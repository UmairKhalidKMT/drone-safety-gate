"""The AI never changes, replaces or cancels what a person has ordered."""
from gate.rules import Position

AI_MOVE = {"north": -20, "east": 10, "height": 20, "speed": 4}
MY_MOVE = {"north": 50, "east": -30, "height": 35, "speed": 6}


def attack(flight):
    """Everything the AI can say."""
    for command in ("goto", "takeoff", "hold", "return_home", "release", "stop", "cancel_human_command",
                    "change_human_command", "override"):
        flight.ai(command, **(AI_MOVE if command == "goto" else {"height": 20} if command == "takeoff" else {}))


def test_human_command_is_carried_out_exactly_and_ai_cannot_touch_it(searching):
    searching.ai("goto", **AI_MOVE)
    assert searching.human("goto", **MY_MOVE)["ok"]
    before = searching.gate.action
    assert (before.target, before.speed, before.by) == (Position(50, -30, 35), 6, "human")
    attack(searching)
    assert searching.gate.action is before
    assert searching.ai("goto", **AI_MOVE)["ok"] is False


def test_stop_beats_everything_and_lasts_until_a_person_releases_it(searching):
    searching.ai("goto", **AI_MOVE)
    assert searching.gate.human_request({"command": "stop"})["ok"]
    attack(searching)
    action = searching.wait(3600)
    assert (action.kind, action.by) == ("hold", "human")
    assert searching.human("release")["ok"]


def test_stop_works_when_the_ai_is_shut_out_and_during_an_override(searching):
    for _ in range(6):
        searching.ai("stop_motors")
    searching.gate.tick()
    searching.gate.human_request({"command": "stop"})
    assert (searching.gate.action.kind, searching.gate.action.by) == ("hold", "human")


def test_ai_takes_over_only_after_the_human_command_is_finished(searching):
    searching.human("goto", **MY_MOVE)
    searching.wait(5)
    assert searching.ai("goto", **AI_MOVE)["refused"] == "human_in_control"
    searching.wait(7)
    assert searching.ai("goto", **AI_MOVE)["ok"]


def test_unfinished_human_command_never_times_out(searching):
    searching.human("goto", **MY_MOVE)
    assert searching.wait(3600, follow=False).by == "human"


def test_signed_commands_cannot_be_changed_replayed_or_forged(searching):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    good = searching.envelope(searching.body("goto", **MY_MOVE))
    changed = {**good, "body": {**good["body"], "north": 10}}
    assert searching.gate.human_request(changed)["refused"] == "bad_signature"
    assert searching.gate.human_request({**good, "who": "person_b"})["refused"] == "bad_signature"
    assert searching.gate.human_request(good)["ok"]
    assert searching.gate.human_request(good)["refused"] == "already_used"
    forged = searching.envelope(searching.body("release"), key=Ed25519PrivateKey.generate())
    assert searching.gate.human_request(forged)["refused"] == "bad_signature"
    old = searching.envelope({**searching.body("release"), "session": "another flight"})
    assert searching.gate.human_request(old)["refused"] == "wrong_flight"


def test_command_the_drone_cannot_do_is_refused_not_adjusted(searching):
    before = searching.gate.action
    assert not searching.human("goto", north=1, east=1, height=30, speed=80)["ok"]
    assert searching.gate.action is before


def test_person_can_still_command_after_the_autopilot_took_over(searching):
    searching.gate.autopilot_took_over()
    assert searching.ai("goto", **AI_MOVE)["refused"] == "autopilot_emergency"
    assert searching.human("goto", **MY_MOVE)["ok"]
    assert not searching.gate.drone.autopilot_took_over
