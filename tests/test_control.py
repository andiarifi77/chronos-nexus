from dataclasses import replace
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from chronos_nexus.control import AdaptivePlanner, ControlPolicy
from chronos_nexus.io import load
from chronos_nexus.output import Plan, Result
from chronos_nexus.planning import Proposal
from chronos_nexus.process_limits import WindowsJob, resident_bytes
from chronos_nexus.runner import atomic_result, execute, make_planner
from chronos_nexus.runtime import RunGuard, RunLimit, unavailable_result
from chronos_nexus.schedule_validation import validate_schedule
from chronos_nexus.search_budget import SearchBudget, SearchStopped, charge
from chronos_nexus.simulation import Simulator
from chronos_nexus.supervisor import run
from chronos_nexus.validation import ValidationError
from tests.test_hybrid import conflict
from tests.test_scheduling import tiny, observation, planner


class AdaptiveTests(unittest.TestCase):
    def test_selector_uses_size_urgency_uncertainty_target_and_remaining_budget(self):
        p=AdaptivePlanner(); f=dict(size=30,urgency=1,uncertainty=.1,targets=3,projects=0,pending=0)
        self.assertEqual(p.choose(f,1,.9,60)[0],"hybrid")
        self.assertEqual(p.choose(dict(f,urgency=0),1,.9,60)[0],"greedy")
        self.assertEqual(p.choose(dict(f,uncertainty=.6),1,.9,60)[0],"greedy")
        self.assertEqual(p.choose(dict(f,size=30000),1,.9,60)[0],"fast")
        self.assertEqual(p.choose(f,.1,.9,60)[0],"fast")
        self.assertEqual(p.choose(f,1,.1,60)[0],"fast")
        self.assertEqual(p.choose(f,1,.01,60)[0],"hold")
        self.assertEqual(p.choose(f,1,.9,80)[0],"hold")
        self.assertEqual(p.choose(f,.001,.9,60)[0],"hold")
        p._backoff=.25
        self.assertEqual(p.choose(f,1,.9,60)[0],"fast")

    def test_fixed_selection_remains_fixed_but_budget_still_applies(self):
        p=AdaptivePlanner(policy=ControlPolicy(mode="fixed",fixed_algorithm="hybrid"))
        self.assertEqual(p.choose({},.001,0,100)[0],"hybrid")
        o=observation(tiny()); p.memory=lambda:o.scoring.configuration.budget.memory_bytes+1
        proposal=p(o)
        validate_schedule(o,proposal)
        self.assertFalse(proposal.plan.jobs)
        self.assertEqual(p.control_statistics["budget_stops"],1)

    def test_nested_search_cannot_reset_parent_allowance(self):
        outer=SearchBudget(10,{"x":2},100,memory=lambda:0)
        inner=SearchBudget(10,{"x":100},100,memory=lambda:0)
        with outer.activate():
            charge("x")
            with inner.activate():
                charge("x")
                with self.assertRaises(SearchStopped): charge("x")
            with self.assertRaises(SearchStopped): charge("x")
        self.assertEqual(outer.used["x"],2)
        self.assertEqual(inner.used["x"],1)
        charge("x")

    def test_elapsed_call_limit_returns_valid_fallback(self):
        now=[0.]
        def clock(): now[0]+=.1; return now[0]
        s=tiny(); s=replace(s,configuration=replace(s.configuration,budget=replace(s.configuration.budget,planning_seconds=.01)))
        o=observation(s); p=AdaptivePlanner(clock=clock,memory=lambda:0)
        proposal=p(o)
        validate_schedule(o,proposal)
        self.assertEqual(p.control_statistics["budget_stops"],1)
        self.assertFalse(proposal.plan.jobs)

    def test_refinement_stop_keeps_validated_fast_seed(self):
        p=AdaptivePlanner(policy=ControlPolicy(mode="fixed",fixed_algorithm="hybrid"),allocation=False)
        o=observation(tiny())
        factory=p._planner
        class Interrupted:
            states=graph_nodes=candidates=0
            def __call__(self,o): raise SearchStopped("injected refinement limit")
        with patch.object(p,"_planner",side_effect=lambda kind,*a: factory(kind,*a) if kind=="fast" else Interrupted()):
            result=p(o)
        self.assertTrue(result.plan.jobs)
        self.assertEqual(p.control_statistics["budget_stops"],1)
        validate_schedule(o,result)

    def test_invalid_refinement_rolls_back_to_seed(self):
        p=AdaptivePlanner(policy=ControlPolicy(mode="fixed",fixed_algorithm="greedy"),allocation=False)
        o=observation(tiny()); factory=p._planner
        class Invalid:
            states=graph_nodes=candidates=0
            def __call__(self,o): return Proposal(Plan(o.version+1,o.time))
        with patch.object(p,"_planner",side_effect=lambda kind,*a: factory(kind,*a) if kind=="fast" else Invalid()):
            result=p(o)
        self.assertTrue(result.plan.jobs)
        self.assertEqual(p.control_statistics["invalid_trials"],1)
        validate_schedule(o,result)

    def test_adaptive_and_fixed_simulations_are_feasible_and_trace_bounded(self):
        for mode in ("adaptive","fixed"):
            p=AdaptivePlanner(policy=ControlPolicy(mode=mode,trace_limit=1),allocation=False)
            sim=Simulator(conflict()); result=sim.run(p)
            self.assertEqual(result.status,"completed")
            self.assertFalse(sim.rejected_plans)
            self.assertEqual(len(result.control_trace),1)
            self.assertGreater(p.control_statistics["trace_omitted"],0)
            sim.assert_conservation()

    def test_seed_never_changes_initial_features_and_allocation_off_is_honored(self):
        o=observation(tiny())
        a,b=AdaptivePlanner(planner_seed=1),AdaptivePlanner(planner_seed=2)
        self.assertEqual(a._features(o),b._features(o))
        p=make_planner(dict(scheduler="adaptive",allocation="off"),tiny())
        self.assertFalse(p.allocation)
        self.assertFalse(p._planner("fast",None).allocation)
        with self.assertRaises(ValidationError): make_planner(dict(scheduler="baseline",uncertainty="aware"),tiny())


class RuntimeTests(unittest.TestCase):
    @unittest.skipUnless(os.name=="nt","Windows kernel containment test")
    def test_windows_job_enforces_commit_limit_before_input_gate(self):
        # This disposable child is the only process assigned to the owned job.
        script="import sys\nsys.stdin.readline()\ntry:\n x=bytearray(128*2**20)\n print('unexpected allocation')\nexcept MemoryError:\n print('memory limited')\n"
        with subprocess.Popen([sys.executable,"-c",script],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE,text=True,creationflags=subprocess.CREATE_NO_WINDOW) as child:
            job=WindowsJob(64*2**20)
            try:
                job.assign(child)
                self.assertIn(child.pid,job.pids())
                self.assertIsNotNone(resident_bytes(child.pid))
                out,err=child.communicate("start\n",timeout=10)
                self.assertEqual(child.returncode,0,err)
                self.assertIn("memory limited",out)
                self.assertLessEqual(job.peak_commit(),64*2**20)
            finally:
                if child.poll() is None: job.terminate(); child.wait(timeout=5)
                job.close()

    def test_output_reserve_survives_compute_deadline(self):
        now=[0.]
        g=RunGuard(10,100,reserve=.2,clock=lambda:now[0],memory=lambda:1)
        now[0]=8.1
        with self.assertRaises(RunLimit): g.check("search")
        g.check("output",output=True)
        now[0]=10
        with self.assertRaises(RunLimit): g.check("output",output=True)

    def test_memory_limit_applies_to_output_as_well(self):
        g=RunGuard(10,100,memory=lambda:100)
        with self.assertRaises(RunLimit): g.check(output=True)

    def test_atomic_output_failure_preserves_previous_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"result.json"
            atomic_result(unavailable_result("first"),path); before=path.read_bytes()
            g=RunGuard(1,1,memory=lambda:2)
            with self.assertRaises(RunLimit): atomic_result(unavailable_result("second"),path,g)
            self.assertEqual(path.read_bytes(),before)
            self.assertFalse(path.with_suffix(".json.tmp").exists())

    def test_stopped_simulation_keeps_consistent_partial_state(self):
        sim=Simulator(tiny()); calls=[0]
        def checkpoint(world,planner):
            calls[0]+=1
            if calls[0]==3: raise RunLimit("test stop")
        result=sim.run(planner(),control=RunGuard(30,2**30),checkpoint=checkpoint)
        self.assertEqual(result.status,"resource_limit")
        self.assertLess(sim.time,sim.config.horizon)
        sim.assert_conservation(); result.validate()

    def test_raw_input_over_budget_has_no_claimed_solution(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"large.json"; path.write_bytes(b" "*2048)
            with self.assertRaisesRegex(RunLimit,"input bytes"):
                execute(dict(input=str(path),memory_mib=1024/2**20))

    def test_nonfinite_limits_are_validation_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            for mib in (float("nan"),float("inf"),-1,0):
                with self.assertRaises(ValidationError): run(dict(output=str(Path(directory)/"r.json"),memory_mib=mib))

    def test_process_deadline_includes_startup_and_returns_valid_uncertified_result(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"r.json"
            report=run(dict(input="examples/minimal.json",output=str(path),run_seconds=.001))
            result=load(path,Result)
            self.assertEqual(report["status"],"resource_limit")
            self.assertEqual(result.status,"resource_limit")
            self.assertIsNone(result.civilization_score)
            self.assertFalse(report["validated_checkpoint"])
            self.assertFalse(report["time_budget_met"])

    def test_process_rejects_insufficient_parent_memory_honestly(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"r.json"
            report=run(dict(input="examples/minimal.json",output=str(path),memory_mib=.001))
            self.assertEqual(report["status"],"resource_limit")
            self.assertEqual(report["kernel_memory_limit"],"not established")
            self.assertIsNone(load(path,Result).civilization_score)

    def test_process_and_cooperative_normal_result_and_sidecar(self):
        with tempfile.TemporaryDirectory() as directory:
            values=[]
            for mode in ("process","cooperative"):
                path=Path(directory)/(mode+".json")
                report=run(dict(input="examples/minimal.json",output=str(path),limits=mode,scheduler="adaptive",
                    horizon=60,planning_horizon=60,run_seconds=15))
                result=load(path,Result); values.append(result.civilization_score)
                self.assertEqual(result.status,"completed")
                self.assertEqual(report["status"],"completed")
                self.assertTrue(report["time_budget_met"])
                self.assertTrue(report["sampled_resident_budget_met"])
                self.assertEqual(json.loads(Path(str(path)+".control.json").read_text())["outcome_stream_version"],2)
            self.assertEqual(*values)


if __name__ == "__main__": unittest.main()
