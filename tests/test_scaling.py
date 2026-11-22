import io
import json
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
import tempfile
import unittest

from chronos_nexus.accounting import Ledger, Site
from chronos_nexus.control import AdaptivePlanner
from chronos_nexus.datasets import DatasetConfig, generate, load_initial, read_private_events
from chronos_nexus.io import loads, to_data
from chronos_nexus.models import Rate
from chronos_nexus.packed_routes import PackedRoutes
from chronos_nexus.simulation import Simulator
from chronos_nexus.stream_input import read_scenario
from chronos_nexus.validation import ValidationError
from tests.test_simulation import world, idle


class ScalingTests(unittest.TestCase):
    def test_chunked_reader_matches_strict_decoder(self):
        obj = to_data(world())
        obj["infrastructure"] = []
        for width in (1, 7, 128, 262144):
            encoded = json.dumps(obj, indent=2)
            self.assertEqual(read_scenario(io.StringIO(encoded), width), loads(encoded))
        for bad in ('{"schema_version":1,"schema_version":1}', '{"routes":[{},]}',
                    json.dumps(obj) + "0", json.dumps(obj).replace('"schema_version": 1', '"schema_version": true')):
            with self.assertRaises(ValidationError):
                read_scenario(io.StringIO(bad), 8)

    def test_compact_routes_preserve_ids_pairing_overrides_and_numerics(self):
        route = world().routes[0]
        table = PackedRoutes()
        for key in ("edge0", "edge1", "edge01", "edge9", "switch"):
            e = replace(route, id=key, reverse_id=None, distance=2**60+1 if key=="switch" else 15)
            table.add(e)
            self.assertEqual(table[key], e)
        changed = replace(table["edge1"], risk=.9, available=False)
        table["edge1"] = changed
        self.assertEqual(table["edge1"], changed)
        self.assertEqual([e.id for e in table.outgoing(route.origin)],list(table))
        with self.assertRaises(ValidationError): table.add(changed)

    def test_fast_route_wire_contract_matches_fallback_at_boundaries(self):
        raw = to_data(world())
        raw["routes"][0].update(id="r0",reverse_id=None)
        raw["routes"][1].update(id="r1",reverse_id=None)
        raw["events"] = []
        raw["missions"] = []
        for size in (17,262144):
            encoded=json.dumps(raw,separators=(",",":"))
            compact=read_scenario(io.StringIO(encoded),size,compact=True)
            self.assertEqual(tuple(compact.routes.values()),loads(encoded).routes)
            for broken in (encoded.replace('"fuel":25', '"fuel":true', 1),
                           encoded.replace('"capacity":'+str(raw["routes"][0]["capacity"])+',"reliability"',
                                           '"capacity":0,"reliability"', 1),
                           encoded.replace('"id":"r1"', '"id":"r0"'),
                           encoded.replace('"reverse_id":null','"reverse_id":"absent"',1),
                           encoded.replace('"origin":"'+raw["routes"][0]["origin"]+'"','"origin":"unknown"',1)):
                self.assertNotEqual(broken,encoded)
                with self.assertRaises(ValidationError):
                    read_scenario(io.StringIO(broken),size,compact=True)

    def test_interleaved_passive_events_have_identical_global_outcomes(self):
        # The empty policy isolates execution/accounting from search decisions.
        class RegionalIdle(AdaptivePlanner):
            def __call__(self, o):
                self.views.append(tuple(v.id for v in o.locations))
                return idle(o)
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"world"
            generate(path,DatasetConfig(64,128,20,8,24,8,seed=66,event_seed=55,shortages=True))
            s=load_initial(path)
            s=replace(s,configuration=replace(s.configuration,horizon=190))
            events=tuple(read_private_events(path))
            reference=Simulator(s,private_events=events)
            expected=reference.run(idle)
            planner=RegionalIdle(allocation=False)
            planner.views=[]
            sim=Simulator(s,private_events=events)
            actual=sim.run(planner,checkpoint=lambda w,p:w.assert_conservation() if w.time in (20,90) else None)
            self.assertEqual(actual.civilization_score,expected.civilization_score)
            self.assertEqual(sim.ledger.rows,reference.ledger.rows)
            self.assertEqual(sim.sites,reference.sites)
            self.assertEqual(sim.status,reference.status)
            self.assertEqual(sim.events_handled,len(events))
            self.assertTrue(all(len(v)<=7 for v in planner.views))

    def test_fractional_mortality_envelope_and_capacity(self):
        loc=world().locations[0]
        base=next(iter(loc.resources.values()))
        loc=replace(loc,population=144,resources={
            "food":replace(base,stock=4,capacity=8,production=Rate(0),consumption=Rate(2)),
            "water":replace(base,stock=0,capacity=5,production=Rate(2),consumption=Rate(4)),
            "energy":replace(base,stock=4,capacity=5,production=Rate(3),consumption=Rate(1))})
        site=Site.create(loc)
        ledger=Ledger(loc.resources)
        ledger.integrate(site,4,{"food","water"},Fraction(1))
        self.assertEqual(site.death_remainder,Fraction(3,10))
        self.assertEqual(ledger.rows["shortage"]["water"],8)
        self.assertEqual(ledger.rows["shortage"]["food"],4)
        self.assertEqual(ledger.rows["waste"]["energy"],7)
