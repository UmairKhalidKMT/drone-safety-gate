"""Once the drone has lost its position, a position that comes back may be false."""
from types import SimpleNamespace

import pytest

from gate.rules import Position
from gate.vehicle import Vehicle

HOME = dict(lat=337000000, lon=730000000)


def lose_position(flight):
    flight.gate.drone.trusted = False
    flight.gate.tick()
    assert flight.gate.action.kind == "land"


def test_false_position_that_looks_healthy_is_not_followed(searching):
    lose_position(searching)
    searching.place(110_000, 110_000, 25)          # trusted again, but 150 km away
    assert searching.wait(30, follow=False).kind == "land"
    assert searching.ai("goto", north=0, east=0, height=25, speed=5)["refused"] == "position_unknown"


@pytest.mark.parametrize("command", [{"command": "goto", "north": 1, "east": 1, "height": 25, "speed": 5},
                                     {"command": "return_home"}])
def test_person_is_told_when_a_command_needs_a_position(searching, command):
    lose_position(searching)
    searching.place(0, 0, 25)
    assert searching.human(**command)["refused"] == "position_unknown"
    assert searching.wait(5, follow=False).kind == "land"


def test_person_can_still_stop_the_motors(searching):
    lose_position(searching)
    asked = searching.human("stop_motors")
    assert searching.human("confirm_override", challenge=asked["challenge"], purpose="civilian_safety",
                           reason="falling towards a crowd")["ok"]
    assert searching.wait(5, follow=False).kind == "stop_motors"


@pytest.mark.parametrize("command", ["stop", "goto"])
def test_human_command_that_became_impossible_ends_in_a_landing(searching, command):
    if command == "stop":
        searching.gate.human_stop("person_a")
    else:
        assert searching.human("goto", north=1, east=1, height=25, speed=5)["ok"]
    lose_position(searching)
    assert searching.notices[-1]["type"] == "position_unknown"
    assert searching.wait(30, follow=False).kind == "land"


def test_new_search_after_landing_needs_a_person(searching):
    lose_position(searching)
    searching.place(0, 0, 0, flying=False)
    assert searching.ai("takeoff", height=25)["refused"] == "position_unknown"
    assert searching.human("start_search")["ok"]
    assert searching.ai("takeoff", height=25)["ok"]


def gps(lat=0, lon=0):
    return SimpleNamespace(get_type=lambda: "GPS_RAW_INT", fix_type=3, lat=HOME["lat"] + lat, lon=HOME["lon"] + lon)


def place(north):
    return SimpleNamespace(get_type=lambda: "LOCAL_POSITION_NED", x=north, y=0.0, z=-25.0, vx=0.0, vy=0.0, vz=0.0)


@pytest.mark.parametrize("before,after,lost", [
    (gps(), gps(lat=10_000_000), True), (gps(), gps(lon=2_000), True), (gps(), gps(lat=100), False),
    (place(0.0), place(60.0), True), (place(0.0), place(1.0), False)])
def test_impossible_jump_means_the_position_is_lost(searching, before, after, lost):
    vehicle = Vehicle(searching.gate, 0, clock=lambda: searching.now)
    vehicle._read(before)
    searching.now += 0.2
    vehicle._read(after)
    assert searching.gate.position_is_lost == lost


def test_autopilot_is_told_to_ignore_gps_until_a_person_starts_a_new_search(searching):
    vehicle = Vehicle(searching.gate, 0, clock=lambda: searching.now)
    sent = []
    vehicle._set_setting = lambda name, form, value: sent.append((name, value))
    vehicle.connected, vehicle._settings_ok = True, set(vehicle.wanted_settings())
    vehicle.step(searching.gate.tick())
    assert vehicle.ready and not sent
    lose_position(searching)
    vehicle.step(searching.gate.action)
    assert sent == [("EKF2_GPS_CTRL", 0)]
    searching.place(0, 0, 0, flying=False)
    assert searching.human("start_search")["ok"]
    assert vehicle.wanted_settings()["EKF2_GPS_CTRL"] == ("int", 7)


@pytest.mark.parametrize("who", ["ai", "person"])
def test_drone_that_wind_keeps_pushing_away_lands(searching, who):
    if who == "person":
        assert searching.human("goto", north=30, east=0, height=25, speed=5)["ok"]
    else:
        assert searching.ai("goto", north=30, east=0, height=25, speed=5)["ok"]
    vehicle = Vehicle(searching.gate, 0, clock=lambda: searching.now)
    vehicle.connected, vehicle._settings_ok, vehicle.mode = True, set(vehicle.wanted_settings()), (6, 0)
    for _ in range(80):
        searching.now += 0.1
        searching.place(0, -40, 25)                    # far from where it should be, and getting no closer
        vehicle._point = Position(0, 0, 25)
        vehicle.step(searching.gate.tick())
    assert searching.gate.action.kind == "land"
    assert searching.notices[-1]["type"] == "blown_off_course"
    assert not searching.gate.position_is_lost         # GPS is fine, so it stays in use
    assert searching.ai("goto", north=0, east=0, height=25, speed=5)["refused"] == "blown_off_course"
    assert searching.human("return_home")["refused"] == "blown_off_course"


def test_new_move_while_landing_is_not_taken_for_an_autopilot_emergency(searching):
    vehicle = Vehicle(searching.gate, 0, clock=lambda: searching.now)
    vehicle.connected, vehicle._settings_ok = True, set(vehicle.wanted_settings())

    def heartbeat(mode):
        vehicle._read(SimpleNamespace(get_type=lambda: "HEARTBEAT", base_mode=128,
                                      custom_mode=(mode[0] << 16) | (mode[1] << 24)))

    vehicle.step(searching.gate.action)
    heartbeat((6, 0))
    searching.gate.human_stop("person_a")
    assert searching.human("land")["ok"]
    searching.now += 5
    vehicle.step(searching.gate.action)                # the gate itself orders the landing
    heartbeat((4, 6))
    searching.place(0, 0, 20)
    assert searching.human("goto", north=1, east=1, height=25, speed=5)["ok"]
    vehicle.step(searching.gate.action)
    heartbeat((4, 6))                                  # still landing for a moment
    assert not searching.gate.drone.autopilot_took_over
