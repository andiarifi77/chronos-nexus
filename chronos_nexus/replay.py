"""Read-only event-boundary recording for short, interactive simulations."""

from collections import defaultdict
from dataclasses import asdict

from .prediction import predict
from .simulation import Simulator
from .validation import check


def _sites(world, observation):
    # Reforecast from public rates and confirmed transfers *after* each commit.
    # A private future disruption must never advance the warning on the map.
    warnings = defaultdict(list)
    for row in predict(observation):
        if row.unmet > 0:
            warnings[row.location].append(dict(resource=row.resource, time=int(row.exhaustion)))
    incoming = defaultdict(list)
    for promise in observation.delivery_promises:
        incoming[promise.destination].append(dict(resource=promise.resource, amount=promise.amount,
                                                   arrival=promise.arrival, mission=promise.mission_id))
    sites = []
    for key, site in world.sites.items():
        stock = {}
        for resource, item in site.stock.items():
            demand = max(0, site.population * item.per_person + item.fixed_consumption)
            stock[resource] = dict(amount=float(item.amount), capacity=item.capacity,
                                   available=item.available, production=float(item.production),
                                   consumption=float(demand))
        x, y, _ = site.model.coordinates
        sites.append(dict(id=key, kind=site.model.kind, x=x, y=y, population=site.population,
                          stock=stock, shortages=warnings[key], incoming=incoming[key]))
    return sites


def _ships(world):
    active = {sid: job for job in world.scheduling.active.values()
              for sid in world.scheduling.members(job)}
    ships = []
    for sid, ship in world.ships.items():
        job = active.get(sid)
        runtime = job or world.trips.get(sid)
        edge = runtime.edge if runtime else None
        mission = None
        paused = sid in world.disabled
        if job:
            mission = next((mid for mid, member in job.job.cargo_assignments.items() if member == sid), None)
            paused = any(member in world.disabled for member in world.scheduling.members(job))
        elif runtime:
            mission = runtime.assignment.mission_id
        if sid in world.destroyed:
            state = "destroyed"
        elif paused:
            state = "paused"
        elif edge:
            state = "travel"
        elif job and job.in_step:
            state = job.job.steps[job.index].kind
        elif sid in world.refueling:
            state = "refuel"
        elif runtime or ship.availability_time > world.time:
            state = "waiting"
        else:
            state = "idle"
        ships.append(dict(id=sid, location=ship.location, fuel=ship.current_fuel,
                          fuel_capacity=ship.fuel_capacity, capacity=ship.cargo_capacity,
                          cargo=dict(ship.cargo), mission=mission, state=state,
                          route=edge.id if edge else None, duration=runtime.total if edge else 0,
                          progress=1 - runtime.remaining / runtime.total if edge else 0))
    return ships


def _missions(world, assignments, observation):
    arrivals = {p.mission_id: p.arrival for p in observation.delivery_promises}
    rows = []
    for mid, mission in world.missions.items():
        status = world.status[mid]
        assignment = assignments.get(mid)
        rows.append(dict(id=mid, origin=mission.origin, destination=mission.destination,
                         cargo_type=mission.cargo_type, cargo_amount=mission.cargo_amount,
                         deadline=mission.deadline, priority=mission.priority, status=status,
                         ship=assignment.spacecraft_id if assignment else None,
                         planned_start=assignment.departure if assignment else None,
                         eta=arrivals.get(mid), relief=mid in world.generated_missions,
                         path=list(assignment.route_ids) if assignment else []))
    return rows


def _metrics(result):
    stats = result.statistics
    return dict(score=result.civilization_score, survival=stats["population_survival_rate"].value,
                completed=stats["completed_missions"].value, failed=stats["failed_missions"].value,
                fuel=stats["fuel_consumed"].value, events=stats["dynamic_events_handled"].value,
                shortages=sum(stats["resource_shortages"].value.values()),
                delivered=sum(stats["resources_delivered"].value.values()),
                facilities=result.score_components["completed_facilities"])


def _event(kind, title, detail, target, **extra):
    return dict(kind=kind, title=title, detail=detail, target=target, **extra)


def _corridor(edge):
    return f"{edge.origin} → {edge.destination}"


def _external(world, event):
    target = event.target
    name = event.kind.replace("_", " ").capitalize()
    kind = "disruption"
    detail = target
    if event.mission:
        kind = "request"
        m = event.mission
        detail = f"{m.cargo_amount} {m.cargo_type} to {m.destination}"
    elif event.resource:
        detail = f"{target} · {event.resource}"
        if event.kind == "production_decrease":
            detail += f" −{event.severity:.0%}"
    elif event.kind in ("population_increase", "new_colony"):
        kind = "update"
        if event.population_delta:
            detail += f" · +{event.population_delta:,} residents"
    elif event.kind in ("wormhole_collapse", "pirate_blockade", "route_unavailable", "route_danger_increase"):
        detail = _corridor(world.routes[target])
        if event.kind == "route_danger_increase":
            detail += f" · risk {event.severity:.0%}"
    return _event(kind, name, detail, target)


def _events(world, audit, external, previous, frame, assignments):
    events = []
    for _, action, key, *rest in audit:
        if action == "external":
            events.append(_external(world, external[key]))
        elif action == "departure":
            m = world.missions[key]
            events.append(_event("dispatch", "Mission started", f"{key} · {m.origin} → {m.destination}", key))
        elif action == "entry":
            events.append(_event("travel", f"{rest[0]} departed", _corridor(world.routes[key]), key))
        elif action == "delivery":
            m = world.missions[key]
            events.append(_event("delivery", f"Delivery to {m.destination}", f"{rest[0]} {m.cargo_type}", m.destination))
        elif action == "invalidated":
            events.append(_event("invalidation", "Assignment released", key, key))
        elif action == "construction_complete":
            facility = world.facilities[key]
            events.append(_event("construction", "Construction complete",
                                 f"{facility.kind.replace('_', ' ')} · {facility.location}", facility.location))

    for change in world.repair.public_changes:
        if change.kind == "recovery":
            kind, key = change.keys[0]
            if kind == "inventory":
                place, resource = key
                events.append(_event("recovery", "Resource restored", f"{place} · {resource}", place))
            elif kind == "route":
                events.append(_event("recovery", "Route reopened", _corridor(world.routes[key]), key))
            else:
                events.append(_event("recovery", "Ship repaired", key, key))

    for item in world.construction_history:
        if item.start == world.time:
            facility = world.facilities[item.infrastructure_id]
            events.append(_event("construction", "Construction started",
                                 f"{facility.kind.replace('_', ' ')} · {facility.location}", facility.location))

    old_status = {m["id"]: m["status"] for m in previous.get("missions", ())}
    for mission in frame["missions"]:
        mid = mission["id"]
        old = assignments.get(mid)
        if old and mission["path"] and list(old.route_ids) != mission["path"]:
            path = mission["path"]
            stops = [mission["origin"], *(world.routes[edge].destination for edge in path)]
            events.append(_event("reroute", f"{mid} rerouted", " → ".join(stops), mid,
                                 path=path, previous_path=list(old.route_ids)))
        if mission["status"] == "failed" and old_status.get(mid) != "failed":
            events.append(_event("failure", f"{mid} failed", world.reasons.get(mid, "Mission failed"), mid))

    warnings = {(s["id"], w["resource"]) for s in previous.get("sites", ()) for w in s["shortages"]}
    for site in frame["sites"]:
        for warning in site["shortages"]:
            if (site["id"], warning["resource"]) not in warnings:
                events.append(_event("shortage", f"{site['id']} shortage forecast",
                                     f"{warning['resource']} · minute {warning['time']}", site["id"]))
    return events


def record(scenario, planner, *, private_events=None, outcome_seed=0):
    """Run the real engine and return self-contained JSON-compatible replay frames."""
    stream = tuple(private_events) if private_events is not None else None
    external = {e.id: e for e in (scenario.events if stream is None else stream)}
    world = Simulator(scenario, private_events=stream, outcome_seed=outcome_seed)
    frames = []
    assignments = {}
    audit_count = row_count = 0

    def capture(sim, policy, final=None):
        nonlocal audit_count, row_count
        # The engine first offers a safety checkpoint before processing minute zero.
        if sim.version == 0 and final is None:
            return
        if frames and frames[-1]["time"] == sim.time:
            return
        row_count += len(sim.routes) + len(sim.missions) + len(sim.ships) + sum(
            len(site.stock) + 1 for site in sim.sites.values())
        check(row_count <= 250_000, "replay too large, use a smaller scenario or shorter simulation horizon")
        result = final or sim.result(0, policy)
        # The result filters out obsolete reservations. Historical assignments
        # are useful only for comparing a previous path with a replacement.
        updated = {a.mission_id: a for a in result.plan.assignments}
        observation = sim.observation()
        frame = dict(time=sim.time, sites=_sites(sim, observation), ships=_ships(sim), metrics=_metrics(result),
                     missions=_missions(sim, updated, observation),
                     routes=[dict(id=e.id, origin=e.origin, destination=e.destination, available=e.available,
                                  travel_time=e.travel_time, fuel=e.fuel, risk=e.risk,
                                  capacity=e.capacity, reliability=e.reliability, distance=e.distance,
                                  wormhole=e.wormhole) for e in sim.routes.values()])
        frame["events"] = _events(sim, sim.audit[audit_count:], external,
                                  frames[-1] if frames else {}, frame, assignments)
        frames.append(frame)
        assignments.update(updated)
        audit_count = len(sim.audit)

    result = world.run(planner, checkpoint=capture)
    capture(world, planner, final=result)
    return dict(horizon=world.config.horizon, status=result.status,
                statistics={key: asdict(metric) for key, metric in result.statistics.items()},
                resources=list(world.resources), frames=frames)
