#!/usr/bin/env python3
"""Validate docs/data/relay.json against docs/data/relay.schema.json.

Uses the jsonschema package when it is installed, otherwise a stdlib fallback that
enforces the keywords this schema uses: type, enum, required, additionalProperties,
minimum, maximum, minLength, maxLength, maxItems, items and the date-time format.
No credentials or network needed. Exits 0 on success, 1 on any failure.

Usage: validate_relay.py [data.json] [schema.json]
"""
import json
import re
import sys
from datetime import datetime

DEFAULT_SCHEMA = "docs/data/relay.schema.json"
DEFAULT_DATA = "docs/data/relay.json"
DATE_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(\.\d+)?([Zz]|[+-]\d{2}:\d{2})$")


def _is_date_time(value):
    if not DATE_TIME.match(value):
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        return False
    return True


def _type_ok(value, expected):
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return False


def fallback_validate(value, schema, path="$"):
    errors = []
    expected = schema.get("type")
    if expected and not _type_ok(value, expected):
        return ["%s: expected %s" % (path, expected)]
    if "enum" in schema and value not in schema["enum"]:
        errors.append("%s: not one of %s" % (path, schema["enum"]))
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append("%s: shorter than %d" % (path, schema["minLength"]))
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append("%s: longer than %d" % (path, schema["maxLength"]))
        if schema.get("format") == "date-time" and not _is_date_time(value):
            errors.append("%s: not an RFC 3339 date-time" % path)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append("%s: below minimum %s" % (path, schema["minimum"]))
        if "maximum" in schema and value > schema["maximum"]:
            errors.append("%s: above maximum %s" % (path, schema["maximum"]))
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append("%s: missing required field %r" % (path, key))
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in props:
                    errors.append("%s: unexpected field %r" % (path, key))
        for key, sub in props.items():
            if key in value:
                errors.extend(fallback_validate(value[key], sub, "%s.%s" % (path, key)))
    if isinstance(value, list):
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append("%s: more than %d items" % (path, schema["maxItems"]))
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append("%s: fewer than %d items" % (path, schema["minItems"]))
        if "items" in schema:
            for i, item in enumerate(value):
                errors.extend(fallback_validate(item, schema["items"], "%s[%d]" % (path, i)))
    return errors


def validate_document(data, schema):
    """Return (engine, errors)."""
    try:
        import jsonschema  # type: ignore
    except ImportError:
        return "stdlib fallback", fallback_validate(data, schema)
    validator = jsonschema.Draft7Validator(schema, format_checker=jsonschema.FormatChecker())
    errors = [
        "%s: %s" % ("$" + "".join("[%r]" % p if isinstance(p, int) else ".%s" % p for p in e.absolute_path), e.message)
        for e in validator.iter_errors(data)
    ]
    # jsonschema only checks date-time when an optional format package is installed; enforce it regardless.
    errors.extend(e for e in fallback_validate(data, {"properties": {"timestamp": {"type": "string", "format": "date-time"}}}) if e not in errors)
    try:
        from importlib.metadata import version
        engine = "jsonschema " + version("jsonschema")
    except Exception:
        engine = "jsonschema"
    return engine, errors


def main(argv):
    data_path = argv[1] if len(argv) > 1 else DEFAULT_DATA
    schema_path = argv[2] if len(argv) > 2 else DEFAULT_SCHEMA
    try:
        with open(schema_path, "r", encoding="utf-8") as f:
            schema = json.load(f)
        with open(data_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        print("FAIL: cannot load input: %s" % exc)
        return 1
    engine, errors = validate_document(data, schema)
    if errors:
        print("FAIL (%s): %d error(s)" % (engine, len(errors)))
        for err in errors:
            print("  - " + err)
        return 1
    print("OK (%s): %s matches %s" % (engine, data_path, schema_path))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
