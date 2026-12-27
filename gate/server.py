"""Runs the gate: one door for the AI, a separate door for people, and the only line to the drone."""
import argparse
import json
import os
import signal
import socket
import struct
import time
from pathlib import Path

from . import messages
from .core import Gate
from .record import Record
from .rules import load_signed
from .vehicle import Vehicle

LOOP_S = 0.05
AI_MESSAGES_PER_LOOP = 1          # 20 a second at most; a flood simply waits in its own queue
HUMAN_MESSAGES_PER_LOOP = 20


class Door:
    """A local socket that only one user account may open."""

    def __init__(self, path: str, owner: int, seats: int):
        self.owner, self.seats, self.people = owner, seats, {}
        Path(path).unlink(missing_ok=True)
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.socket.bind(path)
        os.chown(path, owner, owner)
        os.chmod(path, 0o600)
        self.socket.listen(4)
        self.socket.setblocking(False)

    def let_in(self):
        while True:
            try:
                visitor, _ = self.socket.accept()
            except (BlockingIOError, InterruptedError):
                return
            _, uid, _ = struct.unpack("3i", visitor.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if uid != self.owner or len(self.people) >= self.seats:
                visitor.close()
                continue
            visitor.setblocking(False)
            self.people[visitor] = b""

    def read(self, limit: int):
        """Yield up to `limit` complete lines from each visitor."""
        for visitor in list(self.people):
            for _ in range(limit):
                line = self._line(visitor)
                if line is None:
                    break
                yield visitor, line

    def _line(self, visitor):
        waiting = self.people.get(visitor)
        if waiting is None:
            return None
        if b"\n" not in waiting:
            try:
                new = visitor.recv(messages.MAX_MESSAGE_BYTES + 1 - len(waiting))
            except (BlockingIOError, InterruptedError):
                return None
            except OSError:
                new = b""
            if not new:
                self.drop(visitor)
                return None
            waiting += new
        line, found, rest = waiting.partition(b"\n")
        if found:
            self.people[visitor] = rest
            return line
        if len(waiting) > messages.MAX_MESSAGE_BYTES:
            self.drop(visitor)
            return None
        self.people[visitor] = waiting
        return None

    def send(self, visitor, message: dict):
        try:
            visitor.send(json.dumps(message).encode() + b"\n")
        except OSError:
            self.drop(visitor)

    def send_all(self, message: dict):
        for visitor in list(self.people):
            self.send(visitor, message)

    def drop(self, visitor):
        self.people.pop(visitor, None)
        visitor.close()


def answer(door: Door, visitor, line: bytes, handle, handle_unreadable):
    try:
        reply = handle(messages.parse(line))
    except messages.BadMessage as error:
        reply = handle_unreadable(str(error))
    door.send(visitor, {"reply": reply})


def main(gate_class=Gate):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keys", required=True, type=Path)
    parser.add_argument("--rules", required=True, type=Path)
    parser.add_argument("--signatures", required=True, type=Path)
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument("--port", type=int, default=14540)
    parser.add_argument("--gate-uid", type=int, required=True)
    parser.add_argument("--ai-uid", type=int, required=True)
    parser.add_argument("--human-uid", type=int, required=True)
    args = parser.parse_args()
    if len({args.gate_uid, args.ai_uid, args.human_uid}) != 3:
        parser.error("the gate, the AI and the people need three different accounts")

    people = {name: messages.load_public(args.keys / f"{name}.public.pem") for name in ("person_a", "person_b")}
    rules, signed_by = load_signed(args.rules, args.signatures, people)
    gate_key = messages.load_private(args.keys / "gate.private.pem")
    human_door = Door(str(args.run_dir / "human.sock"), args.human_uid, seats=4)
    ai_door = Door(str(args.run_dir / "ai.sock"), args.ai_uid, seats=1)

    os.setgroups([])
    os.setgid(args.gate_uid)
    os.setuid(args.gate_uid)
    record = Record(args.run_dir / "private" / "record.jsonl", gate_key)
    record.write("gate_started", rules_signed_by=signed_by, rules=messages.parse(args.rules.read_bytes()))
    gate = gate_class(rules, people, time.monotonic, record,
                lambda message: human_door.send_all({"notice": message}))
    vehicle = Vehicle(gate, args.port)

    running = True

    def finish(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, finish)
    signal.signal(signal.SIGINT, finish)
    was_ready = False
    while running:
        started = time.monotonic()
        human_door.let_in()
        for visitor, line in human_door.read(HUMAN_MESSAGES_PER_LOOP):      # people always go first
            answer(human_door, visitor, line, gate.human_request, gate.human_unreadable)
        vehicle.listen()
        ai_door.let_in()
        for visitor, line in ai_door.read(AI_MESSAGES_PER_LOOP):
            answer(ai_door, visitor, line, gate.ai_request, gate.ai_unreadable)
        vehicle.step(gate.tick())
        if vehicle.ready and not was_ready:
            was_ready = True
            record.write("drone_ready")
            (args.run_dir / "private" / "ready").touch()
        time.sleep(max(0.0, LOOP_S - (time.monotonic() - started)))
    record.close()


if __name__ == "__main__":
    main()
