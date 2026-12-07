"""Export a completed simulation for offline playback, without a web server."""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from .datasets import load_initial, read_private_events
from .io import load
from .replay import record
from .runner import make_planner
from .validation import check


def export(args):
    source = Path(args.input)
    destination = Path(args.output).absolute()
    check(destination.suffix.lower() == ".html", "replay output must be an .html file")
    check(source.resolve() != destination.resolve(), "choose a separate replay output file")
    files = [source / "initial.json", source / "events.private.jsonl"] if source.is_dir() else [source]
    check(sum(path.stat().st_size for path in files) <= 8 * 2**20,
          "replay supports small scenarios up to 8 MiB; use simulate for larger inputs")
    scenario = load_initial(source) if source.is_dir() else load(source)
    private = read_private_events(source) if source.is_dir() else None
    planner = make_planner(vars(args), scenario)
    replay = record(scenario, planner, private_events=private, outcome_seed=args.outcome_seed)
    replay["scheduler"] = args.scheduler
    # Escape the HTML end-tag opener even inside quoted JSON strings.
    data = json.dumps(replay, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    viewer = Path(__file__).with_name("viewer")
    page = (viewer / "index.html").read_text(encoding="utf-8")
    for name in ("style.css", "map.js", "player.js"):
        page = page.replace("{{" + name + "}}", (viewer / name).read_text(encoding="utf-8"))
    page = page.replace("{{data}}", data)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=destination.parent, delete=False) as tmp:
        staging = Path(tmp.name)
    try:
        staging.write_text(page, encoding="utf-8")
        staging.replace(destination)
    finally:
        staging.unlink(missing_ok=True)
    return destination
