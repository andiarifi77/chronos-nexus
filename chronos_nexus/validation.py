"""Strict, dependency-free schema decoding shared by constructors and JSON IO."""

from dataclasses import fields, is_dataclass
from functools import lru_cache
from math import isfinite
from types import UnionType
from typing import Annotated, Literal, Union, get_args, get_origin, get_type_hints


class ValidationError(ValueError):
    """Invalid data, with an actionable field path."""


@lru_cache(maxsize=None)
def hints(cls):
    return get_type_hints(cls, include_extras=True)


def check(condition, message):
    if not condition:
        raise ValidationError(message)


def convert(value, annotation, path, *, decode=False):
    origin, args = get_origin(annotation), get_args(annotation)
    if origin is Annotated:
        value = convert(value, args[0], path, decode=decode)
        for rule in args[1:]:
            if rule == "nonnegative":
                check(value >= 0, f"{path}: must be nonnegative")
            elif rule == "positive":
                check(value > 0, f"{path}: must be positive")
            elif rule == "probability":
                check(0 <= value <= 1, f"{path}: must be in [0, 1]")
            elif rule == "id":
                check(bool(value.strip()), f"{path}: must not be blank")
        return value
    if origin in (Union, UnionType):
        for arg in args:
            try:
                return convert(value, arg, path, decode=decode)
            except ValidationError:
                pass
        raise ValidationError(f"{path}: does not match permitted types")
    if origin is Literal:
        check(any(type(value) is type(x) and value == x for x in args),
              f"{path}: expected one of {args}")
        return value
    if annotation is type(None):
        check(value is None, f"{path}: expected null")
        return value
    if annotation in (int, float, str, bool):
        valid = type(value) is annotation
        if annotation is float:
            valid = type(value) in (int, float)
        check(valid, f"{path}: expected {annotation.__name__}")
        if annotation is float:
            try:
                check(isfinite(value), f"{path}: must be finite")
            except OverflowError as exc:
                raise ValidationError(f"{path}: number too large") from exc
        return value
    if origin is tuple:
        check(isinstance(value, tuple) or (decode and isinstance(value, list)),
              f"{path}: expected array")
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(convert(v, args[0], f"{path}[{i}]", decode=decode)
                         for i, v in enumerate(value))
        check(len(value) == len(args), f"{path}: wrong array length")
        return tuple(convert(v, t, f"{path}[{i}]", decode=decode)
                     for i, (v, t) in enumerate(zip(value, args)))
    if origin is dict:
        check(type(value) is dict, f"{path}: expected object")
        return {convert(k, args[0], path, decode=decode):
                convert(v, args[1], f"{path}.{k}", decode=decode)
                for k, v in value.items()}
    if is_dataclass(annotation):
        if isinstance(value, annotation):
            value.validate()
            return value
        check(decode and type(value) is dict, f"{path}: expected {annotation.__name__} object")
        expected = hints(annotation)
        check(not (value.keys() - expected.keys()),
              f"{path}: unknown fields {sorted(value.keys() - expected.keys())}")
        from dataclasses import MISSING
        for field in fields(annotation):
            check(field.name in value or field.default is not MISSING or
                  field.default_factory is not MISSING,
                  f"{path}.{field.name}: required field missing")
        try:
            return annotation(**{k: convert(v, expected[k], f"{path}.{k}", decode=True)
                                 for k, v in value.items()})
        except ValidationError as exc:
            raise ValidationError(f"{path}: {exc}") from exc
    raise TypeError(f"Unsupported schema type: {annotation}")


class Model:
    __slots__ = ()

    def __post_init__(self):
        self.validate()

    def validate(self):
        for name, annotation in hints(type(self)).items():
            convert(getattr(self, name), annotation, f"{type(self).__name__}.{name}")
        self._validate()

    def _validate(self):
        pass
