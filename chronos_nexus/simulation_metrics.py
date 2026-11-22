"""Measured outcomes and the provisional A9 scoring formula."""

import sys
from fractions import Fraction as F

from .output import Allocation, Metric, MissionStatus, Plan, Result, METRIC_NAMES, HybridTrace


def mission_weight(mission):
    """Normalize only after multiplying finite decimal mission weights exactly."""
    return F(str(mission.priority))*F(str(mission.importance))


def resource_total(row, resources, scales):
    return sum((F(q)*F(str(resources[r].importance))/F(str(scales.resource_units[r]))
                for r,q in row.items()),F(0))


def score_formula(survival, security, economy, science, expansion, success,
                  cost, waste, failure, risk, energy):
    """Shared A9 weights; inputs for penalties are already normalized."""
    clip = lambda x: float(min(1, max(0, x)))
    quality = .35*survival + .25*security + .1*economy + .1*science + .05*expansion + .15*success
    return quality, 100*(quality-.05*clip(cost)-.03*clip(waste)-.05*failure-.04*clip(risk)-.03*clip(energy))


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
        return resource_total(rows[row],sim.resources,scales)
    survival = 1 - sim.ledger.deaths / sim.ledger.admitted if sim.ledger.admitted else 1.
    demand = weighted("requested")
    security = float(1 - weighted("shortage") / demand) if demand else 1.
    due = [m for m in sim.missions.values() if m.deadline <= sim.time and m.id not in sim.generated_missions]
    weight = mission_weight
    total = sum(weight(m) for m in due)
    success = float(sum(weight(m) for m in due if sim.status[m.id] == "completed") / total) if total else 1.
    failure = float(sum(weight(m) for m in due if sim.status[m.id] != "completed") / total) if total else 0.
    economy = clip((sim._economy() - sim._initial_economy) / scales.economy)
    science = clip((sum(v.technology for v in sim.sites.values()) - sim._initial_science) / scales.science)
    supplied = sum(bool(sim.sites[v].model.startup_bundle) and
                   all(sim.sites[v].received[r] >= q for r,q in sim.sites[v].model.startup_bundle.items())
                   for v in sim.discovered)
    expansion = supplied / len(sim.discovered) if sim.discovered else 0.
    transport = sim.operating_cost + sim.fuel_burned * scales.fuel_credit_price
    quality, score = score_formula(survival, security, economy, science, expansion, success,
        transport/scales.cost, weighted("waste")/F(str(scales.waste)), failure,
        sim.risk/scales.risk, rows["consumed"].get("energy",0)/F(str(scales.energy)))
    stats = {k: Metric(None, "not_measured", "not collected for this run") for k in METRIC_NAMES}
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
    for name,attr,unit in (("candidate_solutions_evaluated","candidates","candidates"),("states_explored","states","states")):
        if hasattr(planner,attr): metric(name,getattr(planner,attr),unit)
    metric("dynamic_events_handled",sim.events_handled,"external_events")
    if sim.replan_seconds:
        metric("average_replanning_seconds",sum(sim.replan_seconds)/len(sim.replan_seconds),"seconds_per_planning_call")
    metric("execution_seconds",elapsed,"simulation_seconds")
    memory = peak_memory_bytes()
    if memory is not None: metric("peak_memory_bytes",memory,"process_peak_resident_bytes")
    stats["search_space_reduction_percent"] = Metric(None,"percent","requires a paired search on the same observation with matching limits")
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
    if hasattr(planner, "hybrid_statistics") and sim.region is None:
        diagnostics += ("Hybrid/control acceptance uses a public nominal rollout with an optional reliability penalty, not expected nonlinear stochastic utility. "
                        "Cooperative search budgets are not hard whole-run limits; trace score is not final realized score.",)
    if sim.region:
        diagnostics += (f"Adaptive geographic reduction admitted {len(sim.region.locations)} initial sites "
                        f"and {len(sim.region.routes)} routes. Other sites, events and missions remain in global "
                        "accounting and scoring. Outside-region missions can remain unserved.",)
    return Result(1,"completed",plan,score,stats,components,
                  {name:{r:float(q) for r,q in row.items()} for name,row in rows.items()},diagnostics,
                  dict(getattr(planner,"routing_stats",{})),dict(getattr(planner,"allocation_statistics",{})),
                  dict(getattr(planner,"scheduling_statistics",{})),
                  dict(getattr(planner,"infrastructure_statistics",{})),
                  dict(sim.repair.statistics,index_updates=sim.repair.index.updates,
                       dependency_links_visited=sim.repair.index.links_visited),
                  dict(getattr(planner,"hybrid_statistics",{})),
                  tuple(HybridTrace(**row) for row in getattr(planner,"hybrid_trace",())),
                  dict(sim._outcomes.statistics),dict(getattr(planner,"control_statistics",{})),
                  tuple(getattr(planner,"control_trace",())))
