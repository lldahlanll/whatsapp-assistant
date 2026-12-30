"""Configuration Settings using Pydantic-Settings."""

from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = Field(default="whatsapp-platform", description="Application name")
    app_env: Literal["development", "staging", "production"] = Field(
        default="development", description="Execution environment"
    )
    debug: bool = Field(default=False, description="Enable debug logging")

    session_name: str = Field(
        default="default_session", description="WhatsApp Session Identifier"
    )
    pairing_method: Literal["qr", "code"] = Field(
        default="qr", description="Authentication pairing method ('qr' or 'code')"
    )
    pairing_phone_number: str = Field(
        default="", description="Target phone number when PAIRING_METHOD='code'"
    )
    session_watchdog_timeout_seconds: int = Field(
        default=300,
        ge=0,
        description=(
            "Jika WhatsApp terputus lebih lama dari ini (detik), proses keluar dengan kode 1 agar "
            "Docker/systemd me-restart bot. Tidak berlaku saat menunggu scan QR/pairing. 0 = mati."
        ),
    )

    database_url: str = Field(
        default="",
        description="URL PostgreSQL: postgresql+asyncpg://user:password@host:5432/database. Wajib untuk menjalankan bot.",
    )

    command_prefix: str = Field(default="!", description="Bot command prefix")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = Field(
        default="INFO", description="Log level"
    )
    log_file_path: str = Field(
        default="./logs/app.log",
        description=(
            "File log JSON berotasi (production saja). Di Docker ./logs = volume app_logs, "
            "jadi log tetap ada setelah container dibuat ulang. Kosongkan untuk mematikan."
        ),
    )
    log_file_max_bytes: int = Field(
        default=10 * 1024 * 1024, ge=1024 * 1024, description="Ukuran satu file log sebelum dirotasi"
    )
    log_file_backup_count: int = Field(
        default=10, ge=1, le=100, description="Jumlah file log lama yang disimpan (app.log.1 ... .N)"
    )

    # REST API settings
    api_enabled: bool = Field(default=True, description="Enable REST API server")
    api_host: str = Field(
        default="127.0.0.1",
        description="API server bind host (pakai 0.0.0.0 hanya di dalam container / di belakang reverse proxy)",
    )
    api_port: int = Field(default=8000, description="API server port")
    api_key: str = Field(default="", description="API key for X-API-Key authentication (empty = disabled)")
    api_docs_enabled: bool = Field(
        default=False, description="Buka /docs, /redoc dan /openapi.json (jangan aktifkan di production)"
    )
    api_cors_origins: list[str] | str = Field(
        default_factory=list,
        description="Origin yang boleh akses API dari browser (comma-separated). Kosong = CORS mati",
    )

    # AI Multi-Provider settings
    gemini_api_keys: list[str] | str = Field(
        default_factory=list, description="Gemini API key list (comma-separated)"
    )
    groq_api_keys: list[str] | str = Field(
        default_factory=list, description="Groq API key list (comma-separated)"
    )
    openrouter_api_keys: list[str] | str = Field(
        default_factory=list, description="OpenRouter API key list (comma-separated)"
    )

    # 9router settings
    ninerouter_api_keys: list[str] | str = Field(
        default_factory=list,
        description="9router API key list (comma-separated)",
    )
    ninerouter_base_url: str = Field(
        default="",
        description="9router base URL, e.g. http://localhost:4000/v1",
    )
    ninerouter_model_chat: str = Field(
        default="chat-pool",
        description="Virtual model name for chat intent in 9router",
    )
    ninerouter_model_tools: str = Field(
        default="tools-pool",
        description="Virtual model name for finance/tool calling intent in 9router",
    )
    ninerouter_model_vision: str = Field(
        default="vision-pool",
        description="Virtual model name for image/vision intent in 9router",
    )

    ai_cooldown_default_seconds: float = Field(
        default=60.0, description="Default key cooldown when Retry-After is absent"
    )
    ai_rate_limit_max_requests: int = Field(
        default=5, description="Max AI requests per minute per chat"
    )
    ai_rate_limit_per_user_max_requests: int = Field(
        default=3, description="Max AI requests per window per pengirim di grup (0 = nonaktif)"
    )
    ai_rate_limit_window_seconds: float = Field(
        default=60.0, description="Per-chat rate guard window in seconds"
    )
    ai_context_window_messages: int = Field(
        default=10, description="Max messages included in LLM context"
    )
    ai_chat_history_limit: int = Field(
        default=3, description="History message count for chat intent"
    )
    ai_finance_history_limit: int = Field(
        default=5, description="History message count for finance intent"
    )
    ai_max_tool_result_chars: int = Field(
        default=1000, description="Max character budget for compact tool result"
    )
    ai_max_tool_iterations: int = Field(
        default=3, description="Max tool iterations in agentic loop"
    )
    ai_intent_classifier_enabled: bool = Field(
        default=True,
        description="Klasifikasi LLM (~300 token) hanya untuk pesan yang tidak bisa diputuskan router kata kunci",
    )
    ai_intent_classifier_timeout_seconds: float = Field(
        default=8.0, ge=1.0, le=30.0, description="Batas waktu classifier; lewat batas = pakai router kata kunci"
    )
    ai_max_context_chars: int = Field(
        default=16000, description="Max character budget for LLM context"
    )
    ai_default_enabled: bool = Field(
        default=False,
        description="Aktifkan AI otomatis untuk chat baru. Default mati; nyalakan per chat lewat !ai on",
    )
    ai_admin_jids: list[str] | str = Field(
        default_factory=list,
        description="Nomor/JID yang boleh menjalankan !ai on/off/reset/model/stats (comma-separated)",
    )
    ai_bot_mention_name: str = Field(
        default="", description="Bot display name for group chat @mention detection"
    )
    ai_http_timeout_seconds: float = Field(
        default=30.0, description="HTTP timeout for AI provider client"
    )
    ai_typing_min_seconds: float = Field(
        default=1.5,
        description="Lama minimum status mengetik sebelum balasan AI dikirim (0 = tanpa jeda)",
    )
    ai_typing_max_seconds: float = Field(
        default=4.0, description="Lama maksimum status mengetik untuk balasan AI yang panjang"
    )
    ai_vision_enabled: bool = Field(
        default=True, description="Analisis gambar (vision) untuk pesan gambar yang memicu AI"
    )
    ai_image_max_bytes: int = Field(
        default=5 * 1024 * 1024,
        description="Ukuran maksimum gambar (byte) yang diunduh dan dikirim ke model vision",
    )
    ai_memory_enabled: bool = Field(
        default=True,
        description="Memori persisten per pengguna: fakta yang diminta diingat disuntikkan ke system prompt",
    )
    ai_memory_max_entries: int = Field(
        default=20, description="Jumlah maksimum catatan memori per pengguna per chat"
    )
    ai_memory_max_chars: int = Field(
        default=1500, description="Total karakter maksimum memori per pengguna per chat"
    )
    scheduler_enabled: bool = Field(
        default=True,
        description="Pengingat & laporan terjadwal yang dikirim bot secara proaktif",
    )
    scheduler_poll_seconds: float = Field(
        default=20.0, ge=5.0, le=300.0, description="Interval (detik) pengecekan jadwal jatuh tempo"
    )
    agent_enabled: bool = Field(default=False, description="Riset web lewat Hermes (!agent)")
    agent_base_url: str = Field(default="http://hermes:8642", description="Alamat API Hermes")
    agent_api_key: str = Field(default="", description="Sama dengan API_SERVER_KEY di .env.hermes")
    agent_timeout_minutes: float = Field(
        default=10.0, ge=1.0, le=60.0, description="Batas waktu satu tugas riset (menit)"
    )
    ai_voice_enabled: bool = Field(
        default=True,
        description="Transkripsi voice note (Groq Whisper) lalu diproses seperti pesan teks",
    )
    ai_audio_max_bytes: int = Field(
        default=10 * 1024 * 1024,
        description="Ukuran maksimum voice note (byte) yang diunduh dan ditranskripsi",
    )
    ai_audio_max_seconds: int = Field(
        default=180, description="Durasi maksimum voice note (detik) yang ditranskripsi"
    )
    ai_transcription_model: str = Field(
        default="whisper-large-v3-turbo", description="Model transkripsi Groq Whisper"
    )
    ai_transcription_language: str = Field(
        default="id", description="Kode bahasa ISO-639-1 untuk transkripsi (kosong = deteksi otomatis)"
    )

    @property
    def agent_ready(self) -> bool:
        return self.agent_enabled and bool(self.agent_api_key)

    @field_validator(
        "gemini_api_keys",
        "groq_api_keys",
        "openrouter_api_keys",
        "ninerouter_api_keys",
        "ai_admin_jids",
        "api_cors_origins",
        mode="before",
    )
    @classmethod
    def _parse_keys_list(cls, value: str | list[str] | None) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            if not value.strip():
                return []
            return [k.strip() for k in value.split(",") if k.strip()]
        return value


