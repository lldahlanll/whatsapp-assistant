"""Optional tool parameters must accept null.

Groq validates tool-call arguments against the schema on its side. gpt-oss models
fill unused optional parameters with null, so a schema that only allows "string"
makes Groq reject the whole request with a 400, and 9router then falls back to
slower models. The executor treats a null argument as one that was not given.
"""

from typing import Any

import pytest

from whatsapp_platform.infrastructure.ai.composite_executor import CompositeToolExecutor
from whatsapp_platform.infrastructure.ai.tool_schema import ToolDefinition, ToolParameter

TOOL = ToolDefinition(
    name="finance_get_transactions",
    description="Riwayat transaksi.",
    parameters=[
        ToolParameter(name="account_name", type="string", description="Rekening.", required=True),
        ToolParameter(name="month", type="integer", description="Bulan.", required=False),
        ToolParameter(
            name="transaction_type",
            type="string",
            description="Tipe.",
            required=False,
            enum=["income", "expense"],
        ),
    ],
)


def _openai_props() -> dict[str, Any]:
    return TOOL.to_openai_schema()["function"]["parameters"]["properties"]


def test_openai_schema_optional_param_accepts_null() -> None:
    assert _openai_props()["month"]["type"] == ["integer", "null"]


def test_openai_schema_required_param_stays_non_null() -> None:
    assert _openai_props()["account_name"]["type"] == "string"


def test_openai_schema_optional_enum_accepts_null() -> None:
    prop = _openai_props()["transaction_type"]
    assert prop["type"] == ["string", "null"]
    assert prop["enum"] == ["income", "expense", None]


def test_gemini_schema_unchanged() -> None:
    props = TOOL.to_gemini_schema()["parameters"]["properties"]
    assert props["month"]["type"] == "INTEGER"
    assert props["transaction_type"]["enum"] == ["income", "expense"]


class _RecordingExecutor:
    def __init__(self) -> None:
        self.arguments: dict[str, Any] | None = None

    async def execute(self, *, arguments: dict[str, Any], **_: Any) -> str:
        self.arguments = arguments
        return "{}"


@pytest.mark.asyncio
async def test_composite_executor_drops_null_arguments() -> None:
    recorder = _RecordingExecutor()
    composite = CompositeToolExecutor()
    composite.register("finance", recorder)

    await composite.execute(
        tool_name="finance_get_transactions",
        arguments={"limit": 5, "date_from": None, "month": None, "account_name": ""},
        user_jid=None,  # type: ignore[arg-type]
        chat_jid=None,  # type: ignore[arg-type]
    )

    assert recorder.arguments == {"limit": 5, "account_name": ""}
