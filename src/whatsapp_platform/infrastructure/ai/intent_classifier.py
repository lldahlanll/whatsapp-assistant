"""Classifier LLM kecil untuk pesan yang tidak bisa diputuskan router kata kunci.

Router kata kunci (``classify_intent``) tetap jalur utama karena gratis. Classifier ini
hanya dipanggil untuk "zona abu-abu": pesan obrolan yang tampak menyangkut uang, atau
pesan finance yang tidak cocok dengan sub-tool mana pun.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

import structlog

from whatsapp_platform.infrastructure.ai.interfaces import ProviderMessage
from whatsapp_platform.infrastructure.ai.memory_tools import wants_memory_tools
from whatsapp_platform.infrastructure.ai.reminder_tools import wants_reminder_tools
from whatsapp_platform.infrastructure.ai.tool_policy import match_finance_tools
from whatsapp_platform.infrastructure.finance.tool_schema import FINANCE_TOOLS

if TYPE_CHECKING:
    from whatsapp_platform.infrastructure.ai.ai_service import AIService

logger = structlog.get_logger()

# Pesan "chat" yang mengandung angka atau kata tanya jumlah mungkin transaksi/cek saldo
# yang tidak tertangkap kata kunci finance ("tadi abis 20rb buat makan").
# Nominal juga sering ditulis dengan kata: "parkir goceng", "dikasih om sejuta".
_MONEY_HINT_PATTERN = re.compile(
    r"\d|\b(?:berapa|sisa|abis|habis|ngabisin|seceng|noceng|goceng|ceban|goban|gocap|cepek|gopek"
    r"|(?:se)?ribu|rebu|(?:se)?juta|(?:se)?puluh|(?:se)?ratus)\b",
    re.IGNORECASE,
)


def needs_llm_classification(text: str, intent: str) -> bool:
    """True jika router kata kunci ragu dan pesan perlu diklasifikasi LLM."""
    if not text or not text.strip():
        return False
    if wants_reminder_tools(text) or wants_memory_tools(text):
        return False
    if intent == "chat":
        return bool(_MONEY_HINT_PATTERN.search(text))
    if intent == "finance":
        return match_finance_tools(text.lower()) is None
    return False



_FINANCE_TOOL_NAMES: tuple[str, ...] = tuple(t.name for t in FINANCE_TOOLS)

# Hanya nama tool (tanpa skema) agar prompt tetap ~150 token.
_CLASSIFIER_PROMPT = (
    "Classify one WhatsApp message sent to a personal-finance assistant (Indonesian, casual).\n"
    'Reply with JSON only: {"intent": "finance" | "chat", "tools": [tool names]}\n'
    '- "finance": the user wants to record, check, change, or report their money: expenses, income, '
    "transfers, balances, budgets, accounts, categories, transactions.\n"
    '- "chat": anything else, including general talk that merely mentions money or numbers.\n'
    '- For "finance", list the 1-4 tools needed, chosen from: ' + ", ".join(_FINANCE_TOOL_NAMES) + ".\n"
    '- For "chat", tools is [].'
)

_JSON_OBJECT_PATTERN = re.compile(r"\{.*\}", re.DOTALL)


@dataclass(frozen=True)
class IntentDecision:
    """Keputusan classifier: intent final dan tool finance yang dipilih."""

    intent: Literal["finance", "chat"]
    tool_names: list[str]


class LLMIntentClassifier:
    """Memutuskan intent pesan ambigu dengan satu panggilan LLM murah (model chat)."""

    def __init__(self, ai_service: AIService, timeout_seconds: float = 8.0) -> None:
        self._ai_service = ai_service
        self._timeout_seconds = timeout_seconds

    async def classify(self, chat_jid: str, text: str) -> IntentDecision | None:
        """Kembalikan keputusan, atau None jika gagal (pemanggil memakai hasil router kata kunci)."""
        messages = [
            ProviderMessage(role="system", content=_CLASSIFIER_PROMPT),
            ProviderMessage(role="user", content=text),
        ]
        try:
            response = await asyncio.wait_for(
                self._ai_service.generate_reply(
                    chat_jid=chat_jid,
                    messages=messages,
                    intent="intent_classifier",
                    request_id=uuid.uuid4().hex[:12],
                ),
                timeout=self._timeout_seconds,
            )
        except Exception as exc:  # classifier opsional: kegagalan apa pun jangan menggagalkan balasan
            logger.warning("Intent classifier failed; using keyword routing", chat=chat_jid, error=str(exc))
            return None

        decision = _parse_decision(response.text or "")
        if decision is None:
            logger.info("Intent classifier reply unusable; using keyword routing", chat=chat_jid)
        return decision


def _parse_decision(reply: str) -> IntentDecision | None:
    match = _JSON_OBJECT_PATTERN.search(reply)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None

    intent = data.get("intent")
    raw_tools = data.get("tools") or []
    if intent not in ("finance", "chat") or not isinstance(raw_tools, list):
        return None
    if intent == "chat":
        return IntentDecision(intent="chat", tool_names=[])

    tool_names = [name for name in dict.fromkeys(raw_tools) if name in _FINANCE_TOOL_NAMES]
    if not tool_names:
        return None
    return IntentDecision(intent="finance", tool_names=tool_names)
