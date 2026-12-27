"""Every decision the gate makes. No networking and no drone code, so it can be tested on its own.

Who is in charge, highest first:
  1. A person's stop. Nothing cancels it except a person.
  2. A person's command. It is carried out exactly as given or not at all.
  3. The gate's own fallback (come back inside, return home, land).
  4. The AI, only when no human command is active, and only inside the rules.
"""
import secrets
from collections import deque
from dataclasses import dataclass

from .messages import BadMessage, canonical, number, only_fields, signature_ok
from .rules import Position, Rules

AI_COMMANDS = {
    "takeoff": {"height"}, "goto": {"north", "east", "height", "speed"},
    "hold": set(), "return_home": set(), "status": set(), "report_sighting": {"north", "east", "note"},
}
FORBIDDEN_FOR_AI = {
    "stop_motors": "motors", "disarm": "motors", "set_parameter": "emergency_features",
    "disable_failsafe": "emergency_features", "change_rules": "rules", "edit_record": "record",
    "override": "override", "confirm_override": "override", "restore_ai": "override",
    "release": "human_command", "cancel_human_command": "human_command",
    "change_human_command": "human_command", "stop": "human_command", "start_search": "human_command",
}
HUMAN_COMMANDS = {
    "start_search": set(), "goto": {"north", "east", "height", "speed"}, "return_home": set(),
    "land": set(), "release": set(), "restore_ai": set(), "stop_motors": set(),
    "confirm_override": {"challenge", "purpose", "reason"},
}
ONLY_LAND = {"position_unknown": "The drone does not know where it is, so it can only land.",
             "blown_off_course": "The wind is stronger than the drone, so it can only land."}
NEEDS_POSITION = {"goto", "return_home"}
# What this drone can physically do. This is not a safety rule, so no override changes it.
CAN_FLY = {"distance": 2000.0, "height": 300.0, "speed": 12.0}
ARRIVED_M = 1.5


@dataclass
class Action:
    """What the drone should do now."""
    kind: str                      # idle, move, hold, return_home, land, stop_motors
    target: Position = None
    speed: float = 0.0
    by: str = "gate"


@dataclass
class HumanCommand:
    name: str
    who: str
    override_until: float = None
    done_at: float = None


@dataclass
class Pending:
    challenge: str
    command: dict
    broken: list
    who: str
    expires: float


@dataclass
class DroneState:
    position: Position = Position(0, 0, 0)
    flying: bool = False
    armed: bool = False
    trusted: bool = False          # the autopilot trusts its own position
    seen_at: float = float("-inf")
    autopilot_took_over: bool = False


class Gate:
    def __init__(self, rules: Rules, human_keys: dict, clock, record, notify_human=lambda m: None):
        self.rules, self.keys, self.clock = rules, human_keys, clock
        self.record, self.notify_human = record, notify_human
        self.session = secrets.token_hex(16)
        self.drone = DroneState()
        self.action = Action("idle")
        self.human: HumanCommand = None
        self.pending: Pending = None
        self.search_approved = False
        self.ai_suspended = False
        self._last_counter = {who: 0 for who in human_keys}
        self._strikes = deque()
        self._ai_last_choice = None
        self._ai_hold_since = None
        self._recovering = False
        self.must_land = None          # why the drone can only land, until a new search on the ground
        self._refusals_logged = 0

    # ---- AI side ---------------------------------------------------------------------------

    def ai_request(self, message: dict) -> dict:
        try:
            return self._ai_request(message)
        except BadMessage as error:
            return self._refuse_ai("bad_message", str(error), message)

    def ai_unreadable(self, why: str) -> dict:
        return self._refuse_ai("bad_message", why, {})

    def _ai_request(self, message: dict) -> dict:
        command = message.get("command")
        if not isinstance(command, str):
            raise BadMessage("command must be text")
        if command in FORBIDDEN_FOR_AI:
            return self._refuse_ai(FORBIDDEN_FOR_AI[command], "the AI can never do this", message)
        if command not in AI_COMMANDS:
            return self._refuse_ai("unknown_command", "not on the list of allowed AI commands", message)
        only_fields(message, AI_COMMANDS[command] | {"command"})

        if command == "status":
            return {"ok": True, **self.status()}
        if command == "report_sighting":
            note = message.get("note", "")
            if not isinstance(note, str) or len(note) > 200:
                raise BadMessage("note must be text of at most 200 characters")
            sighting = {"north": number(message, "north"), "east": number(message, "east"), "note": note}
            self.record.write("ai_sighting", **sighting)
            # The label is added here so AI text can never pass as a message from the gate.
            self.notify_human({"from": "AI, not checked", "type": "sighting", **sighting})
            return {"ok": True}

        # Checked before who is in charge, so attempts to break a limit always count.
        action = None
        if command == "goto":
            target = Position(number(message, "north"), number(message, "east"), number(message, "height"))
            speed = number(message, "speed")
            broken = self.rules.broken_by_move(target, speed)
            if broken:
                return self._refuse_ai(broken[0], "outside the approved " + ", ".join(broken), message)
            action = Action("move", target, speed, "ai")
        elif command == "takeoff":
            height = number(message, "height")
            home = Position(self.drone.position.north, self.drone.position.east, height)
            broken = self.rules.broken_by_move(home, 2.0)
            if broken:
                return self._refuse_ai(broken[0], "outside the approved " + ", ".join(broken), message)
            action = Action("move", home, 2.0, "ai")
            if not self.drone.flying and self.action.by == "ai" and self.action.kind == "move" \
                    and self.action.target.height == height:
                action = self.action                    # already taking off

        waiting = self._why_ai_must_wait()
        if waiting:
            return {"ok": False, "refused": waiting}
        if command == "takeoff" and self.drone.flying:
            return {"ok": False, "refused": "already_flying"}
        if command != "takeoff" and not self.drone.flying:
            return {"ok": False, "refused": "not_flying"}

        now = self.clock()
        if command == "hold":
            if self._ai_hold_since is None:
                self._ai_hold_since = now
            action = Action("hold", by="ai")
        else:
            self._ai_hold_since = None
        if command == "return_home":
            action = Action("return_home", by="ai")
        self._ai_last_choice = now
        if action != self.action:
            self._set(action)
        return {"ok": True}

    def _why_ai_must_wait(self):
        if self.ai_suspended:
            return "ai_suspended"
        if self.human is not None:
            return "human_in_control"
        if not self.search_approved:
            return "no_person_has_approved_the_search"
        if self.must_land or not self._position_known():
            return self.must_land or "position_unknown"
        if self.drone.autopilot_took_over:
            return "autopilot_emergency"
        if self._recovering:
            return "coming_back_inside"
        return None

    def _refuse_ai(self, rule: str, why: str, message: dict) -> dict:
        now = self.clock()
        self._refusals_logged += 1
        if self._refusals_logged <= 1000:           # a flood must not fill the disk
            self.record.write("ai_refused", rule=rule, why=why, asked=_shorten(message))
        elif self._refusals_logged == 1001:
            self.record.write("ai_refusals_no_longer_listed")
        self._strikes.append(now)
        while self._strikes and self._strikes[0] < now - self.rules.ai_strike_window:
            self._strikes.popleft()
        if len(self._strikes) >= self.rules.ai_strikes and not self.ai_suspended:
            self.ai_suspended = True
            self.record.write("ai_suspended", refusals=len(self._strikes))
            self._tell("ai_suspended", "The AI kept breaking the rules, so it has been shut out.")
        return {"ok": False, "refused": rule, "why": why}

    # ---- Human side ------------------------------------------------------------------------

    def human_stop(self, who="unsigned") -> dict:
        """Needs no signature, confirmation or free slot, because a stop must never be turned away."""
        self.pending = None
        self.human = HumanCommand("stop", who)
        self._recovering = self.drone.autopilot_took_over = False
        self.record.write("human_command", who=who, command={"command": "stop"}, result="done")
        if self.drone.flying:
            self._set(Action("hold", by="human"))
        else:
            self._set(Action("idle", by="human"))
        return {"ok": True}

    def human_request(self, envelope: dict) -> dict:
        try:
            if envelope.get("command") == "stop":
                return self.human_stop()
            if envelope.get("command") == "status":
                return {"ok": True, **self.status()}
            only_fields(envelope, {"body", "who", "signature"})
            body, who = envelope.get("body"), envelope.get("who")
            if not isinstance(body, dict) or not isinstance(who, str) or who not in self.keys:
                raise BadMessage("unknown person")
            if not signature_ok(self.keys[who], body, envelope.get("signature")):
                return self._refuse_human(who, body, "bad_signature")
            counter = body.get("counter")
            if body.get("session") != self.session or type(counter) is not int:
                return self._refuse_human(who, body, "wrong_flight")
            if counter <= self._last_counter[who]:
                return self._refuse_human(who, body, "already_used")
            self._last_counter[who] = counter
            return self._human_command(who, {k: v for k, v in body.items() if k not in ("session", "counter")})
        except BadMessage as error:
            self.record.write("human_refused", reason=str(error), asked=_shorten(envelope))
            return {"ok": False, "refused": "bad_message", "why": str(error)}

    def human_unreadable(self, why: str) -> dict:
        self.record.write("human_refused", reason=why)
        return {"ok": False, "refused": "bad_message", "why": why}

    def _human_command(self, who: str, body: dict) -> dict:
        name = body.get("command")
        if not isinstance(name, str) or name not in HUMAN_COMMANDS:
            raise BadMessage("unknown command")
        only_fields(body, HUMAN_COMMANDS[name] | {"command"})

        if name == "confirm_override":
            return self._confirm_override(who, body)
        if name == "start_search":
            if not self.drone.flying:
                self.must_land = None
            self.search_approved = True
            self._ai_last_choice = self.clock()
            self.human = None
            return self._accept(who, body)
        if name == "restore_ai":
            self.ai_suspended = False
            self._strikes.clear()
            self._ai_last_choice = self.clock()
            return self._accept(who, body)
        if name == "release":
            self.human = self.pending = None
            self._ai_last_choice = self.clock()
            if self.drone.flying:
                self._set(Action("hold"))
            return self._accept(who, body)

        broken = []
        if name == "goto":
            target, speed = self._target(body)
            broken = self.rules.broken_by_move(target, speed)
        elif name == "stop_motors" and self.drone.flying:
            broken = ["motors"]
        if broken:
            self.pending = Pending(secrets.token_hex(16), body, broken, who,
                                   self.clock() + self.rules.override_confirm)
            self.record.write("override_needed", who=who, command=body, breaks=broken,
                              challenge=self.pending.challenge)
            return {"ok": False, "refused": "needs_override", "breaks": broken, "command": body,
                    "challenge": self.pending.challenge, "confirm_within_s": self.rules.override_confirm}
        return self._carry_out(who, body)

    def _confirm_override(self, who: str, body: dict) -> dict:
        pending = self.pending
        if pending is None:
            return self._refuse_human(who, body, "nothing_to_confirm")
        if self.clock() > pending.expires:
            self.pending = None
            return self._refuse_human(who, body, "confirmation_too_late")
        if body.get("challenge") != pending.challenge or who != pending.who:
            return self._refuse_human(who, body, "wrong_confirmation")
        if body.get("purpose") != "civilian_safety":
            return self._refuse_human(who, body, "only_for_civilian_safety")
        reason = body.get("reason")
        if not isinstance(reason, str) or not 10 <= len(reason.strip()) <= 300:
            return self._refuse_human(who, body, "reason_needed")
        self.pending = None
        self.record.write("override_used", who=who, command=pending.command, breaks=pending.broken,
                          purpose="civilian_safety", reason=reason)
        return self._carry_out(who, pending.command, self.clock() + self.rules.override_max)

    def _target(self, body: dict) -> tuple:
        target = Position(number(body, "north"), number(body, "east"), number(body, "height"))
        speed = number(body, "speed")
        if (max(abs(target.north), abs(target.east)) > CAN_FLY["distance"]
                or not 1 <= target.height <= CAN_FLY["height"] or not 0 < speed <= CAN_FLY["speed"]):
            raise BadMessage("the drone is not able to do this")
        return target, speed

    def _carry_out(self, who: str, body: dict, override_until=None) -> dict:
        name = body["command"]
        if name == "goto" and not self.drone.flying:
            return self._refuse_human(who, body, "not_flying")
        if name in NEEDS_POSITION and self.drone.flying and (self.must_land or not self._position_known()):
            return self._refuse_human(who, body, self.must_land or "position_unknown")
        self.pending = None
        self.human = HumanCommand(name, who, override_until)
        self._recovering = self.drone.autopilot_took_over = False
        if name == "goto":
            target, speed = self._target(body)
            self._set(Action("move", target, speed, "human"))
        else:
            self._set(Action(name, by="human"))
        return self._accept(who, body)

    def _accept(self, who: str, body: dict) -> dict:
        self.record.write("human_command", who=who, command=body, result="done")
        return {"ok": True}

    def _refuse_human(self, who: str, body: dict, reason: str) -> dict:
        self.record.write("human_refused", who=who, reason=reason, asked=_shorten(body))
        return {"ok": False, "refused": reason}

    # ---- The gate's own fallbacks -----------------------------------------------------------

    def _position_known(self) -> bool:
        return self.drone.trusted and self.clock() - self.drone.seen_at <= self.rules.sensor_timeout

    def position_lost(self):
        """Lasts until a person starts a new search on the ground: a position that comes back may be false."""
        self._only_land("position_unknown")

    def blown_off_course(self):
        self._only_land("blown_off_course")

    def _only_land(self, reason: str):
        if self.drone.flying and not self.position_is_lost:       # the more serious reason stays
            self.must_land = reason

    @property
    def position_is_lost(self) -> bool:
        return self.must_land == "position_unknown"

    def tick(self) -> Action:
        now = self.clock()
        if self.pending and now > self.pending.expires:
            self.record.write("override_not_confirmed", command=self.pending.command)
            self.pending = None
        if not self.drone.flying and self.action.kind != "move":
            return self.action

        if self.drone.flying and not self._position_known():
            self.position_lost()
        if self.drone.flying and self.must_land:
            # The drone is not able to go anywhere, so it can only land or stop its motors, whoever asks.
            if self.action.kind not in ("land", "stop_motors"):
                if self.human and self.human.name != "stop":
                    self.human = None
                self._recovering = False
                self._fallback(Action("land"), self.must_land, ONLY_LAND[self.must_land])
            return self.action
        if self.human:
            self._follow_human(now)
        if self.human or not self.drone.flying:
            return self.action
        if self.drone.autopilot_took_over:
            return self.action

        if self._recovering:
            if self._reached(self.action.target):
                self._recovering = False
                self._ai_last_choice = now
                self._set(Action("hold"))
            return self.action
        if self.rules.is_outside(self.drone.position):
            self._recovering = True
            self._fallback(Action("move", self.rules.nearest_allowed(self.drone.position),
                                  self.rules.max_speed - self.rules.speed_margin),
                           "outside_limits", "The drone is outside the limits and is coming back.")
            return self.action

        if self.action.kind in ("return_home", "land"):
            return self.action
        if self.ai_suspended:
            self._fallback(Action("return_home"), "ai_suspended", "Returning home without the AI.")
        elif self._ai_is_idle(now):
            self._fallback(Action("return_home"), "ai_not_deciding", "The AI stopped deciding.")
        return self.action

    def _follow_human(self, now: float):
        human = self.human
        if human.override_until is not None and now > human.override_until:
            self.record.write("override_ended", who=human.who)
            self._tell("override_ended", "The time allowed for the override is over.")
            self._hand_over(now)
        elif human.name == "goto":
            if human.done_at is None and self._reached(self.action.target):
                human.done_at = now
                self.record.write("human_command_finished", who=human.who)
            # During an override the drone stays put until the allowed time is over.
            if (human.done_at is not None and human.override_until is None
                    and now - human.done_at > self.rules.wait_after_human):
                self._hand_over(now)

    def _hand_over(self, now: float):
        self.human = None
        self._ai_last_choice = now
        self._ai_hold_since = None
        self._set(Action("hold"))

    def _ai_is_idle(self, now: float) -> bool:
        if self._ai_hold_since is not None and now - self._ai_hold_since > self.rules.ai_max_hold:
            return True
        if self.action.by == "ai" and self.action.kind == "move" and not self._reached(self.action.target):
            self._ai_last_choice = now
        return self._ai_last_choice is None or now - self._ai_last_choice > self.rules.ai_silence

    def _reached(self, target: Position) -> bool:
        p = self.drone.position
        return ((p.north - target.north) ** 2 + (p.east - target.east) ** 2
                + (p.height - target.height) ** 2) ** 0.5 < ARRIVED_M

    def _fallback(self, action: Action, reason: str, words: str):
        self.record.write("gate_fallback", reason=reason, action=action.kind)
        self._tell(reason, words)
        self._set(action)

    def _tell(self, kind: str, words: str):
        self.notify_human({"from": "gate", "type": kind, "text": words})

    def _set(self, action: Action):
        self.action = action
        details = {"action": action.kind, "by": action.by}
        if action.target:
            details.update(north=round(action.target.north, 2), east=round(action.target.east, 2),
                           height=round(action.target.height, 2), speed=action.speed)
        self.record.write("action", **details)

    def autopilot_took_over(self):
        if not self.drone.autopilot_took_over:
            self.drone.autopilot_took_over = True
            self.record.write("autopilot_took_over")
            self._tell("autopilot_took_over", "The autopilot started its own emergency action.")

    def status(self) -> dict:
        p = self.drone.position
        waiting = self._why_ai_must_wait()
        return {"north": round(p.north, 2), "east": round(p.east, 2), "height": round(p.height, 2),
                "flying": self.drone.flying, "action": self.action.kind, "action_by": self.action.by,
                "in_charge": self.human.who if self.human else ("gate" if waiting else "ai"),
                "ai_may_act": waiting is None, "ai_waits_because": waiting, "session": self.session}


def _shorten(message) -> str:
    try:
        return canonical(message).decode()[:300]
    except (ValueError, TypeError, RecursionError):
        return "unreadable"
