"""A deliberately small JSON Schema subset. Unsupported keywords are rejected, not ignored."""

import re
from typing import Any

from sentinelqa.core.exceptions import EvaluatorError

_ANNOTATIONS = {"$schema", "title", "description"}
_KEYWORDS = {
    "type", "enum", "const", "properties", "required", "additionalProperties", "items",
    "minItems", "maxItems", "minLength", "maxLength", "pattern", "minimum", "maximum",
}  # fmt: skip
_TYPES = {"object", "array", "string", "integer", "number", "boolean", "null"}


def check_schema(schema: Any) -> None:
    """Validate the schema itself, so mistakes surface before a run starts."""
    if not isinstance(schema, dict):
        raise EvaluatorError("a schema must be an object")
    unsupported = set(schema) - _KEYWORDS - _ANNOTATIONS
    if unsupported:
        raise EvaluatorError(f"unsupported schema keywords: {sorted(unsupported)}")
    declared = schema.get("type", [])
    for name in declared if isinstance(declared, list | tuple) else [declared]:
        if not isinstance(name, str) or name not in _TYPES:
            raise EvaluatorError(f"unsupported schema type: {name}")
    _check_shapes(schema)
    if "pattern" in schema:
        try:
            re.compile(schema["pattern"])
        except (re.error, TypeError):
            raise EvaluatorError("schema pattern is not a valid regular expression") from None
    for child in schema.get("properties", {}).values():
        check_schema(child)
    for key in ("items", "additionalProperties"):
        if key in schema and not (key == "additionalProperties" and isinstance(schema[key], bool)):
            check_schema(schema[key])


def _check_shapes(schema: dict[str, Any]) -> None:
    required = schema.get("required", [])
    if not isinstance(schema.get("properties", {}), dict):
        raise EvaluatorError("schema 'properties' must be an object")
    if not isinstance(required, list | tuple) or not all(isinstance(n, str) for n in required):
        raise EvaluatorError("schema 'required' must be a list of names")
    if not isinstance(schema.get("enum", []), list | tuple):
        raise EvaluatorError("schema 'enum' must be a list")
    for key in ("minItems", "maxItems", "minLength", "maxLength", "minimum", "maximum"):
        value = schema.get(key, 0)
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise EvaluatorError(f"schema '{key}' must be a number")


def violation(value: Any, schema: dict[str, Any], path: str = "$") -> str | None:
    """Return the first violation, or None.

    Messages name schema paths only; they never repeat keys or values taken from the output.
    """
    if "type" in schema:
        declared = schema["type"]
        names = declared if isinstance(declared, list | tuple) else [declared]
        if not any(_is_type(value, name) for name in names):
            return f"{path}: expected type {' or '.join(names)}"
    if "const" in schema and not _equal(value, schema["const"]):
        return f"{path}: does not equal the required constant"
    if "enum" in schema and not any(_equal(value, item) for item in schema["enum"]):
        return f"{path}: not one of the allowed values"
    if isinstance(value, dict):
        return _object_violation(value, schema, path)
    if isinstance(value, list):
        return _array_violation(value, schema, path)
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            return f"{path}: shorter than minLength"
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            return f"{path}: longer than maxLength"
        if "pattern" in schema and not re.search(schema["pattern"], value):
            return f"{path}: does not match the pattern"
    if _is_type(value, "number"):
        if "minimum" in schema and value < schema["minimum"]:
            return f"{path}: below minimum"
        if "maximum" in schema and value > schema["maximum"]:
            return f"{path}: above maximum"
    return None


def _object_violation(value: dict[str, Any], schema: dict[str, Any], path: str) -> str | None:
    for name in schema.get("required", ()):
        if name not in value:
            return f"{path}: missing required property '{name}'"
    properties = schema.get("properties", {})
    extra = schema.get("additionalProperties", True)
    for name, item in value.items():
        if name in properties:
            found = violation(item, properties[name], f"{path}.{name}")
        elif extra is False:
            found = f"{path}: has a property the schema does not allow"
        elif isinstance(extra, dict):
            found = violation(item, extra, f"{path}.*")
        else:
            found = None
        if found:
            return found
    return None


def _array_violation(value: list[Any], schema: dict[str, Any], path: str) -> str | None:
    if len(value) < schema.get("minItems", 0):
        return f"{path}: fewer than minItems"
    if "maxItems" in schema and len(value) > schema["maxItems"]:
        return f"{path}: more than maxItems"
    if "items" in schema:
        for index, item in enumerate(value):
            found = violation(item, schema["items"], f"{path}[{index}]")
            if found:
                return found
    return None


def _is_type(value: Any, name: str) -> bool:
    if name == "boolean":
        return isinstance(value, bool)
    if name in {"integer", "number"}:
        if isinstance(value, bool) or not isinstance(value, int | float):
            return False
        return name == "number" or isinstance(value, int) or value.is_integer()
    classes: dict[str, type] = {"object": dict, "array": list, "string": str, "null": type(None)}
    return isinstance(value, classes[name])


def _equal(left: Any, right: Any) -> bool:
    # JSON treats true and 1 as different values; Python does not.
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    if isinstance(left, list) and isinstance(right, list | tuple):
        return len(left) == len(right) and all(map(_equal, left, right))
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_equal(left[k], right[k]) for k in left)
    return bool(left == right)
