"""MySQL helpers: SQLAlchemy 2 + PyMySQL, utf8mb4, InnoDB, UTC."""
import os
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import URL, Engine, create_engine, text
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

CHARSET = "utf8mb4"
COLLATION = "utf8mb4_unicode_ci"

# MySQL 8 gives a table utf8mb4_0900_ai_ci if only the charset is named,
# so the collation must always be stated explicitly.
TABLE_ARGS: dict[str, Any] = {
    "mysql_engine": "InnoDB",
    "mysql_charset": CHARSET,
    "mysql_collate": COLLATION,
}


def utcnow() -> datetime:
    """Naive UTC, which is what a MySQL DATETIME column stores."""
    return datetime.now(UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    """Each service subclasses this once, so every service gets its own MetaData."""


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, onupdate=utcnow, nullable=False
    )


class SoftDeleteMixin:
    deleted_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), nullable=True)


def url_from_env() -> URL:
    return URL.create(
        "mysql+pymysql",
        username=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        host=os.environ.get("DB_HOST", "mysql"),
        port=int(os.environ.get("DB_PORT", "3306")),
        database=os.environ["DB_NAME"],
        query={"charset": CHARSET},
    )


def make_engine(url: URL | None = None) -> Engine:
    return create_engine(
        url if url is not None else url_from_env(),
        pool_pre_ping=True,
        pool_recycle=1800,
        connect_args={
            "connect_timeout": 3,
            "collation": COLLATION,
            "init_command": "SET time_zone = '+00:00'",
        },
    )


def ping(engine: Engine) -> bool:
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
