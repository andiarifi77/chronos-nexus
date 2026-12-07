from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from chronos_nexus.io import load, save
from chronos_nexus.models import Event
from chronos_nexus.output import METRIC_NAMES
from chronos_nexus.replay import record
from chronos_nexus.runner import make_planner
from chronos_nexus.scheduling import GreedyScheduler
from chronos_nexus.simulation import Simulator
from tests.test_simulation import world
from tests.test_replanning import components, planner


class ReplayTests(unittest.TestCase):
    def test_demo_records_forecast_repair_and_the_same_score_as_a_normal_run(self):
        scenario = load(Path(__file__).resolve().parents[1] / "examples" / "orbital.json")
        replay = record(scenario, make_planner({"scheduler": "greedy"}, scenario))
        frames = {frame["time"]: frame for frame in replay["frames"]}
        forecast = next(s for s in frames[0]["sites"] if s["id"] == "Nyx")
        self.assertEqual(forecast["shortages"], [{"resource": "energy", "time": 135}])
        self.assertEqual(forecast["stock"]["energy"]["amount"], 50)
        self.assertEqual(sum(p["amount"] for p in forecast["incoming"] if p["resource"] == "energy"), 85)
        reroute = next(e for e in frames[28]["events"] if e["kind"] == "reroute")
        self.assertEqual(reroute["previous_path"], ["Vega-Terra"])
        self.assertEqual(reroute["path"], ["Vega-Selene", "Selene-Terra"])
        routes = {r["id"]: r for r in frames[28]["routes"]}
        self.assertFalse(routes["Vega-Terra"]["available"])
        self.assertTrue(all(routes[r]["available"] for r in reroute["path"]))
        expected = Simulator(scenario).run(make_planner({"scheduler": "greedy"}, scenario))
        last = frames[scenario.configuration.horizon]["metrics"]
        self.assertEqual(last["score"], expected.civilization_score)
        self.assertEqual(last["completed"], expected.statistics["completed_missions"].value)
        self.assertEqual(last["failed"], expected.statistics["failed_missions"].value)

    def test_unstarted_assignment_stays_released_after_its_deadline(self):
        scenario = components(alternate=False, events=(Event("block", 2, "route_unavailable", "ab", 1),))
        frames = record(scenario, planner())["frames"]
        first = [next(m for m in f["missions"] if m["id"] == "first") for f in frames]
        self.assertEqual(first[0]["path"], ["ab"])
        self.assertEqual(first[-1]["status"], "failed")
        self.assertIsNone(first[-1]["ship"])
        self.assertEqual(first[-1]["path"], [])

    def test_paused_ship_resumes_from_observed_position_and_matches_engine(self):
        scenario = world()
        events = (Event("fault", 5, "mechanical_failure", "ship", 1, recovery_time=9),)
        replay = record(scenario, GreedyScheduler(), private_events=events)
        frames = {frame["time"]: frame for frame in replay["frames"]}
        self.assertEqual(list(frames), sorted(frame["time"] for frame in replay["frames"]))
        self.assertEqual(frames[0]["ships"][0]["state"], "load")
        self.assertEqual(frames[1]["ships"][0]["route"], "out")
        self.assertEqual(frames[5]["ships"][0]["state"], "paused")
        self.assertEqual(frames[1]["missions"][0]["eta"], 11)
        self.assertIsNone(frames[5]["missions"][0]["eta"])
        colony = next(s for s in frames[5]["sites"] if s["id"] == "colony")
        self.assertIsNone(colony["incoming"][0]["arrival"])
        self.assertEqual(frames[9]["ships"][0]["state"], "travel")
        for minute in (5, 9):
            self.assertAlmostEqual(frames[minute]["ships"][0]["progress"], 0.4)
        self.assertEqual(frames[11]["metrics"]["completed"], 0)
        self.assertEqual(frames[15]["ships"][0]["location"], "colony")
        self.assertEqual(frames[15]["metrics"]["completed"], 1)

        expected = Simulator(scenario, private_events=events).run(GreedyScheduler())
        final = frames[scenario.configuration.horizon]["metrics"]
        self.assertAlmostEqual(final["score"], expected.civilization_score, places=3)
        self.assertEqual(final["fuel"], expected.statistics["fuel_consumed"].value)
        self.assertEqual(final["delivered"], sum(expected.statistics["resources_delivered"].value.values()))
        self.assertEqual(final["events"], expected.statistics["dynamic_events_handled"].value)

    def test_mission_is_hidden_until_revealed(self):
        scenario = world()
        mission = replace(scenario.missions[0], id="hidden-request", release_time=16)
        event = Event("dispatch", 16, "new_mission", mission.id, 1, mission=mission)
        replay = record(scenario, GreedyScheduler(), private_events=(event,))
        for frame in replay["frames"]:
            if frame["time"] < 16:
                self.assertNotIn(mission.id, json.dumps(frame))
        revealed = next(frame for frame in replay["frames"] if frame["time"] == 16)
        self.assertIn(mission.id, [m["id"] for m in revealed["missions"]])

    def test_cli_safely_embeds_scenario_ids_in_offline_html(self):
        scenario = world()
        ship_id = "Freighter </script><script>alert(1)</script> & Co."
        ship = replace(scenario.spacecraft[0], id=ship_id)
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "scenario.json"
            output = Path(temp) / "new folder" / "replay.html"
            save(replace(scenario, spacecraft=(ship,)), source)
            run = subprocess.run(
                [sys.executable, "-m", "chronos_nexus", "replay", str(source), str(output)],
                capture_output=True, text=True,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            page = output.read_text(encoding="utf-8")
        self.assertNotIn(ship_id, page)
        for token in ("{{style.css}}", "{{map.js}}", "{{player.js}}", "{{data}}"):
            self.assertNotIn(token, page)
        marker = '<script id="replay-data" type="application/json">'
        self.assertIn(marker, page)
        data = json.loads(page.split(marker, 1)[1].split("</script>", 1)[0])
        self.assertEqual(data["frames"][0]["ships"][0]["id"], ship_id)
        self.assertEqual(data["frames"][-1]["time"], scenario.configuration.horizon)
        stats = data["statistics"]
        self.assertEqual(stats.keys(), METRIC_NAMES)
        self.assertEqual(stats["civilization_score"]["value"], data["frames"][-1]["metrics"]["score"])
        self.assertGreater(stats["execution_seconds"]["value"], 0)
        self.assertIsNone(stats["search_space_reduction_percent"]["value"])
        self.assertIn("paired", stats["search_space_reduction_percent"]["reason"])
