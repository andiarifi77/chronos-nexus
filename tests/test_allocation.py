from dataclasses import replace
from fractions import Fraction as F
import itertools
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

from chronos_nexus.allocation import AllocationPolicy, allocate, capacity_envelope
from chronos_nexus.flow import FlowEdge, minimum_cost_flow
from chronos_nexus.io import dumps, loads
from chronos_nexus.models import Event, Infrastructure, Mission, Rate
from chronos_nexus.output import Assignment, Plan, Result
from chronos_nexus.planning import BaselinePlanner, Proposal
from chronos_nexus.prediction import DeliveryPromise, Projection, predict
from chronos_nexus.reservations import Reservation
from chronos_nexus.simulation import Simulator
from chronos_nexus.validation import ValidationError
from tests.test_simulation import world


def famine(horizon=30, *, supply=100, stock=20, consumption=1):
    s = world(horizon)
    a, b = s.locations
    a = replace(a, resources={**a.resources, "food": replace(a.resources["food"], stock=supply)})
    b = replace(b, resources={**b.resources, "food": replace(b.resources["food"], stock=stock,
                                                            consumption=Rate(consumption))})
    return replace(s, locations=(a, b), missions=())


def row(location, resource="food", *, supply=0, demand=0, waste=0, space=1000):
    return Projection(location, resource, 30, F(20) if demand else None, F(demand), F(waste),
                      F(0), supply, demand, True, space)


class FlowTests(unittest.TestCase):
    def test_professor_fixture(self):
        data = json.loads((Path(__file__).resolve().parents[1] / "examples/oracles.json").read_text())["flow"]
        ids = {v: i for i, v in enumerate(data["supplies"])}
        edges = [FlowEdge(ids[a], ids[b], cap, cost) for a, b, cap, cost in data["edges"]]
        answer = minimum_cost_flow(3, edges, ids["a"], ids["c"], 4)
        self.assertEqual((answer.sent, answer.cost, list(answer.flows)), (4, 14, data["edge_flows"]))

    def test_reverse_arcs_reassign_an_earlier_choice(self):
        edges = [FlowEdge(*x) for x in [(0,1,1,0), (0,2,1,0), (1,3,1,1), (1,4,1,2),
                                       (2,3,1,2), (2,4,1,100), (3,5,1,0), (4,5,1,0)]]
        answer = minimum_cost_flow(6, edges, 0, 5, 2)
        self.assertEqual((answer.sent, answer.cost), (2, 4))
        self.assertEqual(answer.flows[2:6], (0, 1, 1, 0))

    def test_random_small_networks_against_exhaustive_integer_flows(self):
        rng = random.Random(601)
        for _ in range(40):
            edges = tuple(FlowEdge(rng.randrange(4), rng.randrange(4), rng.randrange(3), F(rng.randrange(7), 3))
                          for _ in range(7))
            amount = rng.randrange(4)
            best = (0, F(0))
            for values in itertools.product(*(range(e.capacity + 1) for e in edges)):
                balance = [0] * 4
                for e, q in zip(edges, values):
                    balance[e.origin] += q
                    balance[e.destination] -= q
                sent = balance[0]
                if 0 <= sent <= amount and balance == [sent, 0, 0, -sent]:
                    best = min(best, (-sent, sum(e.cost * q for e, q in zip(edges, values))))
            answer = minimum_cost_flow(4, edges, 0, 3, amount)
            self.assertEqual((-answer.sent, answer.cost), best)
            balance = [0] * 4
            for e, q in zip(edges, answer.flows):
                self.assertTrue(0 <= q <= e.capacity)
                balance[e.origin] += q
                balance[e.destination] -= q
            self.assertEqual(balance, [answer.sent, 0, 0, -answer.sent])

    def test_disconnected_zero_and_insufficient_capacity(self):
        self.assertEqual(minimum_cost_flow(2, (), 0, 1, 3).sent, 0)
        result = minimum_cost_flow(2, (FlowEdge(0,1,2,0),), 0, 1, 10)
        self.assertEqual((result.sent, result.cost), (2, 0))
        self.assertEqual(minimum_cost_flow(2, (), 0, 1, 0).augmentations, 0)

    def test_invalid_networks_rejected(self):
        for edge in (FlowEdge(0,2,1,0), FlowEdge(0,1,-1,0), FlowEdge(0,1,1,-1),
                     FlowEdge(0,1,True,0), FlowEdge(0,1,1,float("nan"))):
            with self.assertRaises(ValidationError):
                minimum_cost_flow(2, [edge], 0, 1, 1)


class PredictionTests(unittest.TestCase):
    def test_professors_25_day_example_and_bounded_horizon(self):
        s = famine(40 * 1440, stock=0)
        a = s.locations[0]
        a = replace(a, resources={**a.resources, "food": replace(a.resources["food"], stock=10000,
                                                               capacity=20000, production=Rate(300,1440),
                                                               consumption=Rate(700,1440))})
        o = Simulator(replace(s, locations=(a,s.locations[1]))).observation()
        p = next(p for p in predict(o, 30*1440) if (p.location,p.resource) == (a.id,"food"))
        self.assertEqual(p.exhaustion, 25*1440)
        self.assertEqual(p.unmet, 2000)
        self.assertEqual(p.demand, 2000)
        bounded = next(p for p in predict(o, 7*1440) if (p.location,p.resource) == (a.id,"food"))
        self.assertIsNone(bounded.exhaustion)
        self.assertEqual(bounded.demand, 0)

    def test_fractional_stock_and_round_down_prediction(self):
        sim = Simulator(famine(stock=1, consumption=3))
        sim.sites["colony"].stock["food"].amount = F(3,2)
        p = next(p for p in predict(sim.observation(), 1) if (p.location,p.resource) == ("colony","food"))
        self.assertEqual(p.exhaustion, F(1,2))
        self.assertEqual(p.unmet, F(3,2))
        self.assertEqual(p.shortage(0).time, 0)

    def test_confirmed_delivery_and_pending_withdrawal_count_once(self):
        sim = Simulator(famine(stock=10))
        m = Mission("promised", "earth", "colony", "food", 20, 30, 1, 1)
        sim.missions[m.id], sim.status[m.id] = m, "pending"
        sim.submit(Proposal(Plan(0,0,(Assignment(m.id,"ship",5,15,("out",),"food",20),))))
        o = sim.observation()
        self.assertEqual(o.locations[0].resources["food"].stock, 80)
        predictions = {(p.location,p.resource):p for p in predict(o, 30, reserve_minutes=0)}
        self.assertEqual(predictions["earth","food"].ending_stock, 80)
        self.assertEqual(predictions["colony","food"].unmet, 5)
        self.assertEqual(predictions["colony","food"].ending_stock, 5)
        self.assertEqual(predictions["colony","food"].demand, 0)  # do not duplicate 20 promised units

    def test_unassigned_and_unknown_eta_promises_suppress_duplicates_only(self):
        o = Simulator(famine(stock=10)).observation()
        m = Mission("existing", "earth", "colony", "food", 20, 30, 1, 1)
        for observation in (replace(o, missions=(m,)),
                            replace(o, delivery_promises=(DeliveryPromise(m.id,m.origin,m.destination,"food",20,0,None,True),))):
            p = next(p for p in predict(observation, 30) if (p.location,p.resource) == ("colony","food"))
            self.assertEqual((p.unmet,p.demand,p.exhaustion), (20,0,10))

    def test_reserve_and_unassigned_export_protection(self):
        s = famine()
        a = s.locations[0]
        a = replace(a, resources={**a.resources,"food":replace(a.resources["food"],consumption=Rate(1))})
        o = Simulator(replace(s, locations=(a,s.locations[1]))).observation()
        m = Mission("pending", "earth", "colony", "food", 20, 30, 1, 1)
        o = replace(o, missions=(m,))
        p = next(p for p in predict(o, 30, reserve_minutes=10) if (p.location,p.resource) == ("earth","food"))
        self.assertEqual(p.surplus, 40)  # 100 - 30 consumption - 10 buffer - 20 pending

    def test_unavailable_resource_and_storage_overflow(self):
        s = famine()
        a = s.locations[0]
        a = replace(a, resources={**a.resources,"food":replace(a.resources["food"], stock=99,capacity=100,
                                                              production=Rate(2),consumption=Rate(1),available=False)})
        p = next(p for p in predict(Simulator(replace(s,locations=(a,s.locations[1]))).observation(), 10)
                 if (p.location,p.resource) == ("earth","food"))
        self.assertEqual((p.unmet,p.waste,p.surplus,p.receiving_capacity), (10,19,0,0))

    def test_future_delivery_cannot_create_present_exportable_stock(self):
        o = Simulator(famine(supply=0,stock=100)).observation()
        p = DeliveryPromise("incoming","colony","earth","food",50,0,10,True)
        o = replace(o, delivery_promises=(p,))
        forecast = next(p for p in predict(o, 30, reserve_minutes=0) if (p.location,p.resource) == ("earth","food"))
        self.assertEqual((forecast.surplus,forecast.ending_stock), (0,50))

    def test_same_time_arrival_at_exhaustion_and_delivery_overflow(self):
        o = Simulator(famine(stock=10)).observation()
        promise = DeliveryPromise("p","earth","colony","food",20,0,10,True)
        p = next(p for p in predict(replace(o,delivery_promises=(promise,)),30)
                 if (p.location,p.resource) == ("colony","food"))
        self.assertEqual((p.exhaustion,p.unmet,p.ending_stock),(10,0,0))
        b = o.locations[1]
        b = replace(b,resources={**b.resources,"food":replace(b.resources["food"],capacity=10)})
        p = next(p for p in predict(replace(o,locations=(o.locations[0],b),delivery_promises=(promise,)),30)
                 if (p.location,p.resource) == ("colony","food"))
        self.assertEqual((p.waste,p.unmet,p.receiving_capacity),(10,10,0))

    def test_zero_net_rate_is_not_a_shortage(self):
        s = famine(stock=0)
        b = s.locations[1]
        b = replace(b,resources={**b.resources,"food":replace(b.resources["food"],production=Rate(1))})
        p = next(p for p in predict(Simulator(replace(s,locations=(s.locations[0],b))).observation(),30)
                 if (p.location,p.resource) == ("colony","food"))
        self.assertEqual((p.exhaustion,p.unmet,p.demand),(None,0,0))


class AllocationTests(unittest.TestCase):
    def observation(self, capacity=100):
        s = famine()
        return Simulator(replace(s, routes=tuple(replace(e, capacity=capacity, distance=0, fuel=0,
                                                        travel_time=1,risk=0) for e in s.routes))).observation()

    def test_insufficient_supply_and_demand_conservation(self):
        o = self.observation()
        result = allocate(o, (row("earth",supply=4),row("colony",demand=7)))
        self.assertEqual(sum(x.amount for x in result.shipments),4)
        self.assertEqual(result.relaxed["colony","food"],4)
        self.assertEqual(result.objective, 4 + 3000)

    def test_penalty_can_prefer_unmet_and_waste_can_favor_transport(self):
        o = self.observation()
        projections = (row("earth",supply=1,waste=1),row("colony",demand=1))
        no_waste = allocate(o, projections, AllocationPolicy(shortage_penalty=0,waste_penalty=0))
        waste = allocate(o, projections, AllocationPolicy(shortage_penalty=0,waste_penalty=10))
        self.assertEqual(no_waste.relaxed["colony","food"],0)
        self.assertEqual((waste.relaxed["colony","food"],waste.objective),(1,1))

    def test_receiving_storage_limits_relaxed_delivery(self):
        result = allocate(self.observation(), (row("earth",supply=20),row("colony",demand=20,space=3)))
        self.assertEqual(result.relaxed["colony","food"],3)
        self.assertEqual(result.objective,3+17000)

    def test_resources_share_volume_with_different_unit_sizes(self):
        o = self.observation(capacity=15)
        o = replace(o, resources=tuple(replace(r,cargo_volume=2) if r.id=="fuel" else r for r in o.resources))
        result = allocate(o, (row("earth",supply=20),row("colony",demand=10),
                              row("earth","fuel",supply=20),row("colony","fuel",demand=10)))
        self.assertEqual(result.relaxed,{("colony","food"):10,("colony","fuel"):2})
        self.assertEqual(result.residual_volume["out"],1)

    def test_peak_reservations_are_shared_and_half_open(self):
        o = replace(self.observation(capacity=10), route_reservations=(
            Reservation("a","out",0,10,4),Reservation("b","out",10,20,6)),
            edge_occupancy=(("out",7),))
        self.assertEqual(capacity_envelope(o,30)["out"],3)
        result = allocate(o,(row("earth",supply=20),row("colony",demand=10)))
        self.assertEqual(result.relaxed["colony","food"],3)

    def test_candidate_reduction_does_not_claim_infeasibility(self):
        result = allocate(self.observation(),(row("earth",supply=20),row("colony",demand=10)),
                          AllocationPolicy(max_nodes=1))
        self.assertTrue(result.reduced)
        self.assertEqual(result.relaxed["colony","food"],0)

    def test_parallel_routes_risk_cost_and_integer_flow(self):
        o = self.observation()
        cheap = replace(o.routes[0],id="cheap",capacity=2,reverse_id=None)
        risky = replace(cheap,id="risky",capacity=3,risk=1)
        o = replace(o,routes=(cheap,risky))
        result = allocate(o,(row("earth",supply=5),row("colony",demand=4)))
        self.assertEqual({s.route_ids:s.amount for s in result.shipments}, {("cheap",):2,("risky",):2})
        self.assertEqual(result.objective,24)

    def test_multihop_shared_bottleneck_and_no_commodity_conversion(self):
        o = self.observation()
        edge = o.routes[0]
        routes = (replace(edge,id="a-x",destination="x",capacity=3,reverse_id=None),
                  replace(edge,id="x-b",origin="x",capacity=2,reverse_id=None))
        x = replace(o.locations[0],id="x")
        o = replace(o,routes=routes,locations=(*o.locations,x))
        result = allocate(o,(row("earth",supply=4),row("colony",demand=3),
                              row("earth","fuel",supply=10),row("colony","fuel",demand=3)))
        self.assertEqual(result.shipments[0].route_ids,("a-x","x-b"))
        self.assertEqual(result.relaxed["colony","food"],2)
        self.assertEqual(result.relaxed["colony","fuel"],0)
        self.assertEqual(result.residual_volume["x-b"],0)

    def test_transportation_subproblem_against_exhaustive_assignments(self):
        o = self.observation()
        rng = random.Random(602)
        for _ in range(12):
            supplies = [rng.randrange(1,4),rng.randrange(1,4)]
            demands = [rng.randrange(1,4),rng.randrange(1,4)]
            costs = [rng.randrange(1,8) for _ in range(4)]
            wastes = [rng.randrange(s+1) for s in supplies]
            sites = tuple(replace(o.locations[0],id=v) for v in ("a","b","x","y"))
            routes = tuple(replace(o.routes[0],id=str(i),origin=a,destination=b,
                                   travel_time=costs[i],capacity=2,reverse_id=None)
                           for i,(a,b) in enumerate(itertools.product(("a","b"),("x","y"))))
            obs = replace(o,locations=sites,routes=routes)
            rows = (row("a",supply=supplies[0],waste=wastes[0]),row("b",supply=supplies[1],waste=wastes[1]),
                    row("x",demand=demands[0]),row("y",demand=demands[1]))
            best = None
            for values in itertools.product(range(3),repeat=4):
                out = [values[0]+values[1],values[2]+values[3]]
                incoming = [values[0]+values[2],values[1]+values[3]]
                if any(q>s for q,s in zip(out,supplies)) or any(q>d for q,d in zip(incoming,demands)):
                    continue
                cost = sum(c*q for c,q in zip(costs,values)) + 5*sum(d-q for d,q in zip(demands,incoming))
                cost += 2*sum(max(0,w-q) for w,q in zip(wastes,out))
                best = cost if best is None else min(best,cost)
            result = allocate(obs,rows,AllocationPolicy(shortage_penalty=5,waste_penalty=2))
            self.assertEqual(result.objective,best)


class AllocationIntegrationTests(unittest.TestCase):
    def planner(self, **kwargs):
        return BaselinePlanner(allocation=True,allocation_policy=AllocationPolicy(reserve_minutes=0,**kwargs))

    def test_proactive_delivery_prevents_shortage_and_conserves(self):
        sim = Simulator(famine())
        result = sim.run(self.planner())
        self.assertEqual(len(result.plan.transport_requests),1)
        self.assertEqual(result.plan.transport_requests[0].cargo_amount,10)
        self.assertEqual(result.accounting["shortage"]["food"],0)
        self.assertEqual(result.accounting["delivered"]["food"],10)
        self.assertEqual(result.score_components["mission_success"],1)
        self.assertEqual(result.plan.allocation_demands[0].unmet,0)
        self.assertEqual(result.plan.predicted_shortages[0].time,20)
        self.assertFalse(sim.rejected_plans)
        self.assertEqual(loads(dumps(result),Result),result)
        sim.assert_conservation()

    def test_existing_mission_is_not_duplicated(self):
        s = famine()
        m = Mission("existing","earth","colony","food",10,30,1,1)
        sim = Simulator(replace(s,missions=(m,)))
        result = sim.run(self.planner())
        self.assertEqual(result.plan.transport_requests,())
        self.assertEqual(result.statistics["completed_missions"].value,1)

    def test_unschedulable_requests_report_unmet_and_are_not_duplicated(self):
        s = famine()
        # Full tank is too small for the route; baseline cannot fix it by refueling.
        s = replace(s, spacecraft=(replace(s.spacecraft[0],fuel_capacity=1,current_fuel=1),),
                    events=(Event("wake",5,"population_increase","colony",0,population_delta=0),))
        sim = Simulator(s)
        result = sim.run(self.planner())
        self.assertEqual([m.release_time for m in result.plan.transport_requests],[0,20])
        first = result.plan.allocation_demands[0]
        self.assertEqual((first.demand,first.relaxed,first.requested,first.scheduled,first.unmet),(10,10,10,0,10))
        later = next(d for d in result.plan.allocation_demands if d.generated_at == 5)
        self.assertEqual((later.demand,later.covered_by_promises,later.requested,later.unmet),(10,10,0,10))
        self.assertEqual(result.score_components["mission_failure"],0)

    def test_no_spacecraft_leaves_flow_unscheduled(self):
        sim = Simulator(replace(famine(),spacecraft=()))
        result = sim.run(self.planner())
        self.assertEqual(result.plan.transport_requests,())
        first = result.plan.allocation_demands[0]
        self.assertEqual((first.relaxed,first.requested,first.unmet),(10,0,10))

    def test_reserves_block_export_and_storage_blocks_overdelivery(self):
        s = famine(stock=0)
        a = s.locations[0]
        a = replace(a,resources={**a.resources,"food":replace(a.resources["food"],stock=50,consumption=Rate(1))})
        sim = Simulator(replace(s,locations=(a,s.locations[1])))
        result = sim.run(BaselinePlanner(allocation=True,allocation_policy=AllocationPolicy(reserve_minutes=20)))
        self.assertEqual(result.plan.transport_requests,())
        self.assertEqual(sim.sites["earth"].stock["food"].amount,20)
        s = famine(stock=0)
        b = s.locations[1]
        b = replace(b,resources={**b.resources,"food":replace(b.resources["food"],capacity=3)})
        result = Simulator(replace(s,locations=(s.locations[0],b))).run(self.planner())
        self.assertEqual(result.plan.transport_requests[0].cargo_amount,3)
        self.assertEqual(result.accounting["waste"]["food"],0)

    def test_quiet_world_gets_public_forecast_wakeups(self):
        s = famine(horizon=60,stock=45)
        sim = Simulator(s)
        result = sim.run(self.planner(horizon=30))
        self.assertEqual(result.plan.transport_requests[0].release_time,30)
        self.assertEqual(result.plan.transport_requests[0].cargo_amount,15)
        self.assertEqual(result.accounting["shortage"]["food"],0)

    def test_private_futures_do_not_change_initial_decision(self):
        s = famine()
        other = replace(s,events=(Event("future",15,"production_decrease","earth",1,resource="food"),))
        self.assertEqual(self.planner()(Simulator(s,outcome_seed=0).observation()),
                         self.planner()(Simulator(other,outcome_seed=42).observation()))

    def test_two_resources_use_shared_physical_capacity(self):
        s = famine()
        b = s.locations[1]
        b = replace(b,resources={**b.resources,"fuel":replace(b.resources["fuel"],stock=20,consumption=Rate(1))})
        s = replace(s,locations=(s.locations[0],b),
                    spacecraft=(*s.spacecraft,replace(s.spacecraft[0],id="second")),
                    resources=tuple(replace(r,cargo_volume=2) if r.id=="fuel" else r for r in s.resources),
                    routes=tuple(replace(e,capacity=15) for e in s.routes))
        sim = Simulator(s)
        result = sim.run(self.planner())
        first = [r for r in result.plan.allocation_demands if r.generated_at == 0]
        self.assertEqual({r.resource:r.scheduled for r in first},{"food":10,"fuel":2})
        self.assertTrue(all(e[-1] <= 15 for e in sim.audit if e[1]=="entry"))
        self.assertFalse(sim.rejected_plans)
        sim.assert_conservation()

    def test_old_generated_request_rechecks_reserve(self):
        s = famine(stock=0)
        a = s.locations[0]
        a = replace(a,resources={**a.resources,"food":replace(a.resources["food"],stock=50,consumption=Rate(1))})
        sim = Simulator(replace(s,locations=(a,s.locations[1])))
        m = Mission("old","earth","colony","food",25,30,2,1)
        sim.missions[m.id],sim.status[m.id] = m,"pending"
        sim.generated_missions.add(m.id)
        proposal = self.planner()(sim.observation())
        self.assertNotIn("old",{a.mission_id for a in proposal.plan.assignments})

    def test_old_generated_request_rechecks_destination_need(self):
        sim = Simulator(famine(stock=100))
        m = Mission("old","earth","colony","food",10,30,2,1)
        sim.missions[m.id],sim.status[m.id] = m,"pending"
        sim.generated_missions.add(m.id)
        proposal = self.planner()(sim.observation())
        self.assertEqual(proposal.plan.assignments,())

    def test_old_request_reserves_survive_same_call_construction(self):
        s = famine(stock=0)
        a = s.locations[0]
        a = replace(a,resources={**a.resources,"food":replace(a.resources["food"],consumption=Rate(1))})
        facility = Infrastructure("farm","earth","farm",1,10,{}, {},0,1,materials={"food":50})
        sim = Simulator(replace(s,locations=(a,s.locations[1]),infrastructure=(facility,)))
        m = Mission("old","earth","colony","food",30,30,2,1)
        sim.missions[m.id],sim.status[m.id] = m,"pending"
        sim.generated_missions.add(m.id)
        proposal = BaselinePlanner(allocation=True,allocation_policy=AllocationPolicy(reserve_minutes=20))(sim.observation())
        self.assertEqual(len(proposal.plan.construction),1)
        self.assertEqual(proposal.plan.assignments,())
        sim.submit(proposal)
        self.assertEqual(sim.sites["earth"].stock["food"].amount,50)

    def test_disabled_ship_has_no_invented_confirmed_eta(self):
        s = famine()
        s = replace(s,events=(Event("pause",5,"mechanical_failure","ship",1,recovery_time=25),))
        seen = []
        planner = self.planner()
        def spy(o):
            seen.append(o)
            return planner(o)
        sim = Simulator(s)
        sim.run(spy)
        paused = next(o for o in seen if o.time == 5)
        self.assertIsNone(paused.delivery_promises[0].arrival)
        self.assertEqual(len(sim.generated_missions),1)
        sim.assert_conservation()

    def test_generated_request_validation_is_atomic(self):
        sim = Simulator(famine())
        m = Mission("bad","earth","colony","food",10,30,1,1)
        a = Assignment("bad","ship",0,10,("out",),"food",11)
        with self.assertRaises(ValidationError):
            sim.submit(Proposal(Plan(0,0,(a,),transport_requests=(m,))))
        self.assertEqual(sim.generated_missions,set())
        self.assertEqual(sim.missions,{})
        self.assertEqual(sim.sites["earth"].stock["food"].amount,100)

    def test_cli_allocation_and_bad_horizon(self):
        with tempfile.TemporaryDirectory() as directory:
            source, target = Path(directory)/"input.json", Path(directory)/"result.json"
            source.write_text(dumps(famine()))
            run = subprocess.run([sys.executable,"-m","chronos_nexus","simulate",str(source),str(target),
                                  "--allocation","flow","--reserve-minutes","0","--planning-horizon","30"],
                                 capture_output=True,text=True)
            self.assertEqual(run.returncode,0,run.stderr)
            result = loads(target.read_text(),Result)
            self.assertEqual(len(result.plan.transport_requests),1)
            bad = subprocess.run([sys.executable,"-m","chronos_nexus","simulate",str(source),str(target),
                                  "--planning-horizon","0"],capture_output=True,text=True)
            self.assertEqual(bad.returncode,2)
            self.assertNotIn("Traceback",bad.stderr)


if __name__ == "__main__":
    unittest.main()
