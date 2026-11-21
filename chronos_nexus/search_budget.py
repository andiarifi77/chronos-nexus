"""Cooperative, shared work limits for one hybrid planning invocation.

This is not a process supervisor. Checks bound search work; an individual Python
operation, validation, input loading and result writing may overrun a deadline.
"""

from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from time import perf_counter

from .validation import check


class SearchStopped(Exception):
    pass


_current = ContextVar("chronos_search_budget", default=None)


class SearchBudget:
    def __init__(self, seconds, limits, memory_bytes, *, clock=perf_counter, memory=None):
        check(seconds >= 0 and memory_bytes > 0, "invalid search allowance")
        check(all(type(v) is int and v >= 0 for v in limits.values()), "invalid shared work limit")
        self.clock, self.start = clock, clock()
        self.deadline = self.start + seconds
        self.limits, self.used = dict(limits), Counter()
        self.memory_bytes, self.memory = memory_bytes, memory
        self.next_memory_check = self.start
        self.reason = ""
        self.parent = None

    def charge(self, kind=None, amount=1):
        if self.parent is not None:
            try: self.parent.charge(kind,amount)
            except SearchStopped as exc:
                self.reason = "parent_"+str(exc)
                raise
        now = self.clock()
        reason = "time" if now >= self.deadline else ""
        if kind is not None:
            if self.used[kind] + amount > self.limits.get(kind, float("inf")):
                reason = kind
            if not reason:
                self.used[kind] += amount
        if self.memory is not None and now >= self.next_memory_check:
            value = self.memory()
            self.next_memory_check = now + .02
            if value is not None and value >= self.memory_bytes:
                reason = "memory"
        if reason:
            self.reason = reason
            raise SearchStopped(reason)

    @contextmanager
    def activate(self):
        check(_current.get() is not self,"cannot recursively activate the same search budget")
        previous = self.parent
        self.parent = _current.get()
        token = _current.set(self)
        try:
            yield self
        finally:
            _current.reset(token)
            self.parent = previous


def charge(kind=None, amount=1):
    budget = _current.get()
    if budget is not None:
        budget.charge(kind, amount)
