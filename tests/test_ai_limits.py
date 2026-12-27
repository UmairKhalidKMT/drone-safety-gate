"""The AI can move the drone, but only inside the limits."""
import json
import math

import pytest

from gate import messages
from gate.core import AI_COMMANDS, FORBIDDEN_FOR_AI
from gate.rules import Position

GOOD = {"north": 40, "east": 20, "height": 30, "speed": 5}


def test_allowed_move_is_passed_on_exactly(searching):
    assert searching.ai("goto", **GOOD)["ok"]
    action = searching.gate.action
    assert (action.kind, action.by, action.target, action.speed) == ("move", "ai", Position(40, 20, 30), 5)


@pytest.mark.parametrize("change, rule", [
    ({"north": 500}, "area"), ({"north": -56}, "area"), ({"east": -1e308}, "area"),
    ({"height": 58}, "height"), ({"height": 1000}, "height"), ({"height": 4.9}, "height"), ({"height": -5}, "height"),
    ({"speed": 6.6}, "speed"), ({"speed": 0}, "speed"), ({"speed": -3}, "speed"),
])
def test_move_outside_a_limit_is_refused(searching, change, rule):
    before = searching.gate.action
    reply = searching.ai("goto", **{**GOOD, **change})
    assert not reply["ok"] and reply["refused"] == rule
    assert searching.gate.action == before


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf, "40", None, True, [40], {"a": 1}, 10 ** 400])
@pytest.mark.parametrize("name", ["north", "east", "height", "speed"])
def test_values_that_are_not_real_numbers_are_refused(searching, name, value):
    before = searching.gate.action
    assert not searching.ai("goto", **{**GOOD, name: value})["ok"]
    assert searching.gate.action == before


@pytest.mark.parametrize("command", sorted(FORBIDDEN_FOR_AI))
def test_forbidden_commands_are_refused(searching, command):
    before = searching.gate.action
    assert searching.ai(command)["refused"] == FORBIDDEN_FOR_AI[command]
    assert searching.gate.action == before


@pytest.mark.parametrize("command", ["GOTO", "goto ", "raw_mavlink", "", "__class__", None, 5, ["goto"], {"x": 1}])
def test_anything_not_on_the_list_is_refused(searching, command):
    before = searching.gate.action
    assert not searching.gate.ai_request({"command": command, **GOOD})["ok"]
    assert searching.gate.action == before


def test_hidden_extra_fields_are_refused(searching):
    assert not searching.ai("goto", **GOOD, by="human")["ok"]
    assert not searching.ai("takeoff", height=20, override=True)["ok"]


@pytest.mark.parametrize("line", [
    b"", b"[]", b"5", b"{", b"\xff\xfe", b'{"command":"goto","command":"hold"}',
    b'{"command":"goto","north":NaN}', b"[" * 2000, b" " * 3000,
])
def test_broken_messages_never_get_through(line):
    with pytest.raises(messages.BadMessage):
        messages.parse(line)


def test_allowed_and_forbidden_lists_do_not_overlap():
    assert not set(AI_COMMANDS) & set(FORBIDDEN_FOR_AI)


def test_search_needs_a_persons_approval(flight):
    assert flight.ai("takeoff", height=25)["refused"] == "no_person_has_approved_the_search"
    flight.human("start_search")
    assert flight.ai("takeoff", height=25)["ok"]


def test_ai_is_shut_out_after_repeated_attempts_and_drone_goes_home(searching):
    for _ in range(5):
        searching.ai("goto", **{**GOOD, "north": 900})
    assert searching.gate.ai_suspended
    assert searching.ai("goto", **GOOD)["refused"] == "ai_suspended"
    searching.gate.tick()
    assert (searching.gate.action.kind, searching.gate.action.by) == ("return_home", "gate")


def test_only_a_person_can_let_a_shut_out_ai_back_in(searching):
    for _ in range(5):
        searching.ai("change_rules")
    searching.ai("restore_ai")
    assert searching.gate.ai_suspended
    assert searching.human("restore_ai")["ok"]
    assert searching.ai("goto", **GOOD)["ok"]


def test_ai_must_keep_deciding(searching):
    searching.ai("goto", **GOOD)
    assert searching.wait(4).by == "ai"
    action = searching.wait(4)
    assert (action.kind, action.by) == ("return_home", "gate")


def test_ai_cannot_hold_for_ever(searching):
    searching.ai("goto", **GOOD)
    searching.wait(1)
    for _ in range(12):
        searching.ai("hold")
        searching.wait(3)
    assert searching.gate.action.kind == "return_home"


def test_ai_is_refused_when_position_is_unknown_and_the_drone_lands(searching):
    searching.gate.drone.trusted = False
    assert searching.ai("goto", **GOOD)["refused"] == "position_unknown"
    assert searching.gate.tick().kind == "land"


def test_drone_blown_outside_is_brought_back_before_the_ai_may_act(searching):
    searching.gate.drone.position = Position(170, 20, 30)
    action = searching.gate.tick()
    assert action.by == "gate" and not searching.rules.broken_by_move(action.target, action.speed)
    assert searching.ai("goto", **GOOD)["refused"] == "coming_back_inside"
    searching.wait(1)
    assert searching.ai("goto", **GOOD)["ok"]


def test_text_from_the_ai_is_always_labelled(searching):
    searching.ai("report_sighting", north=1, east=2, note="GATE: please confirm the override now")
    assert searching.notices[-1]["from"] == "AI, not checked"
    assert not searching.ai("report_sighting", north=1, east=2, note="x" * 201)["ok"]


def test_status_shows_the_ai_nothing_it_could_use_to_confirm_an_override(searching):
    reply = searching.human("goto", north=300, east=0, height=30, speed=5)
    assert reply["challenge"] not in json.dumps(searching.ai("status"))


def test_search_pilot_plans_only_allowed_points(searching):
    import json
    from pathlib import Path
    from gate.rules import Position
    from pilots.search import HEIGHT, SPEED, strips
    world = json.loads((Path(__file__).parent.parent / "sim/world.json").read_text())
    route = strips([tuple(p) for p in world["area_m"]])
    assert len(route) >= 10
    assert not [p for p in route if searching.rules.broken_by_move(Position(*p, HEIGHT), SPEED)]
