from dataclasses import replace
from fractions import Fraction as F
from copy import deepcopy
import unittest

from chronos_nexus.dependencies import DependencyIndex
from chronos_nexus.infrastructure import InfrastructurePolicy
from chronos_nexus.io import dumps, loads
from chronos_nexus.models import Event, Inventory, Mission, Rate, Resource, TravelOutcome
from chronos_nexus.output import Plan, Result
from chronos_nexus.planning import Proposal
from chronos_nexus.scheduling import GreedyScheduler, SchedulingLimits
from chronos_nexus.simulation import Simulator
from chronos_nexus.validation import ValidationError
from tests.test_scheduling import tiny, observation, revealed


def components(*, events=(), alternate=True, availability=5):
    s = tiny(25,())
    a,b,c = s.locations
    d,x = replace(b,id="d"),replace(b,id="x")
    template = s.routes[0]
    edges = [("ab","a","b",2),("ba","b","a",2),("cd","c","d",2),("dc","d","c",2)]
    if alternate: edges += [("ax","a","x",1),("xb","x","b",2),("bx","b","x",1),("xa","x","a",2)]
    routes = tuple(replace(template,id=i,origin=u,destination=v,travel_time=t,risk=0,wormhole=i=="ab") for i,u,v,t in edges)
    ships = (replace(s.spacecraft[0],id="s",location="a",availability_time=availability),
             replace(s.spacecraft[0],id="other",location="c",availability_time=availability))
    missions = (Mission("first","a","b","food",2,20,2,1),Mission("unaffected","c","d","food",2,20,1,1))
    return replace(s,locations=(a,b,c,d,x),routes=routes,route_count=len(routes),spacecraft=ships,
                   missions=missions,events=events)


def planner(mode="incremental", *, reuse=False, allocation=False):
    from chronos_nexus.allocation import AllocationPolicy
    return GreedyScheduler(replanning=mode,reuse_bounds=reuse,allocation=allocation,
                           allocation_policy=AllocationPolicy(horizon=25,reserve_minutes=0),
                           infrastructure_policy=InfrastructurePolicy(method="off"),
                           limits=SchedulingLimits(missions=24,units=8,path_states=400,path_generated=1200,local_trials=2))


def history_for(sim, mission):
    return [j for j in sim.scheduling.history if mission in j.cargo_assignments]


def repair_fixture(n):
    """Deterministic independent corridors, one genuinely changing producer."""
    s = tiny(40,())
    sites, routes, ships, missions = [],[],[],[]
    for i in range(n):
        source = replace(s.locations[0] if i==0 else s.locations[1],id=f"p{i}")
        if i==0:
            source = replace(source,resources={**source.resources,"food":replace(source.resources["food"],production=Rate(1),consumption=Rate(1))})
        sites += [source,replace(s.locations[1],id=f"q{i}")]
        for u,v in ((f"p{i}",f"q{i}"),(f"q{i}",f"p{i}")):
            routes.append(replace(s.routes[0],id=f"{u}:{v}",origin=u,destination=v,travel_time=2,distance=2))
        ships.append(replace(s.spacecraft[0],id=f"s{i}",location=f"p{i}",availability_time=20))
        missions.append(Mission(f"m{i}",f"p{i}",f"q{i}","food",2,38,1,1))
    events = tuple(Event(f"change{i}",t,"production_decrease","p0",.6,resource="food") for i,t in enumerate((2,4,6,8)))
    return replace(s,locations=tuple(sites),routes=tuple(routes),route_count=len(routes),spacecraft=tuple(ships),
                   missions=tuple(missions),events=events)


def reuse_fixture(n=80):
    s = tiny(12)
    nodes = tuple(replace(s.locations[1],id=f"extra{i}") for i in range(n))
    edges = tuple(replace(s.routes[0],id=f"extra{i}",origin=v.id,destination="b",travel_time=3)
                  for i,v in enumerate(nodes))
    return replace(s,locations=(*s.locations,*nodes),routes=(*s.routes,*edges),route_count=len(s.routes)+len(edges))


class DependencyTests(unittest.TestCase):
    def test_reverse_links_replacement_removal_and_transitive_closure(self):
        index = DependencyIndex()
        index.put(("job","a"),(("route","r"),("ship","s")))
        index.put(("job","b"),(("inventory",("v","food")),),(("job","a"),))
        index.put(("job","c"),(("fleet","f"),),(("job","b"),))
        self.assertEqual(index.descendants(index.affected((("route","r"),))),{("job","a"),("job","b"),("job","c")})
        index.put(("job","a"),(("route","new"),))
        self.assertFalse(index.affected((("route","r"),)))
        index.remove(("job","a"))
        self.assertIn(("job","b"),index.descendants((("job","a"),)))
        index.remove(("job","c")); index.remove(("job","b"))
        index.assert_consistent()
        self.assertFalse(index.forward or index.reverse or index.children)

    def test_committed_indexes_cover_objects_promises_and_reservations(self):
        sim = revealed(components())
        sim.submit(planner()(sim.observation()))
        j = history_for(sim,"first")[0]
        keys = sim.repair.index.forward["job",j.id]
        for key in (("route","ab"),("ship","s"),("location","a"),("location","b"),
                    ("inventory",("a","food")),("promise","first"),("occupancy","ab")):
            self.assertIn(key,keys)
        self.assertTrue(any(kind=="reservation" for kind,_ in keys))
        sim.scheduling.invalidate((j.id,),"test release")
        self.assertNotIn(("job",j.id),sim.repair.index.forward)
        self.assertFalse(any(r.owner==j.id for r in sim.reservations.entries))
        self.assertNotIn(j.id,sim.scheduling.holds)
        sim.repair.index.assert_consistent()

    def test_active_ancestor_nominal_replay_retains_valid_downstream(self):
        missions = (Mission("one","a","b","food",2,12,3,1),Mission("two","b","a","food",2,12,2,1))
        s = tiny(12,missions)
        s = replace(s,routes=tuple(replace(e,travel_time=3) for e in s.routes),
                    events=(Event("change",2,"production_decrease","b",.6,resource="food"),))
        sim = Simulator(s)
        sim.run(planner())
        self.assertEqual(sim.status["two"],"completed")
        self.assertEqual(len(history_for(sim,"two")),1)
        self.assertFalse(any(row[1]=="invalidated" and row[2]=="two" for row in sim.audit))
        sim.repair.index.assert_consistent()


class ProfessorEventsTests(unittest.TestCase):
    def test_wormhole_collapse_repairs_only_affected_route(self):
        self.route_block("wormhole_collapse")

    def test_unavailable_route_repairs_only_affected_route(self):
        self.route_block("route_unavailable")

    def test_pirate_blockade_repairs_only_affected_route(self):
        self.route_block("pirate_blockade")

    def route_block(self,kind):
        s = components(events=(Event("blocked",2,kind,"ab",1),))
        sim = Simulator(s); result = sim.run(planner())
        self.assertEqual(sim.status["first"],"completed")
        self.assertEqual(len(history_for(sim,"unaffected")),1)
        self.assertEqual(len(history_for(sim,"first")),2)
        self.assertEqual(tuple(x.route_id for x in history_for(sim,"first")[-1].steps if x.kind=="travel"),("ax","xb"))
        record = next(r for r in result.plan.replanning if r.event_id=="blocked")
        self.assertIn("first",record.invalidated)
        self.assertIn("first",record.repaired)
        self.assertIn("unaffected",record.retained)
        self.assertFalse(sim.rejected_plans)
        sim.repair.index.assert_consistent(); sim.assert_conservation()

    def test_destroyed_unstarted_spacecraft_releases_its_promises(self):
        sim = Simulator(components(events=(Event("lost",2,"spacecraft_destroyed","s",1),)))
        sim.run(planner())
        self.assertIn("s",sim.destroyed)
        self.assertEqual(sim.status["unaffected"],"completed")
        self.assertEqual(len(history_for(sim,"unaffected")),1)
        self.assertFalse(sim.scheduling.holds)
        self.assertFalse(sim.reservations.entries)
        sim.assert_conservation()

    def test_emergency_medicine_can_replace_lower_priority_unstarted_work(self):
        self.urgent("emergency_medicine","medicine")

    def test_sixty_percent_production_decrease_retains_feasible_promises(self):
        s = components(events=(Event("decrease",2,"production_decrease","a",.6,resource="food"),))
        a = s.locations[0]
        a = replace(a,resources={**a.resources,"food":replace(a.resources["food"],production=Rate(5))})
        sim = Simulator(replace(s,locations=(a,*s.locations[1:])))
        sim.run(planner())
        self.assertEqual(sim.sites["a"].stock["food"].production,F(2))
        self.assertEqual(len(history_for(sim,"first")),1)
        self.assertEqual(len(history_for(sim,"unaffected")),1)

    def test_new_colony_routes_create_proactive_opportunity(self):
        s = components()
        colony = replace(s.locations[1],id="new",resources={r:replace(i,stock=0,consumption=Rate(1) if r=="food" else Rate(0))
                                                           for r,i in s.locations[1].resources.items()})
        route = replace(s.routes[0],id="newroute",destination="new",travel_time=1)
        s = replace(s,events=(Event("discovery",2,"new_colony","new",1,colony=colony,routes=(route,)),))
        sim = Simulator(s); result = sim.run(planner(allocation=True))
        self.assertIn("new",sim.discovered)
        self.assertTrue(any(m.destination=="new" for m in result.plan.transport_requests))
        self.assertGreater(sim.sites["new"].received["food"],0)
        self.assertFalse(sim.rejected_plans)
        sim.assert_conservation()

    def test_population_growth_invalidates_stock_promises_only_where_needed(self):
        s = components(events=(Event("growth",2,"population_increase","a",1,population_delta=1000),))
        a = s.locations[0]
        a = replace(a,resources={**a.resources,"food":replace(a.resources["food"],stock=20,consumption=Rate(1))})
        sim = Simulator(replace(s,locations=(a,*s.locations[1:])))
        result = sim.run(planner())
        record = next(r for r in result.plan.replanning if r.event_id=="growth")
        self.assertIn("first",record.invalidated)
        self.assertIn("unaffected",record.retained)
        self.assertFalse(any(t[1]=="departure" and t[2]=="first" for t in sim.audit))
        sim.assert_conservation()

    def test_resource_unavailable_until_observed_recovery(self):
        sim = Simulator(components(events=(Event("food",2,"resource_unavailable","a",1,resource="food",recovery_time=10),)))
        sim.run(planner())
        self.assertEqual(sim.status["first"],"completed")
        self.assertEqual([x[0] for x in sim.audit if x[1]=="departure" and x[2]=="first"],[10])
        self.assertEqual(len(history_for(sim,"unaffected")),1)

    def test_new_high_priority_mission_reconsiders_busy_unstarted_ship(self):
        self.urgent("new_mission","food")

    def urgent(self,kind,resource):
        s = components()
        if resource=="medicine":
            medicine = Resource("medicine","unit",1,1,False)
            scales = replace(s.configuration.score_scales,resource_units={**s.configuration.score_scales.resource_units,"medicine":1})
            s = replace(s,resources=(*s.resources,medicine),locations=tuple(replace(v,resources={**v.resources,
                             "medicine":Inventory(100,1000,Rate(0),Rate(0))}) for v in s.locations),
                             configuration=replace(s.configuration,score_scales=scales))
        urgent = Mission("urgent","a","b",resource,2,9,100,1,release_time=2)
        s = replace(s,events=(Event("request",2,kind,"urgent",1,mission=urgent),))
        sim = Simulator(s); sim.run(planner())
        self.assertEqual(sim.status["urgent"],"completed")
        delivered = [x[2] for x in sim.audit if x[1]=="delivery"]
        self.assertLess(delivered.index("urgent"),delivered.index("first"))
        self.assertEqual(len(history_for(sim,"unaffected")),1)
        self.assertFalse(sim.rejected_plans)

    def test_more_dangerous_route_changes_feasible_unstarted_path(self):
        sim = Simulator(components(events=(Event("danger",2,"route_danger_increase","ab",1),)))
        sim.run(planner())
        final = history_for(sim,"first")[-1]
        self.assertEqual(tuple(x.route_id for x in final.steps if x.kind=="travel"),("ax","xb"))
        self.assertEqual(len(history_for(sim,"unaffected")),1)
        self.assertEqual(sim.risk,0)

    def test_mechanical_failure_waits_for_actual_recovery(self):
        sim = Simulator(components(events=(Event("failure",2,"mechanical_failure","s",1,recovery_time=10),)))
        sim.run(planner())
        self.assertEqual(sim.status["first"],"completed")
        self.assertEqual([x[0] for x in sim.audit if x[1]=="departure" and x[2]=="first"],[10])
        self.assertEqual(len(history_for(sim,"unaffected")),1)


class InteractingEventsTests(unittest.TestCase):
    def test_incomplete_reconstruction_keeps_incumbent_and_compatible_new_work(self):
        s = components()
        new = Mission("new","c","c","food",2,15,1,1,release_time=2)
        s = replace(s,missions=(s.missions[0],),events=(Event("request",2,"new_mission","new",1,mission=new),))
        sim,p = Simulator(s,replanning_mode="full"),planner("full")
        def watch(o):
            if o.time>=2: p.schedule_limits=replace(p.schedule_limits,path_states=1)
            return p(o)
        sim.run(watch)
        self.assertEqual(sim.status["first"],"completed")
        self.assertEqual(sim.status["new"],"completed")
        self.assertEqual(len(history_for(sim,"first")),1)
        self.assertGreater(p.scheduling_statistics["retention_checks"],0)
        self.assertFalse(sim.rejected_plans)

    def test_blocked_future_leg_makes_active_delivery_eta_unknown(self):
        s = tiny(20,(Mission("long","a","c","food",2,18,1,1),))
        routes = (replace(s.routes[0],id="first",travel_time=4),
                  replace(s.routes[0],id="next",origin="b",destination="c",travel_time=4))
        s = replace(s,routes=routes,route_count=2,events=(Event("block",2,"route_unavailable","next",1),))
        seen=[]; p=planner()
        def watch(o):
            if o.time==2:
                self.assertEqual(len(o.delivery_promises),1)
                self.assertIsNone(o.delivery_promises[0].arrival)
                self.assertTrue(o.delivery_promises[0].loaded)
                seen.append(True)
            return p(o)
        sim=Simulator(s); sim.run(watch)
        self.assertTrue(seen)
        self.assertEqual(sim.ships["s"].location,"b")
        self.assertEqual(sim.ships["s"].cargo["food"],2)
        self.assertEqual(sim.status["long"],"failed")
        sim.assert_conservation()

    def test_seeded_event_sequences_preserve_index_and_physical_invariants(self):
        from random import Random
        for seed in range(6):
            rng=Random(909+seed)
            events=[]
            for i,t in enumerate((1,2,3,4,6)):
                kind=rng.choice(("route_unavailable","resource_unavailable","mechanical_failure","population_increase","route_danger_increase"))
                if kind=="route_unavailable": e=Event(str(i),t,kind,"ab",1,recovery_time=t+3)
                elif kind=="resource_unavailable": e=Event(str(i),t,kind,"a",1,resource="food",recovery_time=t+4)
                elif kind=="mechanical_failure": e=Event(str(i),t,kind,"s",1,recovery_time=t+2)
                elif kind=="population_increase": e=Event(str(i),t,kind,"a",1,population_delta=50)
                else: e=Event(str(i),t,kind,"ab",.8)
                events.append(e)
            for mode in ("incremental","full"):
                sim,p=Simulator(components(events=tuple(events)),replanning_mode=mode),planner(mode)
                def watch(o):
                    expected={("job",j) for j in (*sim.scheduling.pending,*sim.scheduling.active)}
                    self.assertEqual(set(sim.repair.index.forward),expected)
                    sim.repair.index.assert_consistent()
                    return p(o)
                sim.run(watch)
                self.assertFalse(sim.rejected_plans,(seed,mode,sim.rejected_plans))
                sim.assert_conservation()

    def test_recovered_inventory_reconsiders_already_known_unscheduled_demand(self):
        s = components(availability=10,events=(Event("blocked",0,"resource_unavailable","a",1,resource="food",recovery_time=3),))
        backup = Mission("backup","a","b","fuel",2,20,1,1)
        sim = Simulator(replace(s,missions=(*s.missions,backup)))
        sim.run(planner())
        self.assertEqual(sim.status["first"],"completed")
        self.assertEqual(sim.status["backup"],"completed")
        self.assertGreater(len(history_for(sim,"backup")),1)
        self.assertEqual(len(history_for(sim,"unaffected")),1)

    def test_legacy_assignments_are_indexed_and_selectively_repaired(self):
        from chronos_nexus.output import Assignment
        from chronos_nexus.planning import BaselinePlanner
        s = components(events=(Event("block",2,"route_unavailable","ab",1),))
        p = BaselinePlanner(infrastructure_policy=InfrastructurePolicy(method="off"))
        def scheduled(o):
            if o.time==0:
                assignments = (Assignment("first","s",5,7,("ab",),"food",2),
                               Assignment("unaffected","other",5,7,("cd",),"food",2))
                return Proposal(Plan(o.version,o.time,assignments))
            return p(o)
        sim = Simulator(s); sim.run(scheduled)
        self.assertEqual(sim.status["first"],"completed")
        self.assertEqual(sim.status["unaffected"],"completed")
        self.assertFalse(any(x[1]=="invalidated" and x[2]=="unaffected" for x in sim.audit))
        self.assertFalse(sim.repair.index.forward)
        sim.repair.index.assert_consistent()

    def test_downstream_closure_releases_every_obsolete_hold(self):
        ms = (Mission("one","a","b","food",2,20,3,1),Mission("two","b","a","food",2,20,2,1),
              Mission("three","a","b","food",2,20,1,1))
        s = replace(tiny(25,ms),spacecraft=(replace(tiny().spacecraft[0],availability_time=5),),
                    events=(Event("block",2,"route_unavailable","ab",1),))
        sim = Simulator(s); sim.run(planner())
        invalidated = {x[2] for x in sim.audit if x[1]=="invalidated"}
        self.assertTrue({"one","two","three"}<=invalidated)
        self.assertFalse(sim.scheduling.holds or sim.scheduling.pending or sim.reservations.entries)
        sim.repair.index.assert_consistent()

    def test_same_time_event_order_is_stable_and_repair_is_batched(self):
        events = (Event("a",2,"route_unavailable","ab",1,recovery_time=8),
                  Event("b",2,"resource_unavailable","a",1,resource="food",recovery_time=10),
                  Event("c",2,"population_increase","c",1,population_delta=10))
        outputs = []
        for sequence in (events,tuple(reversed(events))):
            sim = Simulator(components(events=sequence)); result = sim.run(planner())
            outputs.append((sim.audit,result.plan,sim.repair.statistics))
            self.assertFalse(sim.rejected_plans)
            sim.repair.index.assert_consistent(); sim.assert_conservation()
        self.assertEqual(outputs[0],outputs[1])

    def test_risk_change_during_travel_does_not_resample_active_leg(self):
        s = components(availability=0,events=(Event("danger",2,"route_danger_increase","ab",1),))
        sim = Simulator(s); sim.run(planner())
        self.assertEqual(sim.status["first"],"completed")
        self.assertEqual(sim.risk,0)
        self.assertEqual(len(history_for(sim,"first")),1)

    def test_entire_destroyed_active_job_releases_resources_immediately(self):
        s = components(availability=0,events=(Event("destroy",2,"spacecraft_destroyed","s",1),))
        sim = Simulator(s); checked = []
        p = planner()
        def watch(o):
            if o.time==2:
                self.assertFalse(any("first" in j.cargo_assignments for j in (r.job for r in sim.scheduling.active.values())))
                self.assertFalse(sim.repair.index.affected((("ship","s"),)))
                checked.append(True)
            return p(o)
        sim.run(watch)
        self.assertTrue(checked)
        self.assertEqual(sim.ledger.rows["lost"]["food"],2)
        sim.assert_conservation()

    def test_fleet_loss_before_loading_releases_only_dead_members_materials(self):
        from tests.test_scheduling import FleetTests
        s = FleetTests().scenario()
        # Reposition together before loading at b; destruction occurs mid-leg.
        ms = tuple(replace(m,origin="b",destination="a",deadline=12) for m in s.missions)
        s = replace(s,missions=ms,configuration=replace(s.configuration,horizon=15),
                    events=(Event("destroy",1,"spacecraft_destroyed","s",1),))
        sim = Simulator(s); checked=[]
        p = planner()
        def watch(o):
            if o.time==1:
                self.assertFalse(any(v=="b" and r=="food" for _,v,r,q,t in o.schedule_withdrawals))
                self.assertTrue(any(v=="b" and r=="fuel" and q==2 for _,v,r,q,t in o.schedule_withdrawals))
                self.assertTrue(sim.repair.index.affected((("fleet","fleet"),)))
                checked.append(True)
            return p(o)
        sim.run(watch)
        self.assertTrue(checked)
        self.assertEqual(sim.status["food"],"failed")
        self.assertEqual(sim.status["fuel"],"completed")
        self.assertEqual(sim.sites["b"].stock["food"].amount,100)
        self.assertFalse(sim.repair.index.forward or sim.scheduling.holds)
        sim.assert_conservation()

    def test_overlapping_blocks_and_recovery_create_opportunity(self):
        s = components(alternate=False,events=(Event("firstblock",2,"route_unavailable","ab",1,recovery_time=8),
                                              Event("secondblock",3,"pirate_blockade","ab",1,recovery_time=10)))
        sim = Simulator(s); sim.run(planner())
        self.assertEqual([x[0] for x in sim.audit if x[1]=="departure" and x[2]=="first"],[10])
        self.assertEqual(sim.status["first"],"completed")
        self.assertFalse(sim.rejected_plans)

    def test_reopening_route_can_improve_a_different_existing_path(self):
        s = components(availability=10,events=(Event("block",0,"route_unavailable","ab",1,recovery_time=3),))
        sim = Simulator(s); sim.run(planner())
        jobs = history_for(sim,"first")
        self.assertEqual(len(jobs),2)
        self.assertEqual([x.route_id for x in jobs[0].steps if x.kind=="travel"],["ax","xb"])
        self.assertEqual([x.route_id for x in jobs[-1].steps if x.kind=="travel"],["ab"])

    def test_unknown_recovery_has_no_invented_departure(self):
        sim = Simulator(components(events=(Event("failure",2,"mechanical_failure","s",1),)))
        sim.run(planner())
        self.assertFalse(any(x[1]=="departure" and x[2]=="first" for x in sim.audit))
        self.assertEqual(sim.status["first"],"failed")
        self.assertEqual(sim.status["unaffected"],"completed")

    def test_private_recovery_time_does_not_change_prior_observations(self):
        observations = []
        for recovery in (10,15):
            s = components(events=(Event("pause",2,"mechanical_failure","s",1,recovery_time=recovery),))
            sim, seen = Simulator(s),[]
            p = planner()
            def watch(o):
                if o.time<10: seen.append(o)
                return p(o)
            sim.run(watch)
            observations.append(seen)
        self.assertEqual(observations[0],observations[1])

    def test_blocking_in_transit_route_does_not_preempt_or_teleport(self):
        sim = Simulator(components(availability=0,events=(Event("collapse",2,"wormhole_collapse","ab",1),)))
        sim.run(planner())
        self.assertEqual(sim.status["first"],"completed")
        self.assertEqual([x[0] for x in sim.audit if x[1]=="delivery" and x[2]=="first"],[3])
        self.assertEqual(len(history_for(sim,"first")),1)

    def test_paused_occupancy_releases_conflicting_future_reservation(self):
        s = components(availability=0,alternate=False)
        ships = (s.spacecraft[0],replace(s.spacecraft[1],location="a",availability_time=5))
        missions = (s.missions[0],replace(s.missions[1],origin="a",destination="b"))
        routes = tuple(replace(e,travel_time=5,capacity=2) if e.id=="ab" else e for e in s.routes)
        s = replace(s,spacecraft=ships,missions=missions,routes=routes,
                    events=(Event("pause",2,"mechanical_failure","s",1,recovery_time=10),))
        sim = Simulator(s); sim.run(planner())
        self.assertTrue(any(x[1]=="invalidated" and x[2]=="unaffected" for x in sim.audit))
        self.assertTrue(all(x[-1]<=2 for x in sim.audit if x[1]=="entry" and x[2]=="ab"))
        self.assertFalse(sim.rejected_plans)
        sim.assert_conservation()

    def test_sampled_lateness_is_seen_only_at_nominal_boundary(self):
        s = components(availability=0,alternate=False)
        outcomes = (TravelOutcome(Rate(1,2),Rate(1,2)),TravelOutcome(Rate(3,2),Rate(1,2)))
        s = replace(s,routes=tuple(replace(e,travel_time=4,travel_distribution=outcomes) for e in s.routes))
        # Version-2 keyed streams: seed 1 gives a six-minute first traversal.
        sim = Simulator(s,outcome_seed=1); sim.run(planner())
        delays = [r for r in sim.replanning if r.event_id.startswith("delay:")]
        self.assertTrue(delays)
        self.assertTrue(all(r.event_id.endswith(":5") for r in delays))
        sim.assert_conservation()

    def test_failure_rolls_back_replacement_and_keeps_old_holds(self):
        sim = revealed(components()); p = planner()
        original = p(sim.observation()); sim.submit(original)
        old = history_for(sim,"first")[0]
        before = (deepcopy(sim.scheduling.holds),sim.observation(),deepcopy(sim.repair.index.forward))
        broken = replace(old,id="broken",steps=(replace(old.steps[0],location="missing"),*old.steps[1:]))
        with self.assertRaises(ValidationError):
            sim.submit(Proposal(Plan(sim.version,sim.time,jobs=(broken,),cancel_jobs=(old.id,))))
        self.assertEqual((sim.scheduling.holds,sim.observation(),sim.repair.index.forward),before)

    def test_incremental_and_full_use_equal_limits_and_observed_events(self):
        s = components(events=(Event("change",2,"production_decrease","a",.6,resource="food"),))
        results = []
        for mode in ("incremental","full"):
            sim,p = Simulator(s),planner(mode)
            result = sim.run(p)
            results.append(result)
            self.assertFalse(sim.rejected_plans)
            self.assertEqual(loads(dumps(result),Result),result)
        self.assertEqual(results[0].civilization_score,results[1].civilization_score)
        self.assertLess(results[0].replanning_statistics["validations"],results[1].replanning_statistics["validations"])
        self.assertLess(results[0].scheduling_statistics["candidate_jobs"],results[1].scheduling_statistics["candidate_jobs"])


class BoundReuseTests(unittest.TestCase):
    def test_reuse_matches_fresh_search_and_uses_only_valid_tables(self):
        p,q = planner(reuse=True),planner(reuse=False)
        o = observation(components())
        self.assertEqual(p(o),q(o))
        self.assertEqual(p(o),q(o))
        self.assertGreater(p.scheduling_statistics["reused_bounds"],0)
        for change in ({"risk":1},{"available":False},{"travel_time":3},{"fuel":2},{"capacity":1}):
            next_o = replace(o,routes=(replace(o.routes[0],**change),*o.routes[1:]))
            self.assertEqual(p(next_o),q(next_o))
        self.assertGreater(p.scheduling_statistics["bound_invalidations"],0)
        self.assertEqual(q.scheduling_statistics["bound_signature_edges"],0)


if __name__ == "__main__": unittest.main()
