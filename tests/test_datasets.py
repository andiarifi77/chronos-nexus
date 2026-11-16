from dataclasses import replace
import itertools
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from chronos_nexus.datasets import (DatasetConfig, PRESETS, generate, load_initial,
                                    read_private_events, routes, locations, missions)
from chronos_nexus.validation import ValidationError


class DatasetTests(unittest.TestCase):
    def config(self, **kwargs):
        return DatasetConfig(8, 30, 10, 4, 24, 16, **kwargs)

    def test_presets_exact_required_counts(self):
        self.assertEqual(PRESETS, {"small": (100, 500, 50), "medium": (1000, 10000, 500),
                                  "large": (10000, 100000, 5000), "extreme": (100000, 1000000, 50000)})
        for name, counts in PRESETS.items():
            c = DatasetConfig.preset(name)
            self.assertEqual((c.planets, c.routes, c.missions), counts)

    def test_repeatable_bytes_and_seed_variation(self):
        with tempfile.TemporaryDirectory() as root:
            paths = [Path(root) / str(i) for i in range(3)]
            manifests = [generate(p, self.config(seed=s)) for p, s in zip(paths, (7, 7, 8))]
            for name in ("initial.json", "events.private.jsonl", "manifest.private.json"):
                self.assertEqual((paths[0]/name).read_bytes(), (paths[1]/name).read_bytes())
            self.assertNotEqual(manifests[0]["files"], manifests[2]["files"])

    def test_all_topologies_full_validation_counts_and_events(self):
        for topology in ("connected", "disconnected", "bottleneck"):
            with self.subTest(topology=topology), tempfile.TemporaryDirectory() as root:
                p = Path(root) / "bundle"
                generate(p, self.config(topology=topology, shortages=True, tight_deadlines=True))
                initial = load_initial(p)
                private = tuple(read_private_events(p))
                # Independent cross-record schema check, not just generator assertions.
                full = replace(initial, events=private)
                self.assertEqual((len(full.locations), len(full.routes), len(full.missions)), (8, 30, 10))
                self.assertEqual(len(full.spacecraft), 4)
                self.assertEqual(len(full.infrastructure), 16)
                self.assertEqual(len(full.resources), 7)
                self.assertEqual(len({e.kind for e in private}), 12)
                self.assertEqual(initial.events, ())

    def test_topology_guarantees(self):
        for topology in ("connected", "disconnected", "bottleneck"):
            c = self.config(topology=topology)
            edges = tuple(routes(c))
            crossing = [e for e in edges if (int(e.origin[1:]) < 4) != (int(e.destination[1:]) < 4)]
            if topology == "disconnected": self.assertEqual(crossing, [])
            if topology == "bottleneck":
                self.assertEqual(len(crossing), 2)
                self.assertTrue(all(e.capacity == 1 for e in crossing))
            reached = {"p0"}
            for _ in range(c.planets):
                reached.update(e.destination for e in edges if e.origin in reached)
            self.assertEqual(len(reached), 4 if topology == "disconnected" else 8)
            self.assertTrue(any(e.wormhole for e in edges))

    def test_adversarial_flags_and_stream_independence(self):
        base = self.config(seed=90)
        hard = replace(base, shortages=True, tight_deadlines=True)
        self.assertEqual(tuple(routes(base)), tuple(routes(hard)))
        self.assertTrue(all(m.deadline == 1 for m in missions(hard)))
        loc = tuple(locations(hard))[1]
        self.assertGreater(loc.resources["food"].consumption.fraction, loc.resources["food"].production.fraction)

    def test_public_initial_unaffected_by_private_future(self):
        with tempfile.TemporaryDirectory() as root:
            a, b = Path(root)/"a", Path(root)/"b"
            generate(a, self.config(seed=1))
            generate(b, replace(self.config(seed=1), events=0))
            self.assertEqual(load_initial(a), load_initial(b))
            (a/"events.private.jsonl").write_text("not valid JSON")
            (a/"manifest.private.json").unlink()
            self.assertEqual(load_initial(a), load_initial(b))

    def test_minimum_odd_and_zero_optional_counts(self):
        with tempfile.TemporaryDirectory() as root:
            c = DatasetConfig(5, 7, 0, 1, 0, 0, topology="bottleneck")
            generate(Path(root)/"x", c)
            s = load_initial(Path(root)/"x")
            self.assertEqual((len(s.missions), len(s.events), len(s.infrastructure)), (0, 0, 0))

    def test_invalid_config_and_no_overwrite(self):
        for changes in ({"planets": 3}, {"routes": 1}, {"ships": 0}, {"events": -1},
                        {"seed": True}, {"topology": "wrong"}):
            with self.assertRaises(ValidationError): replace(self.config(), **changes)
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(ValidationError): generate(root, self.config())

    def test_failed_write_leaves_no_partial_bundle(self):
        with tempfile.TemporaryDirectory() as root:
            with patch("chronos_nexus.datasets._array", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    generate(Path(root)/"failed", self.config())
            self.assertEqual(list(Path(root).iterdir()), [])

    def test_cli_small_bundle(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/"small"
            result = subprocess.run([sys.executable, "-m", "chronos_nexus", "generate", str(path),
                                     "--size", "small", "--seed", "42"], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(load_initial(path).route_count, 500)


class OracleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((Path(__file__).resolve().parents[1]/"examples/oracles.json").read_text())

    def test_routing_exhaustive_simple_paths(self):
        d = self.data["routing"]
        costs = {(a,b): cost for a,b,cost in d["edges"]}
        candidates = []
        middle = [v for v in d["nodes"] if v not in (d["origin"], d["destination"])]
        for n in range(len(middle)+1):
            for perm in itertools.permutations(middle, n):
                path = (d["origin"],) + perm + (d["destination"],)
                pairs = list(zip(path,path[1:]))
                if all(p in costs for p in pairs): candidates.append((sum(costs[p] for p in pairs),list(path)))
        self.assertEqual(min(candidates), (d["minimum_cost"], d["path"]))
        self.assertFalse(any(b == d["unreachable"] for a,b in costs))

    def test_flow_exhaustive_integer_flows(self):
        d = self.data["flow"]
        feasible = []
        for values in itertools.product(*(range(e[2]+1) for e in d["edges"])):
            balance = dict.fromkeys(d["supplies"], 0)
            for (a,b,cap,cost), amount in zip(d["edges"],values):
                balance[a] += amount
                balance[b] -= amount
            if balance == d["supplies"]:
                feasible.append((sum(e[3]*q for e,q in zip(d["edges"],values)),list(values)))
        self.assertEqual(min(feasible), (d["minimum_cost"],d["edge_flows"]))

    def test_knapsack_exhaustive_subsets(self):
        d = self.data["infrastructure"]
        feasible = []
        for mask in itertools.product((False,True),repeat=len(d["projects"])):
            selected = [p for p,b in zip(d["projects"],mask) if b]
            if sum(p["cost"] for p in selected) <= d["budget"]:
                feasible.append((sum(p["value"] for p in selected),[p["id"] for p in selected]))
        self.assertEqual(max(feasible), (d["maximum_value"],d["selected"]))

    def test_schedule_exhaustive_orders(self):
        d = self.data["scheduling"]
        feasible = []
        for n in range(len(d["jobs"])+1):
            for jobs in itertools.permutations(d["jobs"],n):
                time, valid = 0, True
                for job in jobs:
                    time += job["duration"]
                    valid &= time <= job["deadline"]
                if valid: feasible.append((sum(j["importance"] for j in jobs),[j["id"] for j in jobs]))
        self.assertEqual(max(feasible), (d["maximum_importance"],d["order"]))

    def test_shortage_arithmetic(self):
        d = self.data["shortage"]
        self.assertEqual(d["stock"]/(d["daily_consumption"]-d["daily_production"]), d["days_until_exhaustion"])
