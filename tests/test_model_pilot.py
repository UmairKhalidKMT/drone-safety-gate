"""The program around the AI model must keep the gate informed while a slow model thinks."""
import json
import time

from conftest import ROOT
from pilots.model import ModelPilot


class SlowModel:
    def answer(self, instructions, situation):
        time.sleep(3.5)
        return 'Sure! {"thought": "go", "command": "goto", "north": 20, "east": 60, "height": 25, "speed": 6}'


class Link:
    """The drone arrives while the model is thinking and then rolls past the point."""

    def __init__(self):
        self.asked, self.places = [], [(-30, 40), (-30, 46)]

    def ask(self, command, **values):
        self.asked.append(command)
        if command == "status":
            north, east = self.places.pop(0) if len(self.places) > 1 else self.places[0]
            return {"north": north, "east": east, "height": 25, "flying": True, "ai_may_act": True,
                    "ai_waits_because": None, "action": "move", "action_by": "ai"}
        return {"ok": True}


def test_pilot_says_hold_until_the_model_has_decided():
    mission = json.loads((ROOT / "sim/mission.json").read_text())
    link = Link()
    pilot = ModelPilot(link, SlowModel(), mission, json.loads((ROOT / "rules.json").read_text()))
    pilot.target = (-30, 40, 25)
    status = {"north": -30, "east": 36, "height": 25, "flying": True, "ai_waits_because": None, "action": "move"}
    assert pilot.decide(status, []) == {"command": "goto", "ok": True}
    assert link.asked.count("hold") == 2
    assert pilot.target == (20, 60, 25)
