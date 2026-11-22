"""Exact piecewise resource integration, including exhaustion and mortality boundaries."""

from dataclasses import dataclass, field
from fractions import Fraction as F
from functools import lru_cache
from collections import defaultdict
from .search_budget import charge


ZERO = F(0)


@lru_cache(maxsize=8192)
def per_person_rate(numerator, denominator, population):
    return F(numerator, denominator * population) if population else ZERO


@dataclass(slots=True)
class Stock:
    amount: F
    capacity: int
    production: F
    per_person: F
    fixed_consumption: F
    available: bool


@dataclass(slots=True)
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
            r: Stock(i.stock, i.capacity, (i.production.numerator if i.production.denominator == 1 else i.production.fraction),
                     per_person_rate(i.consumption.numerator, i.consumption.denominator, model.population),
                     ZERO if model.population else i.consumption.fraction, i.available)
            for r, i in model.resources.items()}, technology=model.technology,
            defense=model.defense, refueling=model.refueling, strategic_importance=model.strategic_importance)


class Ledger:
    def __init__(self, resources):
        self.rows = {name: {r: 0 for r in resources} for name in
                     ("initial", "introduced", "produced", "consumed", "requested",
                      "shortage", "waste", "lost", "delivered", "materials")}
        self.deaths = 0
        self.admitted = 0

    def add(self, category, resource, quantity):
        self.rows[category][resource] += quantity

    def integrate(self, site, minutes, essential, mortality):
        """Within each segment rates are constant; split at stock/full/death boundaries."""
        if not minutes:
            return
        # A fixed-population interval is integrable independently per resource.
        # Use the coupled boundary calculation only when a death changes demand.
        demand = {}
        hazards = []
        for r, stock in site.stock.items():
            numerator = stock.per_person.numerator * site.population
            denominator = stock.per_person.denominator
            if not stock.fixed_consumption and numerator >= 0 and numerator % denominator == 0:
                rate = numerator // denominator
            else:
                rate = max(0, F(numerator, denominator) + stock.fixed_consumption)
            demand[r] = rate
            if not rate or r not in essential or not mortality or not site.population:
                continue
            deficit = rate - stock.production
            if not stock.available:
                hazards.append((0, 1))
            elif deficit > 0 and stock.amount < deficit * minutes:
                hazards.append((F(stock.amount) / deficit, F(deficit) / rate))
        # Shortage fractions only increase within a fixed-population interval.
        # Integrate their upper envelope, including simultaneous exhaustion.
        exposure = 0
        largest = 0
        for at, fraction in sorted(hazards):
            if fraction > largest:
                exposure += (minutes - at) * (fraction - largest)
                largest = fraction
        deaths = F(site.population * mortality * exposure, 1440) if exposure else 0
        if site.death_remainder + deaths < 1:
            charge("rollout_segments")
            site.death_remainder += deaths
            for r, stock in site.stock.items():
                produced = stock.production * minutes
                wanted = demand[r] * minutes
                available = stock.amount + produced
                served = min(wanted, available) if stock.available else 0
                balance = available - served
                stock.amount = min(balance, stock.capacity)
                self.add("produced", r, produced)
                self.add("requested", r, wanted)
                self.add("consumed", r, served)
                if served < wanted:
                    self.add("shortage", r, wanted-served)
                if balance > stock.capacity:
                    self.add("waste", r, balance-stock.capacity)
            return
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
                    dt = min(dt, F(stock.amount) / -net)
                if net > 0 and stock.amount < stock.capacity:
                    dt = min(dt, F(stock.capacity - stock.amount) / net)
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
