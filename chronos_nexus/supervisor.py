"""Independent process watchdog, kernel memory limits and atomic publication.

Windows jobs cap committed bytes across the worker tree; POSIX RLIMIT_AS caps
each process's virtual address space. RSS is independently sampled, not hard
capped. Parent/output work is measured and reported even when it overruns.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter,sleep

from .process_limits import WindowsJob,resident_bytes,posix_tree_pids,terminate_tree
from .runner import atomic_metadata,atomic_result,execute,replace_file
from .runtime import RunGuard,RunLimit,unavailable_result
from .validation import ValidationError,check


def _metadata(path):
    try:
        with Path(path).open("r",encoding="utf-8") as stream: return json.loads(stream.read(8192))
    except (OSError,ValueError): return {}


def run(args, *, start=None):
    start = perf_counter() if start is None else start
    seconds = 120. if args.get("run_seconds") is None else args["run_seconds"]
    mib = 512 if args.get("memory_mib") is None else args["memory_mib"]
    check(0 < mib <= sys.maxsize/2**20,"memory limit must be positive, finite and representable")
    memory = int(mib*2**20)
    check(seconds>0 and seconds<float("inf") and memory>0,"time and memory limits must be positive and finite")
    destination = Path(args["output"]).absolute()
    destination.parent.mkdir(parents=True,exist_ok=True)
    mode = args.get("limits","process")
    parent_rss = resident_bytes() or 0
    report = dict(mode=mode,time_limit_seconds=seconds,memory_limit_bytes=memory,
                  scope="CLI entry through result publication; child startup, input and output included",
                  outcome_stream_version=2,outcome_seed=args.get("outcome_seed",0),planner_seed=args.get("planner_seed",0))
    reason,summary = "",{}
    sampled_peak = parent_rss
    with TemporaryDirectory(prefix=".chronos-run-",dir=destination.parent) as temporary:
        directory = Path(temporary)
        if mode == "cooperative":
            try:
                result,guard = execute(args,start=start,checkpoint_path=directory/"checkpoint.json",
                                       configuration_path=directory/"configuration.json")
                report.update(time_limit_seconds=guard.seconds,memory_limit_bytes=guard.memory_bytes)
                atomic_result(guard.annotate(result),directory/"final.json",guard,output=True)
                summary = dict(status=result.status,score=result.civilization_score,
                               completed=result.statistics["completed_missions"].value)
            except (MemoryError,RunLimit) as exc:
                reason = str(exc) or type(exc).__name__
            report["kernel_memory_limit"] = "none"
            report["hard_worker_termination"] = False
            sampled_peak = max(sampled_peak,resident_bytes() or 0)
        else:
            check(mode=="process","unknown limit mode")
            worker_memory = max(1,memory-parent_rss)
            process,job,attached = None,None,False
            try:
                if parent_rss >= memory: raise RunLimit("supervisor resident memory already exceeds budget")
                if os.name == "nt": job = WindowsJob(worker_memory)
                with (directory/"worker.log").open("wb") as log:
                    process = subprocess.Popen([sys.executable,"-m","chronos_nexus._worker"],stdin=subprocess.PIPE,
                        stdout=log,stderr=log,text=True,
                        creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0,
                        start_new_session=os.name!="nt")
                    if job is not None:
                        job.assign(process); attached = True
                    process.stdin.write(json.dumps(dict(args=args,directory=str(directory),start=start,
                                                        worker_memory_bytes=worker_memory,parent_memory_bytes=parent_rss))+"\n")
                    process.stdin.close()
                    effective_seconds,effective_memory = seconds,memory
                    while process.poll() is None:
                        config = _metadata(directory/"configuration.json")
                        if config:
                            effective_seconds = min(seconds,config["seconds"])
                            smaller = min(memory,config["memory_bytes"])
                            if smaller < effective_memory and job is not None:
                                job.tighten(max(1,smaller-parent_rss))
                            effective_memory = smaller
                        pids = job.pids() if job is not None else posix_tree_pids(process.pid)
                        sampled = (resident_bytes() or 0)+sum(resident_bytes(pid) or 0 for pid in pids)
                        sampled_peak = max(sampled_peak,sampled)
                        if perf_counter()-start >= effective_seconds:
                            reason = "independent wall-time watchdog"
                        elif sampled >= effective_memory:
                            reason = "independent resident-memory watchdog"
                        if reason:
                            terminate_tree(process,job)
                            break
                        sleep(.02)
                    process.wait(timeout=5)
                    summary = _metadata(directory/"done.json")
                    if summary.get("status")=="invalid": raise ValidationError(summary.get("reason","invalid input"))
                    if process.returncode and not reason:
                        reason = summary.get("reason") or f"worker terminated (code {process.returncode}); no completed result"
                    report.update(time_limit_seconds=effective_seconds,memory_limit_bytes=effective_memory)
                    if job is not None: report["peak_worker_tree_commit_bytes"] = job.peak_commit()
            except (RunLimit,OSError) as exc:
                reason = str(exc)
            finally:
                if process is not None and process.poll() is None:
                    terminate_tree(process,job if attached else None)
                    process.wait(timeout=5)
                if job is not None: job.close()
            established = attached if os.name=="nt" else _metadata(directory/"containment.json").get("memory_limit_established",False)
            report["kernel_memory_limit"] = ("Windows job committed bytes" if os.name=="nt" else "POSIX per-process RLIMIT_AS") if established else "not established"
            report["hard_worker_termination"] = process is not None
        # A short-lived worker can finish between polls; the parsed scenario's
        # smaller ceilings still govern the published accounting.
        config = _metadata(directory/"configuration.json")
        if config:
            report.update(time_limit_seconds=min(seconds,config["seconds"]),
                          memory_limit_bytes=min(memory,config["memory_bytes"]))
        final,checkpoint = directory/"final.json",directory/"checkpoint.json"
        source = final if not reason and final.exists() and summary.get("status") in ("completed","resource_limit") else checkpoint
        if not source.exists():
            source = directory/"empty.json"
            atomic_result(unavailable_result(reason or "worker could not publish a snapshot"),source)
            report["validated_checkpoint"] = False
        else: report["validated_checkpoint"] = True
        # Bound supervisor publication memory; never load a large checkpoint into
        # the parent's heap. Temporary result and final output share a volume.
        publication = directory/"publication.json"
        with source.open("rb") as inp,publication.open("wb") as out:
            shutil.copyfileobj(inp,out,65536)
        replace_file(publication,destination)
        report["status"] = "resource_limit" if reason or not final.exists() else summary.get("status","resource_limit")
        if reason: report["reason"] = reason
    report["elapsed_seconds"] = perf_counter()-start
    report["sampled_peak_tree_resident_bytes"] = sampled_peak
    report["time_budget_met"] = report["elapsed_seconds"] <= report["time_limit_seconds"]
    report["sampled_resident_budget_met"] = sampled_peak <= report["memory_limit_bytes"]
    report["output_bytes"] = destination.stat().st_size
    report["score"] = summary.get("score") if report["status"]=="completed" else None
    report["local_evaluation_utility"] = (None if report["score"] is None else report["score"]
        -2*min(report["elapsed_seconds"]/report["time_limit_seconds"],2)
        -2*min(sampled_peak/report["memory_limit_bytes"],2))
    atomic_metadata(report,str(destination)+".control.json")
    return report
