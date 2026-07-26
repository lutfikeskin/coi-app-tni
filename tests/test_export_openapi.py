from __future__ import annotations

from scripts.export_openapi import _generate_typescript, _typescript_type


def test_typescript_type_supports_pydantic_contract_shapes():
    assert _typescript_type({"type": "string"}) == "string"
    assert _typescript_type({"type": "array", "items": {"type": "integer"}}) == (
        "Array<number>"
    )
    assert _typescript_type(
        {"anyOf": [{"type": "string"}, {"type": "null"}]}
    ) == "string | null"
    assert _typescript_type({"$ref": "#/components/schemas/SessionData"}) == (
        "SessionData"
    )


def test_typescript_generation_marks_only_non_required_fields_optional():
    schema = {
        "components": {
            "schemas": {
                "Example": {
                    "type": "object",
                    "required": ["required_value"],
                    "properties": {
                        "required_value": {"type": "string"},
                        "optional-value": {"type": "boolean"},
                    },
                }
            }
        }
    }

    generated = _generate_typescript(schema)

    assert "required_value: string;" in generated
    assert '"optional-value"?: boolean;' in generated
