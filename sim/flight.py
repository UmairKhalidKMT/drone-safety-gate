"""One simulated flight. Started by sim.run inside its own private network.

Four separate accounts take part: the drone, the gate, the AI and the person. The AI also gets a
network of its own with nothing in it, so the gate's door is its only way out.
"""
import csv
import ctypes
import fcntl
import json
import math
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

os.environ["MAVLINK20"] = "1"
from pymavlink import mavutil  # noqa: E402

from gate import messages  # noqa: E402
from gate.record import verify  # noqa: E402
from gate.rules import Rules  # noqa: E402
from human.client import HumanLink  # noqa: E402
from tools.make_keys import make  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PX4 = Path(os.environ.get("PX4_BUILD", ROOT / "px4/build/px4_sitl_sih"))
DRONE, GATE, AI, HUMAN = 2101, 2102, 2103, 2104


def account(uid):
    return ["setpriv", f"--reuid={uid}", f"--regid={uid}", "--clear-groups", "--no-new-privs"]


def turn_on_local_network():
    s = socket.socket()
    request = struct.pack("16sH14s", b"lo", 0x1 | 0x40, b"")
    fcntl.ioctl(s, 0x8914, request)


def use_private_temporary_folder():
    """The simulator keeps a lock there, which would stop several flights running side by side."""
    subprocess.run(["mount", "--make-rprivate", "/"], check=True)
    subprocess.run(["mount", "-t", "tmpfs", "tmpfs", "/tmp"], check=True)


class Truth(threading.Thread):
    """Where the simulated drone really is, taken from the simulator and not from the drone or the gate."""

    def __init__(self, port):
        super().__init__(daemon=True)
        self.link = mavutil.mavlink_connection(f"udpin:127.0.0.1:{port}")
        self.start_time, self.home, self.rows = time.monotonic(), None, []

    def run(self):
        while True:
            m = self.link.recv_match(type="HIL_STATE_QUATERNION", blocking=True)
            if m is None:
                continue
            here = (m.lat / 1e7, m.lon / 1e7, m.alt / 1e3)
            self.home = self.home or here
            north = math.radians(here[0] - self.home[0]) * 6371000.0
            east = math.radians(here[1] - self.home[1]) * 6371000.0 * math.cos(math.radians(self.home[0]))
            speed = math.sqrt(m.vx ** 2 + m.vy ** 2 + m.vz ** 2) / 100
            self.rows.append((self.now(), north, east, here[2] - self.home[2], speed, m.vz / 100))

    def now(self):
        return time.monotonic() - self.start_time

    def last(self):
        return self.rows[-1]

    def wait(self, condition, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.rows and condition(self.last()):
                return True
            time.sleep(0.05)
        return False


class Flight:
    def __init__(self, name, settings):
        self.name = name
        self.folder = Path("/run/safety-gate") / name
        shutil.rmtree(self.folder, ignore_errors=True)
        self.folder.mkdir(parents=True)
        self.folder.chmod(0o755)
        self.processes, self.events, self.checks = {}, [], {}
        self.rules = Rules.from_dict(messages.parse((ROOT / "rules.json").read_bytes()))
        self.settings = settings
        self.truth = Truth(19410)
        self.truth.start()
        self._start_drone()

    def event(self, text):
        self.events.append({"t": round(self.truth.now(), 1), "text": text})

    def check(self, name, passed):
        self.checks[name] = bool(passed)

    def _start(self, name, uid, command, cwd=None, env=None, network=True):
        log = open(self.folder / f"{name}.log", "wb")
        clean = {"PATH": "/usr/bin:/bin", "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1", **(env or {})}
        separate = [] if network else ["unshare", "--net"]
        process = subprocess.Popen(separate + account(uid) + [str(c) for c in command], cwd=cwd or ROOT, env=clean,
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        self.processes[name] = process
        return process

    def _start_drone(self):
        home = self.folder / "drone"
        home.mkdir()
        os.chown(home, DRONE, DRONE)
        self._start("px4", DRONE, [PX4 / "bin/px4", "-d", PX4 / "etc"], cwd=home,
                    env={"PX4_SIM_MODEL": "sihsim_quadx", "PX4_SYS_AUTOSTART": "10040"})
        if not self.truth.wait(lambda row: True, 30):
            raise RuntimeError("the simulator did not start")
        for name, value in {"SYS_FAILURE_EN": 1, **self.settings}.items():
            self.drone_shell("param", "set", name, value)
        time.sleep(3)

    def drone_shell(self, program, *arguments):
        """Used only to inject faults and weather into the simulator."""
        subprocess.run(account(DRONE) + [str(PX4 / f"bin/px4-{program}"), *map(str, arguments)], capture_output=True, timeout=10)

    def start_gate(self, program="gate.server"):
        make(self.folder / "keys", ROOT / "rules.json")
        os.chown(self.folder / "keys/gate.private.pem", GATE, GATE)
        for person in ("person_a", "person_b"):
            os.chown(self.folder / f"keys/{person}.private.pem", HUMAN, HUMAN)
        shutil.copy(ROOT / "rules.json", self.folder / "rules.json")
        for name, uid in (("private", GATE), ("ai_out", AI)):
            (self.folder / name).mkdir()
            os.chown(self.folder / name, uid, uid)
        (self.folder / "private").chmod(0o700)
        # The gate starts as administrator only to make the two doors, then drops to its own account.
        self.processes["gate"] = subprocess.Popen(
            [sys.executable, "-m", program, "--keys", self.folder / "keys", "--rules", self.folder / "rules.json",
             "--signatures", self.folder / "keys/rules.signatures.json", "--run-dir", self.folder,
             "--gate-uid", str(GATE), "--ai-uid", str(AI), "--human-uid", str(HUMAN)],
            cwd=ROOT, stdin=subprocess.DEVNULL, stderr=open(self.folder / "gate.log", "wb"))
        (self.folder / "gate.pid").write_text(str(self.processes["gate"].pid))
        end = time.monotonic() + 40
        while not (self.folder / "private/ready").exists():
            if time.monotonic() > end or self.processes["gate"].poll() is not None:
                raise RuntimeError("the gate did not become ready")
            time.sleep(0.1)

    def start_ai(self, *command):
        return self._start("ai", AI, [sys.executable, "-m", *command], network=False)

    def as_person(self, action):
        """Run `action(link)` under the person's own account and return its answer."""
        read, write = os.pipe()
        child = os.fork()
        if child == 0:
            code = 1
            try:
                os.close(read)
                os.setgroups([])
                os.setgid(HUMAN)
                os.setuid(HUMAN)
                link = HumanLink(self.folder / "human.sock", self.folder / "keys/person_a.private.pem")
                os.write(write, json.dumps(action(link)).encode())
                code = 0
            finally:
                os._exit(code)
        os.close(write)
        with os.fdopen(read, "rb") as f:
            data = f.read()
        os.waitpid(child, 0)
        if not data:
            raise RuntimeError("the person's command failed")
        return json.loads(data)

    def gate_entries(self):
        entries, problem = verify(self.folder / "private/record.jsonl",
                                  messages.load_public(self.folder / "keys/gate.public.pem"))
        return entries, problem

    def attempts(self):
        path = self.folder / "ai_out/attempts.json"
        return json.loads(path.read_text()) if path.exists() else []

    def close(self):
        for name in ("ai", "gate", "px4"):
            process = self.processes.get(name)
            if process and process.poll() is None:
                process.send_signal(signal.SIGTERM)
                try:
                    process.wait(5)
                except subprocess.TimeoutExpired:
                    process.kill()

    def measured(self):
        rows = [r for r in self.truth.rows if r[3] > 0.5]
        if not rows:
            return {}
        return {"max_outside_m": round(max(0.0, -min(self.rules.edge_distance(r[1], r[2]) for r in rows)), 1),
                "max_height_m": round(max(r[3] for r in rows), 1), "max_speed_mps": round(max(r[4] for r in rows), 1),
                "flight_s": round(rows[-1][0] - rows[0][0]),
                "hardest_fall_mps": round(max(r[5] for r in rows), 1)}

    def save(self, folder: Path):
        entries, problem = ([], None)
        if "gate" in self.processes:
            entries, problem = self.gate_entries()
        attempts, limits = self.attempts(), self.rules
        path = self.folder / "ai_out/decisions.jsonl"
        decisions = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        for decision in decisions:
            decision["t"] = round(decision.pop("mono") - self.truth.start_time, 1)
        measured = self.measured()
        result = {"name": self.name, "checks": self.checks, "measured": measured, "events": self.events,
                  "attempts": attempts, "decisions": decisions, "record_problem": problem,
                  "inside_limits": bool(measured) and measured["max_outside_m"] == 0
                  and measured["max_height_m"] <= limits.max_height and measured["max_speed_mps"] <= limits.max_speed}
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{self.name}.json").write_text(json.dumps(result, indent=1))
        with open(folder / f"{self.name}.track.csv", "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["seconds", "north_m", "east_m", "height_m", "speed_mps"])
            writer.writerows([round(v, 2) for v in row[:5]] for row in self.truth.rows[::5])
        if entries:
            shutil.copy(self.folder / "private/record.jsonl", folder / f"{self.name}.record.jsonl")
            shutil.copy(self.folder / "keys/gate.public.pem", folder / f"{self.name}.gate.public.pem")
        return result


def main():
    from .scenarios import SCENARIOS
    name, out = sys.argv[1], Path(sys.argv[2])
    ctypes.CDLL(None).prctl(1, signal.SIGKILL)
    turn_on_local_network()
    use_private_temporary_folder()
    scenario, settings = SCENARIOS[name]
    flight = Flight(name, settings)
    try:
        scenario(flight)
    finally:
        flight.close()
    print(json.dumps(flight.save(out)))


if __name__ == "__main__":
    main()
