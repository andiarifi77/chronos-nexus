from dataclasses import replace
from fractions import Fraction as F
from pathlib import Path
import tempfile
import unittest
import subprocess
import sys

from chronos_nexus.accounting import Ledger, Site
from chronos_nexus.io import load, loads, dumps
from chronos_nexus.models import Event, Infrastructure, Rate, TravelOutcome
from chronos_nexus.output import Assignment, Construction, Plan, Result
from chronos_nexus.planning import Proposal, Refuel, BaselinePlanner
from chronos_nexus.simulation import Simulator
from chronos_nexus.validation import ValidationError


def world(horizon=30):
    s = load(Path(__file__).resolve().parents[1]/"examples/minimal.json")
    sites = tuple(replace(v, resources={r:replace(x,production=Rate(0),consumption=Rate(0))
                                        for r,x in v.resources.items()}) for v in s.locations)
    return replace(s, locations=sites, routes=tuple(replace(e,reliability=1) for e in s.routes),
                   spacecraft=tuple(replace(x,reliability=1) for x in s.spacecraft),
                   configuration=replace(s.configuration,horizon=horizon,mortality_per_day=0))


def idle(o): return Proposal(Plan(o.version,o.time))


def assigned(o, *, departure=None, ship="ship", mission="supply", amount=50, arrival=None, path=("out",)):
    t = o.time if departure is None else departure
    return Proposal(Plan(o.version,o.time,(Assignment(mission,ship,t,t+10 if arrival is None else arrival,path,"food",amount),)))


class SimulationTests(unittest.TestCase):
    def test_baseline_delivery_fuel_cost_and_schema(self):
        sim = Simulator(world())
        result = sim.run()
        self.assertEqual(sim.status["supply"],"completed")
        self.assertEqual(sim.sites["earth"].stock["food"].amount,50)
        self.assertEqual(sim.sites["colony"].stock["food"].amount,150)
        self.assertEqual(result.statistics["fuel_consumed"].value,25)
        self.assertEqual(result.statistics["transportation_cost"].value,35)
        self.assertEqual(result.statistics["distance_travelled"].value,15)
        self.assertEqual(loads(dumps(result),Result),result)
        sim.assert_conservation()

    def test_arrival_at_deadline_and_destruction_precedence(self):
        s = world(10)
        s = replace(s, missions=(replace(s.missions[0],deadline=10),))
        self.assertEqual(Simulator(s).run().statistics["completed_missions"].value,1)
        sim = Simulator(replace(s, events=(Event("destroy",10,"spacecraft_destroyed","ship",1),)))
        sim.run()
        self.assertEqual(sim.status["supply"],"failed")
        self.assertEqual(sim.ledger.rows["lost"]["food"],50)
        self.assertEqual(sim.ledger.rows["delivered"]["food"],0)

    def test_exact_exhaustion_and_overflow_between_events(self):
        s = world(10)
        a = s.locations[0]
        a = replace(a,resources={**a.resources,"food":replace(a.resources["food"],stock=10,production=Rate(1),consumption=Rate(3)),
                                "fuel":replace(a.resources["fuel"],stock=999,production=Rate(2))})
        sim = Simulator(replace(s,locations=(a,s.locations[1]),missions=()))
        sim.run(idle)
        self.assertEqual(sim.ledger.rows["shortage"]["food"],10)
        self.assertEqual(sim.ledger.rows["consumed"]["food"],20)
        self.assertEqual(sim.ledger.rows["waste"]["fuel"],19)
        self.assertEqual(sim.sites[a.id].stock["food"].amount,0)

    def test_fractional_partition_and_mortality_invariance(self):
        a = world().locations[0]
        a = replace(a,population=10,resources={"food":replace(a.resources["food"],stock=0,production=Rate(0),consumption=Rate(10))})
        left,right = Site.create(a),Site.create(a)
        l,r = Ledger(("food",)),Ledger(("food",))
        l.integrate(left,1440,{"food"},F(1))
        for dt in (1,13,100,326,1000): r.integrate(right,dt,{"food"},F(1))
        self.assertEqual(left.population,right.population)
        self.assertEqual(left.death_remainder,right.death_remainder)
        self.assertEqual(l.rows,r.rows)
        self.assertGreater(l.deaths,0)
        self.assertLess(l.deaths,10)

    def test_invalid_plan_is_atomic(self):
        sim = Simulator(world())
        sim.run(lambda o: assigned(o,amount=101) if o.time==0 else idle(o))
        self.assertTrue(sim.rejected_plans)
        self.assertEqual(sim.sites["earth"].stock["food"].amount,100)
        self.assertEqual(sim.reservations.entries,[])
        self.assertEqual(sim.fuel_burned,0)

    def test_two_ships_compete_for_stock_and_capacity(self):
        s = world()
        s = replace(s,spacecraft=(s.spacecraft[0],replace(s.spacecraft[0],id="ship2")),
                    missions=(s.missions[0],replace(s.missions[0],id="m2")),
                    routes=tuple(replace(e,capacity=50) for e in s.routes))
        def invalid(o):
            if o.time: return idle(o)
            a = assigned(o).plan.assignments[0]
            return Proposal(Plan(o.version,o.time,(a,replace(a,mission_id="m2",spacecraft_id="ship2"))))
        sim = Simulator(s)
        sim.run(invalid)
        self.assertEqual(sim.fuel_burned,0)
        self.assertIn("capacity",sim.rejected_plans[0][1])

    def test_delayed_arrival_never_overbooks_route(self):
        s = world(30)
        distribution = (TravelOutcome(Rate(1,2),Rate(1,2)),TravelOutcome(Rate(3,2),Rate(1,2)))
        s = replace(s,spacecraft=(s.spacecraft[0],replace(s.spacecraft[0],id="ship2")),
                    missions=(s.missions[0],replace(s.missions[0],id="m2")),
                    routes=tuple(replace(e,capacity=50,travel_distribution=distribution) for e in s.routes))
        def scheduled(o):
            if o.time: return idle(o)
            a = assigned(o).plan.assignments[0]
            b = replace(a,mission_id="m2",spacecraft_id="ship2",departure=10,arrival=20)
            return Proposal(Plan(o.version,o.time,(a,b)))
        sim = Simulator(s,outcome_seed=0) # first multiplier 1.5
        result = sim.run(scheduled)
        entries = [x for x in sim.audit if x[1]=="entry"]
        self.assertEqual(len(entries),1)
        self.assertTrue(all(x[-1]<=50 for x in entries))
        self.assertEqual(sim.status["m2"],"pending")
        self.assertEqual(sim.sites["earth"].stock["food"].amount,50)
        self.assertNotIn("m2", {a.mission_id for a in result.plan.assignments})

    def test_mechanical_pause_retains_occupancy_and_late_delivery(self):
        s = world(30)
        s = replace(s,missions=(replace(s.missions[0],deadline=15),),
                    events=(Event("failure",5,"mechanical_failure","ship",1,recovery_time=20),))
        sim = Simulator(s)
        sim.run()
        self.assertEqual(sim.status["supply"],"failed")
        self.assertEqual(sim.ledger.rows["delivered"]["food"],50)
        self.assertEqual([x[0] for x in sim.audit if x[1]=="delivery"],[25])
        self.assertEqual(sim.distance,15)

    def test_refueling_transfers_stock_and_takes_time(self):
        s = world(20)
        s = replace(s,spacecraft=(replace(s.spacecraft[0],current_fuel=0),))
        sim = Simulator(s)
        sim.run()
        self.assertEqual([x[0] for x in sim.audit if x[1]=="departure"],[1])
        self.assertEqual(sim.status["supply"],"completed")
        sim.assert_conservation()

    def test_construction_timing_effects_and_budget(self):
        s = world(10)
        f = Infrastructure("farm","earth","farm",10,5,{"food":Rate(2)}, {},10,1,technology_delta=1)
        s = replace(s,infrastructure=(f,),missions=())
        def build(o):
            return Proposal(Plan(o.version,o.time,construction=(Construction("farm",0,5,10),))) if o.time==0 else idle(o)
        sim = Simulator(s)
        sim.run(build)
        self.assertEqual(sim.sites["earth"].stock["food"].amount,110)
        self.assertEqual(sim.sites["earth"].population,110)
        self.assertEqual(sim.budget,s.configuration.construction_budget-10)

    def test_hidden_events_and_seeds_do_not_change_observed_prefix(self):
        s = world(20)
        altered = replace(s,events=(Event("future",15,"production_decrease","earth",.6,resource="food"),))
        histories = []
        for case,seed in ((s,0),(altered,123)):
            seen=[]
            def spy(o):
                seen.append(o)
                return idle(o)
            Simulator(case,outcome_seed=seed).run(spy)
            histories.append([o for o in seen if o.time<15])
        self.assertEqual(histories[0],histories[1])
        observation = histories[0][0]
        self.assertFalse(hasattr(observation,"events"))
        self.assertFalse(hasattr(observation,"_rng"))
        sim = Simulator(s)
        snap = sim.observation()
        snap.locations[0].resources.clear()
        self.assertTrue(sim.sites["earth"].stock)

    def test_future_releases_not_in_observation(self):
        s = world()
        s = replace(s,missions=(replace(s.missions[0],release_time=10),))
        seen=[]
        def spy(o):
            seen.append((o.time,tuple(m.id for m in o.missions)))
            return idle(o)
        Simulator(s).run(spy)
        self.assertEqual(seen[0],(0,()))
        self.assertIn((10,("supply",)),seen)

    def test_arrival_storage_overflow_is_waste_not_success(self):
        s=world()
        b=s.locations[1]
        b=replace(b,resources={**b.resources,"food":replace(b.resources["food"],stock=990)})
        sim=Simulator(replace(s,locations=(s.locations[0],b)))
        sim.run()
        self.assertEqual(sim.ledger.rows["delivered"]["food"],10)
        self.assertEqual(sim.ledger.rows["waste"]["food"],40)
        self.assertEqual(sim.status["supply"],"failed")

    def test_cli_produces_valid_result(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"result.json"
            p=subprocess.run([sys.executable,"-m","chronos_nexus","simulate",
                              "examples/minimal.json",str(path),"--horizon","60"],capture_output=True,text=True)
            self.assertEqual(p.returncode,0,p.stderr)
            self.assertEqual(load(path,Result).status,"completed")

    def test_all_generated_event_types_run_and_conserve(self):
        from chronos_nexus.datasets import DatasetConfig,generate,load_initial,read_private_events
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/"bundle"
            generate(path,DatasetConfig(4,12,3,2,12,8,seed=7,shortages=True))
            s=load_initial(path)
            s=replace(s,configuration=replace(s.configuration,horizon=100))
            sim=Simulator(s,private_events=read_private_events(path))
            result=sim.run()
            self.assertEqual(sim.events_handled,12)
            self.assertTrue(sim.discovered)
            self.assertEqual(len(sim.started),7) # eight projects cost 428, budget is 400
            self.assertEqual(loads(dumps(result),Result),result)
            sim.assert_conservation()

    def test_bad_route_capability_fuel_and_future_availability(self):
        for change in ("fuel","capability","availability","route"):
            s=world()
            if change=="fuel": s=replace(s,spacecraft=(replace(s.spacecraft[0],current_fuel=0),))
            if change=="capability": s=replace(s,missions=(replace(s.missions[0],required_capabilities=("missing",)),))
            if change=="availability": s=replace(s,spacecraft=(replace(s.spacecraft[0],availability_time=5),))
            sim=Simulator(s)
            def invalid(o):
                if o.time: return idle(o)
                return assigned(o,path=("back",) if change=="route" else ("out",))
            sim.run(invalid)
            self.assertTrue(sim.rejected_plans,change)
            self.assertEqual(sim.fuel_burned,0)

    def test_construction_materials_shared_with_mission_are_atomic(self):
        s=world()
        f=Infrastructure("f","earth","farm",1,5,{}, {},0,1,materials={"food":60})
        s=replace(s,infrastructure=(f,))
        def invalid(o):
            if o.time: return idle(o)
            return Proposal(replace(assigned(o).plan,construction=(Construction("f",0,5,1),)))
        sim=Simulator(s)
        sim.run(invalid)
        self.assertTrue(sim.rejected_plans)
        self.assertEqual(sim.sites["earth"].stock["food"].amount,100)
        self.assertEqual(sim.budget,s.configuration.construction_budget)

    def test_overlapping_blocks_do_not_reopen_early(self):
        s=world(30)
        s=replace(s,events=(Event("a",0,"route_unavailable","out",1,recovery_time=5),
                            Event("b",1,"pirate_blockade","out",1,recovery_time=15)))
        sim=Simulator(s)
        sim.run()
        self.assertEqual([x[0] for x in sim.audit if x[1]=="departure"],[15])

    def test_multileg_travel_and_partial_distance_at_horizon(self):
        s=world(15)
        c=replace(s.locations[1],id="third")
        edges=(replace(s.routes[0],reverse_id=None),replace(s.routes[0],id="next",origin="colony",destination="third",reverse_id=None))
        s=replace(s,locations=(*s.locations,c),routes=edges,
                  missions=(replace(s.missions[0],destination="third"),))
        def multi(o):
            return assigned(o,path=("out","next"),arrival=20) if o.time==0 else idle(o)
        sim=Simulator(s)
        sim.run(multi)
        self.assertEqual(sim.distance,22.5)
        self.assertEqual(sim.fuel_burned,50)
        self.assertEqual(sim.status["supply"],"in_progress")
        self.assertEqual(sim.ships["ship"].cargo["food"],50)

    def test_future_reserved_stock_can_be_invalidated_by_consumption(self):
        s=world(30)
        a=s.locations[0]
        a=replace(a,resources={**a.resources,"food":replace(a.resources["food"],consumption=Rate(1))})
        # Initial forecast sufficient; event increases consumption before departure.
        s=replace(s,locations=(a,s.locations[1]),events=(Event("growth",5,"population_increase","earth",1,population_delta=1000),))
        def scheduled(o):
            return assigned(o,departure=10) if o.time==0 else idle(o)
        sim=Simulator(s)
        sim.run(scheduled)
        self.assertFalse(any(x[1]=="departure" for x in sim.audit))
        self.assertEqual(sim.reservations.entries,[])

    def test_stale_plan_and_cancellation_release_promises(self):
        sim=Simulator(world())
        # Populate the public initial mission set exactly as the release event does.
        sim._handle("release","supply")
        o=sim.observation()
        with self.assertRaises(ValidationError):
            sim.submit(Proposal(replace(assigned(o).plan,world_version=o.version+1)))
        sim.submit(assigned(o,departure=5))
        self.assertTrue(sim.reservations.entries)
        self.assertEqual(sim.observation().locations[0].resources["food"].stock,50)
        sim.cancel("supply")
        self.assertEqual(sim.reservations.entries,[])
        self.assertEqual(sim.observation().locations[0].resources["food"].stock,100)
        self.assertEqual(sim.sites["earth"].stock["food"].amount,100)

    def test_block_does_not_teleport_ship_already_in_transit(self):
        s=world(20)
        s=replace(s,events=(Event("block",5,"route_unavailable","out",1),))
        sim=Simulator(s)
        sim.run()
        self.assertEqual(sim.status["supply"],"completed")
        self.assertFalse(sim.routes["out"].available)

    def test_cancelled_private_arrival_does_not_leak_timing(self):
        # Different draws would arrive at 5 vs 15. Destruction at t=2 makes both
        # arrival events stale: neither may become a planner wake-up.
        s=world(20)
        outcomes=(TravelOutcome(Rate(1,2),Rate(1,2)),TravelOutcome(Rate(3,2),Rate(1,2)))
        s=replace(s,routes=tuple(replace(e,travel_distribution=outcomes) for e in s.routes),
                  events=(Event("destroy",2,"spacecraft_destroyed","ship",1),))
        calls=[]
        for seed in (0,1):
            times=[]
            baseline=BaselinePlanner()
            def spy(o):
                times.append(o.time)
                return baseline(o)
            Simulator(s,outcome_seed=seed).run(spy)
            calls.append(times)
        self.assertEqual(calls[0],calls[1])
        self.assertEqual(calls[0],[0,2])
