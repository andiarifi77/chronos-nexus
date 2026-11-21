"""Bounded, exact-rational projections of observed inventory and nominal promises."""

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction as F
from math import ceil

from .output import Shortage
from .validation import check
from .search_budget import charge


@dataclass(frozen=True)
class DeliveryPromise:
    mission_id: str
    origin: str
    destination: str
    resource: str
    amount: int
    departure: int
    arrival: int | None
    loaded: bool


@dataclass(frozen=True)
class Projection:
    location: str
    resource: str
    end: int
    exhaustion: F | None
    unmet: F
    waste: F
    ending_stock: F
    surplus: int
    demand: int
    available: bool
    receiving_capacity: int = 0

    def shortage(self, now):
        return Shortage(self.location, self.resource,
                       None if self.exhaustion is None else int(self.exhaustion),
                       "Observed rates/population plus known construction completions; nominal confirmed arrivals; "
                       "no private events, mortality feedback or unknown late ETAs. Time is rounded down; "
                       f"bounded through minute {self.end}.", now)


def _project(initial, capacity, production, consumption, available, now, end, events, rate_events=()):
    stock, minimum, maximum, unmet, waste = F(initial), F(initial), F(initial), F(0), F(0)
    exhaustion = None
    time = now
    timeline = [(t, 1, q, None) for t, q in events if now <= t <= end]
    timeline += [(t, 0, 0, (p, c)) for t, p, c in rate_events if now <= t <= end]
    timeline.append((end, 2, 0, None))
    for at, _, change, rates in sorted(timeline):
        charge("forecast_segments")
        dt = at - time
        net = production - consumption if available else production
        if not available:
            unmet += consumption * dt
            if consumption and dt and exhaustion is None:
                exhaustion = F(time)
        elif net < 0:
            empty = F(time) + stock / -net
            if empty <= at and exhaustion is None:
                exhaustion = empty
            unmet += max(F(0), -(stock + net * dt))
        stock += net * dt
        waste += max(F(0), stock - capacity)
        stock = max(F(0), min(F(capacity), stock))
        minimum = min(minimum, stock)
        maximum = max(maximum, stock)
        if rates is not None:
            production, consumption = rates
        # Outbound promises can become infeasible; report missing withdrawal as unmet.
        if change < 0 and stock < -change:
            unmet += -change - stock
            if exhaustion is None:
                exhaustion = F(at)
        stock += change
        waste += max(F(0), stock - capacity)
        stock = max(F(0), min(F(capacity), stock))
        minimum = min(minimum, stock)
        maximum = max(maximum, stock)
        time = at
    return exhaustion, unmet, waste, stock, minimum, maximum


def promise_events(observation, end):
    """Resource transfers shared by prediction and construction valuation."""
    events = defaultdict(list)
    exact = bool(observation.physical_inventory)
    for _, v, r, q, t in observation.schedule_withdrawals:
        if observation.time <= t <= end and exact: events[v, r].append((t, -q))
    for p in observation.delivery_promises:
        if not p.loaded and p.mission_id not in observation.scheduled_mission_ids and exact:
            if observation.time <= p.departure <= end:
                events[p.origin, p.resource].append((p.departure, -p.amount))
        if p.arrival is not None and observation.time <= p.arrival <= end:
            events[p.destination, p.resource].append((p.arrival, p.amount))
    return events


def predict(observation, horizon=None, *, reserve_minutes=60):
    """Forecast every inventory. Stock in locations is available-to-promise;
    physical_inventory, when present, supplies exact physical balances. Unstarted
    commitments withdraw at departure. Unassigned missions never count as arrivals,
    but suppress duplicate requests and protect their origin stock from exports.
    """
    horizon = observation.planning_horizon if horizon is None else horizon
    check(type(horizon) is int and horizon > 0, "prediction horizon must be positive")
    check(type(reserve_minutes) is int and reserve_minutes >= 0, "invalid reserve duration")
    end = min(observation.time + horizon, observation.horizon)
    check(end >= observation.time, "prediction beyond simulation horizon")
    exact = {(v, r): q for v, r, q in observation.physical_inventory}
    from .construction import rate_timeline
    rates = rate_timeline(observation)
    events = promise_events(observation, end)
    outgoing, incoming = defaultdict(int), defaultdict(int)
    promise_ids = set()
    for p in observation.delivery_promises:
        promise_ids.add(p.mission_id)
        incoming[p.destination, p.resource] += p.amount
    for m in observation.missions:
        if m.id not in promise_ids and m.id not in observation.assigned_missions:
            incoming[m.destination, m.cargo_type] += m.cargo_amount
            outgoing[m.origin, m.cargo_type] += m.cargo_amount
    result = []
    for site in observation.locations:
        for r, inv in site.resources.items():
            key = (site.id, r)
            initial = exact.get(key, F(inv.stock))
            args = (initial, inv.capacity, inv.production.fraction, inv.consumption.fraction,
                    inv.available, observation.time, end)
            exhaustion, unmet, waste, ending, minimum, maximum = _project(*args, events[key], rates[key])
            # Count every active incoming mission once, even overdue or beyond horizon.
            # This conservative suppression avoids issuing replacements for live promises.
            base = _project(*args, [e for e in events[key] if e[1] < 0], rates[key])[1]
            demand = max(0, min(ceil(unmet), ceil(base) - incoming[key]))
            reserve = max([inv.consumption.fraction] + [c for t, _, c in rates[key] if t <= end]) * reserve_minutes
            surplus = max(0, int(min(F(inv.stock), minimum) - reserve - outgoing[key])) if inv.available else 0
            result.append(Projection(site.id, r, end, exhaustion, unmet, waste, ending,
                                     surplus, demand, inv.available, max(0, int(inv.capacity - maximum))))
    return tuple(result)
