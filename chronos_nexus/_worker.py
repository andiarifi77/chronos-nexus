"""Private gated process entry. Input is opened only after parent containment."""

import json
import sys
from pathlib import Path
from time import perf_counter


def main():
    # Parent assigns the OS job/group before releasing this gate.
    request = json.loads(sys.stdin.readline())
    from .process_limits import set_posix_memory
    set_posix_memory(request["worker_memory_bytes"])
    from .runner import execute,atomic_result,atomic_metadata
    from .runtime import RunLimit
    from .validation import ValidationError
    directory = Path(request["directory"])
    atomic_metadata(dict(memory_limit_established=True),directory/"containment.json")
    try:
        result,guard = execute(request["args"],start=request["start"],
            checkpoint_path=directory/"checkpoint.json",configuration_path=directory/"configuration.json",
            kernel_memory_overhead=request["parent_memory_bytes"])
        atomic_result(guard.annotate(result),directory/"final.json",guard,output=True)
        atomic_metadata(dict(status=result.status,score=result.civilization_score,
            completed=result.statistics["completed_missions"].value,finished=perf_counter()),directory/"done.json")
    except (MemoryError,RunLimit) as exc:
        atomic_metadata(dict(status="resource_limit",reason=type(exc).__name__+": "+str(exc)),directory/"done.json")
        return 3
    except (ValidationError,OSError,UnicodeError) as exc:
        atomic_metadata(dict(status="invalid",reason=str(exc)),directory/"done.json")
        return 2
    return 0


if __name__ == "__main__": raise SystemExit(main())
