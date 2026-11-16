# Version 1 data contract and Phase 2 usage

Python 3.11+; standard library only at runtime and for tests. Run from the repository root:

```sh
python -m chronos_nexus --version
python -m chronos_nexus validate examples/minimal.json
python -m chronos_nexus inspect examples/minimal.json
python -m chronos_nexus normalize examples/minimal.json normalized.json
python -m unittest discover -v
```

Optional installation: `python -m pip install .` installs the `chronos-nexus` console command using setuptools. Build tooling may need downloading; direct module execution needs no installation. Exit status 0 means success; 2 means invalid input, CLI usage, or IO error. Errors go to stderr. The CLI does not yet simulate or optimize.

## Executable schemas

The authoritative schemas are Python dataclasses in `chronos_nexus/models.py`, `scenario.py`, and `output.py`. `validation.py` interprets their type annotations for strict JSON decoding and direct constructor checks. Unknown fields, missing required fields, duplicate JSON keys, booleans masquerading as integers, non-finite numbers, invalid probabilities, and bad references are rejected. This is a custom typed schema, not a claim of JSON Schema standard conformance.

`examples/minimal.json` is a hand-authored demonstration fixture (one planet, one colony, paired routes, one ship and mission), not the Phase 3 generator or evaluation dataset. Optional fields get documented dataclass defaults. Serialization writes canonical field names and defaults. Rates are `{ "numerator": 1, "denominator": 3 }`, never floating-point quantities. Three-dimensional coordinates are mandatory; use zero z for 2D data.

Scenario fields: `schema_version`, `planet_count`, `route_count`, `configuration`, `resources`, `locations`, `routes`, `spacecraft`, `fleets`, `missions`, `infrastructure`, `events`. All arrays are required but may be empty. Counts refer to initial records; planet_count excludes colonies/stations. IDs are scoped per entity type. Resource names are extensible, with `energy` and `medicine` reserved for their specific effects/event semantics. Resource units/scales must be declared. The seven brief resource categories are representable without hardcoded restriction to them.

Initial spacecraft are located at nodes. In-transit runtime states and reservations belong to Phase 4. Model dataclasses are frozen and slotted; contained resource dictionaries are ordinary mutable mappings, so consumers must not mutate them behind validation. `dumps` revalidates before writing; do not treat model references as secure read-only planner snapshots. Future observer snapshots are still Phase 4 work.

Infrastructure energy impact is derived from the `energy` entries in production/consumption vectors rather than accepting a second contradictory field. Optional material quantities are explicit. Negative rate deltas are permitted if the individual candidate leaves the site's initial rate nonnegative; combined projects require later feasibility checks. Population impact is nonnegative under the Phase 1 population-addition default.

All 12 event kinds have typed payload fields. Mission events carry a Mission, new-colony events carry a Location and optional Route tuple, resource events name a resource, and population events specify population_delta. For production decreases severity is the removed fraction; for danger increases it is the new risk level. Other event severities are metadata; payload/availability semantics determine action. Recovery times are optional and strictly later. Definitions are checked in chronological `(time,id)` order; future colony references cannot precede creation. A scenario is simulator input and includes private events; it must never be passed wholesale to a future planner.

Result fields: `schema_version`, `status`, `plan`, `civilization_score`, `statistics`. Plan embeds assignments (including route selections), allocations, mission schedule, construction, predicted shortages, and replanning records. This covers the ten output categories without duplicating assignments or routes at the top level. Statistics require all 19 named metric keys; unknown measurements must be null with a reason. `python -m chronos_nexus validate result.json --kind result` validates this envelope. Result validation is structural/domain validation, **not** proof of operational feasibility or an implemented simulation. That validator and result production arrive in Phase 4.

## Graph API and guarantees

`DynamicGraph(nodes, routes)` stores a sparse directed multigraph. `outgoing(id)` and `incoming(id)` iterate stable edge IDs, optionally filtering availability. `edge(id)` reconstructs an immutable Route record. `add_node`, `add_routes`, `set_available`, and `update_edge` modify the graph. Nodes/endpoints/edge IDs are never renumbered; removal is represented by availability=false. Opposite directed arcs are paired using reciprocal `reverse_id` fields and must be inserted together. Their availability and capacity are independent. Parallel edges and self-loops are supported; self-loop reverse pairs still need two distinct edge IDs.

Numeric edge data use `array('Q')`/`array('d')` and bytearrays; non-default distributions and reverse links use sparse dictionaries. Integer travel/fuel/capacity values must fit unsigned 64-bit graph columns. External IDs and node adjacency incur Python overhead. Bulk JSON decoding and Scenario records coexist with graph construction, so this is not yet a demonstrated million-edge memory solution. Phase 12 measures actual peak memory; Phase 3 may require a streaming loader.

Graph version increments once per inserted node, nonempty route batch, or effective edge update. New edges have version zero; each effective edge change increments its version. No-op updates do not invalidate caches. Invalid batches/updates are rejected before mutation for validation errors (not a transactional guarantee against process termination or MemoryError). Pair metadata and endpoints are immutable. API is single-threaded; iterators must not be used across structural mutation.

Expected dictionary lookup and single-edge update cost is O(1) plus bounded Route validation, or O(k) for k distribution entries. Incident-edge iteration is O(degree); insertion is O(batch size plus distribution entries); all graph storage is O(V+E+distribution entries), excluding ID string lengths. Hash-table pathological worst cases can be linear. `assert_consistent` is O(V+E+distribution entries) expected time and O(E) temporary memory; use as a diagnostic, not after every update. No dense adjacency matrix or all-pairs cache is allocated.
