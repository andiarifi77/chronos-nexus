"""Exact piecewise resource integration, including exhaustion and mortality boundaries."""

from dataclasses import dataclass, field
from fractions import Fraction as F
from collections import defaultdict
from .search_budget import charge


@dataclass
class Stock:
    amount: F
    capacity: int
    production: F
    per_person: F
    fixed_consumption: F
    available: bool


@dataclass
class Site:
    model: object
    population: int
    stock: dict
    death_remainder: F = F(0)
    technology: float = 0
    defense: float = 0
    refueling: bool = False
    strategic_importance: float = 0
    received: dict = field(default_factory=lambda: defaultdict(int))

    @classmethod
    def create(cls, model):
        return cls(model, model.population, {
            r: Stock(F(i.stock), i.capacity, i.production.fraction,
                     i.consumption.fraction / model.population if model.population else F(0),
                     F(0) if model.population else i.consumption.fraction, i.available)
            for r, i in model.resources.items()}, technology=model.technology,
            defense=model.defense, refueling=model.refueling, strategic_importance=model.strategic_importance)


class Ledger:
    def __init__(self, resources):
        self.rows = {name: {r: F(0) for r in resources} for name in
                     ("initial", "introduced", "produced", "consumed", "requested",
                      "shortage", "waste", "lost", "delivered", "materials")}
        self.deaths = 0
        self.admitted = 0

    def add(self, category, resource, quantity):
        self.rows[category][resource] += quantity

    def integrate(self, site, minutes, essential, mortality):
        """Within each segment rates are constant; split at stock/full/death boundaries."""
        remaining = F(minutes)
        while remaining > 0:
            charge("rollout_segments")
            dt, flows, unmet_max = remaining, {}, F(0)
            for r, stock in site.stock.items():
                demand = max(F(0), stock.per_person * site.population + stock.fixed_consumption)
                served = (demand if stock.amount > 0 else min(demand, stock.production)) if stock.available else F(0)
                net = stock.production - served
                overflow = max(F(0), net) if stock.amount == stock.capacity else F(0)
                net -= overflow
                if net < 0 and stock.amount > 0:
                    dt = min(dt, stock.amount / -net)
                if net > 0 and stock.amount < stock.capacity:
                    dt = min(dt, (stock.capacity - stock.amount) / net)
                unmet = demand - served
                if r in essential and demand:
                    unmet_max = max(unmet_max, unmet / demand)
                flows[r] = (demand, served, net, overflow, unmet)
            death_rate = site.population * unmet_max * mortality / 1440
            if death_rate:
                dt = min(dt, (1 - site.death_remainder) / death_rate)
            for r, (demand, served, net, overflow, unmet) in flows.items():
                stock = site.stock[r]
                stock.amount += net * dt
                for category, rate in (("produced", stock.production), ("consumed", served),
                                       ("requested", demand), ("shortage", unmet), ("waste", overflow)):
                    self.add(category, r, rate * dt)
            site.death_remainder += death_rate * dt
            if site.death_remainder >= 1:
                site.population -= 1
                self.deaths += 1
                site.death_remainder -= 1
            remaining -= dt
