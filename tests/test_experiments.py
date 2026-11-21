from dataclasses import replace
import json
from pathlib import Path
import unittest

from chronos_nexus.io import load,loads,dumps,to_data
from chronos_nexus.models import Rate, Inventory, ID
from chronos_nexus.validation import convert,shape,hints,required_fields,ValidationError
from chronos_nexus.simulation import Simulator


class ValidationOptimizationTests(unittest.TestCase):
    def test_mutated_nested_inventory_is_revalidated_after_cache_warmup(self):
        s=load(Path(__file__).resolve().parents[1]/"examples/minimal.json")
        s.validate()
        s.locations[0].resources["food"]=Inventory(1,100,Rate(0),Rate(0))
        s.validate()
        s.locations[0].resources["food"]="invalid"
        with self.assertRaises(ValidationError): s.validate()
        with self.assertRaises(ValidationError): dumps(s)

    def test_mutated_mapping_keys_are_not_trusted(self):
        s=load(Path(__file__).resolve().parents[1]/"examples/minimal.json")
        s.validate()
        s.locations[0].resources[" "]=s.locations[0].resources["food"]
        with self.assertRaisesRegex(ValidationError,"blank"): s.validate()

    def test_decode_normalizes_but_validation_preserves_containers(self):
        values={"x":(1,2)}
        self.assertIs(convert(values,dict[ID,tuple[int,...]],"$"),values)
        self.assertEqual(convert({"x":[1,2]},dict[ID,tuple[int,...]],"$",decode=True),values)
        with self.assertRaises(ValidationError): convert({"x":[1,2]},dict[ID,tuple[int,...]],"$")

    def test_primitive_strictness_and_nested_paths(self):
        for value in (True,1.,"1",None):
            with self.assertRaises(ValidationError): convert(value,int,"$.value")
        for value in (float("nan"),float("inf"),10**1000):
            with self.assertRaises(ValidationError): convert(value,float,"$.value")
        with self.assertRaisesRegex(ValidationError,r"\$\[1\].x"):
            convert(({"x":1},{"x":"bad"}),tuple[dict[str,int],...],"$")

    def test_metadata_caches_have_fixed_limits(self):
        self.assertEqual(shape.cache_info().maxsize,256)
        self.assertEqual(hints.cache_info().maxsize,128)
        self.assertEqual(required_fields.cache_info().maxsize,128)

    def test_output_annotation_preserves_actual_checkpoint_time(self):
        from chronos_nexus.runtime import RunGuard,unavailable_result
        result=replace(unavailable_result("test"),runtime_statistics={"observed_simulation_time":175})
        result=RunGuard(30,2**30).annotate(result)
        self.assertEqual(result.runtime_statistics["observed_simulation_time"],175)

    def test_snapshot_mappings_remain_detached_from_world_and_each_other(self):
        from tests.test_hybrid import conflict
        sim=Simulator(conflict())
        a,b=sim.observation(),sim.observation()
        a.locations[0].resources.clear()
        a.locations[0].startup_bundle["food"]=999
        a.spacecraft[0].cargo["food"]=999
        a.infrastructure[0].materials.clear()
        a.scoring.configuration.score_scales.resource_units.clear()
        self.assertTrue(b.locations[0].resources)
        self.assertNotIn("food",b.locations[0].startup_bundle)
        self.assertFalse(sim.ships["s"].cargo)
        self.assertTrue(sim.facilities["lab"].materials)
        self.assertTrue(sim.config.score_scales.resource_units)
        self.assertEqual(b,sim.observation())

    def test_snapshot_reuse_is_limited_to_deeply_immutable_record_schemas(self):
        from dataclasses import fields,is_dataclass
        from tests.test_scheduling import tiny
        sim=Simulator(tiny()); o=sim.observation()
        def immutable(value):
            if is_dataclass(value):
                return value.__dataclass_params__.frozen and all(immutable(getattr(value,f.name)) for f in fields(value))
            if isinstance(value,tuple): return all(immutable(v) for v in value)
            return value is None or type(value) in (int,float,str,bool)
        self.assertTrue(all(immutable(v) for v in (*o.routes,*o.resources,*o.missions,*o.fleets)))


class ExperimentReportingTests(unittest.TestCase):
    def record(self,status="completed",score=50):
        from chronos_nexus.runtime import unavailable_result
        from chronos_nexus.io import to_data
        metrics=to_data(unavailable_result("fixture"))["statistics"]
        metrics["civilization_score"]["value"]=score
        for k in ("resources_delivered","resource_shortages","resource_waste"): metrics[k]["value"]={}
        return dict(group="scales",case="small",policy="adaptive",revision="optimized",status=status,
            horizon=360,observed_time=0,diagnostics=[],statistics=metrics,exit_code=0 if status=="completed" else 3,
            process_seconds=5,control=dict(time_budget_met=True,sampled_resident_budget_met=True,sampled_peak_tree_resident_bytes=100),
            counters=dict(control_statistics={}))

    def test_partial_score_cannot_enter_final_score_average(self):
        from benchmarks.report_phase12 import normalize,summarize
        rows=[normalize(self.record()),normalize(self.record("resource_limit",99))]
        group=summarize(rows)[0]
        self.assertEqual(group["score"]["mean"],50)
        self.assertEqual((group["completed"],group["n"]),(1,2))

    def test_legacy_progress_recovery_and_all_nineteen_metric_scopes(self):
        from benchmarks.report_phase12 import normalize,METRICS
        row=self.record("resource_limit"); row["diagnostics"]=["Stopped; score covers only minute 175."]
        result=normalize(row)
        self.assertEqual(result["observed_time"],175)
        self.assertEqual(set(result["reported_statistics"]),set(METRICS))
        self.assertEqual({k:v["unit"] for k,v in result["reported_statistics"].items()},
                         {k:v[0] for k,v in METRICS.items()})
        self.assertEqual(result["reported_statistics"]["execution_seconds"]["value"],5)
        self.assertEqual(result["reported_statistics"]["peak_memory_bytes"]["value"],100)

    def test_completed_checkpoint_with_failed_process_is_not_success(self):
        from benchmarks.report_phase12 import normalize,summarize
        row=self.record(); row["exit_code"]=124; row["process_seconds"]=100
        row["run_seconds"]=30
        result=normalize(row)
        self.assertEqual(result["attempt_status"],"error")
        self.assertFalse(result["complete_horizon"])
        self.assertFalse(result["budget_target_met"])
        self.assertIsNone(summarize([result])[0]["score"])

    def test_truncated_pruning_pair_has_no_reduction_claim(self):
        from benchmarks.report_phase12 import paired_pruning
        a=dict(kind="pruning",policy="pruned",repeat=0,complete=True,states=10,specification={},value=5)
        b=dict(a,policy="unpruned",states=20,complete=False)
        self.assertIsNone(paired_pruning([a,b])[0]["reduction_percent"])
        b["complete"]=True
        self.assertEqual(paired_pruning([a,b])[0]["reduction_percent"],50)


if __name__=="__main__": unittest.main()
