from dataclasses import replace
from fractions import Fraction as F
from itertools import combinations
from random import Random
import unittest

from chronos_nexus.infrastructure import InfrastructurePolicy, Portfolio, select_infrastructure
from chronos_nexus.io import dumps, loads
from chronos_nexus.knapsack import Item, exact_knapsack, greedy_knapsack
from chronos_nexus.models import Infrastructure, Inventory, Rate, Resource
from chronos_nexus.output import Construction, Plan, Result
from chronos_nexus.planning import BaselinePlanner, Proposal, validate_proposal
from chronos_nexus.prediction import predict
from chronos_nexus.schedule_validation import validate_schedule
from chronos_nexus.scheduling import GreedyScheduler, SchedulingLimits
from chronos_nexus.simulation import Simulator
from chronos_nexus.validation import ValidationError
from tests.test_simulation import world, idle, assigned


def facility(identifier="a", **changes):
    return replace(Infrastructure(identifier, "earth", "farm", 3, 2, {}, {}, 0, 10), **changes)


def scenario(facilities=(), budget=10, horizon=10):
    s = world(horizon)
    return replace(s, missions=(), spacecraft=(), infrastructure=tuple(facilities),
                   configuration=replace(s.configuration, construction_budget=budget, planning_horizon=horizon))


def start(o, facilities):
    return Proposal(Plan(o.version, o.time, construction=tuple(
        Construction(f.id, o.time, o.time+f.construction_time, f.construction_cost) for f in facilities)))


def subsets(items):
    return (s for size in range(len(items)+1) for s in combinations(items, size))


class KnapsackTests(unittest.TestCase):
    def test_exact_against_exhaustive_rational_subsets(self):
        rng = Random(808)
        for _ in range(80):
            items = tuple(Item(str(i), rng.randrange(8), F(rng.randrange(-5,30), rng.randrange(1,6)))
                          for i in range(rng.randrange(1,9)))
            budget = rng.randrange(20)
            feasible = [s for s in subsets(items) if sum(i.cost for i in s) <= budget]
            optimum = max(sum((i.value for i in s), F(0)) for s in feasible)
            result = exact_knapsack(items, budget)
            self.assertTrue(result.exact)
            self.assertEqual(result.value, optimum)
            chosen = [i for i in items if i.id in result.ids]
            self.assertEqual(len(chosen), len(result.ids))
            self.assertEqual(result.cost, sum(i.cost for i in chosen))
            self.assertEqual(result.value, sum((i.value for i in chosen), F(0)))
            self.assertLessEqual(result.cost, budget)
            self.assertLessEqual(greedy_knapsack(items, budget).value, optimum)

    def test_known_optimum_and_reconstruction(self):
        result = exact_knapsack((Item("a",3,5), Item("b",2,4), Item("c",4,6)), 5)
        self.assertEqual((result.ids,result.cost,result.value), (("a","b"),5,9))
        result = exact_knapsack((Item("once",2,3),), 10)
        self.assertEqual(result.ids, ("once",))

    def test_zero_budget_free_negative_and_empty(self):
        items = (Item("free",0,3), Item("bad",0,-2), Item("paid",1,9))
        for solve in (exact_knapsack,greedy_knapsack):
            self.assertEqual(solve(items,0).ids, ("free",))
            self.assertEqual(solve((),0).value,0)

    def test_integer_cost_and_budget_contract_no_rounding(self):
        for invalid in (1.0, F(3,2), True, -1):
            with self.assertRaises(ValidationError): Item("a",invalid,1)
            for solve in (exact_knapsack,greedy_knapsack):
                with self.assertRaises(ValidationError): solve((),invalid)
        with self.assertRaises(ValidationError): Item("a",1,0.5)
        with self.assertRaises(ValidationError): exact_knapsack((Item("x",1,1),)*2,2)
        huge = 10**400
        self.assertEqual(greedy_knapsack((Item("x",3,huge+1),Item("y",3,huge)),3).ids,("x",))

    def test_cell_cap_and_huge_exact_budget_tightening(self):
        items = (Item("a",4,7),Item("b",5,8))
        with self.assertRaisesRegex(ValidationError,"cell limit"): exact_knapsack(items,9,max_cells=19)
        self.assertEqual(exact_knapsack(items,10**50,max_cells=20).value,15)

    def test_bounded_improvement_beats_density_and_singletons(self):
        items = (Item("a",6,13),Item("b",5,10),Item("c",5,10))
        self.assertEqual(greedy_knapsack(items,10,max_trials=0).value,13)
        improved = greedy_knapsack(items,10,max_trials=10)
        self.assertEqual(improved.value,20)
        self.assertLessEqual(improved.trials,10)
        self.assertGreater(improved.improvements,0)

    def test_infeasible_local_trials_leave_incumbent_unchanged(self):
        items = (Item("a",6,13),Item("b",5,10),Item("c",5,10))
        values = {i.id:i.value for i in items}
        def evaluate(ids):
            return None if {"b","c"} <= set(ids) else sum(values[i] for i in ids)
        result = greedy_knapsack(items,10,evaluate=evaluate,max_trials=100)
        self.assertEqual(result.ids,("a",))
        self.assertEqual(result.value,13)


class InfrastructureSelectionTests(unittest.TestCase):
    def test_interacting_small_portfolios_against_exhaustive_subsets(self):
        from copy import deepcopy
        rng = Random(828)
        for _ in range(20):
            fs = tuple(facility(str(i),construction_cost=rng.randrange(1,6),strategic_value=rng.randrange(20),
                               production_delta={"food":Rate(rng.randrange(3))},materials={"fuel":rng.randrange(50)})
                       for i in range(5))
            o = Simulator(scenario(fs,budget=9)).observation()
            before = deepcopy(o)
            p = Portfolio(o,fs)
            optimum = max(v for group in subsets(fs) if sum(f.construction_cost for f in group)<=9
                          if (v:=p.evaluate(tuple(f.id for f in group))) is not None)
            chosen,report,stats = select_infrastructure(o)
            self.assertLessEqual(report.value,float(optimum)+1e-9)
            self.assertEqual(report.value,float(p.evaluate(report.selected)))
            self.assertLessEqual(stats["trials"],96)
            validate_proposal(o,Proposal(Plan(o.version,o.time,construction=chosen)))
            self.assertEqual(o,before)

    def test_independent_asset_values_match_exhaustive_subsets(self):
        rng = Random(818)
        for _ in range(20):
            fs = tuple(facility(str(i), construction_cost=rng.randrange(1,6), construction_time=rng.randrange(1,10),
                                strategic_value=rng.randrange(1,20)) for i in range(6))
            o = Simulator(scenario(fs,budget=10)).observation()
            chosen,report,_ = select_infrastructure(o)
            expected = max(sum(F(10-f.construction_time,10)*f.strategic_value for f in group)
                           for group in subsets(fs) if sum(f.construction_cost for f in group)<=10)
            self.assertTrue(report.exact)
            self.assertAlmostEqual(report.value,float(expected))
            self.assertEqual(report.selected,tuple(c.infrastructure_id for c in chosen))

    def test_distinct_sites_are_independent_even_with_materials(self):
        fs = (facility("earth",production_delta={"food":Rate(1)},materials={"fuel":1}),
              facility("colony",location="colony",production_delta={"food":Rate(2)},materials={"fuel":2}))
        _,report,_ = select_infrastructure(Simulator(scenario(fs)).observation())
        self.assertTrue(report.exact)
        self.assertEqual(report.selected,("colony","earth"))

    def test_shared_materials_and_interactions_are_not_labelled_exact(self):
        fs = tuple(facility(i,materials={"food":60},strategic_value=100) for i in ("a","b"))
        o = Simulator(scenario(fs)).observation()
        chosen,report,_ = select_infrastructure(o)
        self.assertEqual(len(chosen),1)
        self.assertFalse(report.exact)
        self.assertEqual(report.algorithm,"greedy")
        validate_proposal(o,Proposal(Plan(o.version,o.time,construction=chosen)))
        with self.assertRaisesRegex(ValidationError,"independent"):
            select_infrastructure(o,InfrastructurePolicy(method="dp"))

    def test_budget_exhaustion_and_no_repeated_builds(self):
        fs = (facility("a",strategic_value=9), facility("b",strategic_value=8),facility("c",strategic_value=7))
        sim = Simulator(scenario(fs,budget=6))
        result = sim.run(GreedyScheduler(allocation=False,limits=SchedulingLimits(local_trials=0)))
        self.assertEqual(sim.started,{"a","b"})
        self.assertEqual(sim.budget,0)
        self.assertEqual(len(sim.construction_history),2)
        self.assertEqual(result.score_components["construction_spent"],6)
        self.assertFalse(sim.rejected_plans)
        self.assertEqual(loads(dumps(result),Result),result)

    def test_horizon_and_completion_discount(self):
        fs = (facility("quick",strategic_value=10),facility("slow",strategic_value=20,construction_time=9),
              facility("edge",strategic_value=1000,construction_time=10))
        o = Simulator(scenario(fs,budget=3)).observation()
        _,report,_ = select_infrastructure(o)
        self.assertEqual(report.selected,("quick",))
        self.assertEqual(report.value,8)
        self.assertEqual(select_infrastructure(replace(o,planning_horizon=2))[1].selected,())

    def test_shortage_reduction_and_population_demand_change_values(self):
        fs = (facility("farm",production_delta={"food":Rate(2)},strategic_value=0),
              facility("population",population_impact=100,strategic_value=0))
        s = scenario(fs,budget=3)
        earth = s.locations[0]
        earth = replace(earth,resources={**earth.resources,"food":replace(earth.resources["food"],stock=0,consumption=Rate(2))})
        o = Simulator(replace(s,locations=(earth,s.locations[1]))).observation()
        portfolio = Portfolio(o,fs)
        self.assertGreater(portfolio.evaluate(("farm",)),0)
        self.assertLess(portfolio.evaluate(("population",)),0)
        self.assertEqual(select_infrastructure(o)[1].selected,("farm",))

    def test_saturation_and_duplicate_refueling_have_joint_values(self):
        fs = tuple(facility(i,location="colony",production_delta={"food":Rate(1)},
                            strategic_value=0,enables_refueling=True) for i in ("a","b"))
        s = scenario(fs)
        colony = s.locations[1]
        colony = replace(colony,resources={**colony.resources,"food":replace(colony.resources["food"],capacity=108)})
        o = Simulator(replace(s,locations=(s.locations[0],colony))).observation()
        p = Portfolio(o,fs)
        self.assertEqual(p.evaluate(("a",)),12)  # 8 stock + four time-weighted refueling units
        self.assertEqual(p.evaluate(("a","b")),4)  # extra production is waste; port value counted once
        self.assertEqual(len(select_infrastructure(o)[0]),1)

    def test_joint_pair_can_help_when_singles_do_not(self):
        # Full food store: factory wastes output alone, population consumes stock
        # alone; together their output/demand match and population adds value.
        fs = (facility("factory",production_delta={"food":Rate(1)},strategic_value=0),
              facility("housing",population_impact=100,strategic_value=0))
        s = scenario(fs)
        earth = s.locations[0]
        earth = replace(earth,resources={**earth.resources,"food":replace(earth.resources["food"],capacity=100,
                                production=Rate(100),consumption=Rate(100))})
        # One new resident consumes one per minute, benefit .8, loss 8 alone.
        fs = (fs[0],replace(fs[1],population_impact=1))
        o = Simulator(replace(s,locations=(earth,s.locations[1]),infrastructure=fs)).observation()
        p = Portfolio(o,fs)
        self.assertLess(p.evaluate(("factory",)),0)
        self.assertLess(p.evaluate(("housing",)),0)
        chosen,report,_ = select_infrastructure(o)
        self.assertEqual(len(chosen),2)
        self.assertAlmostEqual(report.value,.8)

    def test_dp_cap_fallback_and_candidate_reduction_are_explicit(self):
        fs = tuple(facility(str(i),construction_cost=i+1) for i in range(5))
        o = Simulator(scenario(fs,budget=10)).observation()
        _,report,stats = select_infrastructure(o,InfrastructurePolicy(max_dp_cells=1,max_candidates=2))
        self.assertFalse(report.exact)
        self.assertEqual(report.omitted,3)
        self.assertEqual(stats["omitted"],3)
        with self.assertRaisesRegex(ValidationError,"cell limit"):
            select_infrastructure(o,InfrastructurePolicy(method="dp",max_dp_cells=1))

    def test_pending_completion_changes_prediction_without_duplicate_build(self):
        f = facility(production_delta={"food":Rate(2)},strategic_value=0)
        s = scenario((f,))
        earth = s.locations[0]
        earth = replace(earth,resources={**earth.resources,"food":replace(earth.resources["food"],stock=0,consumption=Rate(1))})
        sim = Simulator(replace(s,locations=(earth,s.locations[1])))
        sim.submit(start(sim.observation(),(f,)))
        o = sim.observation()
        p = next(p for p in predict(o,reserve_minutes=0) if (p.location,p.resource)==("earth","food"))
        self.assertEqual(p.unmet,2)
        self.assertEqual(p.ending_stock,8)
        self.assertEqual(select_infrastructure(o)[0],())
        sim.run(idle)
        self.assertEqual(sim.ledger.rows["shortage"]["food"],2)


class ConstructionExecutionTests(unittest.TestCase):
    def test_consumption_basis_survives_later_population_construction(self):
        reduction = facility("reduction",consumption_delta={"food":Rate(-1)})
        growth = facility("growth",population_impact=100)
        s = scenario()
        earth = s.locations[0]
        earth = replace(earth,resources={**earth.resources,"food":replace(earth.resources["food"],consumption=Rate(1))})
        sim = Simulator(replace(s,locations=(earth,s.locations[1]),infrastructure=(reduction,growth)))
        def planner(o):
            if o.time == 0: return start(o,(reduction,))
            if o.time == 2: return start(o,(growth,))
            return idle(o)
        sim.run(planner)
        self.assertFalse(sim.rejected_plans)
        self.assertEqual(sim.sites["earth"].stock["food"].amount,92)
        self.assertEqual(sim.observation().locations[0].resources["food"].consumption.fraction,1)

    def test_invalidated_pending_rate_does_not_block_another_site(self):
        reduction = facility("reduction",production_delta={"food":Rate(-2)})
        other = facility("other",location="colony")
        s = scenario()
        earth = s.locations[0]
        earth = replace(earth,resources={**earth.resources,"food":replace(earth.resources["food"],production=Rate(2))})
        sim = Simulator(replace(s,locations=(earth,s.locations[1]),infrastructure=(reduction,other)))
        sim.submit(start(sim.observation(),(reduction,)))
        sim.sites["earth"].stock["food"].production = F(0)  # observed disruption after commitment
        sim.submit(start(sim.observation(),(other,)))
        sim.run(idle)
        self.assertEqual(sim.finished,{"reduction","other"})
        self.assertEqual(len(sim.effect_adjustments),1)
        self.assertEqual(sim.sites["earth"].stock["food"].production,0)

    def test_single_combined_population_effect_is_validated_at_completion(self):
        f = facility(population_impact=100,consumption_delta={"food":Rate(-2)})
        s = scenario()
        earth = s.locations[0]
        earth = replace(earth,resources={**earth.resources,"food":replace(earth.resources["food"],consumption=Rate(1))})
        sim = Simulator(replace(s,locations=(earth,s.locations[1]),infrastructure=(f,)))
        sim.submit(start(sim.observation(),(f,)))
        sim.run(idle)
        self.assertEqual(sim.sites["earth"].stock["food"].amount,98)
        self.assertEqual(sim.observation().locations[0].resources["food"].consumption.fraction,0)

    def test_scheduler_replays_storage_after_known_construction(self):
        s = world(30)
        f = facility(location="colony",production_delta={"food":Rate(1)})
        colony = s.locations[1]
        colony = replace(colony,resources={**colony.resources,"food":replace(colony.resources["food"],capacity=150)})
        s = replace(s,locations=(s.locations[0],colony),infrastructure=(f,))
        o = replace(Simulator(s).observation(),missions=s.missions)
        planner = GreedyScheduler(allocation=False,limits=SchedulingLimits(local_trials=0),
                                  infrastructure_policy=InfrastructurePolicy(method="off"))
        plan = planner(o)
        self.assertEqual(len(plan.plan.jobs),1)
        validate_schedule(o,plan)
        combined = replace(plan,plan=replace(plan.plan,construction=start(o,(f,)).plan.construction))
        with self.assertRaisesRegex(ValidationError,"overflow"):
            validate_schedule(o,combined)

    def test_zero_population_uses_fixed_consumption_after_admissions(self):
        f = facility(population_impact=100,consumption_delta={"food":Rate(-1)})
        s = scenario()
        earth = s.locations[0]
        earth = replace(earth,population=0,resources={**earth.resources,"food":replace(earth.resources["food"],consumption=Rate(2))})
        sim = Simulator(replace(s,locations=(earth,s.locations[1]),infrastructure=(f,)))
        sim.submit(start(sim.observation(),(f,)))
        sim.run(idle)
        self.assertEqual(sim.observation().locations[0].resources["food"].consumption.fraction,1)
        self.assertEqual(sim.sites["earth"].stock["food"].amount,88)

    def test_all_eight_categories_apply_vectors_assets_and_energy_once(self):
        kinds = ("energy_plant","farm","hospital","factory","defense_system","research_station","spaceport","mining_facility")
        fs = tuple(facility(str(i),kind=kind,location="colony",construction_cost=1,construction_time=5,
                             production_delta={"energy":Rate(2),"food":Rate(1)}, consumption_delta={"energy":Rate(1)},
                             population_impact=1,technology_delta=1,defense_delta=2,strategic_value=3,
                             enables_refueling=kind=="spaceport",materials={"fuel":1}) for i,kind in enumerate(kinds))
        s = scenario(budget=8)
        energy = Resource("energy","unit",1,1,False)
        scales = replace(s.configuration.score_scales,resource_units={**s.configuration.score_scales.resource_units,"energy":1})
        s = replace(s,infrastructure=fs,resources=(*s.resources,energy),locations=tuple(replace(v,resources={**v.resources,
                    "energy":Inventory(0,1000,Rate(0),Rate(0))}) for v in s.locations),
                    configuration=replace(s.configuration,score_scales=scales))
        sim = Simulator(s)
        before = sim.sites["colony"].population
        sim.submit(start(sim.observation(),fs))
        self.assertEqual(sim.budget,0)
        self.assertEqual(sim.sites["colony"].stock["fuel"].amount,92)
        self.assertEqual(sim.sites["colony"].stock["energy"].production,0)
        result = sim.run(idle)
        site = sim.sites["colony"]
        self.assertEqual(site.population,before+8)
        self.assertEqual(site.technology,s.locations[1].technology+8)
        self.assertEqual(site.defense,s.locations[1].defense+16)
        self.assertEqual(site.strategic_importance,s.locations[1].strategic_importance+24)
        self.assertTrue(site.refueling)
        self.assertEqual(site.stock["energy"].amount,40)
        self.assertEqual(site.stock["food"].amount,140)
        self.assertEqual(sim.ledger.rows["materials"]["fuel"],8)
        self.assertEqual(len(sim.finished),8)
        self.assertEqual(result.score_components["completed_facilities"],8)
        self.assertEqual(sim.observation().locations[1].strategic_importance,25)
        sim.assert_conservation()

    def test_same_time_population_and_consumption_are_order_independent(self):
        results = []
        for swap in (False,True):
            fs = (facility("a" if swap else "b",population_impact=100),
                  facility("b" if swap else "a",consumption_delta={"food":Rate(-1)}))
            s = scenario()
            earth = s.locations[0]
            earth = replace(earth,resources={**earth.resources,"food":replace(earth.resources["food"],consumption=Rate(1))})
            sim = Simulator(replace(s,infrastructure=fs,locations=(earth,s.locations[1])))
            sim.submit(start(sim.observation(),fs))
            sim.run(idle)
            results.append(sim.sites["earth"].stock["food"].amount)
            self.assertEqual(sim.observation().locations[0].resources["food"].consumption.fraction,1)
        self.assertEqual(results,[F(90),F(90)])

    def test_completion_order_prevents_temporary_negative_rate(self):
        fs = (facility("a",production_delta={"food":Rate(-2)},construction_time=2),
              facility("b",production_delta={"food":Rate(-2)},construction_time=3),
              facility("c",production_delta={"food":Rate(2)},construction_time=4))
        s = scenario()
        earth = s.locations[0]
        earth = replace(earth,resources={**earth.resources,"food":replace(earth.resources["food"],production=Rate(2))})
        sim = Simulator(replace(s,infrastructure=fs,locations=(earth,s.locations[1])))
        o = sim.observation()
        with self.assertRaisesRegex(ValidationError,"negative"):
            sim.submit(start(o,(fs[2],fs[0],fs[1])))
        self.assertFalse(sim.started)
        self.assertEqual(sim.budget,10)
        sim.submit(start(o,(fs[0],)))
        with self.assertRaisesRegex(ValidationError,"negative"):
            sim.submit(start(sim.observation(),(fs[1],)))

    def test_completion_at_end_applies_but_produces_no_earlier_resources(self):
        f = facility(construction_time=10,production_delta={"food":Rate(5)})
        sim = Simulator(scenario((f,)))
        self.assertEqual(select_infrastructure(sim.observation())[0],())
        sim.submit(start(sim.observation(),(f,)))
        sim.run(idle)
        self.assertEqual(sim.finished,{"a"})
        self.assertEqual(sim.sites["earth"].stock["food"].amount,100)
        self.assertEqual(sim.sites["earth"].stock["food"].production,5)

    def test_unfinished_facility_only_spends_cost_and_materials(self):
        f = facility(construction_time=11,production_delta={"food":Rate(5)},materials={"food":10})
        sim = Simulator(scenario((f,)))
        sim.submit(start(sim.observation(),(f,)))
        sim.run(idle)
        self.assertFalse(sim.finished)
        self.assertEqual(sim.budget,7)
        self.assertEqual(sim.sites["earth"].stock["food"].amount,90)

    def test_materials_cannot_spend_retained_consumption_reserve(self):
        f = facility(materials={"food":50})
        s = replace(world(),infrastructure=(f,))
        earth = s.locations[0]
        earth = replace(earth,resources={**earth.resources,"food":replace(earth.resources["food"],consumption=Rate(1))})
        sim = Simulator(replace(s,locations=(earth,s.locations[1])))
        sim._handle("release","supply")
        sim.submit(assigned(sim.observation(),departure=10,arrival=20))
        with self.assertRaisesRegex(ValidationError,"unreserved"):
            sim.submit(start(sim.observation(),(f,)))
        self.assertFalse(sim.started)

    def test_increased_population_cannot_starve_existing_future_withdrawal(self):
        f = facility(population_impact=1000)
        s = replace(world(),infrastructure=(f,))
        earth = s.locations[0]
        earth = replace(earth,resources={**earth.resources,"food":replace(earth.resources["food"],consumption=Rate(1))})
        sim = Simulator(replace(s,locations=(earth,s.locations[1])))
        sim._handle("release","supply")
        sim.submit(assigned(sim.observation(),departure=10,arrival=20))
        with self.assertRaisesRegex(ValidationError,"unreserved"):
            sim.submit(start(sim.observation(),(f,)))
        self.assertFalse(sim.started)

    def test_current_scheduler_and_baseline_share_construction_budget_and_materials(self):
        s = world(30)
        f = facility(materials={"food":60},strategic_value=200)
        s = replace(s,infrastructure=(f,))
        for planner in (BaselinePlanner(infrastructure_policy=InfrastructurePolicy()),
                        GreedyScheduler(allocation=False,limits=SchedulingLimits(local_trials=0))):
            sim = Simulator(s)
            result = sim.run(planner)
            self.assertFalse(sim.rejected_plans)
            self.assertFalse(sim.started and sim.status["supply"]=="completed")
            sim.assert_conservation()
            self.assertEqual(loads(dumps(result),Result),result)


if __name__ == "__main__": unittest.main()
