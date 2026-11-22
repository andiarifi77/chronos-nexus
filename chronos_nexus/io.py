"""Strict JSON input/output. Reject unknown keys, duplicate keys, NaN, and Infinity."""

from dataclasses import fields, is_dataclass
import json
from pathlib import Path

from .scenario import Scenario
from .validation import ValidationError, convert


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValidationError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _constant(value):
    raise ValidationError(f"non-finite JSON number: {value}")


def loads(text, model=Scenario):
    try:
        raw = json.loads(text, object_pairs_hook=_pairs, parse_constant=_constant)
        return convert(raw, model, "$", decode=True)
    except ValidationError:
        raise
    except (ValueError, RecursionError) as exc:
        # json.loads also raises plain ValueError for Python's integer-digit
        # limit. Keep malformed/unsupported input on the validation-error path.
        raise ValidationError(f"invalid JSON: {exc}") from exc


def to_data(value):
    if is_dataclass(value):
        return {f.name: to_data(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, tuple):
        return [to_data(v) for v in value]
    if isinstance(value, dict):
        return {k: to_data(v) for k, v in value.items()}
    return value


def dumps(value):
    value.validate()
    return json.dumps(to_data(value), indent=2, allow_nan=False) + "\n"


def load(path, model=Scenario):
    path = Path(path)
    if model is Scenario and path.stat().st_size >= 1024 * 1024:
        from .stream_input import read_scenario
        with path.open(encoding="utf-8-sig") as stream:
            return read_scenario(stream)
    return loads(path.read_text(encoding="utf-8-sig"), model)


def save(value, path):
    Path(path).write_text(dumps(value), encoding="utf-8")
