"""Shared nominal travel durations and half-open route-capacity reservations."""

from dataclasses import dataclass
from fractions import Fraction
from math import ceil


@dataclass(frozen=True, slots=True)
class Reservation:
    owner: str
    edge: str
    start: int
    end: int
    volume: int


class Reservations:
    def __init__(self):
        self.entries = []

    @staticmethod
    def fits(entries, extra, capacity):
        marks = []
        for x in (*entries, extra):
            if x.edge == extra.edge:
                marks.extend(((x.start, x.volume), (x.end, -x.volume)))
        used = 0
        for _, delta in sorted(marks):  # release before entry at equal timestamps
            used += delta
            if used > capacity:
                return False
        return True

    def release(self, owner):
        self.entries = [r for r in self.entries if r.owner != owner]


def duration(edge, ship):
    return max(1, ceil(Fraction(edge.travel_time) / Fraction(str(ship.speed))))
