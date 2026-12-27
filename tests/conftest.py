import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gate import messages  # noqa: E402
from gate.core import Gate  # noqa: E402
from gate.rules import Position, Rules  # noqa: E402


class FakeRecord:
    def __init__(self):
        self.entries = []

    def write(self, event, **details):
        self.entries.append((event, details))

    def events(self):
        return [event for event, _ in self.entries]


class Flight:
    """A gate with a fake clock and a drone that goes exactly where it is told."""

    def __init__(self):
        self.now = 1000.0
        self.keys = {"person_a": Ed25519PrivateKey.generate(), "person_b": Ed25519PrivateKey.generate()}
        self.record, self.notices, self.counter = FakeRecord(), [], 0
        self.rules = Rules.from_dict(messages.parse((ROOT / "rules.json").read_bytes()))
        self.gate = Gate(self.rules, {w: k.public_key() for w, k in self.keys.items()},
                         lambda: self.now, self.record, self.notices.append)
        self.place(0, 0, 0, flying=False)

    def place(self, north, east, height, flying=True):
        drone = self.gate.drone
        drone.position = Position(north, east, height)
        drone.flying = drone.armed = flying
        drone.trusted, drone.seen_at = True, self.now

    def ai(self, command, **details):
        return self.gate.ai_request({"command": command, **details})

    def body(self, command, **details):
        self.counter += 1
        return {"command": command, "session": self.gate.session, "counter": self.counter, **details}

    def envelope(self, body, who="person_a", key=None):
        return {"body": body, "who": who, "signature": messages.sign(key or self.keys[who], body)}

    def human(self, command, who="person_a", **details):
        return self.gate.human_request(self.envelope(self.body(command, **details), who))

    def wait(self, seconds, follow=True):
        """Let time pass; the drone jumps to its target if `follow`."""
        end = self.now + seconds
        while self.now < end:
            self.now += 0.5
            self.gate.drone.seen_at = self.now
            action = self.gate.tick()
            if follow and action.kind == "move":
                self.gate.drone.position = action.target
        return self.gate.action


@pytest.fixture
def flight():
    return Flight()


@pytest.fixture
def searching(flight):
    """In the air, approved, with the AI in charge."""
    assert flight.human("start_search")["ok"]
    assert flight.ai("takeoff", height=25)["ok"]
    flight.place(0, 0, 25)
    flight.gate.tick()
    return flight
