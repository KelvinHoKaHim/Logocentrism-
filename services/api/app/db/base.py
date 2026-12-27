"""SQLAlchemy declarative base and cross-dialect column types."""

from typing import Any

from sqlalchemy import JSON, Text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.types import TypeDecorator, TypeEngine


class Base(DeclarativeBase):
    """Base class for all Audiobook Studio ORM models."""


JSONBCompat = JSON().with_variant(JSONB(), "postgresql")


class StringArray(TypeDecorator[list[str]]):
    """Store list[str] as PostgreSQL TEXT[] and JSON array on SQLite."""

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect: Dialect) -> TypeEngine[Any]:
        if dialect.name == "postgresql":
            return dialect.type_descriptor(ARRAY(Text()))
        return dialect.type_descriptor(JSON())

    def process_bind_param(self, value: list[str] | None, dialect: Dialect) -> list[str]:
        if value is None:
            return []
        return list(value)

    def process_result_value(self, value: Any, dialect: Dialect) -> list[str]:
        if value is None:
            return []
        return [str(item) for item in value]
