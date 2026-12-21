"""Provider-agnostic tool schema for LLM tool calling (dipakai finance, reminder, memory)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ToolParameter:
    """Parameter definition for an LLM tool."""

    name: str
    type: str  # "string", "integer", "number", "boolean", "array", "object"
    description: str
    required: bool = False
    enum: list[str] | None = None


@dataclass
class ToolDefinition:
    """Provider-agnostic tool definition."""

    name: str
    description: str
    parameters: list[ToolParameter] = field(default_factory=list)

    def to_openai_schema(self) -> dict[str, Any]:
        """Convert to OpenAI / Groq tool schema format.

        Optional parameters also accept null: Groq validates tool-call arguments
        against this schema, and gpt-oss fills unused optional ones with null.
        The executor drops null arguments, so null means "not given".
        """
        properties: dict[str, Any] = {}
        required: list[str] = []

        for param in self.parameters:
            prop: dict[str, Any] = {
                "type": param.type if param.required else [param.type, "null"],
                "description": param.description,
            }
            if param.enum:
                prop["enum"] = param.enum if param.required else [*param.enum, None]
            properties[param.name] = prop
            if param.required:
                required.append(param.name)

        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                },
            },
        }

    def to_gemini_schema(self) -> dict[str, Any]:
        """Convert to Gemini function_declaration format."""
        properties: dict[str, Any] = {}
        required: list[str] = []

        type_map = {
            "string": "STRING",
            "integer": "INTEGER",
            "number": "NUMBER",
            "boolean": "BOOLEAN",
            "array": "ARRAY",
            "object": "OBJECT",
        }

        for param in self.parameters:
            prop: dict[str, Any] = {
                "type": type_map.get(param.type, "STRING"),
                "description": param.description,
            }
            if param.enum:
                prop["enum"] = param.enum
            properties[param.name] = prop
            if param.required:
                required.append(param.name)

        schema: dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "OBJECT",
                "properties": properties,
            },
        }
        if required:
            schema["parameters"]["required"] = required
        return schema
