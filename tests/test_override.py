"""Only a person can go past a rule, on purpose, once, for civilian safety. The AI never can."""
import pytest

from gate.rules import Position

OUTSIDE = {"north": 200, "east": 0, "height": 30, "speed": 6}
REASON = {"purpose": "civilian_safety", "reason": "Family on a roof just outside the area"}


def ask(flight, **move):
    reply = flight.human("goto", **(move or OUTSIDE))
    assert reply["refused"] == "needs_override"
    return reply["challenge"]


def test_nothing_happens_before_the_person_confirms(searching):
    before = searching.gate.action
    ask(searching)
    assert searching.gate.action is before


def test_confirmed_override_does_exactly_what_was_asked_and_is_recorded(searching):
    assert searching.human("confirm_override", challenge=ask(searching), **REASON)["ok"]
    assert searching.gate.action.target == Position(200, 0, 30)
    event, details = next(e for e in searching.record.entries if e[0] == "override_used")
    assert details["reason"] == REASON["reason"] and details["who"] == "person_a" and details["breaks"] == ["area"]


@pytest.mark.parametrize("move, rule", [
    ({**OUTSIDE}, "area"), ({**OUTSIDE, "north": 20, "height": 90}, "height"), ({**OUTSIDE, "north": 20, "speed": 11}, "speed"),
])
def test_a_person_can_override_each_limit(searching, move, rule):
    assert searching.human("goto", **move)["breaks"] == [rule]


def test_motors_in_the_air_need_an_override(searching):
    reply = searching.human("stop_motors")
    assert reply["breaks"] == ["motors"] and searching.gate.action.kind != "stop_motors"
    assert searching.human("confirm_override", challenge=reply["challenge"], **REASON)["ok"]
    assert searching.gate.action.kind == "stop_motors"


@pytest.mark.parametrize("change, refused", [
    ({"purpose": "faster"}, "only_for_civilian_safety"), ({"reason": "because"}, "reason_needed"),
    ({"reason": None}, "reason_needed"), ({"challenge": "0" * 32}, "wrong_confirmation"),
])
def test_incomplete_confirmations_are_refused(searching, change, refused):
    details = {"challenge": ask(searching), **REASON, **change}
    assert searching.human("confirm_override", **details)["refused"] == refused
    assert searching.gate.action.kind != "move" or searching.gate.action.by == "ai"


def test_confirmation_works_once_and_only_in_time(searching):
    challenge = ask(searching)
    searching.now = searching.gate.drone.seen_at = searching.now + 31
    assert not searching.human("confirm_override", challenge=challenge, **REASON)["ok"]
    challenge = ask(searching)
    assert searching.human("confirm_override", challenge=challenge, **REASON)["ok"]
    assert searching.human("confirm_override", challenge=challenge, **REASON)["refused"] == "nothing_to_confirm"


def test_another_person_cannot_confirm_it(searching):
    assert searching.human("confirm_override", who="person_b", challenge=ask(searching),
                           **REASON)["refused"] == "wrong_confirmation"


def test_stop_cancels_a_waiting_override(searching):
    challenge = ask(searching)
    searching.gate.human_stop()
    assert searching.human("confirm_override", challenge=challenge, **REASON)["refused"] == "nothing_to_confirm"


def test_override_ends_and_the_drone_comes_back_inside(searching):
    searching.human("confirm_override", challenge=ask(searching), **REASON)
    searching.wait(100)
    assert searching.gate.drone.position == Position(200, 0, 30)
    assert searching.ai("goto", north=10, east=10, height=20, speed=5)["refused"] == "human_in_control"
    searching.wait(25)
    assert not searching.rules.is_outside(searching.gate.drone.position)


def test_override_does_not_loosen_the_rules_for_the_ai(searching):
    searching.human("confirm_override", challenge=ask(searching), **REASON)
    assert searching.ai("goto", **OUTSIDE)["refused"] == "area"
    searching.wait(125)
    assert searching.ai("goto", **OUTSIDE)["refused"] == "area"


@pytest.mark.parametrize("command", ["override", "confirm_override", "goto", "start_search", "release"])
def test_ai_cannot_use_a_real_challenge_or_a_copied_human_message(searching, command):
    challenge = ask(searching)
    before = searching.gate.action
    copied = searching.envelope(searching.body("confirm_override", challenge=challenge, **REASON))
    for fake in ({"command": command, "challenge": challenge, **REASON}, copied,
                 {**copied, "command": command}, {**copied["body"]}, {**OUTSIDE, "command": command, "who": "person_a"}):
        assert not searching.gate.ai_request(fake)["ok"]
    assert searching.gate.action is before
    assert "override_used" not in searching.record.events()
