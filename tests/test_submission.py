"""Submission regressions for input contracts and atomic output failure paths."""

import json
from dataclasses import replace
from math import isfinite
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from chronos_nexus.io import loads,load
from chronos_nexus.output import Result
from chronos_nexus.runner import atomic_result,atomic_metadata,execute
from chronos_nexus.runtime import RunGuard,RunLimit,unavailable_result
from chronos_nexus.validation import ValidationError


def sharing_error(code=32):
    error=PermissionError("injected Windows file sharing conflict")
    error.winerror=code
    return error


class SubmissionTests(unittest.TestCase):
    def test_resource_normalization_preserves_extreme_nonzero_weights(self):
        from tests.test_scheduling import tiny,planner,observation
        from chronos_nexus.models import Rate
        from chronos_nexus.simulation import Simulator
        from chronos_nexus.horizon import evaluate
        from chronos_nexus.uncertainty import adjusted_evaluation
        for importance,scale in ((1e308,1),(1e-300,1e300)):
            with self.subTest(importance=importance):
                s=tiny(8,())
                s=replace(s,resources=tuple(replace(r,importance=importance) for r in s.resources),
                    locations=tuple(replace(v,resources={r:replace(i,stock=0,production=Rate(0),consumption=Rate(1))
                        for r,i in v.resources.items()}) for v in s.locations),
                    configuration=replace(s.configuration,mortality_per_day=0,
                        score_scales=replace(s.configuration.score_scales,resource_units={r.id:scale for r in s.resources})))
                o=observation(s); proposal=planner()(o)
                self.assertTrue(isfinite(evaluate(o,proposal).score))
                self.assertTrue(isfinite(adjusted_evaluation(o,proposal).score))
                result=Simulator(s).run(planner())
                self.assertEqual(result.score_components["resource_security"],0)

    def test_large_finite_mission_weights_score_and_forecast_without_overflow(self):
        from tests.test_scheduling import tiny,planner,observation
        from chronos_nexus.simulation import Simulator
        from chronos_nexus.horizon import evaluate
        from chronos_nexus.uncertainty import adjusted_evaluation
        s=tiny(8)
        s=replace(s,missions=tuple(replace(m,priority=1e308,importance=1e308) for m in s.missions))
        o=observation(s); proposal=planner()(o)
        self.assertTrue(isfinite(evaluate(o,proposal).score))
        self.assertTrue(isfinite(adjusted_evaluation(o,proposal).score))
        result=Simulator(s).run(planner())
        self.assertTrue(isfinite(result.civilization_score))
        self.assertEqual(result.score_components["mission_success"],1)

    def test_tiny_positive_weights_do_not_turn_failed_demand_into_empty_cohort(self):
        from tests.test_scheduling import tiny,planner,observation
        from chronos_nexus.simulation import Simulator
        from chronos_nexus.horizon import evaluate
        s=tiny(8)
        s=replace(s,missions=tuple(replace(m,priority=1e-300,importance=1e-300,cargo_amount=1000) for m in s.missions))
        o=observation(s)
        self.assertAlmostEqual(evaluate(o,planner()(o)).score,55)
        result=Simulator(s).run(planner())
        self.assertEqual(result.score_components["mission_success"],0)
        self.assertEqual(result.score_components["mission_failure"],1)

    def test_integer_digit_limit_is_a_validation_error(self):
        limit=sys.get_int_max_str_digits()
        if not limit: self.skipTest("interpreter integer-string limit disabled")
        with self.assertRaisesRegex(ValidationError,"invalid JSON"):
            loads('{"planet_count":'+"1"*(limit+1)+'}')

    def test_original_duplicate_key_error_is_preserved(self):
        with self.assertRaisesRegex(ValidationError,"^duplicate JSON key: x$"):
            loads('{"x":1,"x":2}')

    def test_nonfinite_and_nonpositive_planning_limits_are_not_clamped_away(self):
        for seconds in (float("nan"),float("inf"),-1,0,True):
            with self.subTest(seconds=seconds),self.assertRaisesRegex(ValidationError,"planning seconds"):
                execute(dict(input="not-opened.json",planning_seconds=seconds))

    def test_transient_sharing_errors_publish_a_complete_result(self):
        original=os.replace
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"result.json"
            atomic_result(unavailable_result("old"),path)
            attempts=[]
            def replace(source,target):
                attempts.append(1)
                if len(attempts)<3: raise sharing_error()
                original(source,target)
            with patch("chronos_nexus.runner.os.replace",side_effect=replace),patch("chronos_nexus.runner.sleep") as sleep:
                atomic_result(unavailable_result("new"),path)
            self.assertEqual(len(attempts),3)
            self.assertEqual(sleep.call_count,2)
            self.assertIn("new",load(path,Result).diagnostics[0])
            self.assertFalse(path.with_suffix(".json.tmp").exists())

    def test_persistent_sharing_error_is_bounded_and_preserves_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"result.json"
            atomic_result(unavailable_result("old"),path); before=path.read_bytes()
            with patch("chronos_nexus.runner.os.replace",side_effect=sharing_error(5)) as replace,patch("chronos_nexus.runner.sleep") as sleep:
                with self.assertRaises(PermissionError): atomic_result(unavailable_result("new"),path)
            self.assertEqual(replace.call_count,4)
            self.assertAlmostEqual(sum(c.args[0] for c in sleep.call_args_list),.14)
            self.assertEqual(path.read_bytes(),before)

    def test_retry_respects_cooperative_deadline(self):
        now=[0.]
        def advance(seconds): now[0]+=seconds
        guard=RunGuard(.02,2**30,clock=lambda:now[0],memory=lambda:0)
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"result.json"
            atomic_result(unavailable_result("old"),path); before=path.read_bytes()
            with patch("chronos_nexus.runner.os.replace",side_effect=sharing_error()) as replace,patch("chronos_nexus.runner.sleep",side_effect=advance):
                with self.assertRaises(RunLimit): atomic_result(unavailable_result("new"),path,guard)
            self.assertEqual(replace.call_count,1)
            self.assertEqual(path.read_bytes(),before)

    def test_ordinary_permission_error_does_not_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch("chronos_nexus.runner.os.replace",side_effect=PermissionError("denied")) as replace,patch("chronos_nexus.runner.sleep") as sleep:
                with self.assertRaises(PermissionError): atomic_result(unavailable_result("test"),Path(directory)/"result.json")
            self.assertEqual(replace.call_count,1)
            sleep.assert_not_called()

    def test_metadata_uses_the_same_bounded_atomic_replacement(self):
        original=os.replace
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"control.json"
            attempts=[]
            def replace(source,target):
                attempts.append(1)
                if len(attempts)==1: raise sharing_error(33)
                original(source,target)
            with patch("chronos_nexus.runner.os.replace",side_effect=replace),patch("chronos_nexus.runner.sleep"):
                atomic_metadata({"completed":True},path)
            self.assertEqual(json.loads(path.read_text()),{"completed":True})


if __name__=="__main__": unittest.main()
