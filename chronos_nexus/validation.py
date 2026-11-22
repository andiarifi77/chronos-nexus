"""Strict, dependency-free schema decoding shared by constructors and JSON IO."""

from dataclasses import MISSING, fields, is_dataclass
from functools import lru_cache
from math import isfinite
from types import UnionType
from typing import Annotated, Literal, Union, get_args, get_origin, get_type_hints


class ValidationError(ValueError):
    """Invalid data, with an actionable field path."""


@lru_cache(maxsize=128)
def hints(cls):
    return get_type_hints(cls, include_extras=True)


@lru_cache(maxsize=256)
def shape(annotation):
    """Cache schema metadata only; mutable model values are always rechecked."""
    return get_origin(annotation), get_args(annotation)


@lru_cache(maxsize=128)
def model_fields(cls):
    return fields(cls)


def decoded_model(cls, raw, path):
    """Every child has its schema checked exactly once during JSON decoding."""
    annotations = hints(cls)
    unknown = raw.keys() - annotations.keys()
    if unknown:
        raise ValidationError(f"{path}: unknown fields {sorted(unknown)}")
    instance = object.__new__(cls)
    for field in model_fields(cls):
        name = field.name
        if name in raw:
            value = convert(raw[name], annotations[name], f"{path}.{name}", decode=True)
        elif field.default is not MISSING:
            value = field.default
        elif field.default_factory is not MISSING:
            value = field.default_factory()
        else:
            raise ValidationError(f"{path}.{name}: required field missing")
        object.__setattr__(instance, name, value)
    instance._validate()
    return instance


def check(condition, message):
    if not condition:
        raise ValidationError(message)


def convert(value, annotation, path, *, decode=False):
    # Primitive leaves are the common case. No typing introspection or eager
    # error-message formatting is necessary on their successful validation path.
    if annotation is int or annotation is float or annotation is str or annotation is bool:
        valid = type(value) is annotation or (annotation is float and type(value) is int)
        if not valid:
            raise ValidationError(f"{path}: expected {annotation.__name__}")
        if annotation is float:
            try:
                if not isfinite(value): raise ValidationError(f"{path}: must be finite")
            except OverflowError as exc:
                raise ValidationError(f"{path}: number too large") from exc
        return value
    origin, args = shape(annotation)
    if origin is Annotated:
        value = convert(value, args[0], path, decode=decode)
        for rule in args[1:]:
            if rule == "nonnegative":
                if value < 0: raise ValidationError(f"{path}: must be nonnegative")
            elif rule == "positive":
                if value <= 0: raise ValidationError(f"{path}: must be positive")
            elif rule == "probability":
                if not 0 <= value <= 1: raise ValidationError(f"{path}: must be in [0, 1]")
            elif rule == "id":
                if not value.strip(): raise ValidationError(f"{path}: must not be blank")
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
    if origin is tuple:
        check(isinstance(value, tuple) or (decode and isinstance(value, list)),
              f"{path}: expected array")
        if len(args) == 2 and args[1] is Ellipsis:
            if not decode:
                for i,v in enumerate(value): convert(v,args[0],f"{path}[{i}]")
                return value
            return tuple(convert(v, args[0], f"{path}[{i}]", decode=decode)
                         for i, v in enumerate(value))
        check(len(value) == len(args), f"{path}: wrong array length")
        if not decode:
            for i,(v,t) in enumerate(zip(value,args)): convert(v,t,f"{path}[{i}]")
            return value
        return tuple(convert(v, t, f"{path}[{i}]", decode=decode)
                     for i, (v, t) in enumerate(zip(value, args)))
    if origin is dict:
        check(type(value) is dict, f"{path}: expected object")
        if not decode:
            for k,v in value.items():
                convert(k,args[0],path)
                convert(v,args[1],f"{path}.{k}")
            return value
        return {convert(k, args[0], path, decode=decode):
                convert(v, args[1], f"{path}.{k}", decode=decode)
                for k, v in value.items()}
    if is_dataclass(annotation):
        if isinstance(value, annotation):
            value.validate()
            return value
        check(decode and type(value) is dict, f"{path}: expected {annotation.__name__} object")
        try:
            return decoded_model(annotation, value, path)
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
