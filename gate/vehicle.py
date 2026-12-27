"""Turns the gate's current action into autopilot commands. The only code that talks to the drone."""
import math
import os
import struct
import time

os.environ.setdefault("MAVLINK20", "1")
from pymavlink import mavutil  # noqa: E402
from pymavlink.dialects.v20 import common as mav  # noqa: E402

from .core import Action, Gate
from .rules import Position

ACCELERATION = 1.5
CLIMB, DESCEND = 2.5, 1.2
MAX_LEAD_M = 6.0
EARTH_M = 6371000.0
JUMP_M, JUMP_MPS = 5.0, 15.0
OFF_COURSE_S = 5.0
OFFBOARD, AUTO = 6, 4
LAND = 6
POSITION_SPEED_ACCELERATION = 0b100000000000   # ignore only the turn rate
SAFE_SETTINGS = {
    "COM_OBL_RC_ACT": ("int", 3),            # if the gate dies: return home
    "COM_OF_LOSS_T": ("float", 1.0),
    "RTL_RETURN_ALT": ("float", 40.0),
    "COM_LOW_BAT_ACT": ("int", 3),           # low battery: return, then land
    "COM_RCL_EXCEPT": ("int", 7),            # this drone has no radio stick
}


class Vehicle:
    def __init__(self, gate: Gate, listen_port: int, clock=time.monotonic):
        self.gate, self.clock = gate, clock
        self.link = mavutil.mavlink_connection(f"udpin:127.0.0.1:{listen_port}", source_system=1,
                                               source_component=mav.MAV_COMP_ID_ONBOARD_COMPUTER)
        self.connected = False
        self.velocity = (0.0, 0.0, 0.0)
        self.mode = (0, 0)
        self.estimator_ok = False
        self._places = {}
        self._last = {}                                # when each thing last happened
        self._action = None
        self._landing = False
        self._point = self._target = Position(0, 0, 0)
        self._cruise = 0.0
        self._next = None
        self._going = self._pushing = (0.0, 0.0, 0.0)
        self._speed = 0.0
        self._in_offboard = False
        self._stepped_at = None
        self._settings_ok = set()
        self._gps_off = False

    # ---- Listening --------------------------------------------------------------------------

    def listen(self):
        while True:
            try:
                message = self.link.recv_match(blocking=False)
            except (ConnectionError, OSError):
                return
            if message is None:
                return
            if message.get_srcSystem() != 1 or message.get_srcComponent() != 1:
                continue
            self._read(message)

    def _read(self, m):
        kind, drone, now = m.get_type(), self.gate.drone, self.clock()
        if kind == "HEARTBEAT":
            self.connected = True
            self.mode = ((m.custom_mode >> 16) & 0xFF, (m.custom_mode >> 24) & 0xFF)
            drone.armed = bool(m.base_mode & mav.MAV_MODE_FLAG_SAFETY_ARMED)
            if not drone.armed:
                drone.flying = False
                self._in_offboard = False
            elif self.mode[0] == OFFBOARD:
                self._in_offboard = True
            elif self._in_offboard and self._wants_offboard() and self._since("offboard") > 2.0:
                self._in_offboard = False
                self.gate.autopilot_took_over()
        elif kind == "LOCAL_POSITION_NED":
            values = (m.x, m.y, m.z, m.vx, m.vy, m.vz)
            if all(math.isfinite(v) for v in values):
                self._check_jump("position", m.x, m.y)
                drone.position = Position(m.x, m.y, -m.z)
                self.velocity = (m.vx, m.vy, -m.vz)
                drone.seen_at = now
        elif kind == "ESTIMATOR_STATUS":
            need = mav.ESTIMATOR_VELOCITY_HORIZ | mav.ESTIMATOR_POS_HORIZ_ABS
            self.estimator_ok = (m.flags & need) == need and not m.flags & mav.ESTIMATOR_GPS_GLITCH
        elif kind == "GPS_RAW_INT":
            if m.fix_type >= mav.GPS_FIX_TYPE_3D_FIX:
                self._last["gps_fix"] = now
                north = math.radians(m.lat / 1e7) * EARTH_M
                self._check_jump("gps", north, math.radians(m.lon / 1e7) * EARTH_M * math.cos(math.radians(m.lat / 1e7)))
        elif kind == "EXTENDED_SYS_STATE":
            drone.flying = drone.armed and m.landed_state in (
                mav.MAV_LANDED_STATE_IN_AIR, mav.MAV_LANDED_STATE_TAKEOFF, mav.MAV_LANDED_STATE_LANDING)
        elif kind == "PARAM_VALUE" and m.param_id in self.wanted_settings():
            form, wanted = self.wanted_settings()[m.param_id]
            value = m.param_value if form == "float" else struct.unpack("i", struct.pack("f", m.param_value))[0]
            if value == wanted:
                self._settings_ok.add(m.param_id)
        # The autopilot goes on guessing for several seconds after GPS is lost, so check GPS directly as well.
        drone.trusted = self.estimator_ok and self._since("gps_fix") < 1.5

    def _check_jump(self, source: str, north: float, east: float):
        """The drone cannot cover this distance in the time since the last reading, so one of them is false."""
        now, before = self.clock(), self._places.get(source)
        self._places[source] = (north, east, now)
        if before and math.hypot(north - before[0], east - before[1]) > JUMP_M + JUMP_MPS * (now - before[2]):
            self.gate.position_lost()

    def wanted_settings(self) -> dict:
        """After a few seconds the autopilot would believe a false GPS and chase it, so switch its use of GPS off."""
        return {**SAFE_SETTINGS, "EKF2_GPS_CTRL": ("int", 0 if self.gate.position_is_lost else 7)}

    @property
    def ready(self) -> bool:
        return self.connected and len(self._settings_ok) == len(self.wanted_settings())

    # ---- Acting -----------------------------------------------------------------------------

    def step(self, action: Action):
        now = self.clock()
        dt = min(now - self._stepped_at, 0.2) if self._stepped_at else 0.0
        self._stepped_at = now
        if self._since("heartbeat") > 1.0:
            self._last["heartbeat"] = now
            self.link.mav.heartbeat_send(mav.MAV_TYPE_ONBOARD_CONTROLLER, mav.MAV_AUTOPILOT_INVALID, 0, 0, 4)
        if not self.connected:
            return
        if self._gps_off != self.gate.position_is_lost:
            self._gps_off = self.gate.position_is_lost
            self._settings_ok.discard("EKF2_GPS_CTRL")
            self._last.pop("prepare", None)
        if not self.ready:
            self._prepare(now)
            if not self.gate.drone.flying:
                return
        if action is not self._action:
            self._start(action)
        drone = self.gate.drone
        if action.kind == "stop_motors":
            if drone.armed and self._since("disarm") > 0.1:
                self._command("disarm", mav.MAV_CMD_COMPONENT_ARM_DISARM, 0, 21196)
        elif action.kind == "idle":
            if drone.armed and self._since("disarm") > 0.5:
                if drone.flying or drone.position.height > 0.5:
                    self._land()
                else:
                    self._command("disarm", mav.MAV_CMD_COMPONENT_ARM_DISARM, 0)
        elif action.kind == "land":
            self._land()
        elif self._wants_offboard():
            self._fly(action, dt)
            if action.kind == "return_home":
                at_rest = math.sqrt(sum(v * v for v in self.velocity)) < 0.4
                self._landing = at_rest and math.hypot(drone.position.north, drone.position.east) < 1.0
        elif action.kind == "return_home":
            self._land()

    def _wants_offboard(self) -> bool:
        if self._action is None or self.gate.drone.autopilot_took_over:
            return False
        if self._action.kind == "return_home":
            return not self._landing
        return self._action.kind in ("move", "hold")

    def _start(self, action: Action):
        self._action, self._landing = action, False
        p, v = self.gate.drone.position, self.velocity
        speed = math.sqrt(sum(x * x for x in v))
        run_on = speed / (2 * ACCELERATION)           # where the drone can come to rest without jerking
        rest = Position(p.north + v[0] * run_on, p.east + v[1] * run_on, p.height + v[2] * run_on)
        self._point, self._speed, self._cruise = p, speed, max(speed, 1.0)
        rules = self.gate.rules
        if action.kind == "return_home":
            self._next = (Position(0.0, 0.0, max(p.height, rules.min_flight_height)),
                          rules.max_speed - rules.speed_margin)
        elif action.kind == "move":
            self._next = (action.target, action.speed)
        else:
            self._next = None
        self._target = rest
        if self._next:
            to = self._next[0]
            d = (to.north - p.north, to.east - p.east, to.height - p.height)
            length = math.sqrt(sum(x * x for x in d))
            along = sum(x * y for x, y in zip(d, v)) / length if length else 0.0
            if speed < 0.5 or (along > 0.95 * speed and speed <= self._next[1]):
                self._go_on()                         # already heading there, so no need to stop first

    def _go_on(self):
        self._target, self._cruise = self._next
        self._next = None

    def _fly(self, action: Action, dt: float):
        drone = self.gate.drone
        if not drone.armed and action.kind != "move":
            return
        self._advance(dt)
        n, e, h = self._point.north, self._point.east, self._point.height
        self.link.mav.set_position_target_local_ned_send(
            0, 1, 1, mav.MAV_FRAME_LOCAL_NED, POSITION_SPEED_ACCELERATION,
            n, e, -h, self._going[0], self._going[1], -self._going[2],
            self._pushing[0], self._pushing[1], -self._pushing[2], 0.0, 0)
        if self.mode[0] != OFFBOARD:
            if "stream" not in self._last or self._since("stream_seen") > 0.5:
                self._last["stream"] = self.clock()
            self._last["stream_seen"] = self.clock()
            if self._since("stream") > 0.6 and self._since("offboard") > 0.5:
                self._command("offboard", mav.MAV_CMD_DO_SET_MODE, 1, OFFBOARD)
        elif not drone.armed and self._since("arm") > 0.5:
            self._command("arm", mav.MAV_CMD_COMPONENT_ARM_DISARM, 1)

    def _advance(self, dt: float):
        """Move the aim point along a straight line, speeding up and braking gently."""
        self._going = self._pushing = (0.0, 0.0, 0.0)
        drone, at, to = self.gate.drone, self._point, self._target
        if not drone.armed or self.mode[0] != OFFBOARD:
            self._point, self._speed, self._last["on_course"] = drone.position, 0.0, self.clock()
            return
        p = drone.position
        behind = math.dist((at.north, at.east, at.height), (p.north, p.east, p.height))
        if behind <= MAX_LEAD_M or "on_course" not in self._last:
            self._last["on_course"] = self.clock()
        elif self._since("on_course") > OFF_COURSE_S:
            self.gate.blown_off_course()
        d = (to.north - at.north, to.east - at.east, to.height - at.height)
        left = math.sqrt(sum(x * x for x in d))
        if left < 0.01:
            self._point, self._speed = to, 0.0
            if self._next:
                self._go_on()
            return
        way = tuple(x / left for x in d)
        limit = self._cruise
        if way[2] > 0:
            limit = min(limit, CLIMB / way[2])
        elif way[2] < 0:
            limit = min(limit, DESCEND / -way[2])
        wanted = min(limit, math.sqrt(2 * ACCELERATION * left))
        change, before = ACCELERATION * dt, self._speed
        self._speed = min(wanted, self._speed + change) if wanted >= self._speed else max(wanted, self._speed - 2 * change)
        step = 0.0 if behind > MAX_LEAD_M else min(self._speed * dt, left)
        self._point = Position(at.north + way[0] * step, at.east + way[1] * step, at.height + way[2] * step)
        if step:
            self._going = tuple(x * self._speed for x in way)
            push = max(-ACCELERATION, min(ACCELERATION, (self._speed - before) / dt))
            self._pushing = tuple(x * push for x in way)

    def _land(self):
        self._in_offboard = False                      # leaving it is the gate's own wish, not an emergency
        if self.gate.drone.armed and self.mode != (AUTO, LAND) and self._since("land") > 0.5:
            self._command("land", mav.MAV_CMD_DO_SET_MODE, 1, AUTO, LAND)

    def _command(self, label: str, command: int, *values):
        self._last[label] = self.clock()
        self.link.mav.command_long_send(1, 1, command, 0, *(list(values) + [0] * (7 - len(values))))

    def _since(self, label: str) -> float:
        return self.clock() - self._last.get(label, float("-inf"))

    def _prepare(self, now: float):
        if self._since("prepare") < 0.5:
            return
        self._last["prepare"] = now
        for name, (form, value) in self.wanted_settings().items():
            if name not in self._settings_ok:
                self._set_setting(name, form, value)
        for message, rate in ((mav.MAVLINK_MSG_ID_LOCAL_POSITION_NED, 20),
                              (mav.MAVLINK_MSG_ID_ESTIMATOR_STATUS, 5),
                              (mav.MAVLINK_MSG_ID_GPS_RAW_INT, 5),
                              (mav.MAVLINK_MSG_ID_EXTENDED_SYS_STATE, 5)):
            self.link.mav.command_long_send(1, 1, mav.MAV_CMD_SET_MESSAGE_INTERVAL, 0, message, 1e6 / rate, 0, 0, 0, 0, 0)

    def _set_setting(self, name: str, form: str, value):
        raw = value if form == "float" else struct.unpack("f", struct.pack("i", value))[0]
        kind = mav.MAV_PARAM_TYPE_REAL32 if form == "float" else mav.MAV_PARAM_TYPE_INT32
        self.link.mav.param_set_send(1, 1, name.encode(), raw, kind)
