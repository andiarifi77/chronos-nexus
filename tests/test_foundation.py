import copy
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import unittest

from chronos_nexus.graph import DynamicGraph
from chronos_nexus.io import dumps, load, loads, to_data
from chronos_nexus.models import Event, Fleet, Infrastructure, Rate, Route, TravelOutcome
from chronos_nexus.output import METRIC_NAMES, Metric, Plan, Result
from chronos_nexus.validation import ValidationError

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "minimal.json"


class SchemaTests(unittest.TestCase):
    def setUp(self):
        self.scenario = load(EXAMPLE)
        self.raw = to_data(self.scenario)

    def reject(self, mutate):
        mutate(self.raw)
        with self.assertRaises(ValidationError):
            loads(json.dumps(self.raw))

    def test_roundtrip_exact_rates_and_fields(self):
        self.assertEqual(loads(dumps(self.scenario)), self.scenario)
        self.assertEqual(Rate(1, 3).fraction * 3, 1)

    def test_missing_and_unknown_fields(self):
        self.reject(lambda d: d.update(typo=1))
        del self.raw["typo"]
        self.reject(lambda d: d.pop("locations"))

    def test_reject_bad_numeric_domains(self):
        for value in (True, -1, 1.5, "2"):
            with self.subTest(value=value):
                self.raw = to_data(self.scenario)
                self.reject(lambda d: d["spacecraft"][0].update(current_fuel=value))

    def test_duplicate_json_and_nonfinite(self):
        for text in ('{"x": 1, "x": 2}', '{"x": NaN}', '{"x": Infinity}'):
            with self.assertRaises(ValidationError):
                loads(text)

    def test_version_and_counts(self):
        self.reject(lambda d: d.update(schema_version=2))
        self.raw = to_data(self.scenario)
        self.reject(lambda d: d.update(planet_count=3))

    def test_reference_and_duplicate_id(self):
        self.reject(lambda d: d["routes"][0].update(destination="missing"))
        self.raw = to_data(self.scenario)
        self.reject(lambda d: d["spacecraft"].append(copy.deepcopy(d["spacecraft"][0])))

    def test_capacity_tank_and_volume(self):
        for field, value in (("current_fuel", 101), ("cargo", {"food": 101})):
            self.raw = to_data(self.scenario)
            self.reject(lambda d: d["spacecraft"][0].update({field: value}))
        self.raw = to_data(self.scenario)
        self.reject(lambda d: d["locations"][0]["resources"]["food"].update(stock=1001))

    def test_deadline_and_event_payload(self):
        self.reject(lambda d: d["missions"][0].update(release_time=1000))
        self.raw = to_data(self.scenario)
        self.reject(lambda d: d["events"].append(dict(id="e", time=1,
                    kind="new_colony", target="c", severity=1)))

    def test_probability_distribution(self):
        route = self.scenario.routes[0]
        outcomes = (TravelOutcome(Rate(1, 2), Rate(1, 2)),
                    TravelOutcome(Rate(3, 2), Rate(1, 2)))
        self.assertEqual(replace(route, travel_distribution=outcomes).travel_distribution, outcomes)
        with self.assertRaises(ValidationError):
            replace(route, travel_distribution=outcomes[:1])

    def test_direct_construction_validates(self):
        with self.assertRaises(ValidationError):
            Rate(1, 0)
        with self.assertRaises(ValidationError):
            replace(self.scenario.routes[0], risk=float("nan"))

    def test_fleet_consistency(self):
        with self.assertRaises(ValidationError):
            replace(self.scenario, fleets=(Fleet("f", ("unknown",)),))
        fleet = Fleet("f", ("ship",))
        with self.assertRaises(ValidationError):
            replace(self.scenario, fleets=(fleet, replace(fleet, id="g")))

    def test_all_event_variants_and_future_references(self):
        colony = replace(self.scenario.locations[1], id="new")
        mission = replace(self.scenario.missions[0], id="new_m", release_time=10)
        medicine = replace(mission, id="med", cargo_type="medicine")
        events = (
            Event("1", 10, "wormhole_collapse", "out", 1),
            Event("2", 10, "route_unavailable", "out", 1),
            Event("3", 10, "pirate_blockade", "out", 1),
            Event("4", 10, "spacecraft_destroyed", "ship", 1),
            Event("5", 10, "emergency_medicine", "med", 1, mission=medicine),
            Event("6", 10, "production_decrease", "earth", .6, resource="food"),
            Event("7", 10, "new_colony", "new", 1, colony=colony),
            Event("8", 10, "population_increase", "earth", 1, population_delta=10),
            Event("9", 10, "resource_unavailable", "earth", 1, resource="food", recovery_time=20),
            Event("a", 10, "new_mission", "new_m", 1, mission=mission),
            Event("b", 10, "route_danger_increase", "out", .9),
            Event("c", 10, "mechanical_failure", "ship", 1, recovery_time=20),
        )
        self.assertEqual(len({e.kind for e in events}), 12)
        # Private stream definitions can refer to colonies only after their creation.
        later = replace(events[7], id="after", time=11, target="new")
        valid = replace(self.scenario, events=(events[6], later))
        self.assertEqual(loads(dumps(valid)), valid)
        with self.assertRaises(ValidationError):
            replace(self.scenario, events=(replace(later, time=9), events[6]))

    def test_facility_energy_is_single_canonical_vector(self):
        facility = Infrastructure("farm", "earth", "farm", 10, 5,
                                  {"food": Rate(2)}, {}, 0, 1)
        self.assertEqual(facility.energy_impact, 0)
        replace(self.scenario, infrastructure=(facility,))
        with self.assertRaises(ValidationError):
            replace(self.scenario, infrastructure=(replace(facility, production_delta={"food": Rate(-100)}),))

    def test_graph_record_reconstruction(self):
        graph = DynamicGraph((v.id for v in self.scenario.locations), self.scenario.routes)
        self.assertEqual(tuple(graph.edges()), self.scenario.routes)

    def test_output_roundtrip_and_null_reason(self):
        metrics = {name: Metric(None, "not_measured", "Phase 4 pending") for name in METRIC_NAMES}
        result = Result(1, "planned", Plan(0, 0), None, metrics)
        self.assertEqual(loads(dumps(result), Result), result)
        with self.assertRaises(ValidationError):
            Metric(None, "minutes")
        with self.assertRaises(ValidationError):
            replace(result, statistics={})


class GraphTests(unittest.TestCase):
    def setUp(self):
        self.route = Route("ab", "a", "b", 15, 10, 25, .1, 500, .97)
        self.graph = DynamicGraph(("a", "b", "c"), (self.route,))

    def test_directed_parallel_incoming(self):
        self.graph.add_routes((replace(self.route, id="parallel", wormhole=True),))
        self.assertEqual(list(self.graph.outgoing("a")), ["ab", "parallel"])
        self.assertEqual(list(self.graph.incoming("b")), ["ab", "parallel"])
        self.assertEqual(list(self.graph.outgoing("b")), [])
        self.graph.assert_consistent()

    def test_undirected_pair(self):
        forward = replace(self.route, id="ac", destination="c", reverse_id="ca")
        reverse = replace(forward, id="ca", origin="c", destination="a", reverse_id="ac")
        self.graph.add_routes((forward, reverse))
        self.graph.set_available("ac", False)
        self.assertTrue(self.graph.edge("ca").available)
        self.graph.assert_consistent()

    def test_failed_batch_is_atomic(self):
        version = self.graph.version
        with self.assertRaises(ValidationError):
            self.graph.add_routes((replace(self.route, id="new"), self.route))
        self.assertEqual(self.graph.edge_count, 1)
        self.assertEqual(self.graph.version, version)
        with self.assertRaises(ValidationError):
            self.graph.add_routes((replace(self.route, id="x", reverse_id="missing"),))

    def test_updates_versions_and_atomic_failure(self):
        version = self.graph.version
        self.graph.set_available("ab", False)
        self.assertEqual(self.graph.version, version + 1)
        self.assertEqual(self.graph.edge_version("ab"), 1)
        self.assertEqual(list(self.graph.outgoing("a", available_only=True)), [])
        self.assertEqual(list(self.graph.outgoing("a")), ["ab"])
        self.graph.set_available("ab", False)
        self.assertEqual(self.graph.version, version + 1)
        with self.assertRaises(ValidationError):
            self.graph.update_edge("ab", risk=.5, fuel=-1)
        self.assertEqual(self.graph.edge("ab").risk, .1)
        with self.assertRaises(ValidationError):
            self.graph.update_edge("ab", destination="c")
        self.graph.update_edge("ab", fuel=10, risk=.2)
        self.assertEqual(self.graph.edge("ab").fuel, 10)
        self.graph.assert_consistent()

    def test_uint_overflow_rejected_before_mutation(self):
        with self.assertRaises(ValidationError):
            self.graph.update_edge("ab", fuel=2**64)
        self.assertEqual(self.graph.edge("ab").fuel, 25)


class CLITests(unittest.TestCase):
    def test_validate_and_inspect(self):
        for command in ("validate", "inspect"):
            result = subprocess.run([sys.executable, "-m", "chronos_nexus", command, str(EXAMPLE)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["routes"], 2)

    def test_missing_file_is_clean_error(self):
        result = subprocess.run([sys.executable, "-m", "chronos_nexus", "validate", "missing.json"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
