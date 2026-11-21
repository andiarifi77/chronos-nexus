"""Optional, separately measurable reuse of exact reverse travel lower bounds.

Only bound tables survive; route labels, stock, reservations and schedules do not.
An O(E) signature check deliberately trades invalidation simplicity for scan cost.
"""


class BoundTables(dict):
    def __init__(self):
        super().__init__()
        self.signature = None
        self.retained = set()

    def prepare(self, routes, statistics, reuse):
        self.retained.clear()
        if not reuse:
            self.clear()
            self.signature = None
            return
        signature = tuple((e.id,e.origin,e.destination,e.available,e.reliability>0,
                           e.travel_time,e.fuel,e.capacity) for e in routes)
        statistics["bound_signature_edges"] += len(routes)
        if signature != self.signature:
            if self.signature is not None: statistics["bound_invalidations"] += 1
            self.clear()
        else:
            self.retained = set(self)-{"graph"}
        self.signature = signature
        # Graph edges must be fresh even when only risk/price metadata changed.
        self.pop("graph",None)
