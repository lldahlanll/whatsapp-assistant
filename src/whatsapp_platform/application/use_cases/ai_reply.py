"""Alur kerja utama untuk membuat balasan AI dari pesan WhatsApp yang masuk."""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import structlog

from whatsapp_platform.application.use_cases.get_conversation import (
    GetConversationHistoryUseCase,
)
from whatsapp_platform.domain.entities.message import Message, MessageDirection
from whatsapp_platform.domain.value_objects.message_content import (
    MediaContent,
    MediaType,
    TextContent,
)
from whatsapp_platform.features.finance.receipt import (
    GROUP_REPLY,
    ReceiptRecorder,
    asks_to_record,
    receipt_prompt,
    wants_receipt,
    written_amounts,
)
from whatsapp_platform.infrastructure.ai.ai_service import AIService
from whatsapp_platform.infrastructure.ai.claim_guard import (
    UNBACKED_CLAIM_REPLY,
    UNBACKED_DELETE_NOTE,
    UNBACKED_DELETE_REPLY,
    UNBACKED_FINANCE_NOTE,
    UNBACKED_REMINDER_NOTE,
    UNBACKED_REMINDER_REPLY,
    UNBACKED_SAVE_REPLY,
    UNBACKED_UPDATE_REPLY,
    asks_to_confirm_delete,
    is_delete_claim,
    is_save_claim,
    is_unbacked_finance_action_claim,
    is_unbacked_finance_claim,
    is_unbacked_reminder_claim,
    is_update_claim,
)
from whatsapp_platform.infrastructure.ai.constants import (
    AI_IMAGE_DEFAULT_MIME_TYPE,
    AI_IMAGE_DEFAULT_PROMPT,
    IntentType,
    classify_intent,
)
from whatsapp_platform.infrastructure.ai.context_policy import ContextPolicyManager
from whatsapp_platform.infrastructure.ai.finance_fast_path import try_finance_mutation_fast_path
from whatsapp_platform.infrastructure.ai.intent_classifier import needs_llm_classification
from whatsapp_platform.infrastructure.ai.interfaces import (
    AIResponse,
    ImagePart,
    ProviderMessage,
)
from whatsapp_platform.infrastructure.ai.tool_policy import is_confirmation_reply, select_followup_tool_names
from whatsapp_platform.infrastructure.config.settings import Settings
from whatsapp_platform.shared.utils.timezone import now_local

if TYPE_CHECKING:
    from whatsapp_platform.features.ai.memory_store import UserMemoryStore
    from whatsapp_platform.infrastructure.ai.composite_executor import CompositeToolExecutor
    from whatsapp_platform.infrastructure.ai.intent_classifier import LLMIntentClassifier

logger = structlog.get_logger()

# Pola untuk mencegah manipulasi peran (role spoofing) pada pesan pengguna
_ROLE_SPOOF_PATTERN = re.compile(
    r"(?i)^(system|assistant|user|instruction|prompt)\s*:",
    re.MULTILINE,
)

_EMOJI_PATTERN = re.compile(
    r"[\U0001F000-\U0001FAFF"
    r"\U00002600-\U000027BF"
    r"\U00002300-\U000023FF"
    r"\U00002B50-\U00002B55"
    r"\U0000FE00-\U0000FE0F"
    r"\U0000200D]"
    r"+",
    flags=re.UNICODE,
)


def strip_emojis(text: str) -> str:
    """Hapus icon atau emoji dari teks balasan agar jawaban bersih dan profesional."""
    if not text:
        return text
    cleaned = _EMOJI_PATTERN.sub("", text)
    cleaned_lines = [re.sub(r"[ \t]+", " ", line).strip() for line in cleaned.splitlines()]
    return "\n".join(cleaned_lines).strip()


def _current_date_note() -> str:
    """Tanggal lokal hari ini, agar LLM bisa menghitung 'kemarin', '3 hari lalu', dst."""
    today = now_local()
    return (
        f"Today is {today.strftime('%A')}, {today.strftime('%Y-%m-%d')} "
        "(Asia/Jakarta time, WIB). Resolve relative dates such as 'hari ini', 'kemarin', "
        "or '3 hari lalu' from this date."
    )


class _ToolRunRecorder:
    """Membungkus executor untuk satu giliran: mencatat tool yang dipanggil, yang sukses, dan transaksi yang dicari."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.called: set[str] = set()
        self.succeeded: set[str] = set()
        self.found: list[dict[str, Any]] = []  # hasil pencarian transaksi terakhir

    @property
    def is_enabled(self) -> bool:
        return bool(getattr(self._inner, "is_enabled", True))

    async def execute(self, tool_name: str, *args: Any, **kwargs: Any) -> str:
        self.called.add(tool_name)
        result = await self._inner.execute(tool_name, *args, **kwargs)
        try:
            data = json.loads(result)
            if data.get("status") == "success":
                self.succeeded.add(tool_name)
            if tool_name == "finance_get_transaction_detail":
                self.found = data.get("transactions") or []
        except (TypeError, ValueError, AttributeError):
            pass
        return result


def _escape_role_spoof(text: str) -> str:
    return _ROLE_SPOOF_PATTERN.sub(lambda m: m.group(0).rstrip(":") + ":\u200b", text)


def _extract_image(msg: Message) -> ImagePart | None:
    """Ambil gambar (bytes sudah diunduh handler) dari pesan pemicu, jika ada."""
    content = msg.content
    if (
        isinstance(content, MediaContent)
        and content.media_type == MediaType.IMAGE
        and content.file_bytes
    ):
        return ImagePart(
            data=content.file_bytes,
            mime_type=content.mime_type or AI_IMAGE_DEFAULT_MIME_TYPE,
        )
    return None


def _as_utc(ts: datetime) -> datetime:
    """Timestamp dari DB bisa naive (disimpan sebagai UTC)."""
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


# Balasan pilihan yang lebih dari dua kata: "yang 7rb aja", "nomor 2 aja ya", "pake yang kas aja".
_CHOICE_REPLY = re.compile(r"(?:yang|yg|nomor|nomer|no|pake|pakai|pke|dari)\b(?:\s+\S+){1,4}$")
# Koreksi atas yang baru dicatat: "eh salah, harusnya 16rb", "bukan 15rb tapi 16rb".
_CORRECTION_REPLY = re.compile(
    r"(?:(?:eh|ups|aduh|oh|maaf|sori|sorry)\W+)?"
    r"(?:salah(?!\s+satu)|(?:se)?harusnya|maksud(?:ku|nya)?|ralat|koreksi|bukan)\b[^?]{0,60}$"
)
_FINANCE_CONTEXT_WORDS = (
    "konfirmasi", "yakin", "rekening", "transaksi", "saldo", "budget", "anggaran", "kategori", "hapus",
)
_FOLLOWUP_LOOKBACK = 8
_FOLLOWUP_MAX_AGE = timedelta(minutes=30)


def _is_outbound(msg: Message) -> bool:
    return msg.direction == MessageDirection.OUTBOUND or msg.is_from_me


def _text_of(msg: Message) -> str:
    return msg.content.text if isinstance(msg.content, TextContent) else ""


def _message_to_provider_role(msg: Message) -> ProviderMessage:
    text = msg.content.text if isinstance(msg.content, TextContent) else "[media]"
    text = _escape_role_spoof(text)

    if msg.direction == MessageDirection.OUTBOUND or msg.is_from_me:
        return ProviderMessage(role="assistant", content=text)

    sender_label = msg.push_name or msg.sender_jid.user
    return ProviderMessage(role="user", content=f"[{sender_label}]: {text}")


class AIReplyUseCase:
    """Memproses pesan, menyiapkan riwayat & alat bantu, lalu meminta balasan ke AI."""

    def __init__(
        self,
        ai_service: AIService,
        get_conv_uc: GetConversationHistoryUseCase,
        tool_executor: CompositeToolExecutor | None = None,
        context_window_messages: int = 20,
        max_context_chars: int = 16000,
        settings: Settings | None = None,
        memory_store: UserMemoryStore | None = None,
        intent_classifier: LLMIntentClassifier | None = None,
    ) -> None:
        self._ai_service = ai_service
        self._get_conv_uc = get_conv_uc
        self._tool_executor = tool_executor
        self._context_window_messages = context_window_messages
        self._max_context_chars = max_context_chars
        self._settings = settings or Settings()
        self._memory_store = memory_store if self._settings.ai_memory_enabled else None
        self._intent_classifier = intent_classifier
        self._receipts = ReceiptRecorder(tool_executor, ai_service) if tool_executor else None

    async def execute(
        self,
        chat_jid_str: str,
        trigger_message: Message,
        model_override: str | None = None,
        history_since: datetime | None = None,
    ) -> AIResponse:
        """Generate an AI reply for the trigger message in the given chat.

        history_since: pesan yang lebih lama dari waktu ini diabaikan (hasil !ai reset).
        """
        image = _extract_image(trigger_message)
        if isinstance(trigger_message.content, TextContent):
            trigger_text = trigger_message.content.text
        elif isinstance(trigger_message.content, MediaContent):
            trigger_text = trigger_message.content.caption or ""
        else:
            trigger_text = ""

        # 1. Intent classification BEFORE history fetch (with fallback guard)
        tools_available = bool(self._tool_executor and self._tool_executor.is_enabled)
        sender_label = trigger_message.push_name or trigger_message.sender_jid.user

        # Foto struk: di grup diarahkan ke chat pribadi, dan balasan atas draf diproses tanpa LLM.
        receipts = self._receipts if tools_available else None
        reads_receipt = False
        receipt_note: str | None = None
        if receipts is not None:
            answer: str | None = None
            if image is None:
                answer, receipt_note = await receipts.answer(trigger_message, trigger_text, history_since)
            elif not trigger_message.chat_jid.is_group:
                receipts.forget(trigger_message)
                reads_receipt = wants_receipt(trigger_text)
            elif asks_to_record(trigger_text):
                answer = GROUP_REPLY
            if answer is not None:
                return await self._reply_without_llm(chat_jid_str, sender_label, trigger_text, image, answer)

        intent: IntentType
        if image is not None:
            # Gambar selalu ke intent "image" → 9router memakai model vision
            intent = "image"
        else:
            try:
                intent = classify_intent(trigger_text) if tools_available else "chat"
            except Exception as exc:
                logger.warning("Intent classification failed, falling back to 'chat'", error=str(exc))
                intent = "chat"

        # Dukung jawaban pendek ('ya', 'hapus', 'yang 7rb aja') atas balasan finance dari bot
        finance_tool_names: list[str] | None = None
        is_followup = False
        if tools_available and intent == "chat" and trigger_text:
            clean_trigger = trigger_text.strip().lower()
            confirmation_words = {
                "ya", "iya", "y", "yes", "oke", "ok", "lanjut", "lanjutkan",
                "yakin", "benar", "betul", "setuju", "hapus", "batal", "batalkan",
                "tidak", "gak", "nggak", "no", "deal", "siap", "gas"
            }
            if (
                clean_trigger in confirmation_words
                or len(clean_trigger.split()) <= 2
                or is_confirmation_reply(clean_trigger)
                or _CHOICE_REPLY.match(clean_trigger)
                or _CORRECTION_REPLY.match(clean_trigger)
            ):
                try:
                    recent = [
                        m for m in await self._get_conv_uc.execute(chat_jid_str, limit=_FOLLOWUP_LOOKBACK)
                        if m.id != trigger_message.id
                        and (history_since is None or _as_utc(m.timestamp) > history_since)
                        and _as_utc(trigger_message.timestamp) - _as_utc(m.timestamp) <= _FOLLOWUP_MAX_AGE
                    ]
                    if any(
                        _is_outbound(m) and any(k in _text_of(m).lower() for k in _FINANCE_CONTEXT_WORDS)
                        for m in recent[:2]
                    ):
                        intent = "finance"
                        is_followup = True
                        finance_tool_names = select_followup_tool_names(
                            trigger_text, [_text_of(m) for m in recent if not _is_outbound(m)]
                        )
                        logger.info("Inherited 'finance' intent from previous bot message", chat=chat_jid_str)
                except Exception as exc:
                    logger.debug("Failed to check confirmation context", error=str(exc))

        # Router kata kunci ragu (zona abu-abu) → satu panggilan LLM murah untuk memutuskan.
        # Jawaban lanjutan tidak ditanyakan: classifier hanya melihat satu pesan, bukan percakapannya.
        if (
            self._intent_classifier is not None
            and tools_available
            and image is None
            and not is_followup
            and needs_llm_classification(trigger_text, intent)
        ):
            decision = await self._intent_classifier.classify(chat_jid_str, trigger_text)
            if decision is not None:
                logger.info(
                    "Intent decided by classifier",
                    chat=chat_jid_str,
                    keyword_intent=intent,
                    intent=decision.intent,
                    tools=decision.tool_names,
                )
                intent = decision.intent
                finance_tool_names = decision.tool_names or None

        # 2. Resolve ContextPolicy (system prompt, dynamic tools, history limit)
        is_group = trigger_message.chat_jid.is_group
        policy = ContextPolicyManager.get_policy(
            intent=intent,
            text=trigger_text,
            settings=self._settings,
            tools_enabled=tools_available and image is None,
            is_group=is_group,
            memory_enabled=self._memory_store is not None,
            reminders_enabled=self._settings.scheduler_enabled,
            finance_tool_names=finance_tool_names,
        )

        # 3. Fetch DB conversation history using policy.history_limit (with fallback guard)
        history: list[Message] = []
        if policy.history_limit > 0:
            try:
                history = await self._get_conv_uc.execute(
                    chat_jid_str, limit=policy.history_limit
                )
                history = list(reversed(history))  # oldest → newest
                if history_since is not None:
                    history = [m for m in history if _as_utc(m.timestamp) > history_since]
            except Exception as exc:
                logger.warning(
                    "Failed to fetch conversation history, proceeding without history",
                    chat=chat_jid_str,
                    error=str(exc),
                )
                history = []

        # Apply character-based truncation guard (C6)
        history = self._truncate_to_char_budget(history, chat_jid_str)

        logger.debug(
            "AI context policy resolved",
            chat=chat_jid_str,
            intent=policy.intent,
            history_count=len(history),
            tool_count=len(policy.tools) if policy.tools else 0,
        )

        system_content = f"{policy.system_prompt}\n\n{_current_date_note()}"
        memory_block = await self._render_memory(chat_jid_str, trigger_message)
        if memory_block:
            system_content = f"{system_content}\n\n{memory_block}"
        messages: list[ProviderMessage] = [
            ProviderMessage(role="system", content=system_content),
        ]

        # Add DB history (excludes the trigger message which is appended below)
        trigger_id = trigger_message.id
        for msg in history:
            if msg.id == trigger_id:
                continue
            messages.append(_message_to_provider_role(msg))

        # Add the trigger message as the final "user" turn
        if reads_receipt:
            display_trigger_text = receipt_prompt(trigger_text)
        elif image is not None:
            display_trigger_text = trigger_text or AI_IMAGE_DEFAULT_PROMPT
        else:
            display_trigger_text = trigger_text or "[media message]"
        messages.append(
            ProviderMessage(
                role="user",
                content=f"[{sender_label}]: {_escape_role_spoof(display_trigger_text)}",
                images=[image] if image is not None else None,
            )
        )

        request_id = uuid.uuid4().hex[:12]

        # 4. Delegate to AIService with selected tools
        recorder: _ToolRunRecorder | None = None
        if policy.tools and self._tool_executor:
            recorder = _ToolRunRecorder(self._tool_executor)
            response = await self._ai_service.generate_reply_with_tools(
                chat_jid=chat_jid_str,
                messages=messages,
                tool_executor=recorder,
                tools=policy.tools,
                user_jid=trigger_message.sender_jid,
                wa_chat_jid=trigger_message.chat_jid,
                model_override=model_override,
                max_tool_iterations=self._settings.ai_max_tool_iterations,
                max_tool_result_chars=self._settings.ai_max_tool_result_chars,
                intent=policy.intent,
                request_id=request_id,
                message_id=trigger_message.id,
                user_text=trigger_text,
            )
        else:
            response = await self._ai_service.generate_reply(
                chat_jid=chat_jid_str,
                messages=messages,
                model_override=model_override,
                intent=policy.intent,
                request_id=request_id,
            )
            # Tanpa tool, klaim "berhasil dicatat" untuk pesan finance pasti karangan LLM.
            if is_unbacked_finance_claim(trigger_text, response.text):
                logger.warning("Blocked unbacked finance success claim", chat=chat_jid_str, intent=policy.intent)
                response.text = UNBACKED_CLAIM_REPLY

        if reads_receipt and receipts is not None:
            draft_reply = await receipts.read(trigger_message, trigger_text, response.text)
            if draft_reply is not None:
                return await self._reply_without_llm(chat_jid_str, sender_label, trigger_text, image, draft_reply)

        if recorder is not None and (question := await self._official_delete_question(
            recorder, response.text, trigger_message, trigger_text
        )):
            response.text = question

        response.text = self._guard_unbacked_claims(
            trigger_text, response.text, recorder.succeeded if recorder else set(), chat_jid_str, policy.intent
        )

        if receipt_note and response.text:
            response.text = f"{response.text}\n\n{receipt_note}"

        # 5. Persist trigger and AI reply to the context cache
        # Bytes gambar tidak disimpan ke konteks; cukup penanda teks.
        context_text = f"[gambar] {trigger_text}".strip() if image is not None else trigger_text
        await self._ai_service.append_to_context(
            chat_jid_str, "user", f"[{sender_label}]: {context_text}"
        )
        if response.text:
            response.text = strip_emojis(response.text)
            await self._ai_service.append_to_context(
                chat_jid_str, "assistant", response.text
            )

        return response

    async def _official_delete_question(
        self, recorder: _ToolRunRecorder, reply: str, trigger_message: Message, trigger_text: str
    ) -> str | None:
        """Ganti pertanyaan "yakin mau hapus?" karangan LLM dengan konfirmasi resmi dari tool hapus.

        Tanpa itu server tidak tahu ada yang ditanyakan, sehingga "ya" dari user memunculkan pertanyaan kedua.
        Tidak ada yang terhapus di sini: tool dipanggil tanpa confirm.
        """
        if "finance_delete_transaction" in recorder.called or not asks_to_confirm_delete(reply):
            return None
        found = recorder.found
        if len(found) > 1:
            amounts = written_amounts(reply.replace("*", ""))
            found = [t for t in found if t["amount"] in amounts]
        if len(found) != 1:
            return None
        result = await recorder.execute(
            tool_name="finance_delete_transaction",
            arguments={"transaction_id": found[0]["transaction_id"]},
            user_jid=trigger_message.sender_jid,
            chat_jid=trigger_message.chat_jid,
            message_id=trigger_message.id,
            user_text=trigger_text,
        )
        if json.loads(result).get("status") != "need_confirmation":
            return None
        logger.info("Replaced the model's own delete question", chat=str(trigger_message.chat_jid))
        return try_finance_mutation_fast_path("finance_delete_transaction", result)

    async def _reply_without_llm(
        self, chat_jid_str: str, sender_label: str, text: str, image: ImagePart | None, reply: str
    ) -> AIResponse:
        """Balasan yang disusun kode; tetap masuk konteks agar percakapan berikutnya nyambung."""
        said = f"[gambar] {text}".strip() if image is not None else text
        reply = strip_emojis(reply)
        await self._ai_service.append_to_context(chat_jid_str, "user", f"[{sender_label}]: {said}")
        await self._ai_service.append_to_context(chat_jid_str, "assistant", reply)
        return AIResponse(text=reply, provider_used="receipt", key_index_used=0, token_usage=None, latency_ms=0.0)

    @staticmethod
    def _guard_unbacked_claims(
        user_text: str | None, reply: str, succeeded: set[str], chat: str, intent: str
    ) -> str:
        """Ganti/tandai klaim sukses yang tidak didukung tool sukses di giliran ini.

        Jika ada tool lain yang benar-benar sukses, balasan TIDAK diganti (agar konfirmasi yang benar
        tetap terlihat dan user tidak mengulang -> data dobel), cukup ditambah catatan peringatan.
        """
        if not reply:
            return reply
        notes: list[str] = []
        # Tool baca (get/list) yang sukses tidak membuktikan apa pun terhapus.
        if is_delete_claim(reply) and not any(
            word in name for name in succeeded for word in ("delete", "reset", "forget")
        ):
            logger.warning("Blocked unbacked delete claim", chat=chat, intent=intent)
            if all("_get_" in name or "_list" in name for name in succeeded):
                return UNBACKED_DELETE_REPLY
            notes.append(UNBACKED_DELETE_NOTE)
        finance_saved = any(name.startswith("finance_") for name in succeeded)
        if not finance_saved and is_unbacked_finance_action_claim(user_text, reply):
            logger.warning("Blocked unbacked finance action claim", chat=chat, intent=intent)
            if not succeeded:
                return UNBACKED_CLAIM_REPLY
            notes.append(UNBACKED_FINANCE_NOTE)
        # Janji "pengingat diset" tanpa reminder_create yang sukses = pesan tidak akan pernah terkirim.
        if "reminder_create" not in succeeded and is_unbacked_reminder_claim(user_text, reply):
            logger.warning("Blocked unbacked reminder claim", chat=chat, intent=intent)
            if not succeeded:
                return UNBACKED_REMINDER_REPLY
            notes.append(UNBACKED_REMINDER_NOTE)
        if all("_get_" in name or "_list" in name for name in succeeded) and is_update_claim(reply):
            logger.warning("Blocked unbacked update claim", chat=chat, intent=intent)
            return UNBACKED_UPDATE_REPLY
        if not succeeded and is_save_claim(reply):
            logger.warning("Blocked unbacked save claim", chat=chat, intent=intent)
            return UNBACKED_SAVE_REPLY
        return "\n\n".join([reply, *notes]) if notes else reply

    async def _render_memory(self, chat_jid_str: str, trigger_message: Message) -> str:
        """Blok memori pengguna untuk system prompt; gagal baca memori tidak menggagalkan balasan."""
        if self._memory_store is None:
            return ""
        try:
            block = await self._memory_store.render_for_prompt(
                chat_jid_str, str(trigger_message.sender_jid)
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to load user memory", chat=chat_jid_str, error=str(exc))
            return ""
        return _escape_role_spoof(block)

    def _truncate_to_char_budget(
        self, messages: list[Message], chat_jid_str: str
    ) -> list[Message]:
        """Trim oldest messages until total character count is within budget (C6).

        Applies AFTER the message-count cap in execute().  Iterates from the
        oldest end and drops messages until the remaining content fits.
        Logs when truncation occurs so it's visible in debugging.
        """
        total_chars = sum(
            len(m.content.text) if isinstance(m.content, TextContent) else 10
            for m in messages
        )

        if total_chars <= self._max_context_chars:
            return messages

        original_count = len(messages)
        while messages and total_chars > self._max_context_chars:
            dropped = messages.pop(0)  # remove oldest
            total_chars -= (
                len(dropped.content.text)
                if isinstance(dropped.content, TextContent)
                else 10
            )

        logger.info(
            "AI context truncated to fit character budget",
            chat=chat_jid_str,
            dropped_messages=original_count - len(messages),
            remaining_messages=len(messages),
            max_chars=self._max_context_chars,
            final_chars=total_chars,
        )
        return messages
