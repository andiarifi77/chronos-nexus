"""Public construction timelines and simultaneous, additive completion effects."""

from collections import defaultdict
from fractions import Fraction as F

from .accounting import Site
from .validation import check


def apply_effects(site, facilities, *, strict=False):
    """Apply a same-time batch. Return rate clamps caused by intervening changes.

    Consumption deltas are fixed adjustments to the original per-person demand;
    reductions do not change the per-person coefficient. Demand is floored at zero.
    """
    production, consumption = defaultdict(F), defaultdict(F)
    facilities = tuple(facilities)
    population = site.population + sum(f.population_impact for f in facilities)
    for f in facilities:
        for r, d in f.production_delta.items(): production[r] += d.fraction
        for r, d in f.consumption_delta.items(): consumption[r] += d.fraction
    adjustments = []
    # Check the whole batch before mutating, including new population's demand.
    changes = {}
    for r, stock in site.stock.items():
        p = stock.production + production[r]
        fixed = stock.fixed_consumption + consumption[r]
        demand = stock.per_person * population + fixed
        if p < 0 or demand < 0:
            check(not strict, "construction would make rate negative at completion")
            adjustments.append(r)
        changes[r] = max(F(0), p), max(-stock.per_person * population, fixed)
    for r, (p, fixed) in changes.items():
        site.stock[r].production, site.stock[r].fixed_consumption = p, fixed
    site.population = population
    site.technology += sum(f.technology_delta for f in facilities)
    site.defense += sum(f.defense_delta for f in facilities)
    site.strategic_importance += sum(f.strategic_value for f in facilities)
    site.refueling |= any(f.enables_refueling for f in facilities)
    return adjustments


def rate_timeline(observation, additional=(), *, strict=False):
    """Absolute rates after each known completion; no hidden future events.

    additional and building_facilities contain (facility definition, completion).
    """
    sites = {}
    basis = {(v, r): (p, fixed) for v, r, p, fixed in observation.consumption_basis}
    batches = defaultdict(list)
    for f, at in (*observation.building_facilities, *additional):
        check(at >= observation.time, "construction completion is in the past")
        batches[at, f.location].append(f)
    locations = {v.id: v for v in observation.locations}
    result = defaultdict(list)
    for (at, location), facilities in sorted(batches.items()):
        if location not in sites:
            sites[location] = Site.create(locations[location])
            for r, x in sites[location].stock.items():
                if (location, r) in basis:
                    x.per_person, x.fixed_consumption = basis[location, r]
        site = sites[location]
        apply_effects(site, facilities, strict=strict)
        for r, x in site.stock.items():
            result[location, r].append((at, x.production,
                                       max(F(0), x.per_person * site.population + x.fixed_consumption)))
    return result
