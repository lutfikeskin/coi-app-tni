"""Export a deterministic private OpenAPI schema for frontend type generation."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi import FastAPI

from web.api.v1 import router as api_v1_router


def _typescript_name(reference: str) -> str:
    return reference.rsplit("/", 1)[-1]


def _typescript_type(schema: dict[str, Any]) -> str:
    reference = schema.get("$ref")
    if isinstance(reference, str):
        return _typescript_name(reference)

    variants = schema.get("anyOf") or schema.get("oneOf")
    if isinstance(variants, list):
        return " | ".join(_typescript_type(item) for item in variants)

    combined = schema.get("allOf")
    if isinstance(combined, list):
        return " & ".join(_typescript_type(item) for item in combined)

    enum_values = schema.get("enum")
    if isinstance(enum_values, list):
        return " | ".join(json.dumps(value) for value in enum_values)

    schema_type = schema.get("type")
    if isinstance(schema_type, list):
        return " | ".join(_typescript_type({**schema, "type": item}) for item in schema_type)
    if schema_type == "string":
        return "string"
    if schema_type in {"integer", "number"}:
        return "number"
    if schema_type == "boolean":
        return "boolean"
    if schema_type == "null":
        return "null"
    if schema_type == "array":
        item_type = _typescript_type(schema.get("items") or {})
        return f"Array<{item_type}>"
    if schema_type == "object" or "properties" in schema:
        additional = schema.get("additionalProperties")
        if isinstance(additional, dict):
            return f"Record<string, {_typescript_type(additional)}>"
        return "Record<string, unknown>"
    return "unknown"


def _typescript_property(name: str) -> str:
    if re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", name):
        return name
    return json.dumps(name)


def _generate_typescript(schema: dict[str, Any]) -> str:
    blocks = [
        "// This file is generated from frontend/openapi.json.",
        "// Run `npm run api:generate` from frontend/; do not edit by hand.",
        "",
    ]
    schemas = schema.get("components", {}).get("schemas", {})
    for name in sorted(schemas):
        definition = schemas[name]
        properties = definition.get("properties")
        if definition.get("type") == "object" and isinstance(properties, dict):
            required = set(definition.get("required") or [])
            blocks.append(f"export interface {name} {{")
            for property_name, property_schema in properties.items():
                optional = "" if property_name in required else "?"
                blocks.append(
                    f"  {_typescript_property(property_name)}{optional}: "
                    f"{_typescript_type(property_schema)};"
                )
            blocks.append("}")
        else:
            blocks.append(f"export type {name} = {_typescript_type(definition)};")
        blocks.append("")
    return "\n".join(blocks)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--typescript-output", required=True, type=Path)
    args = parser.parse_args()

    app = FastAPI(title="TNI COI Platform API", openapi_url=None)
    app.include_router(api_v1_router)
    schema = app.openapi()
    payload = json.dumps(schema, indent=2, sort_keys=True) + "\n"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(payload, encoding="utf-8")
    args.typescript_output.parent.mkdir(parents=True, exist_ok=True)
    args.typescript_output.write_text(_generate_typescript(schema), encoding="utf-8")


if __name__ == "__main__":
    main()
