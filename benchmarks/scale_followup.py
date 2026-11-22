"""Repeat the scale audit on the original Phase 12 inputs and retain each full result."""

import argparse
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from benchmarks import phase12


def measure(destination):
    destination.mkdir(parents=True, exist_ok=False)
    phase12.write(destination / "hardware.json", phase12.hardware())
    phase12.write(destination / "source.json", phase12.source())
    # one_run verifies every input hash against its recorded Phase 12 manifest.
    original = phase12.OUTPUT
    try:
        with TemporaryDirectory(dir=phase12.DATA.parent) as scratch:
            phase12.OUTPUT = Path(scratch)
            shutil.copytree(original / "inputs", phase12.OUTPUT / "inputs")
            for seconds, planning, scales in (
                (30, .25, phase12.SCALES), (120, 10, ("small", "extreme"))
            ):
                group = f"budget-{seconds}"
                for scale in scales:
                    record = phase12.one_run(scale, "adaptive", 0, budget=seconds,
                                             planning=planning, group=group)
                    files = phase12.OUTPUT / group / f"{scale}-adaptive-0-optimized"
                    stem = f"{scale}-{seconds}"
                    with ZipFile(destination / (stem + ".zip"), "w", ZIP_DEFLATED) as archive:
                        for path in sorted(files.iterdir()):
                            if path.name != "record.json":
                                archive.write(path, path.name)
                    phase12.write(destination / (stem + ".json"), record)
    finally:
        phase12.OUTPUT = original


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, default=phase12.DATA.parent / "scale-followup")
    measure(cli.parse_args().output)
