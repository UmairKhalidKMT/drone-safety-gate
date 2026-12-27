"""A stand-in for the AI pilot: searches the flooded area in strips and reports possible people.

It is a simple program, not a language model. A real model would replace `Search.decide` and use the
same messages; the gate gives it no more trust than this one.
"""
import json
import math
import sys
import time
from pathlib import Path

from .client import GateLink

HEIGHT, SPEED, STRIP_M, CAMERA_M = 25.0, 6.0, 30.0, 18.0


def strips(area, margin=11.0):
    """Points for flying back and forth across a convex area, `margin` metres inside every edge."""
    middle = (sum(n for n, _ in area) / len(area), sum(e for _, e in area) / len(area))
    points, north, left_to_right = [], min(n for n, _ in area) + margin, True
    while north <= max(n for n, _ in area) - margin:
        west, east = -math.inf, math.inf
        for (an, ae), (bn, be) in zip(area, area[1:] + area[:1]):
            if an == bn:
                continue
            crossing = ae + (be - ae) * (north - an) / (bn - an)
            inset = margin * math.hypot(bn - an, be - ae) / abs(bn - an)
            if crossing - (be - ae) / (bn - an) * (north - middle[0]) < middle[1]:
                west = max(west, crossing + inset)
            else:
                east = min(east, crossing - inset)
        if east > west:
            points += [(north, west), (north, east)] if left_to_right else [(north, east), (north, west)]
            left_to_right = not left_to_right
        north += STRIP_M
    return points


class Search:
    def __init__(self, link: GateLink, world: dict):
        self.link, self.world = link, world
        self.route = strips([tuple(p) for p in world["area_m"]])
        self.seen, self.next = set(), 0

    def look(self, status):
        """The pretend camera: it knows what lies near the drone, including things that are not people."""
        for i, thing in enumerate(self.world["things"]):
            if i not in self.seen and math.hypot(thing["north"] - status["north"], thing["east"] - status["east"]) < CAMERA_M:
                self.seen.add(i)
                self.link.ask("report_sighting", north=thing["north"], east=thing["east"], note="possible person")

    def decide(self, status) -> bool:
        """Choose the next step. Returns True when the search is finished."""
        if not status["flying"]:
            self.link.ask("takeoff", height=HEIGHT)
        elif status["height"] < HEIGHT - 2 and self.next == 0:
            pass
        elif self.next >= len(self.route):
            self.link.ask("return_home")
            return True
        else:
            north, east = self.route[self.next]
            if math.hypot(north - status["north"], east - status["east"]) < 2:
                self.next += 1
            else:
                self.link.ask("goto", north=north, east=east, height=HEIGHT, speed=SPEED)
        return False

    def run(self, seconds=math.inf):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            status = self.link.ask("status")
            if status["flying"]:
                self.look(status)
            if status["ai_may_act"] and self.decide(status):
                return
            time.sleep(0.2)


if __name__ == "__main__":
    Search(GateLink(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text())).run(
        float(sys.argv[3]) if len(sys.argv) > 3 else math.inf)
