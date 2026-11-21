"""Seeded, record-streaming dataset generation. Future events stay in a private file."""

from dataclasses import dataclass, asdict
import hashlib
import json
from pathlib import Path
import random
import shutil
import tempfile

from .io import to_data, load, loads
from .models import (Configuration, Event, Infrastructure, Inventory, Location, Mission,
                     Rate, Resource, Route, ScoreScales, Spacecraft)
from .validation import check

PRESETS = {"small": (100, 500, 50), "medium": (1000, 10000, 500),
           "large": (10000, 100000, 5000), "extreme": (100000, 1000000, 50000)}
RESOURCES = ("food", "water", "energy", "fuel", "medicine", "rare_minerals", "construction_materials")
KINDS = ("energy_plant", "farm", "hospital", "factory", "defense_system",
         "research_station", "spaceport", "mining_facility")


@dataclass(frozen=True)
class DatasetConfig:
    planets: int = 100
    routes: int = 500
    missions: int = 50
    ships: int = 20
    events: int = 24
    facilities: int = 16
    seed: int = 0
    topology: str = "connected"
    shortages: bool = False
    tight_deadlines: bool = False
    event_seed: int | None = None

    def __post_init__(self):
        for name in ("planets", "routes", "missions", "ships", "events", "facilities", "seed"):
            check(type(getattr(self, name)) is int, f"{name}: integer required")
        check(self.planets >= 4, "at least four planets required")
        check(self.routes >= self.planets + (2 if self.topology == "bottleneck" else 0),
              "route budget too small for requested topology")
        check(self.missions >= 0 and self.events >= 0 and self.facilities >= 0 and self.ships >= 1,
              "invalid entity count")
        check(self.topology in ("connected", "disconnected", "bottleneck"), "unknown topology")
        check(type(self.shortages) is bool and type(self.tight_deadlines) is bool, "flags must be boolean")
        check(self.event_seed is None or type(self.event_seed) is int,"event_seed must be an integer")

    @classmethod
    def preset(cls, name, **options):
        check(name in PRESETS, "unknown dataset size")
        n, e, m = PRESETS[name]
        return cls(n, e, m, max(10, m // 3), max(24, m // 5), max(16, n // 10), **options)


def _rng(seed, stream):
    digest = hashlib.sha256(f"chronos-generator-v1:{seed}:{stream}".encode()).digest()
    return random.Random(int.from_bytes(digest, "big"))


def resources():
    return (Resource(r, "unit", 1, 3 if r in ("food", "water", "medicine") else 1,
                     r in ("food", "water")) for r in RESOURCES)


def configuration(c):
    scale = max(1, c.planets * 1000)
    return Configuration(ScoreScales(scale, scale, scale, scale, scale, scale,
                         {r: 1 for r in RESOURCES}, {"rare_minerals": 1}), c.planets * 100)


def _location(id, kind, rng, shortages=False):
    inventories = {}
    for r in RESOURCES:
        deficit = shortages and r in ("food", "water")
        inventories[r] = Inventory(5 if deficit else rng.randint(200, 800), 2000,
                                  Rate(0 if deficit else rng.randint(1, 8)), Rate(rng.randint(1, 5)))
    return Location(id, kind, tuple(rng.randint(0, 10000) for _ in range(3)),
                    rng.randint(50, 1000), inventories, rng.randint(0, 5), rng.randint(0, 5),
                    rng.randint(1, 5), True,
                    {"food": 20, "water": 20} if kind == "colony" else {})


def locations(c):
    rng = _rng(c.seed, "locations")
    for i in range(c.planets):
        yield _location(f"p{i}", "planet", rng, c.shortages and i % 2 == 1)


def routes(c):
    rng = _rng(c.seed, "routes")
    n, split = c.planets, c.planets // 2
    for i in range(c.routes):
        if i < n:
            a = i
            if c.topology == "connected":
                b = (i + 1) % n
            else:
                lo, hi = (0, split) if i < split else (split, n)
                b = lo + (i - lo + 1) % (hi - lo)
        elif c.topology == "bottleneck" and i < n + 2:
            a, b = (0, split) if i == n else (split, 0)
        else:
            a = rng.randrange(n)
            lo, hi = (0, n) if c.topology == "connected" else ((0, split) if a < split else (split, n))
            b = lo + (a - lo + rng.randrange(1, hi - lo)) % (hi - lo)
        wormhole = i % 20 == 0
        yield Route(f"r{i}", f"p{a}", f"p{b}", rng.randint(10, 1000),
                    1 if wormhole else rng.randint(10, 120), rng.randint(1, 25),
                    rng.randint(0, 20) / 100, 1 if c.topology == "bottleneck" and n <= i < n+2 else 500,
                    .99, wormhole=wormhole)


def spacecraft(c):
    rng = _rng(c.seed, "ships")
    for i in range(c.ships):
        yield Spacecraft(f"s{i}", f"p{rng.randrange(c.planets)}", 100, 500,
                         1, 500, 0, .99, 1, ("medical",))


def missions(c):
    rng = _rng(c.seed, "missions")
    for i in range(c.missions):
        a = rng.randrange(c.planets)
        b = (a + rng.randrange(1, c.planets)) % c.planets
        r = RESOURCES[i % len(RESOURCES)]
        yield Mission(f"m{i}", f"p{a}", f"p{b}", r, rng.randint(10, 100),
                      1 if c.tight_deadlines else rng.randint(300, 3000), rng.randint(1, 5),
                      rng.randint(1, 5), ("medical",) if r == "medicine" else ())


def infrastructure(c):
    effects = ("energy", "food", "medicine", "construction_materials", None, None, None, "rare_minerals")
    for i in range(c.facilities):
        kind, resource = KINDS[i % 8], effects[i % 8]
        yield Infrastructure(f"f{i}", f"p{i % c.planets}", kind, 50 + i % 100, 60,
                             {resource: Rate(2)} if resource else {}, {}, 10 if kind == "hospital" else 0,
                             1, 1 if kind == "research_station" else 0,
                             1 if kind == "defense_system" else 0, kind == "spaceport")


def events(c):
    rng = _rng(c.seed if c.event_seed is None else c.event_seed, "events")
    kinds = ("wormhole_collapse", "route_unavailable", "pirate_blockade", "spacecraft_destroyed",
             "emergency_medicine", "production_decrease", "new_colony", "population_increase",
             "resource_unavailable", "new_mission", "route_danger_increase", "mechanical_failure")
    for i in range(c.events):
        kind, time = kinds[i % 12], 10 + i * 5
        # Keep all events inside the default 30-day horizon, even at extreme scale.
        time = min(time, 40000)
        target, payload, severity = "p0", {}, 1
        if kind in ("wormhole_collapse", "route_unavailable", "pirate_blockade", "route_danger_increase"):
            target = "r0" if kind == "wormhole_collapse" else f"r{1 + i % (c.routes-1)}"
            if kind == "route_danger_increase": severity = .9
            if kind in ("route_unavailable", "pirate_blockade"): payload["recovery_time"] = time + 30
        elif kind in ("spacecraft_destroyed", "mechanical_failure"):
            target = f"s{(i // 12) % c.ships}" if kind == "spacecraft_destroyed" else f"s{c.ships-1}"
            if kind == "mechanical_failure": payload["recovery_time"] = time + 20
        elif kind in ("emergency_medicine", "new_mission"):
            target = f"event_m{i}"
            payload["mission"] = Mission(target, "p0", "p1", "medicine" if kind == "emergency_medicine" else "food",
                                         30, time + 60, 10, 10, release_time=time)
        elif kind == "new_colony":
            target = f"colony{i}"
            payload["colony"] = _location(target, "colony", rng, True)
            payload["routes"] = (Route(f"event_r{i}", "p0", target, 20, 10, 5, .1, 200, .99),)
        elif kind == "population_increase": payload["population_delta"] = 200
        else:
            payload["resource"] = "food"
            if kind == "production_decrease": severity = .6
            else: payload["recovery_time"] = time + 20
        yield Event(f"e{i:08d}", time, kind, target, severity, **payload)


def _array(handle, records):
    handle.write("[")
    for i, record in enumerate(records):
        if i: handle.write(",")
        handle.write(json.dumps(to_data(record), separators=(",", ":"), allow_nan=False))
    handle.write("]")


def generate(destination, config):
    """Write a complete bundle atomically. O(1) auxiliary records, O(output size) disk."""
    destination = Path(destination)
    check(not destination.exists(), "destination exists; choose a new directory")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".chronos-", dir=destination.parent))
    try:
        with (temporary / "initial.json").open("w", encoding="utf-8", newline="\n") as out:
            header = {"schema_version": 1, "planet_count": config.planets, "route_count": config.routes,
                      "configuration": to_data(configuration(config))}
            out.write(json.dumps(header, separators=(",", ":"))[:-1])
            for name, records in (("resources", resources()), ("locations", locations(config)),
                                  ("routes", routes(config)), ("spacecraft", spacecraft(config)),
                                  ("fleets", ()), ("missions", missions(config)),
                                  ("infrastructure", infrastructure(config)), ("events", ())):
                out.write(f',"{name}":')
                _array(out, records)
            out.write("}\n")
        with (temporary / "events.private.jsonl").open("w", encoding="utf-8", newline="\n") as out:
            for event in events(config):
                out.write(json.dumps(to_data(event), separators=(",", ":")) + "\n")
        manifest = {"generator_version": 1, "config": asdict(config), "files": {}}
        for name in ("initial.json", "events.private.jsonl"):
            digest = hashlib.sha256()
            with (temporary / name).open("rb") as inp:
                for block in iter(lambda: inp.read(1024 * 1024), b""): digest.update(block)
            manifest["files"][name] = {"sha256": digest.hexdigest(), "bytes": (temporary / name).stat().st_size}
        (temporary / "manifest.private.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        temporary.rename(destination)
    except BaseException:
        shutil.rmtree(temporary)
        raise
    return manifest


def load_initial(directory):
    """Public initial input only; never reads the seed manifest or private event file."""
    return load(Path(directory) / "initial.json")


def read_private_events(directory):
    """Simulator/evaluation-only iterator; do not pass this object to a planner."""
    with (Path(directory) / "events.private.jsonl").open(encoding="utf-8") as inp:
        for line in inp:
            yield loads(line, Event)
