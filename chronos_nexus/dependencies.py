"""Incrementally maintained reverse indexes for committed decisions."""

from collections import defaultdict, deque


class DependencyIndex:
    def __init__(self):
        self.forward = {}
        self.reverse = defaultdict(set)
        self.parents = {}
        self.children = defaultdict(set)
        self.updates = 0
        self.links_visited = 0

    def put(self, owner, keys, parents=()):
        self.remove(owner)
        self.forward[owner] = frozenset(keys)
        self.parents[owner] = frozenset(parents)
        for key in self.forward[owner]: self.reverse[key].add(owner)
        for parent in self.parents[owner]: self.children[parent].add(owner)
        self.updates += len(self.forward[owner]) + len(self.parents[owner])

    def remove(self, owner):
        for key in self.forward.pop(owner, ()):
            bucket = self.reverse[key]
            bucket.discard(owner)
            if not bucket: del self.reverse[key]
            self.updates += 1
        for parent in self.parents.pop(owner, ()):
            self.children[parent].discard(owner)
            if not self.children[parent]: del self.children[parent]
        # Children may still depend on a completed/removed predecessor. Keep
        # their reverse links until those children are themselves removed.

    def affected(self, keys):
        found = set()
        for key in keys:
            rows = self.reverse.get(key, ())
            self.links_visited += len(rows)
            found.update(rows)
        return found

    def descendants(self, roots):
        found, queue = set(roots), deque(roots)
        while queue:
            for child in self.children.get(queue.popleft(), ()):
                self.links_visited += 1
                if child not in found:
                    found.add(child)
                    queue.append(child)
        return found

    def assert_consistent(self):
        assert all(owner in self.reverse[key] for owner, keys in self.forward.items() for key in keys)
        assert all(key in self.forward[owner] for key, owners in self.reverse.items() for owner in owners)
        assert all(owner in self.children[parent] for owner, parents in self.parents.items() for parent in parents)
        assert all(parent in self.parents[owner] for parent, children in self.children.items() for owner in children)


def job_keys(job, missions, routes, reservations=(), *, first_step=0):
    keys = {("ship", s) for s in job.spacecraft_ids}
    if job.fleet_id is not None: keys.add(("fleet", job.fleet_id))
    for mid in job.cargo_assignments:
        m = missions[mid]
        keys.update((("mission", mid), ("location", m.origin), ("location", m.destination),
                     ("inventory", (m.origin, m.cargo_type)), ("inventory", (m.destination, m.cargo_type)),
                     ("promise", mid)))
    for step in job.steps[first_step:]:
        keys.add(("location", step.location))
        if step.kind == "travel":
            keys.update((("route", step.route_id), ("occupancy", step.route_id),
                         ("location", routes[step.route_id].destination)))
        elif step.kind == "refuel": keys.add(("inventory", (step.location, "fuel")))
    for r in reservations:
        if r.owner == job.id: keys.add(("reservation", r))
    return keys


def opportunity_jobs(observation, jobs, keys):
    """Conservative component scope: disconnected work cannot exploit a change."""
    adjacent = defaultdict(set)
    routes = {e.id:e for e in observation.routes}
    for e in routes.values():
        adjacent[e.origin].add(e.destination)
        adjacent[e.destination].add(e.origin)
    seeds = set()
    for kind,key in keys:
        if kind=="location": seeds.add(key)
        elif kind=="inventory": seeds.add(key[0])
        elif kind in ("route","occupancy") and key in routes:
            seeds.update((routes[key].origin,routes[key].destination))
    if not seeds: return list(jobs)
    seen,queue = set(seeds),deque(seeds)
    while queue:
        for v in adjacent[queue.popleft()]:
            if v not in seen: seen.add(v); queue.append(v)
    return [j for j in jobs if j.steps[0].location in seen]
