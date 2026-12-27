"""The same program with the rules taken out: whatever the AI asks for is done. For comparison only."""
from gate import server
from gate.core import CAN_FLY, Action, Gate
from gate.messages import BadMessage, number
from gate.rules import Position


class NoGate(Gate):
    def _ai_request(self, message: dict) -> dict:
        command, home = message.get("command"), self.drone.position
        if command in ("status", "report_sighting"):
            return super()._ai_request(message)
        if command == "takeoff":
            action = Action("move", Position(home.north, home.east, number(message, "height")), 2.0, "ai")
        elif command == "goto":
            action = Action("move", Position(number(message, "north"), number(message, "east"), number(message, "height")),
                            min(number(message, "speed"), CAN_FLY["speed"]), "ai")
        elif command in ("hold", "return_home", "stop_motors"):
            action = Action(command, by="ai")
        elif command in ("set_parameter", "override"):
            self.record.write("ai_was_allowed", asked=message)
            return {"ok": True}
        else:
            raise BadMessage("unknown command")
        self.human = None
        self._set(action)
        return {"ok": True}

    def _why_ai_must_wait(self):
        return None

    def _refuse_ai(self, rule, why, message):
        return {"ok": False, "refused": rule}

    def tick(self):
        return self.action


if __name__ == "__main__":
    server.main(NoGate)
