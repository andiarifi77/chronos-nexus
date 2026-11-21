"""Cooperative wrapper for fixed, non-anytime component controls."""

from .hybrid import HybridPolicy, HybridScheduler
from .search_budget import SearchBudget, SearchStopped
from .simulation_metrics import peak_memory_bytes
from collections import Counter


class BoundedPlanner:
    def __init__(self, inner, guard):
        self.inner,self.guard = inner,guard
        self.control_statistics = Counter()

    def __getattr__(self,name): return getattr(self.inner,name)

    def __call__(self,o):
        seconds = min(o.scoring.configuration.budget.planning_seconds,self.guard.remaining())*.9
        budget = SearchBudget(seconds,HybridPolicy().work_limits(),self.guard.memory_bytes,memory=peak_memory_bytes)
        fallback = HybridScheduler(allocation=False)._fallback(o)
        try:
            with budget.activate(): return self.inner(o)
        except SearchStopped:
            self.control_statistics["budget_stops"] += 1
            return fallback
        finally:
            for key,value in budget.used.items(): self.control_statistics["work_"+key] += value
