"""Penerima event pesan masuk untuk memicu balasan otomatis dari AI."""

from __future__ import annotations

import asyncio
import hashlib
import time
from collections import defaultdict
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import structlog

from whatsapp_platform.application.use_cases.ai_reply import AIReplyUseCase
from whatsapp_platform.application.use_cases.send_message import SendMessageUseCase
from whatsapp_platform.domain.entities.message import Message, MessageDirection
from whatsapp_platform.domain.events.messaging_events import MessageReceived
from whatsapp_platform.domain.value_objects.message_content import (
    MediaContent,
    MediaType,
    TextContent,
)
from whatsapp_platform.features.ai.config_store import AIChatConfigStore
from whatsapp_platform.features.ai.rate_guard import PerChatRateGuard
from whatsapp_platform.infrastructure.ai.constants import (
    AI_AUDIO_DOWNLOAD_FAILED_MESSAGE,
    AI_AUDIO_EMPTY_TRANSCRIPT_MESSAGE,
    AI_AUDIO_TOO_LARGE_MESSAGE,
    AI_AUDIO_TOO_LONG_MESSAGE,
    AI_AUDIO_TRANSCRIPTION_FAILED_MESSAGE,
    AI_AUDIO_UNSUPPORTED_MESSAGE,
    AI_FALLBACK_BUSY_MESSAGE,
    AI_FALLBACK_ERROR_MESSAGE,
    AI_IMAGE_DEFAULT_MIME_TYPE,
    AI_IMAGE_DOWNLOAD_FAILED_MESSAGE,
    AI_IMAGE_SUPPORTED_MIME_TYPES,
    AI_IMAGE_TOO_LARGE_MESSAGE,
    AI_IMAGE_UNSUPPORTED_MESSAGE,
)
from whatsapp_platform.infrastructure.ai.interfaces import AllProvidersExhaustedError, ProviderError
from whatsapp_platform.infrastructure.ai.transcriber import SUPPORTED_AUDIO_MIME_TYPES
from whatsapp_platform.infrastructure.config.settings import Settings

if TYPE_CHECKING:
    from whatsapp_platform.application.interfaces.messaging_gateway import IMessagingGateway
    from whatsapp_platform.domain.repositories.message_repository import IMessageRepository
    from whatsapp_platform.domain.value_objects.jid import JID
    from whatsapp_platform.infrastructure.ai.transcriber import GroqWhisperTranscriber

logger = structlog.get_logger()


# Kecepatan "mengetik" bot: balasan lebih panjang menampilkan status mengetik lebih lama.
TYPING_CHARS_PER_SECOND = 40.0


def typing_hold_seconds(
    reply_chars: int, elapsed: float, min_seconds: float, max_seconds: float
) -> float:
    """Sisa waktu menahan status mengetik, dihitung dari waktu yang sudah dipakai AI."""
    target = min(max_seconds, max(min_seconds, reply_chars / TYPING_CHARS_PER_SECOND))
    return max(0.0, target - elapsed)


class MediaRejectedError(Exception):
    """Gambar/voice note tidak bisa diproses; ``user_message`` dikirim balik ke pengguna."""

    def __init__(self, reason: str, user_message: str) -> None:
        super().__init__(reason)
        self.reason = reason
        self.user_message = user_message



class AIMessageHandler:
    """Mendengarkan pesan masuk dan membalas secara otomatis menggunakan AI jika fitur aktif."""

    def __init__(
        self,
        ai_reply_uc: AIReplyUseCase,
        send_msg_uc: SendMessageUseCase,
        config_store: AIChatConfigStore,
        rate_guard: PerChatRateGuard,
        settings: Settings,
        message_repo: IMessageRepository | None = None,
        idempotency_ttl_seconds: float = 900.0,
        gateway: IMessagingGateway | None = None,
        transcriber: GroqWhisperTranscriber | None = None,
    ) -> None:
        self._ai_reply_uc = ai_reply_uc
        self._send_msg_uc = send_msg_uc
        self._config_store = config_store
        self._rate_guard = rate_guard
        self._settings = settings
        self._message_repo = message_repo
        self._idempotency_ttl = idempotency_ttl_seconds
        self._gateway = gateway
        self._transcriber = transcriber if settings.ai_voice_enabled else None
        self._processed_msg_ids: dict[str, float] = {}
        # Secondary dedup: fingerprint based on content (catches same message with different IDs)
        # TTL is short (10s) — hanya untuk de-bounce duplikat Neonize multi-device
        self._content_fingerprints: dict[str, float] = {}
        self._content_dedup_ttl: float = 10.0
        # Per-chat lock: serializes concurrent MessageEv callbacks for the same chat.
        # Neonize multi-device fires 2 events nearly simultaneously with different IDs;
        # without a lock both coroutines pass the content-fingerprint check before
        # either records the fingerprint → duplicate AI reply.
        self._chat_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    def _is_duplicate_and_record(self, msg_id: str) -> bool:
        """Check if message_id was recently processed; purge expired entries."""
        now = time.monotonic()
        expired = [mid for mid, ts in self._processed_msg_ids.items() if now - ts > self._idempotency_ttl]
        for mid in expired:
            self._processed_msg_ids.pop(mid, None)

        if msg_id in self._processed_msg_ids:
            return True

        self._processed_msg_ids[msg_id] = now
        return False

    def _is_content_duplicate_and_record(self, chat: str, sender_user: str, text: str) -> bool:
        """Secondary dedup berdasarkan fingerprint konten.

        Neonize/Whatsmeow kadang mengirim 2 MessageEv untuk pesan yang sama
        dengan message_id berbeda (multi-device protocol quirk). Event pertama
        bisa datang dengan sender @s.whatsapp.net, event kedua dengan @lid —
        sehingga str(sender_jid) berbeda meski orangnya sama.

        Solusi: gunakan hanya bagian `user` (angka nomor HP) sebagai kunci
        fingerprint, bukan full JID string.
        """
        now = time.monotonic()
        # Purge expired fingerprints
        expired = [fp for fp, ts in self._content_fingerprints.items() if now - ts > self._content_dedup_ttl]
        for fp in expired:
            self._content_fingerprints.pop(fp, None)

        raw = f"{chat}|{sender_user}|{text}"
        fingerprint = hashlib.md5(raw.encode(), usedforsecurity=False).hexdigest()
        if fingerprint in self._content_fingerprints:
            return True

        self._content_fingerprints[fingerprint] = now
        return False

    async def on_message_received(self, event: MessageReceived) -> None:
        """Handle inbound WhatsApp message for AI auto-reply."""
        msg = event.message
        if not msg:
            return

        # Serialize processing per chat to prevent race conditions from Neonize
        # multi-device duplicates: two events for the same message arrive nearly
        # simultaneously, so we acquire a per-chat lock before any dedup checks.
        chat_lock = self._chat_locks[str(msg.chat_jid)]
        async with chat_lock:
            await self._handle_message(event, msg)

    async def _handle_message(self, event: MessageReceived, msg: Message) -> None:
        """Core message processing logic, called under per-chat lock."""

        # Guard 0: Idempotency check FIRST
        if msg.id and self._is_duplicate_and_record(msg.id):
            logger.debug(
                "AI reply skipped: duplicate message ID",
                message_id=msg.id,
                chat=str(msg.chat_jid),
            )
            return

        if msg.is_from_me:
            return

        raw_msg = getattr(event, "raw_message", None) or getattr(msg, "raw_message", None)

        # Teks biasa, gambar (caption opsional) jika vision aktif, atau voice note jika transkripsi aktif
        image_content: MediaContent | None = None
        audio_content: MediaContent | None = None
        if isinstance(msg.content, TextContent):
            text = msg.content.text.strip()
        elif (
            isinstance(msg.content, MediaContent)
            and msg.content.media_type == MediaType.IMAGE
            and self._settings.ai_vision_enabled
        ):
            image_content = msg.content
            text = (image_content.caption or "").strip()
        elif (
            isinstance(msg.content, MediaContent)
            and msg.content.media_type == MediaType.AUDIO
            and self._transcriber is not None
        ):
            audio_content = msg.content
            text = ""
        else:
            return

        if text.startswith(self._settings.command_prefix):
            return
        media_content = image_content or audio_content
        if not text and media_content is None:
            return

        # Media tanpa bytes hanya bisa diproses jika gateway bisa mengunduhnya
        if media_content is not None and media_content.file_bytes is None and (
            self._gateway is None or raw_msg is None
        ):
            logger.debug(
                "AI media reply skipped: no gateway/raw message to download media",
                message_id=msg.id,
                chat=str(msg.chat_jid),
            )
            return

        if image_content is not None:
            fingerprint_text = f"[image:{self._image_digest(raw_msg) or msg.id}] {text}"
        elif audio_content is not None:
            fingerprint_text = f"[audio:{self._audio_digest(raw_msg) or msg.id}]"
        else:
            fingerprint_text = text

        # Guard 0b: Content-fingerprint dedup (catches same message with different IDs).
        # Because we are now running under a per-chat lock, this check is atomic:
        # the second duplicate event will always see the fingerprint recorded by
        # the first event before it reaches this point.
        # Use sender_jid.user (numeric only) to normalize LID vs phone-number JID:
        # Neonize fires 2 events — one with @s.whatsapp.net, one with @lid — same
        # person but different full JID strings, which would produce different fingerprints.
        if self._is_content_duplicate_and_record(
            str(msg.chat_jid), msg.sender_jid.user, fingerprint_text
        ):
            logger.debug(
                "AI reply skipped: duplicate content fingerprint (Neonize multi-device quirk)",
                message_id=msg.id,
                chat=str(msg.chat_jid),
            )
            return

        chat_jid_str = str(msg.chat_jid)
        config = await self._config_store.get(chat_jid_str)
        if not config.enabled:
            return

        # Group chat guard: require bot @mention OR reply to bot message
        if msg.chat_jid.is_group:
            is_mentioned = await self._is_bot_mentioned(msg, text)
            is_reply = await self._is_reply_to_bot(msg)
            if not is_mentioned and not is_reply:
                logger.debug(
                    "AI reply skipped: bot neither mentioned nor replied to in group chat",
                    chat=chat_jid_str,
                    message_id=msg.id,
                )
                return
            # Group chat: quote the user's message when replying
            quoted_target = raw_msg or msg.id
        else:
            # Private chat: reply without quoting
            quoted_target = None

        # Per-chat rate guard
        # Di grup, batas per pengirim juga berlaku agar satu anggota tidak menghabiskan kuota grup.
        allowed = await self._rate_guard.check_and_record(
            chat_jid_str, sender=str(msg.sender_jid) if msg.chat_jid.is_group else None
        )
        if not allowed:
            logger.warning(
                "AI request rate limit exceeded for chat",
                chat=chat_jid_str,
                message_id=msg.id,
            )
            return

        try:
            # 1. Typing ON indicator
            await self._set_typing(msg.chat_jid, composing=True)
            typing_started = time.monotonic()

            try:
                # 2. Unduh gambar / transkripsi voice note (jika ada), lalu kirim ke LLM
                if image_content is not None:
                    trigger_msg = await self._attach_image(msg, image_content, raw_msg)
                elif audio_content is not None:
                    trigger_msg = await self._transcribe_audio(msg, audio_content, raw_msg)
                else:
                    trigger_msg = msg
                response = await self._ai_reply_uc.execute(
                    chat_jid_str=chat_jid_str,
                    trigger_message=trigger_msg,
                    model_override=config.model,
                    history_since=config.context_reset_at,
                )
                await asyncio.sleep(
                    typing_hold_seconds(
                        reply_chars=len(response.text),
                        elapsed=time.monotonic() - typing_started,
                        min_seconds=self._settings.ai_typing_min_seconds,
                        max_seconds=self._settings.ai_typing_max_seconds,
                    )
                )
            finally:
                # 3. Typing OFF indicator (always executed in finally block)
                await self._set_typing(msg.chat_jid, composing=False)

            # 4. Reply to User
            await self._send_msg_uc.execute(chat_jid_str, response.text, quoted=quoted_target)
            logger.info(
                "AI reply sent",
                chat=chat_jid_str,
                message_id=msg.id,
                provider=response.provider_used,
                key_index=response.key_index_used,
                latency_ms=round(response.latency_ms, 1),
            )
        except MediaRejectedError as exc:
            logger.info(
                "AI media reply rejected",
                chat=chat_jid_str,
                message_id=msg.id,
                reason=exc.reason,
            )
            try:
                await self._send_msg_uc.execute(
                    chat_jid_str,
                    exc.user_message,
                    quoted=quoted_target,
                )
            except Exception as send_exc:  # noqa: BLE001
                logger.error(
                    "Failed to send media rejection message",
                    chat=chat_jid_str,
                    error=str(send_exc),
                )
        except AllProvidersExhaustedError:
            logger.error("All AI providers exhausted for request", chat=chat_jid_str)
            try:
                await self._send_msg_uc.execute(
                    chat_jid_str,
                    AI_FALLBACK_BUSY_MESSAGE,
                    quoted=quoted_target,
                )
            except Exception as send_exc:  # noqa: BLE001
                logger.error(
                    "Failed to send busy fallback message",
                    chat=chat_jid_str,
                    error=str(send_exc),
                )
        except Exception as exc:
            logger.error(
                "Unhandled error generating AI reply",
                chat=chat_jid_str,
                error=str(exc),
                exc_info=True,
            )
            try:
                await self._send_msg_uc.execute(
                    chat_jid_str,
                    AI_FALLBACK_ERROR_MESSAGE,
                    quoted=quoted_target,
                )
            except Exception as send_exc:  # noqa: BLE001
                logger.error(
                    "Failed to send error fallback message",
                    chat=chat_jid_str,
                    error=str(send_exc),
                )

    async def _attach_image(
        self, msg: Message, content: MediaContent, raw_msg: Any
    ) -> Message:
        """Validasi & unduh gambar, kembalikan salinan pesan dengan bytes gambar terisi.

        Raises:
            MediaRejectedError: format tidak didukung, ukuran melebihi batas, atau unduhan gagal.
        """
        mime_type = (
            (content.mime_type or AI_IMAGE_DEFAULT_MIME_TYPE).split(";")[0].strip().lower()
        )
        if mime_type not in AI_IMAGE_SUPPORTED_MIME_TYPES:
            raise MediaRejectedError(f"unsupported_mime:{mime_type}", AI_IMAGE_UNSUPPORTED_MESSAGE)

        max_bytes = self._settings.ai_image_max_bytes
        too_large_message = AI_IMAGE_TOO_LARGE_MESSAGE.format(
            max_mb=f"{max_bytes / (1024 * 1024):g}"
        )

        # Cek ukuran yang dideklarasikan WhatsApp sebelum mengunduh
        declared_size = self._declared_image_size(raw_msg)
        if declared_size > max_bytes:
            raise MediaRejectedError(f"declared_size:{declared_size}", too_large_message)

        data = content.file_bytes
        if data is None:
            if self._gateway is None:
                raise MediaRejectedError("no_gateway", AI_IMAGE_DOWNLOAD_FAILED_MESSAGE)
            try:
                data = await self._gateway.download_media(raw_msg)
            except Exception as exc:
                logger.warning(
                    "Failed to download image for AI reply",
                    chat=str(msg.chat_jid),
                    message_id=msg.id,
                    error=str(exc),
                )
                raise MediaRejectedError("download_failed", AI_IMAGE_DOWNLOAD_FAILED_MESSAGE) from exc

        if not data:
            raise MediaRejectedError("empty_image", AI_IMAGE_DOWNLOAD_FAILED_MESSAGE)
        if len(data) > max_bytes:
            raise MediaRejectedError(f"size:{len(data)}", too_large_message)

        return replace(msg, content=replace(content, file_bytes=data, mime_type=mime_type))

    async def _transcribe_audio(
        self, msg: Message, content: MediaContent, raw_msg: Any
    ) -> Message:
        """Unduh & transkripsi voice note, kembalikan salinan pesan sebagai TextContent.

        Pesan hasil transkripsi diproses persis seperti pesan teks (intent, finance, memori).

        Raises:
            MediaRejectedError: format/durasi/ukuran tidak valid, unduhan atau transkripsi gagal.
        """
        mime_type = (content.mime_type or "audio/ogg").split(";")[0].strip().lower()
        if mime_type not in SUPPORTED_AUDIO_MIME_TYPES:
            raise MediaRejectedError(f"unsupported_audio_mime:{mime_type}", AI_AUDIO_UNSUPPORTED_MESSAGE)

        max_seconds = self._settings.ai_audio_max_seconds
        declared_seconds = self._declared_audio_seconds(raw_msg)
        if declared_seconds > max_seconds:
            raise MediaRejectedError(
                f"audio_seconds:{declared_seconds}",
                AI_AUDIO_TOO_LONG_MESSAGE.format(max_seconds=max_seconds),
            )

        max_bytes = self._settings.ai_audio_max_bytes
        too_large_message = AI_AUDIO_TOO_LARGE_MESSAGE.format(max_mb=f"{max_bytes / (1024 * 1024):g}")
        if self._declared_audio_size(raw_msg) > max_bytes:
            raise MediaRejectedError("audio_declared_size", too_large_message)

        data = content.file_bytes
        if data is None:
            if self._gateway is None:
                raise MediaRejectedError("no_gateway", AI_AUDIO_DOWNLOAD_FAILED_MESSAGE)
            try:
                data = await self._gateway.download_media(raw_msg)
            except Exception as exc:
                logger.warning(
                    "Failed to download voice note for AI reply",
                    chat=str(msg.chat_jid),
                    message_id=msg.id,
                    error=str(exc),
                )
                raise MediaRejectedError("audio_download_failed", AI_AUDIO_DOWNLOAD_FAILED_MESSAGE) from exc

        if not data:
            raise MediaRejectedError("empty_audio", AI_AUDIO_DOWNLOAD_FAILED_MESSAGE)
        if len(data) > max_bytes:
            raise MediaRejectedError(f"audio_size:{len(data)}", too_large_message)

        if self._transcriber is None:
            raise MediaRejectedError("no_transcriber", AI_AUDIO_TRANSCRIPTION_FAILED_MESSAGE)
        try:
            transcript = await self._transcriber.transcribe(data, mime_type)
        except (ProviderError, AllProvidersExhaustedError) as exc:
            logger.warning(
                "Voice note transcription failed",
                chat=str(msg.chat_jid),
                message_id=msg.id,
                error=str(exc),
            )
            raise MediaRejectedError("transcription_failed", AI_AUDIO_TRANSCRIPTION_FAILED_MESSAGE) from exc

        if not transcript:
            raise MediaRejectedError("empty_transcript", AI_AUDIO_EMPTY_TRANSCRIPT_MESSAGE)

        logger.info(
            "Voice note transcribed",
            chat=str(msg.chat_jid),
            message_id=msg.id,
            audio_bytes=len(data),
            transcript_chars=len(transcript),
        )
        return replace(msg, content=TextContent(text=transcript))

    @staticmethod
    def _audio_message_proto(raw_msg: Any) -> Any:
        message = getattr(raw_msg, "Message", None) or raw_msg
        return getattr(message, "audioMessage", None) if message is not None else None

    @classmethod
    def _audio_digest(cls, raw_msg: Any) -> str:
        sha = getattr(cls._audio_message_proto(raw_msg), "fileSHA256", b"")
        return sha.hex() if isinstance(sha, bytes) and sha else ""

    @classmethod
    def _declared_audio_seconds(cls, raw_msg: Any) -> int:
        seconds = getattr(cls._audio_message_proto(raw_msg), "seconds", 0)
        return seconds if isinstance(seconds, int) else 0

    @classmethod
    def _declared_audio_size(cls, raw_msg: Any) -> int:
        size = getattr(cls._audio_message_proto(raw_msg), "fileLength", 0)
        return size if isinstance(size, int) else 0

    @staticmethod
    def _image_message_proto(raw_msg: Any) -> Any:
        message = getattr(raw_msg, "Message", None) or raw_msg
        return getattr(message, "imageMessage", None) if message is not None else None

    @classmethod
    def _image_digest(cls, raw_msg: Any) -> str:
        """SHA256 file gambar dari protobuf WhatsApp (untuk dedup), kosong jika tidak ada."""
        sha = getattr(cls._image_message_proto(raw_msg), "fileSHA256", b"")
        return sha.hex() if isinstance(sha, bytes) and sha else ""

    @classmethod
    def _declared_image_size(cls, raw_msg: Any) -> int:
        size = getattr(cls._image_message_proto(raw_msg), "fileLength", 0)
        return size if isinstance(size, int) else 0

    async def _set_typing(self, chat_jid: JID, composing: bool) -> None:
        """Send typing presence indicator to chat if gateway is available."""
        if not self._gateway:
            return
        try:
            await self._gateway.send_chat_presence(chat_jid, composing=composing)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to send chat presence", chat=str(chat_jid), error=str(exc))

    async def _is_bot_mentioned(self, msg: Message, text: str) -> bool:
        """Check if the bot itself was mentioned via JID metadata or text name."""
        bot_name = self._settings.ai_bot_mention_name.strip().lower()
        if bot_name and f"@{bot_name}" in text.lower():
            return True

        if not msg.mentioned_jids:
            return False

        own_ids = await self._gateway.get_own_user_ids() if self._gateway else set()
        if not own_ids:
            # Identitas bot belum diketahui: jangan anggap mention orang lain sebagai mention bot.
            logger.warning("Own WhatsApp identity unknown; ignoring JID mentions", chat=str(msg.chat_jid))
            return False
        return any(jid.user in own_ids for jid in msg.mentioned_jids)

    async def _is_reply_to_bot(self, msg: Message) -> bool:
        """Check if the message is replying to a previous message sent by the bot."""
        if not msg.reply_to_id and not msg.quoted_sender_jid:
            return False

        if msg.reply_to_id and self._message_repo:
            quoted_msg = await self._message_repo.get_by_id(msg.reply_to_id)
            if quoted_msg and (quoted_msg.is_from_me or quoted_msg.direction == MessageDirection.OUTBOUND):
                return True

        if msg.quoted_sender_jid:
            if (
                msg.quoted_sender_jid.user in ("me", "bot")
                or "me@" in str(msg.quoted_sender_jid)
            ):
                return True

        return False
