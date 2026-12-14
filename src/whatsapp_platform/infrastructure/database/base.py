"""SQLAlchemy Async engine and session setup."""

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class DatabaseConfigError(ValueError):
    """DATABASE_URL kosong atau bukan PostgreSQL."""


CONNECT_TIMEOUT_SECONDS = 10
COMMAND_TIMEOUT_SECONDS = 30


def ensure_postgres_url(db_url: str) -> None:
    """Tolak URL selain ``postgresql+asyncpg`` dengan petunjuk; URL asli tidak ditampilkan (berisi password)."""
    try:
        valid = make_url(db_url).drivername == "postgresql+asyncpg"
    except ArgumentError:
        valid = False
    if not valid:
        raise DatabaseConfigError(
            "DATABASE_URL harus berupa postgresql+asyncpg://user:password@host:5432/database. "
            "SQLite tidak didukung lagi; lihat DEPLOY.md untuk memindahkan data lama."
        )


def create_engine_and_session_factory(db_url: str):
    ensure_postgres_url(db_url)
    engine = create_async_engine(
        db_url,
        pool_size=5,
        max_overflow=5,
        # Cek koneksi sebelum dipakai, jadi bot pulih sendiri setelah PostgreSQL di-restart.
        pool_pre_ping=True,
        connect_args={"timeout": CONNECT_TIMEOUT_SECONDS, "command_timeout": COMMAND_TIMEOUT_SECONDS},
    )
    async_session_factory = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )
    return engine, async_session_factory
