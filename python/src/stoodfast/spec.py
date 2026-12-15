"""The shared action spec (spec/actions.json), bundled with the package.

The same file drives the TypeScript package and the hosted Worker, so tool
names, descriptions, input schemas and status meanings cannot drift apart.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from importlib import resources

from .errors import InvalidInput, NotFound


@lru_cache(maxsize=1)
def load() -> dict:
    text = resources.files("stoodfast").joinpath("data/actions.json").read_text(encoding="utf-8")
    return json.loads(text)


@lru_cache(maxsize=1)
def constants() -> dict:
    """The shared constants table (spec/constants.json): name -> {"value", "from"}."""
    text = resources.files("stoodfast").joinpath("data/constants.json").read_text(encoding="utf-8")
    return json.loads(text)["constants"]


def action(name: str) -> dict:
    for a in load()["actions"]:
        if a["name"] == name or a.get("cli") == name:
            return a
    raise InvalidInput(f"unknown action {name!r}", hint="actions: " + ", ".join(a["name"] for a in load()["actions"]))


def status_info(status: str) -> dict:
    return load()["statuses"].get(status) or load()["statuses"]["unknown"]


def data_license() -> dict:
    return load()["license"]["data"]


def notice() -> str:
    return load()["notice"]


ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,127}$")


def check_id(value, what: str = "id") -> str:
    """A formula or claim id: lower-case letters, digits and hyphens only.

    Everything that becomes part of a URL or a file path passes through here,
    so path characters ('/', '..', '%', backslashes, NULs) can never reach either.
    """
    if not isinstance(value, str) or not ID_RE.match(value):
        shown = repr(value)[:80]
        raise InvalidInput(f"{what} {shown} is not a valid Stoodfast id",
                           hint="ids are lower-case letters, digits and hyphens, for example hall-factor")
    if value in reserved_ids():
        # the name of one of the site's own files (index, catalog, ...): never a record, so nothing is fetched
        raise NotFound(f"no formula or audit has the id {value!r}", hint="search_formulas finds ids")
    return value


@lru_cache(maxsize=1)
def reserved_ids() -> frozenset:
    return frozenset(load()["reserved_ids"]["ids"])


def validate_args(name: str, args: dict) -> dict:
    """Check arguments against the action's input schema (the subset of JSON
    Schema the spec uses) and fill defaults. Returns a new dict."""
    schema = action(name)["inputSchema"]
    if not isinstance(args, dict):
        raise InvalidInput("arguments must be an object")
    props = schema.get("properties", {})
    out = {}
    for key, value in args.items():
        if key not in props:
            raise InvalidInput(f"unknown argument {key[:60]!r} for {name}", hint="arguments: " + ", ".join(props))
        if value is None:
            continue
        out[key] = _check(key, value, props[key])
    for key in schema.get("required", []):
        if key not in out:
            raise InvalidInput(f"missing argument {key!r} for {name}")
    for key, p in props.items():
        if key not in out and "default" in p:
            out[key] = p["default"]
    return out


def _check(key: str, value, p: dict):
    t = p.get("type")
    types = t if isinstance(t, list) else [t]
    if "integer" in types and isinstance(value, str) and re.fullmatch(r"-?\d{1,9}", value):
        value = int(value)                                    # command-line and query-string values arrive as text
    if "boolean" in types and isinstance(value, str) and value in ("true", "false"):
        value = value == "true"
    ok = False
    for one in types:
        if one == "string" and isinstance(value, str):
            ok = True
        elif one == "boolean" and isinstance(value, bool):
            ok = True
        elif one == "integer" and isinstance(value, int) and not isinstance(value, bool):
            ok = True
        elif one == "number" and isinstance(value, (int, float)) and not isinstance(value, bool):
            ok = True
        elif one == "object" and isinstance(value, dict):
            ok = True
        elif one == "array" and isinstance(value, list):
            ok = True
    if not ok:
        raise InvalidInput(f"argument {key!r} must be of type {t}")
    if isinstance(value, str):
        if len(value) > p.get("maxLength", 100_000):
            raise InvalidInput(f"argument {key!r} is too long (limit {p['maxLength']} characters)")
        if "pattern" in p and not re.match(p["pattern"], value):
            raise InvalidInput(f"argument {key!r} has an invalid form",
                               hint="ids are lower-case letters, digits and hyphens, for example hall-factor")
    if "enum" in p and value not in p["enum"]:
        raise InvalidInput(f"argument {key!r} must be one of {p['enum']}")
    if isinstance(value, int) and not isinstance(value, bool) and "integer" in types:
        if "minimum" in p and value < p["minimum"]:
            raise InvalidInput(f"argument {key!r} must be at least {p['minimum']}")
        if "maximum" in p and value > p["maximum"]:
            raise InvalidInput(f"argument {key!r} must be at most {p['maximum']}")
    if isinstance(value, dict) and len(value) > p.get("maxProperties", 10_000):
        raise InvalidInput(f"argument {key!r} has too many entries (limit {p['maxProperties']})")
    if isinstance(value, list):
        items = p.get("items", {})
        for v in value:
            if "enum" in items and v not in items["enum"]:
                raise InvalidInput(f"argument {key!r} items must be among {items['enum']}")
    return value
