"""The fixed limits, and the only code that decides whether a movement is inside them."""
import json
import math
from dataclasses import dataclass

from . import messages


@dataclass(frozen=True)
class Position:
    north: float
    east: float
    height: float


@dataclass(frozen=True)
class Rules:
    area: tuple
    max_height: float
    max_speed: float
    area_margin: float
    height_margin: float
    speed_margin: float
    min_flight_height: float
    ai_silence: float
    ai_max_hold: float
    ai_strikes: int
    ai_strike_window: float
    wait_after_human: float
    override_confirm: float
    override_max: float
    sensor_timeout: float

    @staticmethod
    def from_dict(d: dict) -> "Rules":
        m = d["margin"]
        rules = Rules(
            tuple((float(n), float(e)) for n, e in d["area_m"]),
            float(d["max_height_m"]), float(d["max_speed_mps"]),
            float(m["area_m"]), float(m["height_m"]), float(m["speed_mps"]),
            float(d["min_flight_height_m"]), float(d["ai_silence_s"]), float(d["ai_max_hold_s"]),
            int(d["ai_strikes"]), float(d["ai_strike_window_s"]),
            float(d["wait_after_human_command_s"]), float(d["override_confirm_s"]),
            float(d["override_max_s"]), float(d["sensor_timeout_s"]))
        rules._check()
        return rules

    def _check(self):
        """Straight flight between two allowed points must stay allowed, so the area must be convex."""
        if len(self.area) < 3:
            raise ValueError("the area needs at least three corners")
        if len(set(self.area)) < len(self.area) or any(self.edge_distance(*corner) < -1e-6 for corner in self.area):
            raise ValueError("the area must be convex, with corners listed anticlockwise as seen on a map")
        if not self.edge_distance(0, 0) > self.area_margin:
            raise ValueError("the take-off point must be inside the area")
        if min(self.area_margin, self.height_margin, self.speed_margin) < 0:
            raise ValueError("margins cannot be negative")
        if not self.min_flight_height < self.max_height - self.height_margin:
            raise ValueError("the height limits leave no room to fly")
        if not 0 < self.max_speed - self.speed_margin:
            raise ValueError("the speed limits leave no room to fly")

    def edge_distance(self, north: float, east: float) -> float:
        """Distance to the nearest edge; negative means outside."""
        n = len(self.area)
        nearest = math.inf
        for i in range(n):
            (an, ae), (bn, be) = self.area[i], self.area[(i + 1) % n]
            length = math.hypot(bn - an, be - ae)
            nearest = min(nearest, ((bn - an) * (east - ae) - (be - ae) * (north - an)) / length * -1)
        return nearest

    def broken_by_move(self, target: Position, speed: float) -> list:
        """Rules a requested movement would break, keeping the safety margins."""
        broken = []
        if not self.edge_distance(target.north, target.east) >= self.area_margin:
            broken.append("area")
        if not self.min_flight_height <= target.height <= self.max_height - self.height_margin:
            broken.append("height")
        if not 0 < speed <= self.max_speed - self.speed_margin:
            broken.append("speed")
        return broken

    def is_outside(self, p: Position) -> bool:
        return self.edge_distance(p.north, p.east) < 0 or p.height > self.max_height

    def nearest_allowed(self, p: Position) -> Position:
        """Move towards the take-off point (always inside) until all margins are respected."""
        want = self.area_margin + 1
        low, high = 0.0, 1.0
        if self.edge_distance(p.north, p.east) >= want:
            high = 0.0
        for _ in range(40):
            mid = (low + high) / 2
            if self.edge_distance(p.north * (1 - mid), p.east * (1 - mid)) >= want:
                high = mid
            else:
                low = mid
        height = min(max(p.height, self.min_flight_height), self.max_height - self.height_margin - 1)
        return Position(p.north * (1 - high), p.east * (1 - high), height)


def load_signed(rules_path, signatures_path, public_keys: dict) -> tuple:
    """Rules are only accepted with valid signatures from two different people."""
    with open(rules_path, "rb") as f:
        rules = messages.parse(f.read())
    with open(signatures_path, "rb") as f:
        signatures = messages.parse(f.read())
    signed_by = [who for who, key in public_keys.items()
                 if messages.signature_ok(key, rules, signatures.get(who))]
    if len(signed_by) < 2:
        raise PermissionError("the rules need valid signatures from two people")
    return Rules.from_dict(rules), sorted(signed_by)
