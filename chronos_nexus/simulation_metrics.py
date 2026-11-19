"""Measured outcomes and the provisional A9 scoring formula."""

import sys

from .output import Allocation, Metric, MissionStatus, Plan, Result, METRIC_NAMES


def peak_memory_bytes():
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
                (name, ctypes.c_size_t) for name in ("peak", "working", "peak_paged", "paged",
                                                    "peak_nonpaged", "nonpaged", "pagefile", "peak_pagefile")]
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        psapi.GetProcessMemoryInfo.argtypes = (wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD)
        info = Counters()
        info.cb = ctypes.sizeof(info)
        if psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(info), info.cb):
            return int(info.peak)
        return None
    try:
        import resource
        value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return int(value if sys.platform == "darwin" else value * 1024)
    except (ImportError, OSError):
        return None


def make_result(sim, elapsed, planner):
    rows, scales = sim.ledger.rows, sim.config.score_scales
    clip = lambda x: min(1., max(0., float(x)))
    def weighted(row):
        return sum(float(rows[row][r]) * sim.resources[r].importance / scales.resource_units[r]
                   for r in sim.resources)
    survival = 1 - sim.ledger.deaths / sim.ledger.admitted if sim.ledger.admitted else 1.
    demand = weighted("requested")
    security = 1 - weighted("shortage") / demand if demand else 1.
    due = [m for m in sim.missions.values() if m.deadline <= sim.time and m.id not in sim.generated_missions]
    weight = lambda m: m.priority * m.importance
    total = sum(weight(m) for m in due)
    success = sum(weight(m) for m in due if sim.status[m.id] == "completed") / total if total else 1.
    failure = sum(weight(m) for m in due if sim.status[m.id] != "completed") / total if total else 0.
    economy = clip((sim._economy() - sim._initial_economy) / scales.economy)
    science = clip((sum(v.technology for v in sim.sites.values()) - sim._initial_science) / scales.science)
    supplied = sum(bool(sim.sites[v].model.startup_bundle) and
                   all(sim.sites[v].received[r] >= q for r,q in sim.sites[v].model.startup_bundle.items())
                   for v in sim.discovered)
    expansion = supplied / len(sim.discovered) if sim.discovered else 0.
    transport = sim.operating_cost + sim.fuel_burned * scales.fuel_credit_price
    quality = .35*survival + .25*security + .1*economy + .1*science + .05*expansion + .15*success
    score = 100*(quality - .05*clip(transport/scales.cost) - .03*clip(weighted("waste")/scales.waste)
                 - .05*failure - .04*clip(sim.risk/scales.risk) - .03*clip(rows["consumed"].get("energy",0)/scales.energy))
    stats = {k: Metric(None, "not_measured", "not implemented in this phase") for k in METRIC_NAMES}
    def metric(k,v,unit): stats[k] = Metric(v,unit)
    metric("civilization_score",score,"points")
    metric("population_survival_rate",survival,"fraction")
    for key,row in (("resources_delivered","delivered"),("resource_shortages","shortage"),("resource_waste","waste")):
        metric(key,{r:float(q) for r,q in rows[row].items()},"resource_units")
    for key,status in (("completed_missions","completed"),("failed_missions","failed")):
        metric(key,sum(x == status for x in sim.status.values()),"missions")
    metric("distance_travelled",sim.distance,"distance_units")
    metric("fuel_consumed",sim.fuel_burned,"fuel_units")
    metric("transportation_cost",transport,"credits")
    metric("total_risk",sim.risk,"risk_ship_minutes")
    if hasattr(planner,"graph_nodes"):
        metric("graph_nodes_explored",planner.graph_nodes,"forward_and_heuristic_node_expansions")
    for name,attr in (("candidate_solutions_evaluated","candidates"),("states_explored","states")):
        if hasattr(planner,attr): metric(name,getattr(planner,attr),"candidates")
    metric("dynamic_events_handled",sim.events_handled,"external_events")
    if sim.replan_seconds:
        metric("average_replanning_seconds",sum(sim.replan_seconds)/len(sim.replan_seconds),"seconds_per_planning_call")
    metric("execution_seconds",elapsed,"simulation_seconds")
    memory = peak_memory_bytes()
    if memory is not None: metric("peak_memory_bytes",memory,"process_peak_resident_bytes")
    stats["search_space_reduction_percent"] = Metric(None,"percent","no comparable unpruned run in Phase 4")
    departed = {event[2] for event in sim.audit if event[1] == "departure"}
    scheduled = {mid for j,_ in sim.scheduling.pending.values() for mid in j.cargo_assignments}
    assignments = {a.mission_id:a for a in sim.history if a.mission_id in departed or a.mission_id in sim.pending or a.mission_id in scheduled}
    allocations = tuple(Allocation(m.origin,m.destination,m.cargo_type,m.cargo_amount,
                                   m.cargo_amount if m.id in assignments else 0,
                                   0 if m.id in assignments else m.cargo_amount) for m in sim.missions.values())
    plan = Plan(sim.version,0,tuple(assignments.values()),allocations,
                tuple(MissionStatus(m,sim.status[m],sim.reasons.get(m,"awaiting service")) for m in sorted(sim.missions)),
                tuple(sim.construction_history),tuple(sim.shortage_history),tuple(sim.replanning),tuple(sim.refuel_history),
                tuple(sim.missions[mid] for mid in sorted(sim.generated_missions)),tuple(sim.allocation_history),
                tuple(j for j in sim.scheduling.history if j.id in sim.scheduling.started or j.id in sim.scheduling.pending),
                infrastructure_decisions=tuple(sim.infrastructure_decisions))
    components = dict(survival=survival,resource_security=security,economy=economy,science=science,
                      expansion=expansion,mission_success=success,mission_failure=failure,quality=quality,
                      admitted_population=sim.ledger.admitted,deaths=sim.ledger.deaths,
                      final_population=sum(v.population for v in sim.sites.values()),
                      construction_spent=sim.config.construction_budget-sim.budget, construction_remaining=sim.budget,
                      completed_facilities=len(sim.finished),
                      final_strategic_importance=sum(v.strategic_importance for v in sim.sites.values()))
    if memory is not None:
        components["local_evaluation_utility"] = score - 2*min(elapsed/sim.config.budget.run_seconds,2) - 2*min(memory/sim.config.budget.memory_bytes,2)
    diagnostics = tuple(f"t={t}: rejected plan: {reason}" for t,reason in sim.rejected_plans) + tuple(sim.effect_adjustments)
    if getattr(planner,"routing_stats",{}).get("incomplete_searches",0):
        diagnostics += ("Bounded routing discarded or left unexplored states; missing routes are not proofs of infeasibility.",)
    if getattr(planner, "allocation", False):
        diagnostics += ("Allocation is a priority-ordered, single-resource static flow relaxation; "
                        "unmet demand includes requests without spacecraft assignments. Forecast rows are snapshots, not additive.",)
        if planner.allocation_statistics["reduced_calls"]:
            diagnostics += ("Allocation candidate limits omitted options; unmet demand is not proof of infeasibility.",)
    if getattr(planner,"scheduling_statistics",{}).get("incomplete_paths",0):
        diagnostics += ("Scheduling path limits discarded alternatives; missing schedules do not prove infeasibility.",)
    return Result(1,"completed",plan,score,stats,components,
                  {name:{r:float(q) for r,q in row.items()} for name,row in rows.items()},diagnostics,
                  dict(getattr(planner,"routing_stats",{})),dict(getattr(planner,"allocation_statistics",{})),
                  dict(getattr(planner,"scheduling_statistics",{})),
                  dict(getattr(planner,"infrastructure_statistics",{})))
