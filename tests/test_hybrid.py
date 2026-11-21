from copy import deepcopy
from dataclasses import replace
from fractions import Fraction as F
import unittest
from unittest.mock import patch

from chronos_nexus.allocation import AllocationPolicy, allocate
from chronos_nexus.horizon import evaluate
from chronos_nexus.hybrid import Effort, HybridPolicy, HybridScheduler, Screen, urgency
from chronos_nexus.infrastructure import InfrastructurePolicy
from chronos_nexus.io import dumps, loads
from chronos_nexus.models import Event, Fleet, Mission, Rate
from chronos_nexus.output import Construction, Plan, Result
from chronos_nexus.planning import Proposal
from chronos_nexus.prediction import predict
from chronos_nexus.schedule_reference import exact_schedule
from chronos_nexus.schedule_validation import validate_schedule
from chronos_nexus.scheduling import GreedyScheduler, SchedulingLimits, schedule_quality
from chronos_nexus.search_budget import SearchBudget, SearchStopped, charge
from chronos_nexus.simulation import Simulator
from chronos_nexus.validation import ValidationError
from tests.test_allocation import famine, row
from tests.test_infrastructure import facility
from tests.test_replanning import components
from tests.test_scheduling import tiny, observation, revealed
from tests.test_simulation import idle


def planner(**kwargs):
    return HybridScheduler(allocation_policy=AllocationPolicy(horizon=30, reserve_minutes=0),
        limits=SchedulingLimits(missions=24, units=8, path_states=300, path_generated=900, local_trials=0),
        **kwargs)


def conflict():
    s = tiny(10, (Mission("urgent", "a", "b", "food", 10, 6, 5, 1),))
    a = replace(s.locations[0], resources={**s.locations[0].resources,
        "food": replace(s.locations[0].resources["food"], stock=10)})
    f = facility("lab", location="a", kind="research_station", materials={"food": 10},
                 strategic_value=1000, technology_delta=1)
    return replace(s, locations=(a, *s.locations[1:]), infrastructure=(f,))


def donors():
    s = tiny(12, ())
    a,b,c = s.locations
    a = replace(a, resources={**a.resources, "food": replace(a.resources["food"], stock=20)})
    b = replace(b, resources={**b.resources, "food": replace(b.resources["food"], stock=1, consumption=Rate(1))})
    c = replace(c, resources={**c.resources, "food": replace(c.resources["food"], stock=20)})
    routes = (s.routes[0], replace(s.routes[0], id="cb", origin="c", travel_time=2, distance=2))
    return replace(s, locations=(a,b,c), routes=routes, route_count=2,
                   spacecraft=(replace(s.spacecraft[0], location="c", cargo_capacity=20),))


class HybridTests(unittest.TestCase):
    def test_urgency_slack_scarcity_and_overdue(self):
        self.assertEqual(urgency(10, 60, 1), 10)
        self.assertEqual(urgency(10, 0, 1), 20)
        self.assertEqual(urgency(10, -5, 1), 20)
        self.assertGreater(urgency(10, 0, 1), urgency(10, 0, 4))
        self.assertEqual(urgency(0, 0, 0), 0)

    def test_parameter_validation(self):
        for args in ({"trials": -1}, {"targets": True}, {"reserve_fraction": 1},
                     {"smoothing_minutes": 0}, {"prediction": 1}):
            with self.assertRaises(ValidationError): HybridPolicy(**args)

    def test_shared_budget_is_not_reset_between_algorithms_and_context_restores(self):
        budget = SearchBudget(10, {"path_expanded": 2}, 100, memory=lambda: 1)
        with budget.activate():
            charge("path_expanded")
            charge("path_expanded")
            with self.assertRaises(SearchStopped): charge("path_expanded")
        charge("path_expanded")  # inactive: component algorithms still work normally
        self.assertEqual(budget.used["path_expanded"], 2)

    def test_effort_warmup_exploitation_rotation_and_fixed_ablation(self):
        e = Effort()
        kinds = ("transport", "allocation", "construction")
        for k in kinds:
            self.assertEqual(e.choose(kinds, dict.fromkeys(kinds, 1)), k)
            e.record(k, 5 if k == "allocation" else 0, .1)
        self.assertEqual(e.choose(kinds, dict.fromkeys(kinds, 1)), "allocation")
        e.record("allocation", 5, .1)
        self.assertEqual(e.choose(kinds, dict.fromkeys(kinds, 1)), "transport")
        self.assertEqual(e.choose(kinds, dict.fromkeys(kinds, 1), False), "transport")

    def test_screen_repositioning_capability_capacity_and_relaxed_fuel(self):
        s = tiny()
        o = observation(s)
        bound, count = Screen(o).mission(s.missions[0])
        self.assertEqual((bound,count), (2,1))
        self.assertEqual(Screen(o).mission(replace(s.missions[0], cargo_amount=11))[1], 0)
        self.assertEqual(Screen(o).mission(replace(s.missions[0], required_capabilities=("cold",)))[1], 0)
        # Optimistic bound ignores fuel; the operational validator/search decides.
        o = replace(o, routes=tuple(replace(e, fuel=1) for e in o.routes))
        self.assertEqual(Screen(o).mission(s.missions[0])[1], 1)

    def test_screen_allows_repositioning_before_future_mission_release(self):
        s = tiny(8,(Mission("future","b","a","food",1,7,1,1,release_time=5),))
        self.assertEqual(Screen(observation(s)).mission(s.missions[0]),(7,1))

    def test_nominal_score_matches_deterministic_execution(self):
        s = tiny()
        sim = revealed(s)
        o = sim.observation()
        proposal = planner(allocation=False)(o)
        predicted = evaluate(o, proposal).score
        result = sim.run(lambda snapshot: replace(proposal,plan=replace(proposal.plan,world_version=snapshot.version))
                         if snapshot.time == 0 else idle(snapshot))
        self.assertAlmostEqual(predicted, result.civilization_score)
        self.assertEqual(sim.status["m"], "completed")
        sim.assert_conservation()

    def test_nominal_mortality_and_known_completion_match_execution(self):
        s = famine(horizon=20, stock=0, consumption=100)
        f = facility("farm", location="colony", construction_time=7, production_delta={"food": Rate(110)})
        s = replace(s, infrastructure=(f,), spacecraft=(), configuration=replace(s.configuration,
                    mortality_per_day=.5, planning_horizon=20))
        sim = Simulator(s); o = sim.observation()
        p = Proposal(Plan(0,0,construction=(Construction("farm",0,7,3),)))
        expected = evaluate(o,p).score
        result = sim.run(lambda o: replace(p,plan=replace(p.plan,world_version=o.version)) if o.time == 0 else idle(o))
        self.assertAlmostEqual(expected, result.civilization_score)

    def test_generated_delivery_is_not_external_mission_reward(self):
        o = observation(donors())
        p = planner()(o)
        self.assertTrue(p.plan.transport_requests)
        value = evaluate(o,p)
        # Empty external cohort already has full mission credit in both scores.
        self.assertLess(value.score-evaluate(o,idle(o)).score, 25.1)

    def test_construction_transport_feedback_beats_one_way_pipeline(self):
        s = conflict(); o = observation(s)
        original = GreedyScheduler(allocation=False)(o)
        self.assertTrue(original.plan.construction)
        self.assertFalse(original.plan.jobs)
        h = planner(allocation=False)
        p = h(o)
        self.assertFalse(p.plan.construction)
        self.assertEqual(tuple(mid for j in p.plan.jobs for mid in j.cargo_assignments), ("urgent",))
        self.assertGreater(evaluate(o,p).score, evaluate(o,original).score)
        self.assertGreater(h.hybrid_statistics["construction_trials"], 0)
        validate_schedule(o,p)

    def test_joint_ablation_cannot_reopen_construction(self):
        o = observation(conflict())
        full = planner(allocation=False)(o)
        ablated = planner(allocation=False, policy=HybridPolicy(joint=False))(o)
        self.assertGreater(evaluate(o,full).score, evaluate(o,ablated).score)

    def test_failed_flow_donor_is_replaced_and_late_relief_is_useful(self):
        s = donors(); o = observation(s)
        h = planner(); p = h(o)
        self.assertEqual({m.origin for m in p.plan.transport_requests}, {"c"})
        self.assertTrue(p.plan.jobs)
        self.assertGreater(h.hybrid_statistics["allocation_trials"], 0)
        sim = Simulator(s); result = sim.run(planner())
        self.assertLess(result.statistics["resource_shortages"].value["food"], 11)
        self.assertEqual(len(sim.generated_missions), 1)
        sim.assert_conservation()

    def test_allocation_changes_keep_one_shared_capacity_ledger(self):
        s = donors(); o = observation(s)
        rows = (row("a", supply=20), row("b", demand=20), row("a", "fuel", supply=20), row("b", "fuel", demand=20))
        o = replace(o, routes=(replace(o.routes[0], capacity=10),))
        for order in (("food","fuel"), ("fuel","food")):
            result = allocate(o, rows, AllocationPolicy(), resource_order=order)
            self.assertLessEqual(sum(x.amount for x in result.shipments), 10)
            self.assertTrue(all(q >= 0 for q in result.residual_volume.values()))

    def test_existing_promises_suppress_duplicate_proactive_requests(self):
        sim = revealed(donors()); h = planner()
        first = h(sim.observation()); sim.submit(first)
        second = h(sim.observation())
        self.assertFalse(second.plan.transport_requests)
        self.assertFalse(second.plan.cancel_jobs)

    def test_reserves_protect_source(self):
        s = donors(); a,b,c = s.locations
        c = replace(c, resources={**c.resources,"food":replace(c.resources["food"],consumption=Rate(1))})
        s = replace(s,locations=(a,b,c))
        h = HybridScheduler(allocation_policy=AllocationPolicy(horizon=12,reserve_minutes=20))
        p = h(observation(s))
        self.assertFalse(p.plan.transport_requests)

    def test_time_memory_and_work_exhaustion_return_feasible_fallback(self):
        o = observation(tiny())
        variants = [planner(memory=lambda: 10**20),
                    planner(policy=HybridPolicy(rollout_segments=1))]
        clock = iter(range(1000))
        o = replace(o, scoring=replace(o.scoring,configuration=replace(o.scoring.configuration,
                    budget=replace(o.scoring.configuration.budget,planning_seconds=.001))))
        variants.append(planner(clock=lambda: next(clock)))
        for h in variants:
            p = h(o)
            validate_schedule(o,p)
            self.assertGreater(h.hybrid_statistics["budget_stops"], 0)

    def test_exhaustion_after_seed_keeps_validated_plan(self):
        o = observation(tiny()); h = planner(allocation=False)
        original = h._trial
        calls = 0
        def limited(*args):
            nonlocal calls
            calls += 1
            if calls > 1: raise SearchStopped("test")
            return original(*args)
        h._trial = limited
        p = h(o)
        self.assertTrue(p.plan.jobs)
        validate_schedule(o,p)

    def test_invalid_trial_is_atomic_and_search_restores_parameters(self):
        s = conflict(); sim = revealed(s); o = sim.observation(); before = deepcopy(o)
        h = planner(allocation=False)
        original = h.construct
        def invalid(view,base,order,export):
            if h.excluded_assignments: raise ValidationError("injected invalid trial")
            return original(view,base,order,export)
        h.construct = invalid
        p = h(o)
        self.assertEqual(o,before)
        self.assertEqual(sim.budget,s.configuration.construction_budget)
        self.assertFalse(sim.scheduling.pending)
        self.assertEqual(h.risk_weight,1)
        self.assertFalse(h.excluded_assignments)
        validate_schedule(o,p)

    def test_convergence_is_monotonic_within_each_observation(self):
        h = planner(allocation=False); sim = Simulator(conflict()); result = sim.run(h)
        groups = {}
        for row in result.hybrid_trace: groups.setdefault(row.call,[]).append(row.score)
        for values in groups.values(): self.assertEqual(values,sorted(values))
        self.assertEqual(loads(dumps(result),Result), result)
        self.assertLessEqual(h.hybrid_statistics["trials"],h.policy.trials*h.hybrid_statistics["calls"])

    def test_candidate_reduction_is_heuristic_and_ablatable(self):
        ms = (Mission("one","a","b","food",1,8,2,1), Mission("two","a","b","food",1,8,1,1))
        o = observation(tiny(8,ms))
        reduced = planner(allocation=False,policy=HybridPolicy(targets=1, trials=0))
        broad = planner(allocation=False,policy=HybridPolicy(targets=1,reduction=False,trials=0))
        a,b = reduced(o),broad(o)
        self.assertEqual(len(a.plan.jobs),1)
        self.assertEqual(len(b.plan.jobs),2)
        self.assertGreater(reduced.hybrid_statistics["target_omissions"],0)

    def test_tiny_exact_reference_bounds_heuristic_mission_value(self):
        ms = (Mission("long","a","c","food",1,6,5,1),Mission("short1","a","b","food",1,4,3,1),
              Mission("short2","a","b","food",1,8,3,1))
        o = observation(tiny(8,ms))
        exact = exact_schedule(o)
        self.assertTrue(exact.complete)
        p = planner(allocation=False)(o)
        value = schedule_quality(p.plan.jobs,{m.id:m for m in o.missions},{s.id:s for s in o.spacecraft},
                                 {e.id:e for e in o.routes})[0]
        self.assertEqual(value,exact.value)

    def test_private_events_and_outcome_seed_do_not_change_initial_decision(self):
        s = donors()
        changed = replace(s,events=(Event("hidden",5,"route_unavailable","cb",1,recovery_time=9),))
        a,b = Simulator(s,outcome_seed=1),Simulator(changed,outcome_seed=99)
        self.assertEqual(a.observation(),b.observation())
        self.assertEqual(planner()(a.observation()),planner()(b.observation()))

    def test_interacting_events_retain_unaffected_work(self):
        events = (Event("block",2,"route_unavailable","ab",1,recovery_time=9),
                  Event("production",3,"production_decrease","a",.6,resource="food"))
        sim = Simulator(components(events=events))
        result = sim.run(planner(allocation=False,infrastructure_policy=InfrastructurePolicy(method="off")))
        self.assertEqual(sim.status["unaffected"],"completed")
        self.assertEqual(len([j for j in sim.scheduling.history if "unaffected" in j.cargo_assignments]),1)
        self.assertFalse(sim.rejected_plans)
        sim.repair.index.assert_consistent()
        sim.assert_conservation()

    def test_trace_storage_is_bounded(self):
        h = planner(policy=HybridPolicy(trace_limit=1)); h(observation(donors()))
        self.assertEqual(len(h.hybrid_trace),1)
        self.assertGreater(h.hybrid_statistics["trace_omitted"],0)

    def test_completed_at_horizon_asset_counts_but_later_completion_does_not(self):
        s = tiny(8, ())
        f = facility("science",location="a",construction_time=8,technology_delta=10)
        s = replace(s,infrastructure=(f,))
        o = observation(s); h = planner(allocation=False)
        p = h(o)
        self.assertEqual(tuple(c.infrastructure_id for c in p.plan.construction),("science",))
        later = replace(s,infrastructure=(replace(f,construction_time=9),))
        self.assertFalse(planner(allocation=False)(observation(later)).plan.construction)

    def test_invalid_flagged_root_releases_downstream_closure_on_budget_stop(self):
        ms = (Mission("one","a","b","food",1,8,2,1),Mission("two","b","a","food",1,8,1,1))
        sim = revealed(tiny(8,ms))
        p = planner(allocation=False)(sim.observation()); sim.submit(p)
        first = p.plan.jobs[0]
        o = sim.observation()
        o = replace(o,reconsider_jobs=frozenset((first.id,)),routes=tuple(replace(e,available=False) for e in o.routes))
        h = planner(allocation=False,memory=lambda:10**20)
        fallback = h(o)
        self.assertEqual(set(fallback.plan.cancel_jobs),{j.id for j in p.plan.jobs})
        validate_schedule(o,fallback)
        self.assertEqual(len(sim.scheduling.pending),2)  # detached until submission

    def test_unknown_eta_is_not_credited_as_delivery_or_completion(self):
        sim = revealed(tiny())
        sim.submit(planner(allocation=False)(sim.observation()))
        o = sim.observation()
        nominal = evaluate(o,idle(o))
        unknown = replace(o,delivery_promises=tuple(replace(p,arrival=None) for p in o.delivery_promises))
        frozen = evaluate(unknown,idle(unknown))
        self.assertIn("m",nominal.completed)
        self.assertNotIn("m",frozen.completed)
        self.assertLess(frozen.score,nominal.score)

    def test_full_and_incremental_hybrid_preserve_feasibility(self):
        s = components(events=(Event("block",2,"route_unavailable","ab",1,recovery_time=9),))
        for mode in ("full","incremental"):
            sim = Simulator(s)
            sim.run(planner(allocation=False,replanning=mode))
            self.assertFalse(sim.rejected_plans)
            sim.assert_conservation()
            sim.repair.index.assert_consistent()

    def test_urgency_repair_order_reduces_shortage_without_search(self):
        s = tiny(20,(Mission("long","a","c","food",1,20,3,1),
                     Mission("relief","a","b","food",10,20,2,2)))
        a,b,c = s.locations
        b = replace(b,resources={**b.resources,"food":replace(b.resources["food"],stock=0,consumption=Rate(1))})
        s = replace(s,locations=(a,b,c),spacecraft=(replace(s.spacecraft[0],availability_time=5),))
        sim = revealed(s)
        old = GreedyScheduler(allocation=False,limits=SchedulingLimits(local_trials=0))(sim.observation())
        self.assertEqual(len(old.plan.jobs),2)
        sim.submit(old)
        o = replace(sim.observation(),reconsider_jobs=frozenset(j.id for j in old.plan.jobs))
        full = planner(allocation=False,policy=HybridPolicy(trials=0))(o)
        ablated = planner(allocation=False,policy=HybridPolicy(trials=0,repair_order=False))(o)
        self.assertGreater(evaluate(o,full).score,evaluate(o,ablated).score)
        self.assertEqual(set(full.plan.cancel_jobs),{j.id for j in old.plan.jobs})
        self.assertFalse(ablated.plan.cancel_jobs)

    def test_joint_construction_swap_matches_exhaustive_tiny_subsets(self):
        s = tiny(8,())
        a = facility("a",location="a",technology_delta=1,strategic_value=1000)
        b = facility("b",location="a",technology_delta=10,strategic_value=0)
        s = replace(s,infrastructure=(a,b),configuration=replace(s.configuration,construction_budget=3))
        o = observation(s)
        candidates = [idle(o)] + [Proposal(Plan(o.version,o.time,construction=(
            Construction(f.id,o.time,o.time+f.construction_time,f.construction_cost),))) for f in (a,b)]
        optimum = max(evaluate(o,p).score for p in candidates)
        result = planner(allocation=False)(o)
        self.assertAlmostEqual(evaluate(o,result).score,optimum)
        self.assertEqual(result.plan.construction[0].infrastructure_id,"b")
        self.assertFalse(result.plan.infrastructure_decisions[0].exact)

    def test_coordinated_fleet_constraints_survive_joint_search(self):
        s = tiny(8,(Mission("one","a","b","food",2,8,2,1),Mission("two","a","b","food",2,8,1,1)))
        ships = (replace(s.spacecraft[0],cargo_capacity=2),replace(s.spacecraft[0],id="t",cargo_capacity=2))
        s = replace(s,spacecraft=ships,fleets=(Fleet("fleet",("s","t"),True),),
                    routes=tuple(replace(e,capacity=4) for e in s.routes))
        sim = Simulator(s); result = sim.run(planner(allocation=False))
        self.assertEqual(set(sim.status.values()),{"completed"})
        self.assertTrue(all(j.fleet_id=="fleet" and set(j.spacecraft_ids)=={"s","t"} for j in result.plan.jobs))
        sim.assert_conservation()

    def test_mechanical_pause_keeps_active_job_and_unknown_eta(self):
        s = components(availability=0,events=(Event("pause",2,"mechanical_failure","s",1,recovery_time=8),))
        h, seen = planner(allocation=False), []
        class Observe:
            allocation = False
            def __call__(self,o):
                if o.time == 2:
                    seen.extend(p.arrival for p in o.delivery_promises if p.mission_id == "first")
                return h(o)
        sim = Simulator(s); sim.run(Observe())
        self.assertEqual(seen,[None])
        self.assertEqual(sim.status["first"],"completed")
        self.assertEqual(len([j for j in sim.scheduling.history if "first" in j.cargo_assignments]),1)
        self.assertFalse(sim.rejected_plans)
        sim.assert_conservation()


if __name__ == "__main__":
    unittest.main()
