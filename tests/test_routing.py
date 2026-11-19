"""Independent exhaustive path/walk oracles; no production search used to compute optima."""

from dataclasses import replace
from fractions import Fraction as F
import itertools
import json
from math import ceil, log
from pathlib import Path
import random
import subprocess
import sys
import unittest

from chronos_nexus.graph import DynamicGraph
from chronos_nexus.models import Route, Spacecraft
from chronos_nexus.routing import (RoutingGraph, RouteRequest, RouteProfile, Weights, Scales, SearchLimits)
from chronos_nexus.reservations import Reservation
from chronos_nexus.planning import BaselinePlanner
from chronos_nexus.simulation import Simulator
from chronos_nexus.validation import ValidationError
from tests.test_simulation import world


def edge(id,a,b,distance=1,fuel=1,time=1,**kwargs):
    return Route(id,a,b,distance,time,fuel,kwargs.pop("risk",0),kwargs.pop("capacity",100),
                 kwargs.pop("reliability",1),**kwargs)


def request(origin="a",target="g",fuel=20,deadline=20,profile=None):
    ship=Spacecraft("s",origin,100,100,1,fuel,0,1,1)
    return RouteRequest(origin,target,ship,0,deadline,10,
                        profile=profile or RouteProfile(Weights(1,0,0,0,0),Scales(1,1,1,1,1)))


def exhaustive(nodes, edges, req, reservations=(), walks=False):
    """Enumerate all simple paths, or deadline-bounded walks for time-window cases."""
    answers=[]
    stack=[(req.origin,(),(F(0),)*5,F(1),{req.origin})]
    while stack:
        node,path,vector,probability,visited=stack.pop()
        if node == req.destination:
            weights=req.profile.weights
            scales=req.profile.scales
            cost=sum(v*F(str(getattr(weights,k)))/F(str(getattr(scales,k)))
                     for v,k in zip(vector,("distance","fuel","time","risk","reliability")))
            answers.append((cost,vector,path,probability))
            continue
        for e in edges:
            if e.origin != node or not e.available or e.reliability==0 or e.capacity < max(1,req.cargo_volume): continue
            if not walks and e.destination in visited: continue
            minutes=max(1,ceil(F(e.travel_time)/F(str(req.ship.speed))))
            increment=(F(str(e.distance)),F(e.fuel),F(minutes),F(str(e.risk))*minutes,
                       F.from_float(-log(e.reliability))+F.from_float(-log(req.ship.reliability)))
            new=tuple(a+b for a,b in zip(vector,increment))
            success=probability*F(str(e.reliability))*F(str(req.ship.reliability))
            if new[1] > req.ship.current_fuel or new[2] > req.deadline-req.departure or success < F(str(req.min_reliability)): continue
            # Independent per-minute occupancy oracle; all interval endpoints are integers.
            if any(sum(r.volume for r in reservations if r.edge==e.id and r.start<=t<r.end)+max(1,req.cargo_volume)>e.capacity
                   for t in range(req.departure+int(vector[2]),req.departure+int(new[2]))): continue
            stack.append((e.destination,path+(e.id,),new,success,visited|{e.destination}))
    return answers


def frontier(answers):
    vectors={a[1] for a in answers}
    return {v for v in vectors if not any(u!=v and all(a<=b for a,b in zip(u,v)) for u in vectors)}


class RoutingTests(unittest.TestCase):
    def assert_exact(self,nodes,edges,req,reservations=(),walks=False):
        expected=exhaustive(nodes,edges,req,reservations,walks)
        graph=RoutingGraph(nodes,edges)
        for algorithm in ("dijkstra","astar"):
            result=getattr(graph,algorithm)(req,reservations)
            self.assertTrue(result.complete)
            self.assertEqual(result.best.cost if result.best else None,min((a[0] for a in expected),default=None))
            if result.best:
                self.assertIn((result.best.cost,result.best.vector,result.best.route_ids,result.best.success_probability),expected)
        result=graph.pareto(req,reservations)
        self.assertTrue(result.complete)
        self.assertEqual({s.vector for s in result.solutions},frontier(expected))
        return result

    def test_known_routing_fixture(self):
        fixture=json.loads((Path(__file__).resolve().parents[1]/"examples/oracles.json").read_text())["routing"]
        edges=[edge(str(i),a,b,distance=d) for i,(a,b,d) in enumerate(fixture["edges"])]
        r=self.assert_exact(fixture["nodes"],edges,request(target="c"))
        self.assertEqual(r.best.cost,fixture["minimum_cost"])

    def test_random_tiny_multigraphs_against_exhaustive_paths(self):
        for seed in range(20):
            rng=random.Random(seed)
            nodes=("a","b","c","d","g")
            edges=[edge(str(i),rng.choice(nodes),rng.choice(nodes),rng.randrange(5),rng.randrange(5),
                        rng.randrange(1,5),risk=rng.choice((0,.1,.3)),reliability=rng.choice((.9,.99,1)))
                   for i in range(12)]
            req=request(fuel=7,deadline=10,profile=RouteProfile(Weights(1,2,1,3,2)))
            with self.subTest(seed=seed): self.assert_exact(nodes,edges,req)

    def test_fuel_constraint_requires_multiple_labels_at_node(self):
        edges=[edge("cheap","a","b",1,9),edge("frugal","a","b",3,1),edge("finish","b","g",1,2)]
        r=self.assert_exact(("a","b","g"),edges,request(fuel=10))
        self.assertEqual(r.best.route_ids,("frugal","finish"))

    def test_deadline_constraint_requires_faster_more_expensive_label(self):
        edges=[edge("slow","a","b",1,1,5),edge("fast","a","b",3,1,1),edge("finish","b","g",1,1,2)]
        r=self.assert_exact(("a","b","g"),edges,request(deadline=3))
        self.assertEqual(r.best.route_ids,("fast","finish"))

    def test_reservation_labels_at_different_times_not_merged(self):
        edges=[edge("early","a","b",1,1,1),edge("later","a","b",2,1,3),edge("finish","b","g",1,1,1,capacity=10)]
        reservations=(Reservation("other","finish",0,3,10),)
        r=self.assert_exact(("a","b","g"),edges,request(deadline=5),reservations,walks=True)
        self.assertEqual(r.best.route_ids,("later","finish"))

    def test_cycle_can_delay_arrival_when_waiting_is_not_available(self):
        edges=[edge("ab","a","b",0,0),edge("loop","b","b",0,0),edge("bg","b","g",0,0,capacity=10)]
        r=self.assert_exact(("a","b","g"),edges,request(deadline=4),
                            (Reservation("busy","bg",0,3,10),),walks=True)
        self.assertEqual(r.best.arrival,4)
        self.assertEqual(r.best.route_ids,("ab","loop","loop","bg"))

    def test_zero_cost_cycles_terminate_and_unreachable(self):
        edges=[edge("ab","a","b",0,0),edge("ba","b","a",0,0),edge("bg","b","g",0,0)]
        zero=RouteProfile(Weights(0,0,0,0,0))
        graph=RoutingGraph(("a","b","g","isolated"),edges)
        for method in ("dijkstra","astar","pareto"):
            result=getattr(graph,method)(request(profile=zero))
            self.assertEqual(result.best.cost,0)
            self.assertLess(result.stats.expanded,6)
            self.assertIsNone(getattr(graph,method)(request(target="isolated")).best)

    def test_wormhole_heuristic_cannot_assume_coordinate_distance(self):
        edges=[edge("direct","a","g",100,1,100),edge("wormhole","a","b",0,1,1,wormhole=True),edge("bg","b","g",1,1,1)]
        r=self.assert_exact(("a","b","g"),edges,request(deadline=200))
        self.assertEqual(r.best.route_ids,("wormhole","bg"))
        graph=RoutingGraph(("a","b","g"),edges)
        self.assertEqual(graph.astar(request(),heuristic="zero").best.cost,graph.dijkstra(request()).best.cost)
        with self.assertRaises(ValidationError): graph.astar(request(),heuristic="euclidean")

    def test_availability_volume_capability_and_ship_start_constraints(self):
        edges=[edge("closed","a","g",0,available=False),edge("narrow","a","g",0,capacity=9),
               edge("dead","a","g",0,reliability=0),edge("valid","a","g",3)]
        r=self.assert_exact(("a","g"),edges,request())
        self.assertEqual(r.best.route_ids,("valid",))
        graph=RoutingGraph(("a","g"),edges)
        req=request()
        for bad in (replace(req,cargo_volume=101),replace(req,required_capabilities=("medical",)),
                    replace(req,ship=replace(req.ship,location="g")),
                    replace(req,ship=replace(req.ship,availability_time=1))):
            self.assertIsNone(graph.dijkstra(bad).best)

    def test_empty_ship_still_requires_one_capacity_unit(self):
        graph=RoutingGraph(("a","g"),(edge("ag","a","g",capacity=1),))
        req=replace(request(),cargo_volume=0)
        self.assertIsNone(graph.dijkstra(req,(Reservation("busy","ag",0,1,1),)).best)

    def test_decimal_speed_duration_consistent_with_executor(self):
        req=replace(request(),ship=replace(request().ship,speed=.1),deadline=100)
        r=self.assert_exact(("a","g"),(edge("ag","a","g",time=1),),req)
        self.assertEqual(r.best.arrival,10)

    def test_reliability_hard_bound_and_per_leg_ship_reliability(self):
        edges=[edge("risky","a","g",1,reliability=.8),edge("ab","a","b",1,reliability=.99),edge("bg","b","g",1,reliability=.99)]
        req=replace(request(),min_reliability=.96,ship=replace(request().ship,reliability=.99))
        r=self.assert_exact(("a","b","g"),edges,req)
        self.assertEqual(r.best.success_probability,F(99,100)**4)
        self.assertGreaterEqual(r.best.reliability,.96)
        # Decimal product .9*.9 meets .81 exactly, without rounded log threshold loss.
        req=replace(request(),min_reliability=.81,ship=replace(request().ship,reliability=.9))
        self.assertIsNotNone(RoutingGraph(("a","g"),(edge("ag","a","g",reliability=.9),)).dijkstra(req).best)

    def test_normalization_and_mission_preferences_change_choice(self):
        edges=[edge("short","a","g",1,8,8),edge("fast","a","g",10,1,1)]
        graph=RoutingGraph(("a","g"),edges)
        self.assertEqual(graph.dijkstra(request()).best.route_ids,("short",))
        req=request(profile=RouteProfile(Weights(1,0,1,0,0),Scales(100,1,1,1,1)))
        self.assertEqual(graph.dijkstra(req).best.route_ids,("fast",))
        pareto=graph.pareto(request())
        self.assertEqual(len(pareto.solutions),2)

    def test_risk_and_reliability_are_distinct_preferences(self):
        edges=(edge("low_exposure","a","g",risk=0,reliability=.5),
               edge("reliable","a","g",risk=.5,reliability=1))
        graph=RoutingGraph(("a","g"),edges)
        risk=request(profile=RouteProfile(Weights(0,0,0,1,0)))
        reliable=request(profile=RouteProfile(Weights(0,0,0,0,1)))
        self.assertEqual(graph.dijkstra(risk).best.route_ids,("low_exposure",))
        self.assertEqual(graph.dijkstra(reliable).best.route_ids,("reliable",))
        self.assertEqual(len(graph.pareto(risk).solutions),2)

    def test_same_origin_destination_has_empty_route(self):
        req=request(target="a",deadline=0,fuel=0)
        graph=RoutingGraph(("a",),())
        for method in ("dijkstra","astar","pareto","bounded"):
            r=getattr(graph,method)(req)
            self.assertEqual(r.best.route_ids,())
            self.assertEqual(r.best.reliability,1)

    def test_bounded_reports_loss_and_preserves_feasibility(self):
        edges=[edge("cheap","a","b",1,9),edge("frugal","a","b",3,1),edge("finish","b","g",1,2)]
        graph=RoutingGraph(("a","b","g"),edges)
        exact=graph.pareto(request(fuel=10))
        limited=graph.bounded(request(fuel=10),limits=SearchLimits(labels_per_node=1))
        self.assertIsNotNone(exact.best)
        self.assertIsNone(limited.best)
        self.assertFalse(limited.complete)
        self.assertGreater(limited.stats.truncated,0)
        sufficient=graph.bounded(request(fuel=10),limits=SearchLimits())
        self.assertTrue(sufficient.complete)
        self.assertEqual(sufficient.best.cost,exact.best.cost)

    def test_budget_stops_and_keeps_discovered_incumbent(self):
        graph=RoutingGraph(("a","b","g"),(edge("goal","a","g"),edge("ab","a","b")))
        result=graph.bounded(request(),limits=SearchLimits(max_expansions=1))
        self.assertFalse(result.complete)
        self.assertEqual(result.best.route_ids,("goal",))
        result=graph.bounded(request(),limits=SearchLimits(max_generated=1))
        self.assertEqual(result.stats.generated,1)
        self.assertFalse(result.complete)
        self.assertIsNone(result.best)

    def test_dynamic_graph_snapshot_rebuilt_after_update(self):
        graph=DynamicGraph(("a","g"),(edge("ag","a","g"),))
        old=RoutingGraph.from_dynamic(graph)
        graph.set_available("ag",False)
        self.assertIsNotNone(old.dijkstra(request()).best)
        self.assertIsNone(RoutingGraph.from_dynamic(graph).dijkstra(request()).best)

    def test_invalid_weights_scales_limits_and_reservations(self):
        for factory in (lambda:Weights(-1),lambda:Scales(0),lambda:Weights(time=float("nan")),lambda:SearchLimits(max_expansions=0)):
            with self.assertRaises(ValidationError): factory()
        with self.assertRaises(ValidationError):
            RoutingGraph(("a","g"),(edge("x","a","g"),)).dijkstra(request(),(Reservation("x","x",1,1,1),))

    def test_astar_accounts_for_preprocessing(self):
        edges=[edge("ag","a","g",2)]
        for i in range(8): edges.extend((edge(f"a{i}","a",str(i),1),edge(f"g{i}",str(i),"g",20)))
        graph=RoutingGraph(("a","g",*(str(i) for i in range(8))),edges)
        a,d=graph.astar(request()),graph.dijkstra(request())
        self.assertEqual(a.best.cost,d.best.cost)
        self.assertGreater(a.stats.heuristic_nodes,0)
        self.assertGreater(a.stats.heuristic_edges,0)


class RoutingIntegrationTests(unittest.TestCase):
    def test_baseline_multileg_and_counters(self):
        s=world(30)
        third=replace(s.locations[1],id="third")
        edges=(replace(s.routes[0],reverse_id=None),replace(s.routes[0],id="next",origin="colony",destination="third",reverse_id=None))
        s=replace(s,locations=(*s.locations,third),routes=edges,missions=(replace(s.missions[0],destination="third"),))
        old=Simulator(s).run(BaselinePlanner("direct"))
        self.assertEqual(old.statistics["completed_missions"].value,0)
        for method in ("dijkstra","astar","pareto","bounded"):
            result=Simulator(s).run(BaselinePlanner(method))
            self.assertEqual(result.statistics["completed_missions"].value,1)
            self.assertEqual(result.plan.assignments[0].route_ids,("out","next"))
            self.assertGreater(result.statistics["graph_nodes_explored"].value,0)
            self.assertGreater(result.routing_statistics["queries"],0)

    def test_cli_routing_and_clean_invalid_input(self):
        for args,code in ((["--algorithm","astar"],0),(["--weights","-1","0","0","0","0"],2)):
            result=subprocess.run([sys.executable,"-m","chronos_nexus","route","examples/minimal.json","supply","ship",*args],capture_output=True,text=True)
            self.assertEqual(result.returncode,code,result.stderr)
            if code==0:
                payload=json.loads(result.stdout)
                self.assertTrue(payload["complete"])
                self.assertEqual(payload["solutions"][0]["route_ids"],["out"])
            else: self.assertNotIn("Traceback",result.stderr)

    def test_tentative_reservation_causes_alternate_path(self):
        s=world(30)
        middle=replace(s.locations[1],id="middle")
        e=s.routes[0]
        edges=(replace(e,reverse_id=None,capacity=50),
               replace(e,id="via1",destination="middle",reverse_id=None),
               replace(e,id="via2",origin="middle",reverse_id=None))
        s=replace(s,locations=(*s.locations,middle),routes=edges,route_count=3,
                  spacecraft=(s.spacecraft[0],replace(s.spacecraft[0],id="ship2")),
                  missions=(s.missions[0],replace(s.missions[0],id="m2",priority=0)))
        sim=Simulator(s)
        result=sim.run(BaselinePlanner("astar"))
        self.assertEqual(result.statistics["completed_missions"].value,2)
        paths={a.mission_id:a.route_ids for a in result.plan.assignments}
        self.assertEqual(paths["supply"],("out",))
        self.assertEqual(paths["m2"],("via1","via2"))
        self.assertFalse(sim.rejected_plans)

    def test_mission_specific_profiles(self):
        s=world(30)
        # Slower and shorter versus faster and longer, with separate per-mission weights.
        edges=(replace(s.routes[0],reverse_id=None,distance=1,travel_time=20),
               replace(s.routes[0],id="fast",reverse_id=None,distance=20,travel_time=1))
        s=replace(s,routes=edges)
        for profile,expected in ((RouteProfile(Weights(1,0,0,0,0)),"out"),
                                 (RouteProfile(Weights(0,0,1,0,0)),"fast")):
            result=Simulator(s).run(BaselinePlanner("dijkstra",profiles={"supply":profile}))
            self.assertEqual(result.plan.assignments[0].route_ids,(expected,))
