"""Geographic candidate reduction for the adaptive controller under load."""

from collections import defaultdict
from dataclasses import dataclass
from heapq import nsmallest


@dataclass(frozen=True)
class Region:
    locations: tuple
    location_ids: frozenset
    routes: tuple
    ships: tuple
    facilities: tuple

    @classmethod
    def choose(cls, sim):
        # Only initially observable physical inputs participate in selection.
        ships = [s for s in sim.ships.values() if s.id not in sim.coordinated_members]
        staffed = {s.location for s in ships}
        projects = defaultdict(list)
        for f in sim.facilities.values():
            projects[f.location].append(f)
        def rank(site):
            return (site not in staffed, not bool(projects.get(site)), site)
        anchor = min(sim.sites, key=rank)
        def outgoing(site):
            if hasattr(sim.routes, "outgoing"):
                return sim.routes.outgoing(site)
            return (e for e in sim.routes.values() if e.origin == site)
        nearby = {e.destination for e in outgoing(anchor) if e.available}
        ids = [anchor, *nsmallest(5, nearby - {anchor}, key=rank)]
        if not any(projects.get(v) for v in ids) and projects:
            ids.append(min(projects, key=rank))
        sites = frozenset(ids)
        # Capping even parallel arcs keeps preparation on dense maps bounded.
        edges = nsmallest(32, (e for site in ids for e in outgoing(site) if e.destination in sites),
                          key=lambda e: (not e.available, e.travel_time, e.fuel, e.id))
        return cls(tuple(ids), sites, tuple(e.id for e in edges),
                   tuple(s.id for s in ships if s.location in sites)[:4],
                   tuple(f.id for v in ids for f in projects.get(v, ()))[:8])
