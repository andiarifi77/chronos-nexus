"""Whole-run cooperative accounting at consistent simulation boundaries."""

from dataclasses import replace
from time import perf_counter

from .output import Metric, Plan, Result, METRIC_NAMES
from .simulation_metrics import peak_memory_bytes
from .validation import check


class RunLimit(Exception):
    pass


class RunGuard:
    def __init__(self, seconds, memory_bytes, reserve=.1, *, start=None, clock=perf_counter, memory=peak_memory_bytes):
        check(type(seconds) in (int,float) and 0 < seconds < float("inf"), "invalid run seconds")
        check(type(memory_bytes) is int and memory_bytes > 0, "invalid memory allowance")
        check(0 <= reserve < 1, "invalid output reserve")
        self.clock, self.memory = clock, memory
        self.start = clock() if start is None else start
        self.seconds, self.memory_bytes, self.reserve = seconds, memory_bytes, reserve
        self.reason = ""
        self.stage = "loading"

    def remaining(self, *, output=False):
        fraction = 1 if output else 1-self.reserve
        return max(0., self.start+self.seconds*fraction-self.clock())

    def check(self, stage=None, *, output=False):
        if stage: self.stage = stage
        # The compute deadline leaves an output reserve. A previous compute stop
        # must not prevent publication while the full deadline still permits it.
        self.reason = ""
        usage = self.memory()
        if usage is not None and usage >= self.memory_bytes:
            self.reason = "memory"
        elif self.remaining(output=output) <= 0:
            self.reason = "time"
        if self.reason: raise RunLimit(f"{self.stage}: {self.reason}")

    def annotate(self, result, status=None):
        elapsed, memory = self.clock()-self.start, self.memory()
        controls = dict(result.runtime_statistics)
        controls.update(elapsed_seconds=elapsed, memory_limit_bytes=self.memory_bytes,
                        time_limit_seconds=self.seconds,
                        observed_simulation_time=controls.get("observed_simulation_time",result.plan.generated_at))
        if memory is not None: controls["worker_peak_resident_bytes"] = memory
        components = dict(result.score_components)
        if result.civilization_score is not None and memory is not None:
            components["local_evaluation_utility"] = result.civilization_score-2*min(elapsed/self.seconds,2)-2*min(memory/self.memory_bytes,2)
        return replace(result,status=status or result.status,runtime_statistics=controls,score_components=components)


def unavailable_result(reason, *, stage="loading"):
    """No parsed/validated world exists. Empty output is explicitly uncertified."""
    stats = {k:Metric(None,"not_measured","No completed, validated simulation snapshot") for k in METRIC_NAMES}
    return Result(1,"resource_limit",Plan(0,0),None,stats,
                  diagnostics=(f"Resource limit during {stage}: {reason}. No world feasibility or final score is certified.",))
