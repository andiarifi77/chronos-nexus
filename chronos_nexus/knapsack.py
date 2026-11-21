"""Our exact 0/1 integer-credit DP and bounded greedy portfolio search."""

from dataclasses import dataclass
from fractions import Fraction as F
from itertools import chain, combinations

from .validation import check
from .search_budget import charge


@dataclass(frozen=True)
class Item:
    id: str
    cost: int
    value: F

    def __post_init__(self):
        check(type(self.cost) is int and self.cost >= 0, "knapsack costs must be nonnegative integers")
        check(type(self.value) in (int, F), "knapsack values must be integers or Fractions")
        check(isinstance(self.id, str) and bool(self.id), "invalid knapsack ID")
        object.__setattr__(self, "value", F(self.value))


@dataclass(frozen=True)
class Selection:
    ids: tuple[str, ...]
    cost: int
    value: F
    algorithm: str
    exact: bool
    states: int = 0
    trials: int = 0
    improvements: int = 0


def _inputs(items, budget):
    items = tuple(items)
    check(type(budget) is int and budget >= 0, "knapsack budget must be a nonnegative integer")
    check(all(isinstance(i, Item) for i in items), "invalid knapsack item")
    check(len({i.id for i in items}) == len(items), "duplicate knapsack ID")
    return items


def exact_knapsack(items, budget, *, max_cells=2_000_000):
    """Maximize independent fixed values. Numeric budget is never rounded.

    A choice row per item makes reconstruction independent of later DP updates.
    Nonpositive items cannot improve this restricted objective and are omitted.
    """
    items = _inputs(items, budget)
    check(type(max_cells) is int and max_cells > 0, "invalid DP cell limit")
    free = tuple(i for i in items if i.cost == 0 and i.value > 0)
    paid = tuple(i for i in items if 0 < i.cost <= budget and i.value > 0)
    capacity = min(budget, sum(i.cost for i in paid))
    cells = len(paid) * (capacity + 1)
    check(cells <= max_cells, "exact DP cell limit exceeded")
    charge("dp_cells", cells)
    values, choices = [F(0)] * (capacity + 1), []
    for item in paid:
        charge()
        row = bytearray(capacity + 1)
        for b in range(capacity, item.cost - 1, -1):
            if b % 256 == 0: charge()
            candidate = values[b - item.cost] + item.value
            if candidate > values[b]:
                values[b], row[b] = candidate, 1
        choices.append(row)
    b = values.index(values[-1])  # smallest capacity attaining the optimum
    selected = list(free)
    for item, row in zip(reversed(paid), reversed(choices)):
        if row[b]:
            selected.append(item)
            b -= item.cost
    return Selection(tuple(sorted(i.id for i in selected)), sum(i.cost for i in selected),
                     sum((i.value for i in selected), F(0)), "dp", True, cells)


def greedy_knapsack(items, budget, *, evaluate=None, max_trials=96, window=12):
    """Density seed, best singleton, then bounded one-out/two-in trials.

    evaluate(ids) returns joint utility, or None when infeasible. Trials are pure;
    only strict improvements replace the incumbent. No approximation guarantee
    is asserted for an interacting objective or this bounded neighborhood.
    """
    items = _inputs(items, budget)
    check(type(max_trials) is int and max_trials >= 0 and type(window) is int and window > 0,
          "invalid greedy search limits")
    by_id = {i.id: i for i in items}
    if evaluate is None:
        evaluate = lambda ids: sum((by_id[i].value for i in ids), F(0))
    calls = 0

    def score(ids):
        nonlocal calls
        charge("portfolio_evaluations")
        calls += 1
        if sum(by_id[i].cost for i in ids) > budget: return None
        return evaluate(tuple(sorted(ids)))

    ranked = sorted(items, key=lambda i: (i.cost != 0, -i.value / max(1, i.cost), -i.value, i.id))
    selected, value = (), score(())
    check(value is not None, "empty infrastructure portfolio must be feasible")
    for item in ranked:
        trial = (*selected, item.id)
        candidate = score(trial)
        if candidate is not None and candidate > value: selected, value = trial, candidate
    for item in ranked:
        candidate = score((item.id,))
        if candidate is not None and candidate > value: selected, value = (item.id,), candidate
    # Rebuild the bounded neighborhood after an accepted move, stop at trial cap.
    trials = improvements = 0
    while trials < max_trials:
        outsiders = [i.id for i in ranked if i.id not in selected][:window]
        removals = [None] + sorted(selected, key=lambda i: (by_id[i].value, i))[:window]
        improved = False
        for remove in removals:
            for additions in chain(combinations(outsiders, 1), combinations(outsiders, 2)):
                if trials >= max_trials: break
                trials += 1
                trial = tuple(i for i in selected if i != remove) + additions
                candidate = score(trial)
                if candidate is not None and candidate > value:
                    selected, value = trial, candidate
                    improvements += 1
                    improved = True
                    break
            if improved or trials >= max_trials: break
        if not improved: break
    return Selection(tuple(sorted(selected)), sum(by_id[i].cost for i in selected), value,
                     "greedy", False, calls, trials, improvements)
