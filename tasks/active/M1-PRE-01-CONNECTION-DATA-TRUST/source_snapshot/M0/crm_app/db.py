"""SQLAlchemy 2.0 модели для CRM.

Lead → Client → Order — воронка продаж.
SQLite (aiosqlite) для MVP. Схема версионируется Alembic (migrations/),
рантайм-создание через create_all + _run_migrations пока сохранено.
"""

from __future__ import annotations

import enum
import json
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
    relationship,
)


class Base(DeclarativeBase):
    pass


# ── Перечисления ────────────────────────────────────────────────────────────


class LeadSource(enum.StrEnum):
    kwork = "kwork"
    telegram = "telegram"
    landing = "landing"
    free_audit = "free_audit"


class LeadStatus(enum.StrEnum):
    new = "new"
    contacted = "contacted"
    qualified = "qualified"
    converted = "converted"
    archived = "archived"


class OrderStatus(enum.StrEnum):
    new = "new"
    in_progress = "in_progress"
    delivered = "delivered"
    paid = "paid"
    cancelled = "cancelled"


# ── Модели ──────────────────────────────────────────────────────────────────


class Lead(Base):
    __tablename__ = "leads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[LeadSource] = mapped_column(
        Enum(LeadSource, name="lead_source", native_enum=False, length=20),
        nullable=False,
    )
    contact: Mapped[str] = mapped_column(String(255), nullable=False)
    nm_id: Mapped[str | None] = mapped_column(String(50), nullable=True)
    service_interest: Mapped[str | None] = mapped_column(String(10), nullable=True)
    status: Mapped[LeadStatus] = mapped_column(
        Enum(LeadStatus, name="lead_status", native_enum=False, length=20),
        nullable=False,
        default=LeadStatus.new,
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "source": self.source.value,
            "contact": self.contact,
            "nm_id": self.nm_id,
            "service_interest": self.service_interest,
            "status": self.status.value,
            "notes": self.notes,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class Client(Base):
    __tablename__ = "clients"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    contact: Mapped[str] = mapped_column(String(255), nullable=False)
    inn: Mapped[str | None] = mapped_column(String(20), nullable=True)
    total_orders: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_revenue: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    first_order_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_order_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

    orders: Mapped[list[Order]] = relationship(
        "Order", back_populates="client", cascade="all, delete-orphan"
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "contact": self.contact,
            "inn": self.inn,
            "total_orders": self.total_orders,
            "total_revenue": self.total_revenue,
            "first_order_at": self.first_order_at.isoformat() if self.first_order_at else None,
            "last_order_at": self.last_order_at.isoformat() if self.last_order_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(
        ForeignKey("clients.id", ondelete="CASCADE"), nullable=False
    )
    service_n: Mapped[str] = mapped_column(String(10), nullable=False)
    price: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[OrderStatus] = mapped_column(
        Enum(OrderStatus, name="order_status", native_enum=False, length=20),
        nullable=False,
        default=OrderStatus.new,
    )
    pdf_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    feedback_score: Mapped[int | None] = mapped_column(Integer, nullable=True)

    client: Mapped[Client] = relationship("Client", back_populates="orders")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "client_id": self.client_id,
            "service_n": self.service_n,
            "price": self.price,
            "status": self.status.value,
            "pdf_path": self.pdf_path,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "delivered_at": self.delivered_at.isoformat() if self.delivered_at else None,
            "feedback_score": self.feedback_score,
        }


# ── Модели Trial / Subscription / Anti-abuse ────────────────────────────────


class TrialStatus(enum.StrEnum):
    active = "active"
    paused = "paused"
    expired = "expired"
    completed = "completed"
    cancelled = "cancelled"


class TrialPattern(enum.StrEnum):
    a = "A"
    b = "B"


class SubscriptionStatus(enum.StrEnum):
    active = "active"
    cancelled = "cancelled"
    expired = "expired"
    suspended = "suspended"
    downgrade_pending = "downgrade_pending"
    past_due = "past_due"


class Trial(Base):
    """Trial-период пользователя портала."""

    __tablename__ = "trials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    pattern: Mapped[str] = mapped_column(String(1), nullable=False, default="A")
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    extended_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    base_tier: Mapped[str | None] = mapped_column(String(20), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "pattern": self.pattern,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "ends_at": self.ends_at.isoformat() if self.ends_at else None,
            "score": self.score,
            "status": self.status,
            "extended_days": self.extended_days,
            "base_tier": self.base_tier,
        }


class Subscription(Base):
    """Подписка пользователя. Цены — Numeric (Decimal), не Float."""

    __tablename__ = "subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    tier: Mapped[str] = mapped_column(String(20), nullable=False, default="free")
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"))
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    is_b2b: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_recurring: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    payment_method_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    next_tier: Mapped[str | None] = mapped_column(String(20), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "tier": self.tier,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "ends_at": self.ends_at.isoformat() if self.ends_at else None,
            "price": str(self.price),
            "status": self.status,
            "is_b2b": self.is_b2b,
            "is_recurring": self.is_recurring,
            "payment_method_id": self.payment_method_id,
        }


class TrustEvent(Base):
    """Событие, изменившее Trust Score пользователя."""

    __tablename__ = "trust_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(30), nullable=False)
    score_delta: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "event_type": self.event_type,
            "score_delta": self.score_delta,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class Fingerprint(Base):
    """Отпечаток сессии (не PII). Хранится 90 дней."""

    __tablename__ = "fingerprints"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    fingerprint_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "fingerprint_hash": self.fingerprint_hash,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class SellerIdHash(Base):
    """SHA-256 хэш WB seller_id. Сырой ID не храним."""

    __tablename__ = "seller_id_hashes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "hash": self.hash,
            "user_id": self.user_id,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class XRayRun(Base):
    __tablename__ = "xray_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shop_id: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "shop_id": self.shop_id,
            "status": self.status,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "result_json": self.result_json,
            "error_message": self.error_message,
        }


class Refund(Base):
    """Refund record — отдельная таблица для full/partial refunds."""

    __tablename__ = "refunds"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    payment_id: Mapped[int] = mapped_column(
        ForeignKey("payments.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    provider: Mapped[str] = mapped_column(
        String(20), nullable=False, default="yookassa"
    )
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="RUB")
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        Index("ix_refunds_payment", "payment_id"),
        Index("ix_refunds_provider", "provider"),
        Index("ix_refunds_status", "status"),
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "payment_id": self.payment_id,
            "provider": self.provider,
            "external_id": self.external_id,
            "amount": str(self.amount),
            "currency": self.currency,
            "status": self.status,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "error_message": self.error_message,
        }


class ForecastRun(Base):
    __tablename__ = "forecast_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String(50), nullable=False)
    shop_uid: Mapped[str] = mapped_column(String(32), nullable=False)
    sku_id: Mapped[str] = mapped_column(String(100), nullable=False)
    horizon_days: Mapped[int] = mapped_column(Integer, nullable=False, default=7)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC),
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "shop_uid": self.shop_uid,
            "sku_id": self.sku_id,
            "horizon_days": self.horizon_days,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class UserAction(Base):
    __tablename__ = "user_actions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int | None] = mapped_column(
        ForeignKey("xray_runs.id", ondelete="CASCADE"), nullable=True
    )
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    recommendation_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    sku_ref: Mapped[str | None] = mapped_column(String(100), nullable=True)
    suggested_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    applied_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    action_type: Mapped[str] = mapped_column(String(50), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    outcome_7d: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    outcome_14d: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    outcome_30d: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    applied_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "run_id": self.run_id,
            "user_id": self.user_id,
            "recommendation_type": self.recommendation_type,
            "sku_ref": self.sku_ref,
            "suggested_value": self.suggested_value,
            "applied_value": self.applied_value,
            "action_type": self.action_type,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "outcome_7d": self.outcome_7d.isoformat() if self.outcome_7d else None,
            "outcome_14d": self.outcome_14d.isoformat() if self.outcome_14d else None,
            "outcome_30d": self.outcome_30d.isoformat() if self.outcome_30d else None,
            "applied_at": self.applied_at.isoformat() if self.applied_at else None,
        }


# ── Модели Billing / Invoice / Webhook ───────────────────────────────────────


class Payment(Base):
    """Платёж через YooKassa. Цены — Numeric (Decimal), не Float."""

    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    yookassa_payment_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    tbank_payment_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    provider: Mapped[str] = mapped_column(String(20), nullable=False, default="yookassa")
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="RUB")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    tier: Mapped[str | None] = mapped_column(String(20), nullable=True)
    payment_method_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_recurring: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(36), nullable=True, unique=True, index=True)
    invoice_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "invoices.id", ondelete="SET NULL", name="fk_payments_invoice_id_invoices"
        ),
        nullable=True,
    )
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index(
            "uq_payments_invoice_succeeded",
            "invoice_id",
            unique=True,
            sqlite_where=text("invoice_id IS NOT NULL AND status = 'succeeded'"),
            postgresql_where=text("invoice_id IS NOT NULL AND status = 'succeeded'"),
        ),
        Index(
            "uq_payments_yookassa_id",
            "yookassa_payment_id",
            unique=True,
            sqlite_where=text("yookassa_payment_id IS NOT NULL"),
            postgresql_where=text("yookassa_payment_id IS NOT NULL"),
        ),
        Index(
            "uq_payments_tbank_id",
            "tbank_payment_id",
            unique=True,
            sqlite_where=text("tbank_payment_id IS NOT NULL"),
            postgresql_where=text("tbank_payment_id IS NOT NULL"),
        ),
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "yookassa_payment_id": self.yookassa_payment_id,
            "amount": str(self.amount),
            "currency": self.currency,
            "status": self.status,
            "tier": self.tier,
            "payment_method_id": self.payment_method_id,
            "is_recurring": self.is_recurring,
            "idempotency_key": self.idempotency_key,
            "invoice_id": self.invoice_id,
            "error_message": self.error_message,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "paid_at": self.paid_at.isoformat() if self.paid_at else None,
        }


class Invoice(Base):
    """B2B-счёт на оплату. Цены — Numeric (Decimal), не Float."""

    __tablename__ = "invoices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    number: Mapped[str] = mapped_column(String(20), nullable=False, unique=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    period_months: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    pdf_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    tier: Mapped[str | None] = mapped_column(String(20), nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True, default="RUB")
    pricing_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    period_label: Mapped[str | None] = mapped_column(String(40), nullable=True)
    payment_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "payments.id",
            ondelete="SET NULL",
            name="fk_invoices_payment_id_payments",
            use_alter=True,
        ),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "number": self.number,
            "user_id": self.user_id,
            "amount": str(self.amount),
            "period_months": self.period_months,
            "pdf_path": self.pdf_path,
            "status": self.status,
            "tier": self.tier,
            "currency": self.currency,
            "pricing_snapshot": self.pricing_snapshot,
            "period_label": self.period_label,
            "payment_id": self.payment_id,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "paid_at": self.paid_at.isoformat() if self.paid_at else None,
        }


class WebhookEvent(Base):
    """Событие вебхука для audit trail (провайдер-нейтральный ключ)."""

    __tablename__ = "webhook_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    provider: Mapped[str | None] = mapped_column(String(20), nullable=True)
    provider_event_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(36), nullable=True)
    status: Mapped[str | None] = mapped_column(String(20), nullable=True, default="processing")
    attempts: Mapped[int | None] = mapped_column(Integer, nullable=True, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    yookassa_payment_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    processed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        Index(
            "uq_webhook_provider_idempotency",
            "provider",
            "idempotency_key",
            unique=True,
            sqlite_where=text(
                "provider IS NOT NULL AND idempotency_key IS NOT NULL"
            ),
            postgresql_where=text(
                "provider IS NOT NULL AND idempotency_key IS NOT NULL"
            ),
        ),
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "event_type": self.event_type,
            "provider": self.provider,
            "provider_event_id": self.provider_event_id,
            "idempotency_key": self.idempotency_key,
            "status": self.status,
            "attempts": self.attempts,
            "last_error": self.last_error,
            "processed_at": self.processed_at.isoformat() if self.processed_at else None,
            "yookassa_payment_id": self.yookassa_payment_id,
            "payload_json": "[REDACTED — raw payload, see audit log]",
            "processed": self.processed,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class DunningAttempt(Base):
    """Попытка dunning-платежа (3 попытки: 1/3/7 дней)."""

    __tablename__ = "dunning_attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "attempt_number": self.attempt_number,
            "next_attempt_at": self.next_attempt_at.isoformat() if self.next_attempt_at else None,
            "status": self.status,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class PDNTransferLog(Base):
    """Лог передачи обезличенных данных в LLM (для DPIA).

    Хранит только хэш промпта и счётчик замен — без самих ПД.
    152-ФЗ: ст. 18.1 (DPIA), ст. 12 (трансграничная передача).
    """

    __tablename__ = "pdn_transfer_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    llm_prompt_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    redactions_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "llm_prompt_hash": self.llm_prompt_hash,
            "redactions_count": self.redactions_count,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


# ── Модели Portal (User, Workspace, Membership, RevokedToken) ───────────────


class VerificationToken(Base):
    """Одноразовый токен подтверждения email."""

    __tablename__ = "verification_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    token_type: Mapped[str] = mapped_column(String(20), nullable=False, default="email")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class User(Base):
    """Пользователь портала."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    trust_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_blocked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # 152-ФЗ: факт согласия на обработку ПД (фиксируется при регистрации)
    agreed_to_terms: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    pdn_consent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    marketing_consent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    consent_revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_password_change: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False), nullable=False, default=lambda: datetime.now(UTC)
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "email": self.email,
            "phone": self.phone,
            "name": self.name,
            "trust_score": self.trust_score,
            "is_deleted": self.is_deleted,
            "agreed_to_terms": self.agreed_to_terms,
            "pdn_consent": self.pdn_consent,
            "marketing_consent": self.marketing_consent,
            "deleted_at": self.deleted_at.isoformat() if self.deleted_at else None,
            "consent_revoked_at": self.consent_revoked_at.isoformat() if self.consent_revoked_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class Workspace(Base):
    """Рабочее пространство (верхнеуровневая сущность)."""

    __tablename__ = "workspaces"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    owner_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    tier: Mapped[str] = mapped_column(String(20), nullable=False, default="free")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "owner_id": self.owner_id,
            "tier": self.tier,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class Membership(Base):
    """Членство пользователя в workspace."""

    __tablename__ = "memberships"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(30), nullable=False, default="viewer")
    invited_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    accepted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "workspace_id": self.workspace_id,
            "role": self.role,
            "invited_at": self.invited_at.isoformat() if self.invited_at else None,
            "accepted_at": self.accepted_at.isoformat() if self.accepted_at else None,
        }


class RevokedToken(Base):
    """Blacklist отозванных JWT токенов."""

    __tablename__ = "revoked_tokens"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # jti
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    revoked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "token_hash": self.token_hash,
            "revoked_at": self.revoked_at.isoformat() if self.revoked_at else None,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
        }


class AuditLog(Base):
    """Аудит-лог действий Owner/Admin."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    action: Mapped[str] = mapped_column(String(50), nullable=False)
    resource: Mapped[str] = mapped_column(String(50), nullable=False)
    changes_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    created_at: Mapped[datetime] = mapped_column(        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "workspace_id": self.workspace_id,
            "action": self.action,
            "resource": self.resource,
            "changes_json": self.changes_json,
            "ip": self.ip,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


# ── Магазины маркетплейсов ──────────────────────────────────────────────────


class ShopStatus(enum.StrEnum):
    """Статус подключения магазина."""

    ACTIVE = "active"
    DISCONNECTED = "disconnected"
    ERROR = "error"
    #: Пользователь удалил магазин из кабинета (soft-delete: `deleted_at`).
    DELETED = "deleted"


class Shop(Base):
    """Подключённый магазин маркетплейса (SQLite-persistence).

    Секреты не хранятся в открытом виде:
    - `api_key_encrypted` — Fernet-токен основного секрета
      (api_key для WB/Ozon, oauth_token для Яндекс.Маркет);
    - `access_data_encrypted` — Fernet-токен JSON с остальными полями доступа;
    - `seller_id_hash` — SHA-256 хэш seller_id (сырой ID не храним).

    `user_id` — синтетический идентификатор портала вида `user_<shop_id>`,
    поэтому это не FK на `users.id` (там целочисленные PK реальных строк).
    """

    __tablename__ = "shops"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shop_uid: Mapped[str] = mapped_column(String(32), nullable=False, unique=True, index=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    marketplace: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    shop_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    #: Имя магазина, заданное пользователем (user-facing, Connect 2.0).
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    #: Когда истекает текущий ключ доступа (плановая ротация).
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    #: Стадия синхронизации 0..5 (0 — не синхронизировался).
    sync_stage: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: Время последней успешной синхронизации.
    last_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    #: Последняя ошибка синхронизации (для UI «что пошло не так»).
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    #: Soft-delete: заполняется при удалении магазина пользователем.
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    shop_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    api_key_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    access_data_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    seller_id_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=ShopStatus.ACTIVE.value
    )
    # WB-специфичные поля (см. docs/WB_CONNECT.md, §5)
    api_token_access_level: Mapped[str | None] = mapped_column(
        String(20), nullable=True
    )
    api_token_categories: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )
    api_token_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    api_token_issued_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    api_token_deprecated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Ozon-специфичные поля (см. docs/OZON_CONNECT.md)
    api_client_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="Ozon Client ID (числовой, публичный)"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    @property
    def access_data(self) -> dict[str, Any]:
        """Поля доступа с расшифрованным основным секретом (только в памяти)."""
        from .shop_store import decrypt_access_data

        return decrypt_access_data(self)

    @property
    def masked_api_key(self) -> str:
        """Маскированный секрет для логов и API-ответов."""
        from .shop_store import decrypt_secret, mask_secret

        if not self.api_key_encrypted:
            return ""
        try:
            return mask_secret(decrypt_secret(self.api_key_encrypted))
        except Exception:  # noqa: BLE001 — повреждённый токен не должен ронять ответ
            return "***"

    def to_dict(self) -> dict[str, Any]:
        """Безопасное представление: без открытых секретов."""
        return {
            "id": self.id,
            "shop_uid": self.shop_uid,
            "user_id": self.user_id,
            "marketplace": self.marketplace,
            "shop_name": self.shop_name,
            "name": self.name or self.shop_name,
            "shop_ref": self.shop_ref,
            "api_key_masked": self.masked_api_key,
            "seller_id_hash": self.seller_id_hash,
            "status": self.status,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "sync_stage": self.sync_stage or 0,
            "last_synced_at": (
                self.last_synced_at.isoformat() if self.last_synced_at else None
            ),
            "last_error": self.last_error,
            "deleted_at": self.deleted_at.isoformat() if self.deleted_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class MasterProduct(Base):
    """Мастер-товар: один и тот же физический товар на разных маркетплейсах.

    Селлер продаёт одну и ту же вещь на WB, Ozon и ЯМ тремя отдельными
    карточками. Себестоимость у них общая — её и держит мастер-товар,
    а карточки площадок (``products``) ссылаются на него через
    ``Product.master_id``.

    ``master_sku`` — собственный артикул селлера (внутренний ключ),
    уникальный в рамках пользователя: ``uq_master_user_sku``.
    """

    __tablename__ = "master_products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    #: Внутренний артикул селлера — объединяющий ключ для карточек МП.
    master_sku: Mapped[str] = mapped_column(String(128), nullable=False)
    #: JSON с 13 компонентами себестоимости (общий для всех карточек).
    cost_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        UniqueConstraint("user_id", "master_sku", name="uq_master_user_sku"),
    )


class Product(Base):
    """Карточка товара маркетплейса (склад синонимов Product → Sku).

    `external_id` — идентификатор карточки у площадки: WB `nmId`, Ozon `product_id`,
    ЯМ `offerId`. Себестоимость хранится JSON-ом (13 компонентов) — схема
    разворачивается движком unit-econ/margin-control, а не колонками.
    """

    __tablename__ = "products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shop_id: Mapped[int] = mapped_column(
        ForeignKey("shops.id", ondelete="CASCADE"), nullable=False, index=True
    )
    #: Тенант (multi-tenancy, RLS). NULL для старых записей (обратная совместимость).
    tenant_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    #: Идентификатор карточки у площадки (WB nmId / Ozon product_id / ЯМ offerId).
    external_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    #: Артикул продавца (vendor_code). Используется для массового импорта
    #: себестоимости через CSV. Отличается от external_id (nmId/product_id).
    vendor_code: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    #: Мастер-товар: объединение этой карточки с карточками других МП.
    #: NULL — карточка ещё не сгруппирована (обычное состояние до онбординга).
    master_id: Mapped[int | None] = mapped_column(
        ForeignKey("master_products.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    brand: Mapped[str | None] = mapped_column(String(255), nullable=True)
    category: Mapped[str | None] = mapped_column(String(255), nullable=True)
    current_price: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0")
    )
    #: JSON с 13 компонентами себестоимости (cost, logistics, kvv, ...).
    cost_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    stock: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, onupdate=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        UniqueConstraint("shop_id", "external_id", name="uq_product_shop_external"),
    )


class Sku(Base):
    """Размер/вариация карточки: barcode (WB) / SKU (Ozon) / offerId (ЯМ).

    Именно по этим записям работают Unit-Econ, Forecast, ABC-XYZ и Stock —
    выручка и остаток площадки приходят в разрезе SKU, а не карточки.
    """

    __tablename__ = "skus"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True
    )
    shop_id: Mapped[int] = mapped_column(
        ForeignKey("shops.id", ondelete="CASCADE"), nullable=False, index=True
    )
    #: barcode (WB) / SKU (Ozon) / offerId (ЯМ).
    sku_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    current_price: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0")
    )
    cost_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    stock: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, onupdate=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        UniqueConstraint("shop_id", "sku_id", name="uq_sku_shop_sku"),
    )


class CostHistory(Base):
    """История изменений себестоимости — журнал для прозрачности.

    Каждая запись — факт: какая себестоимость была до правки и какая стала.
    Себестоимость — обязательное условие расчёта маржи, поэтому правки
    обязаны быть прослеживаемыми (кто, когда, почему и на сколько изменил).

    `sku_row_id` — локальный PK строки ``skus``, а не ``sku_id`` (barcode):
    у одной карточки несколько размеров, поэтому прайс-правки приходят в
    разрезе карточки (``products.id``), а ``sku_id`` в пути запроса —
    просто способ найти карточку.
    """

    __tablename__ = "cost_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: Локальный PK карточки товара (``products.id``).
    sku_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True
    )
    old_cost: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"))
    new_cost: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"))
    changed_by: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    #: Компоненты, из которых складывалась себестоимость (JSON).
    components_json: Mapped[str | None] = mapped_column(Text, nullable=True)


class MarketplaceSnapshot(Base):
    """Ежедневный срез состояния магазина маркетплейса.

    Хранит агрегаты для быстрой аналитики (sku_count, revenue, avg_price, rating)
    и полный JSON для детального разбора. Идемпотентность — по (shop_uid, snapshot_date).
    """

    __tablename__ = "marketplace_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shop_uid: Mapped[str] = mapped_column(String(32), nullable=False)
    marketplace: Mapped[str] = mapped_column(String(10), nullable=False)
    snapshot_date: Mapped[datetime] = mapped_column(
        Date, nullable=False, default=lambda: datetime.now(UTC).date()
    )
    sku_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    revenue: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    avg_price: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    rating: Mapped[float | None] = mapped_column(Float, nullable=True)
    data_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        Index(
            "ix_marketplace_snapshots_shop_date",
            "shop_uid",
            "snapshot_date",
        ),
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "shop_uid": self.shop_uid,
            "marketplace": self.marketplace,
            "snapshot_date": self.snapshot_date.isoformat() if self.snapshot_date else None,
            "sku_count": self.sku_count,
            "revenue": str(self.revenue) if self.revenue is not None else None,
            "avg_price": str(self.avg_price) if self.avg_price is not None else None,
            "rating": self.rating,
            "data_json": self.data_json,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class MarketplaceOrder(Base):
    """Заказы маркетплейса (WB/Ozon/ЯМ) — отдельно от CRM orders.

    Хранит реальные заказы маркетплейса для аналитики и дашбордов.
    marketplace-заказы не смешиваются с CRM-заказами (таблица `orders`).
    """

    __tablename__ = "marketplace_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shop_uid: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    marketplace: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    #: Тенант (multi-tenancy, RLS). NULL для старых записей (обратная совместимость).
    tenant_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    order_id: Mapped[str] = mapped_column(String(64), nullable=False)
    nm_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: Legacy-цена (РРЦ). Оставлена для совместимости старых экранов и тестов;
    #: для WB заполняется priceWithDisc БЕЗ forPay/finishedPrice (см. sync.py).
    #: Как универсальную базу прибыли использовать запрещено.
    price: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    #: База продавца: priceWithDisc WB (цена со скидкой продавца, до комиссии).
    #: None = данных нет (не 0.0).
    seller_price_basis: Mapped[float | None] = mapped_column(Float, nullable=True)
    #: Цена, заплаченная покупателем: finishedPrice WB (после СПП площадки).
    buyer_paid_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    #: Причина, почему цена не заполнена: None | "missing_price_basis".
    price_basis_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str | None] = mapped_column(String(50), nullable=True)
    fulfillment_model: Mapped[str | None] = mapped_column(String(32), nullable=True)
    fulfillment_variant: Mapped[str | None] = mapped_column(String(40), nullable=True)
    model_resolution: Mapped[str | None] = mapped_column(String(16), nullable=True)
    model_evidence: Mapped[str | None] = mapped_column(String(512), nullable=True)
    vendor_model_value: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source_operation: Mapped[str | None] = mapped_column(String(160), nullable=True)
    source_platform: Mapped[str | None] = mapped_column(String(40), nullable=True)
    delivery_route: Mapped[str | None] = mapped_column(String(80), nullable=True)
    order_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    record_type: Mapped[str | None] = mapped_column(String(10), nullable=True)  # order|sale
    raw_data: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        UniqueConstraint("shop_uid", "order_id", name="uq_marketplace_orders_shop_order"),
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "shop_uid": self.shop_uid,
            "marketplace": self.marketplace,
            "order_id": self.order_id,
            "nm_id": self.nm_id,
            "price": self.price,
            "seller_price_basis": self.seller_price_basis,
            "buyer_paid_price": self.buyer_paid_price,
            "price_basis_status": self.price_basis_status,
            "quantity": self.quantity,
            "status": self.status,
            "fulfillment_model": self.fulfillment_model,
            "fulfillment_variant": self.fulfillment_variant,
            "model_resolution": self.model_resolution,
            "model_evidence": self.model_evidence,
            "vendor_model_value": self.vendor_model_value,
            "source_operation": self.source_operation,
            "source_platform": self.source_platform,
            "delivery_route": self.delivery_route,
            "order_date": self.order_date.isoformat() if self.order_date else None,
            "record_type": self.record_type,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class PhoneVerification(Base):
    """Верификация телефона по SMS-коду.

    Телефон хранится только в виде SHA-256 хэша (152-ФЗ).
    Код также хранится в виде хэша.
    """

    __tablename__ = "phone_verifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    phone_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "phone_hash": self.phone_hash,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "attempts": self.attempts,
            "status": self.status,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class SiteEvent(Base):
    """Анонимное событие лендинга для аналитики без ПД (152-ФЗ).

    Храним только имя события, JSON-свойства (без email/IP/UA/ФИО) и
    SHA-256 хэш session_id. Сырой session_id не сохраняется.
    """

    __tablename__ = "site_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_name: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    props_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    session_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "event_name": self.event_name,
            "props_json": self.props_json,
            "session_hash": self.session_hash,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class Feedback(Base):
    """Обратная связь от пользователей."""

    __tablename__ = "feedback"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    type: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    screenshot_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "type": self.type,
            "text": self.text,
            "email": self.email,
            "screenshot_path": self.screenshot_path,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


# ── Reviews Reply ────────────────────────────────────────────────────────────


class ReviewTopic(enum.StrEnum):
    quality = "quality"
    delivery = "delivery"
    pricing = "pricing"
    service = "service"
    usability = "usability"
    other = "other"


class ReviewSentiment(enum.StrEnum):
    positive = "positive"
    negative = "negative"
    neutral = "neutral"


class ReviewUrgency(enum.StrEnum):
    low = "low"
    medium = "medium"
    high = "high"


class Review(Base):
    """Отзыв с WB или другого источника."""

    __tablename__ = "reviews"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    external_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True, unique=True)
    source: Mapped[str] = mapped_column(String(50), nullable=False, default="wb")
    nm_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    author_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    photos_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    topic: Mapped[ReviewTopic | None] = mapped_column(
        Enum(ReviewTopic, name="review_topic", native_enum=False, length=20), nullable=True
    )
    sentiment: Mapped[ReviewSentiment | None] = mapped_column(
        Enum(ReviewSentiment, name="review_sentiment", native_enum=False, length=20), nullable=True
    )
    urgency: Mapped[ReviewUrgency | None] = mapped_column(
        Enum(ReviewUrgency, name="review_urgency", native_enum=False, length=20), nullable=True
    )
    keywords: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_published: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    replies: Mapped[list[ReviewReply]] = relationship(
        back_populates="review", cascade="all, delete-orphan"
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "external_id": self.external_id,
            "source": self.source,
            "nm_id": self.nm_id,
            "author_name": self.author_name,
            "photos": json.loads(self.photos_json) if self.photos_json else [],
            "text": self.text,
            "rating": self.rating,
            "topic": self.topic.value if self.topic else None,
            "sentiment": self.sentiment.value if self.sentiment else None,
            "urgency": self.urgency.value if self.urgency else None,
            "keywords": self.keywords,
            "is_published": self.is_published,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "synced_at": self.synced_at.isoformat() if self.synced_at else None,
        }


class ReviewReply(Base):
    """Шаблонный ответ на отзыв (без LLM)."""

    __tablename__ = "review_replies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    review_id: Mapped[int] = mapped_column(
        ForeignKey("reviews.id", ondelete="CASCADE"), nullable=False
    )
    tone: Mapped[str] = mapped_column(String(20), nullable=False)
    topic: Mapped[str] = mapped_column(String(20), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    is_published: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    review: Mapped[Review] = relationship(back_populates="replies")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "review_id": self.review_id,
            "tone": self.tone,
            "topic": self.topic,
            "body": self.body,
            "is_published": self.is_published,
            "published_at": self.published_at.isoformat() if self.published_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class PDFReport(Base):
    """Клиентский PDF-отчёт (xray / margin / unit-econ)."""

    __tablename__ = "pdf_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    report_type: Mapped[str] = mapped_column(String(20), nullable=False)
    shop_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    sku_ids_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    pdf_path: Mapped[str | None] = mapped_column(String(500), nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "report_type": self.report_type,
            "shop_id": self.shop_id,
            "sku_ids_json": self.sku_ids_json,
            "file_size_bytes": self.file_size_bytes,
            "generated_at": self.generated_at.isoformat() if self.generated_at else None,
            "pdf_path": self.pdf_path,
        }


class AdvertCost(Base):
    """Рекламные расходы WB по дням (из /adv/v3/fullstats)."""

    __tablename__ = "advert_costs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    shop_uid: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    date: Mapped[str] = mapped_column(String(10), nullable=False)  # YYYY-MM-DD
    campaign_id: Mapped[int] = mapped_column(Integer, nullable=False)
    spend: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    views: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    clicks: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "shop_uid": self.shop_uid,
            "date": self.date,
            "campaign_id": self.campaign_id,
            "spend": self.spend,
            "views": self.views,
            "clicks": self.clicks,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class WbFinanceReport(Base):
    """Детализация отчёта о реализации WB — finance-api, одна строка отчёта.

    Источник: POST /api/finance/v1/sales-reports/detailed
    (docs/WB_API_MAP.md, раздел «Документы и бухгалтерия»). В ответе 96 полей
    на строку — это вся таблица, включая штрафы (`penalty`), хранение
    (`paid_storage`) и логистику (`delivery_service`).

    Отличие от `fetch_sales()` (statistics-api): там только продажи и цены,
    здесь — полная юнит-экономика реализации: ВВ, удержания, логистика,
    хранение, эквайринг, скидки. Заменить детализацию отчёта выборкой продаж
    нельзя.

    Три поля ответа осознанно НЕ зеркалятся в типизированные колонки:
    `dateFrom`/`dateTo` — у всех строк одного отчёта они одинаковые (это
    границы отчёта, а не строки), поэтому период хранится своими колонками
    `date_from`/`date_to`, а `reportId` — своя Integer-колонка. Все три
    значения остаются в `raw_data`.

    `raw_data` — полный JSON строки: новые поля WB не требуют миграции схемы.
    """

    __tablename__ = "wb_finance_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: Магазин-владелец (shops.shop_uid).
    shop_uid: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    marketplace: Mapped[str] = mapped_column(String(10), nullable=False, default="wb")
    #: Чья строка. `user_20` — синтетический ID портала, как у shops.user_id.
    owner_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    #: reportId из ответа WB — связка строк в один отчёт.
    report_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    date_from: Mapped[str | None] = mapped_column(String(10), nullable=True)
    date_to: Mapped[str | None] = mapped_column(String(10), nullable=True)
    period: Mapped[str | None] = mapped_column(String(10), nullable=True)  # daily|weekly
    #: Полный JSON строки ответа WB (включая dateFrom/dateTo).
    raw_data: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        # Один отчёт WB = один reportId. Строки различаются составным ключом:
        # report + тип документа + артикул + даты. srid/orderUid не годятся —
        # у них бывает None (удержания и штрафы идут без заказа).
        UniqueConstraint(
            "shop_uid", "report_id", "rrd_id", "doc_type_name",
            "nm_id", "rr_date", "sale_dt", "order_uid",
            name="uq_wb_finance_report_row",
        ),
    )

    acquiring_bank: Mapped[str | None] = mapped_column(String, nullable=True)  # acquiringBank
    acquiring_fee: Mapped[float | None] = mapped_column(Float, nullable=True)  # acquiringFee
    acquiring_percent: Mapped[float | None] = mapped_column(Float, nullable=True)  # acquiringPercent
    additional_payment: Mapped[float | None] = mapped_column(Float, nullable=True)  # additionalPayment
    agency_vat: Mapped[float | None] = mapped_column(Float, nullable=True)  # agencyVat
    article_substitution: Mapped[str | None] = mapped_column(String, nullable=True)  # articleSubstitution
    b2b_customer_tin: Mapped[str | None] = mapped_column(String, nullable=True)  # b2bCustomerTin
    bonus_type_name: Mapped[str | None] = mapped_column(String, nullable=True)  # bonusTypeName
    brand_name: Mapped[str | None] = mapped_column(String, nullable=True)  # brandName
    buyer_tax_registration_reason_code: Mapped[str | None] = mapped_column(String, nullable=True)  # buyerTaxRegistrationReasonCode
    cashback_amount: Mapped[float | None] = mapped_column(Float, nullable=True)  # cashbackAmount
    cashback_commission_change: Mapped[float | None] = mapped_column(Float, nullable=True)  # cashbackCommissionChange
    cashback_discount: Mapped[float | None] = mapped_column(Float, nullable=True)  # cashbackDiscount
    commission_percent: Mapped[float | None] = mapped_column(Float, nullable=True)  # commissionPercent
    country: Mapped[str | None] = mapped_column(String, nullable=True)  # country
    create_date: Mapped[str | None] = mapped_column(String, nullable=True)  # createDate
    currency: Mapped[str | None] = mapped_column(String, nullable=True)  # currency
    declaration_number: Mapped[str | None] = mapped_column(String, nullable=True)  # declarationNumber
    deduction: Mapped[float | None] = mapped_column(Float, nullable=True)  # deduction
    delivery_amount: Mapped[float | None] = mapped_column(Float, nullable=True)  # deliveryAmount
    delivery_method: Mapped[str | None] = mapped_column(String, nullable=True)  # deliveryMethod
    delivery_service: Mapped[float | None] = mapped_column(Float, nullable=True)  # deliveryService
    dlv_prc: Mapped[float | None] = mapped_column(Float, nullable=True)  # dlvPrc
    doc_type_name: Mapped[str | None] = mapped_column(String, nullable=True)  # docTypeName
    fix_tariff_date_from: Mapped[str | None] = mapped_column(String, nullable=True)  # fixTariffDateFrom
    fix_tariff_date_to: Mapped[str | None] = mapped_column(String, nullable=True)  # fixTariffDateTo
    for_pay: Mapped[float | None] = mapped_column(Float, nullable=True)  # forPay
    gi_box_type_name: Mapped[str | None] = mapped_column(String, nullable=True)  # giBoxTypeName
    gi_id: Mapped[float | None] = mapped_column(Float, nullable=True)  # giId
    installment_cofinancing_amount: Mapped[float | None] = mapped_column(Float, nullable=True)  # installmentCofinancingAmount
    is_b2b: Mapped[bool | None] = mapped_column(Boolean, nullable=True)  # isB2b
    is_kgvp_v2: Mapped[float | None] = mapped_column(Float, nullable=True)  # isKgvpV2
    kiz: Mapped[str | None] = mapped_column(String, nullable=True)  # kiz
    kvw: Mapped[float | None] = mapped_column(Float, nullable=True)  # kvw
    kvw_base: Mapped[float | None] = mapped_column(Float, nullable=True)  # kvwBase
    loyalty_discount: Mapped[float | None] = mapped_column(Float, nullable=True)  # loyaltyDiscount
    loyalty_id: Mapped[float | None] = mapped_column(Float, nullable=True)  # loyaltyId
    nm_id: Mapped[float | None] = mapped_column(Float, nullable=True)  # nmId
    office_name: Mapped[str | None] = mapped_column(String, nullable=True)  # officeName
    order_dt: Mapped[str | None] = mapped_column(String, nullable=True)  # orderDt
    order_id: Mapped[float | None] = mapped_column(Float, nullable=True)  # orderId
    order_uid: Mapped[str | None] = mapped_column(String, nullable=True)  # orderUid
    paid_acceptance: Mapped[float | None] = mapped_column(Float, nullable=True)  # paidAcceptance
    paid_storage: Mapped[float | None] = mapped_column(Float, nullable=True)  # paidStorage
    paid_with_social_certificate: Mapped[bool | None] = mapped_column(Boolean, nullable=True)  # paidWithSocialCertificate
    payment_processing: Mapped[float | None] = mapped_column(Float, nullable=True)  # paymentProcessing
    payment_schedule: Mapped[float | None] = mapped_column(Float, nullable=True)  # paymentSchedule
    penalty: Mapped[float | None] = mapped_column(Float, nullable=True)  # penalty
    ppvz_office_id: Mapped[float | None] = mapped_column(Float, nullable=True)  # ppvzOfficeId
    ppvz_office_name: Mapped[str | None] = mapped_column(String, nullable=True)  # ppvzOfficeName
    ppvz_reward: Mapped[float | None] = mapped_column(Float, nullable=True)  # ppvzReward
    ppvz_sales_commission: Mapped[float | None] = mapped_column(Float, nullable=True)  # ppvzSalesCommission
    ppvz_supplier_inn: Mapped[str | None] = mapped_column(String, nullable=True)  # ppvzSupplierInn
    ppvz_supplier_name: Mapped[str | None] = mapped_column(String, nullable=True)  # ppvzSupplierName
    product_discount_for_report: Mapped[float | None] = mapped_column(Float, nullable=True)  # productDiscountForReport
    quantity: Mapped[float | None] = mapped_column(Float, nullable=True)  # quantity
    rebill_logistic_cost: Mapped[float | None] = mapped_column(Float, nullable=True)  # rebillLogisticCost
    rebill_logistic_org: Mapped[str | None] = mapped_column(String, nullable=True)  # rebillLogisticOrg
    report_type: Mapped[float | None] = mapped_column(Float, nullable=True)  # reportType
    retail_amount: Mapped[float | None] = mapped_column(Float, nullable=True)  # retailAmount
    retail_price: Mapped[float | None] = mapped_column(Float, nullable=True)  # retailPrice
    retail_price_with_disc: Mapped[float | None] = mapped_column(Float, nullable=True)  # retailPriceWithDisc
    return_amount: Mapped[float | None] = mapped_column(Float, nullable=True)  # returnAmount
    rr_date: Mapped[str | None] = mapped_column(String, nullable=True)  # rrDate
    rrd_id: Mapped[float | None] = mapped_column(Float, nullable=True)  # rrdId
    sale_dt: Mapped[str | None] = mapped_column(String, nullable=True)  # saleDt
    sale_percent: Mapped[float | None] = mapped_column(Float, nullable=True)  # salePercent
    sale_price_affiliated_discount_prc: Mapped[float | None] = mapped_column(Float, nullable=True)  # salePriceAffiliatedDiscountPrc
    sale_price_promocode_discount_prc: Mapped[float | None] = mapped_column(Float, nullable=True)  # salePricePromocodeDiscountPrc
    sale_price_wholesale_discount_prc: Mapped[float | None] = mapped_column(Float, nullable=True)  # salePriceWholesaleDiscountPrc
    seller_oper_name: Mapped[str | None] = mapped_column(String, nullable=True)  # sellerOperName
    seller_promo: Mapped[float | None] = mapped_column(Float, nullable=True)  # sellerPromo
    seller_promo_discount: Mapped[float | None] = mapped_column(Float, nullable=True)  # sellerPromoDiscount
    seller_promo_id: Mapped[float | None] = mapped_column(Float, nullable=True)  # sellerPromoId
    shk_id: Mapped[float | None] = mapped_column(Float, nullable=True)  # shkId
    sku: Mapped[str | None] = mapped_column(String, nullable=True)  # sku
    spp: Mapped[float | None] = mapped_column(Float, nullable=True)  # spp
    srid: Mapped[str | None] = mapped_column(String, nullable=True)  # srid
    srv_dbs: Mapped[bool | None] = mapped_column(Boolean, nullable=True)  # srvDbs
    sticker_id: Mapped[str | None] = mapped_column(String, nullable=True)  # stickerId
    subject_name: Mapped[str | None] = mapped_column(String, nullable=True)  # subjectName
    sup_rating_up: Mapped[float | None] = mapped_column(Float, nullable=True)  # supRatingUp
    tech_size: Mapped[str | None] = mapped_column(String, nullable=True)  # techSize
    title: Mapped[str | None] = mapped_column(String, nullable=True)  # title
    trbx_id: Mapped[str | None] = mapped_column(String, nullable=True)  # trbxId
    utd_ucd_date: Mapped[str | None] = mapped_column(String, nullable=True)  # utdUcdDate
    utd_ucd_number: Mapped[str | None] = mapped_column(String, nullable=True)  # utdUcdNumber
    uuid_promocode: Mapped[str | None] = mapped_column(String, nullable=True)  # uuidPromocode
    vendor_code: Mapped[str | None] = mapped_column(String, nullable=True)  # vendorCode
    vw: Mapped[float | None] = mapped_column(Float, nullable=True)  # vw
    vw_nds: Mapped[float | None] = mapped_column(Float, nullable=True)  # vwNds
    warehouse_logistics_coeff: Mapped[float | None] = mapped_column(Float, nullable=True)  # warehouseLogisticsCoeff
    wibes_discount_percent: Mapped[float | None] = mapped_column(Float, nullable=True)  # wibesDiscountPercent

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "shop_uid": self.shop_uid,
            "marketplace": self.marketplace,
            "owner_id": self.owner_id,
            "report_id": self.report_id,
            "date_from": self.date_from,
            "date_to": self.date_to,
            "period": self.period,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "acquiringBank": self.acquiring_bank,
            "acquiringFee": self.acquiring_fee,
            "acquiringPercent": self.acquiring_percent,
            "additionalPayment": self.additional_payment,
            "agencyVat": self.agency_vat,
            "articleSubstitution": self.article_substitution,
            "b2bCustomerTin": self.b2b_customer_tin,
            "bonusTypeName": self.bonus_type_name,
            "brandName": self.brand_name,
            "buyerTaxRegistrationReasonCode": self.buyer_tax_registration_reason_code,
            "cashbackAmount": self.cashback_amount,
            "cashbackCommissionChange": self.cashback_commission_change,
            "cashbackDiscount": self.cashback_discount,
            "commissionPercent": self.commission_percent,
            "country": self.country,
            "createDate": self.create_date,
            "currency": self.currency,
            "declarationNumber": self.declaration_number,
            "deduction": self.deduction,
            "deliveryAmount": self.delivery_amount,
            "deliveryMethod": self.delivery_method,
            "deliveryService": self.delivery_service,
            "dlvPrc": self.dlv_prc,
            "docTypeName": self.doc_type_name,
            "fixTariffDateFrom": self.fix_tariff_date_from,
            "fixTariffDateTo": self.fix_tariff_date_to,
            "forPay": self.for_pay,
            "giBoxTypeName": self.gi_box_type_name,
            "giId": self.gi_id,
            "installmentCofinancingAmount": self.installment_cofinancing_amount,
            "isB2b": self.is_b2b,
            "isKgvpV2": self.is_kgvp_v2,
            "kiz": self.kiz,
            "kvw": self.kvw,
            "kvwBase": self.kvw_base,
            "loyaltyDiscount": self.loyalty_discount,
            "loyaltyId": self.loyalty_id,
            "nmId": self.nm_id,
            "officeName": self.office_name,
            "orderDt": self.order_dt,
            "orderId": self.order_id,
            "orderUid": self.order_uid,
            "paidAcceptance": self.paid_acceptance,
            "paidStorage": self.paid_storage,
            "paidWithSocialCertificate": self.paid_with_social_certificate,
            "paymentProcessing": self.payment_processing,
            "paymentSchedule": self.payment_schedule,
            "penalty": self.penalty,
            "ppvzOfficeId": self.ppvz_office_id,            "ppvzOfficeName": self.ppvz_office_name,
            "ppvzReward": self.ppvz_reward,
            "ppvzSalesCommission": self.ppvz_sales_commission,
            "ppvzSupplierInn": self.ppvz_supplier_inn,
            "ppvzSupplierName": self.ppvz_supplier_name,
            "productDiscountForReport": self.product_discount_for_report,
            "quantity": self.quantity,
            "rebillLogisticCost": self.rebill_logistic_cost,
            "rebillLogisticOrg": self.rebill_logistic_org,
            "reportType": self.report_type,
            "retailAmount": self.retail_amount,
            "retailPrice": self.retail_price,
            "retailPriceWithDisc": self.retail_price_with_disc,
            "returnAmount": self.return_amount,
            "rrDate": self.rr_date,
            "rrdId": self.rrd_id,
            "saleDt": self.sale_dt,
            "salePercent": self.sale_percent,
            "salePriceAffiliatedDiscountPrc": self.sale_price_affiliated_discount_prc,
            "salePricePromocodeDiscountPrc": self.sale_price_promocode_discount_prc,
            "salePriceWholesaleDiscountPrc": self.sale_price_wholesale_discount_prc,
            "sellerOperName": self.seller_oper_name,
            "sellerPromo": self.seller_promo,
            "sellerPromoDiscount": self.seller_promo_discount,
            "sellerPromoId": self.seller_promo_id,
            "shkId": self.shk_id,
            "sku": self.sku,
            "spp": self.spp,
            "srid": self.srid,
            "srvDbs": self.srv_dbs,
            "stickerId": self.sticker_id,
            "subjectName": self.subject_name,
            "supRatingUp": self.sup_rating_up,
            "techSize": self.tech_size,
            "title": self.title,
            "trbxId": self.trbx_id,
            "utdUcdDate": self.utd_ucd_date,
            "utdUcdNumber": self.utd_ucd_number,
            "uuidPromocode": self.uuid_promocode,
            "vendorCode": self.vendor_code,
            "vw": self.vw,
            "vwNds": self.vw_nds,
            "warehouseLogisticsCoeff": self.warehouse_logistics_coeff,
            "wibesDiscountPercent": self.wibes_discount_percent,
        }




class WbFinanceSyncState(Base):
    """Durable cursor and completeness marker for a finance report period."""

    __tablename__ = "wb_finance_sync_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shop_uid: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    owner_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    date_from: Mapped[str] = mapped_column(String(10), nullable=False)
    date_to: Mapped[str] = mapped_column(String(10), nullable=False)
    cursor_rrd_id: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    complete: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        UniqueConstraint(
            "shop_uid", "date_from", "date_to",
            name="uq_wb_finance_sync_state_period",
        ),
    )


#: (имя поля в ответе WB, имя колонки, SQLAlchemy-тип) — карта 93 зеркалируемых
#: полей. Держим рядом с parse_finance_row, чтобы список не расходился с моделью.
_FINANCE_FIELD_MAP: list[tuple[str, str, str]] = [
    ("acquiringBank", "acquiring_bank", "String"),
    ("acquiringFee", "acquiring_fee", "Float"),
    ("acquiringPercent", "acquiring_percent", "Float"),
    ("additionalPayment", "additional_payment", "Float"),
    ("agencyVat", "agency_vat", "Float"),
    ("articleSubstitution", "article_substitution", "String"),
    ("b2bCustomerTin", "b2b_customer_tin", "String"),
    ("bonusTypeName", "bonus_type_name", "String"),
    ("brandName", "brand_name", "String"),
    ("buyerTaxRegistrationReasonCode", "buyer_tax_registration_reason_code", "String"),
    ("cashbackAmount", "cashback_amount", "Float"),
    ("cashbackCommissionChange", "cashback_commission_change", "Float"),
    ("cashbackDiscount", "cashback_discount", "Float"),
    ("commissionPercent", "commission_percent", "Float"),
    ("country", "country", "String"),
    ("createDate", "create_date", "String"),
    ("currency", "currency", "String"),
    ("declarationNumber", "declaration_number", "String"),
    ("deduction", "deduction", "Float"),
    ("deliveryAmount", "delivery_amount", "Float"),
    ("deliveryMethod", "delivery_method", "String"),
    ("deliveryService", "delivery_service", "Float"),
    ("dlvPrc", "dlv_prc", "Float"),
    ("docTypeName", "doc_type_name", "String"),
    ("fixTariffDateFrom", "fix_tariff_date_from", "String"),
    ("fixTariffDateTo", "fix_tariff_date_to", "String"),
    ("forPay", "for_pay", "Float"),
    ("giBoxTypeName", "gi_box_type_name", "String"),
    ("giId", "gi_id", "Float"),
    ("installmentCofinancingAmount", "installment_cofinancing_amount", "Float"),
    ("isB2b", "is_b2b", "Boolean"),
    ("isKgvpV2", "is_kgvp_v2", "Float"),
    ("kiz", "kiz", "String"),
    ("kvw", "kvw", "Float"),
    ("kvwBase", "kvw_base", "Float"),
    ("loyaltyDiscount", "loyalty_discount", "Float"),
    ("loyaltyId", "loyalty_id", "Float"),
    ("nmId", "nm_id", "Float"),
    ("officeName", "office_name", "String"),
    ("orderDt", "order_dt", "String"),
    ("orderId", "order_id", "Float"),
    ("orderUid", "order_uid", "String"),
    ("paidAcceptance", "paid_acceptance", "Float"),
    ("paidStorage", "paid_storage", "Float"),
    ("paidWithSocialCertificate", "paid_with_social_certificate", "Boolean"),
    ("paymentProcessing", "payment_processing", "Float"),
    ("paymentSchedule", "payment_schedule", "Float"),
    ("penalty", "penalty", "Float"),
    ("ppvzOfficeId", "ppvz_office_id", "Float"),
    ("ppvzOfficeName", "ppvz_office_name", "String"),
    ("ppvzReward", "ppvz_reward", "Float"),
    ("ppvzSalesCommission", "ppvz_sales_commission", "Float"),
    ("ppvzSupplierInn", "ppvz_supplier_inn", "String"),
    ("ppvzSupplierName", "ppvz_supplier_name", "String"),
    ("productDiscountForReport", "product_discount_for_report", "Float"),
    ("quantity", "quantity", "Float"),
    ("rebillLogisticCost", "rebill_logistic_cost", "Float"),
    ("rebillLogisticOrg", "rebill_logistic_org", "String"),
    ("reportType", "report_type", "Float"),
    ("retailAmount", "retail_amount", "Float"),
    ("retailPrice", "retail_price", "Float"),
    ("retailPriceWithDisc", "retail_price_with_disc", "Float"),
    ("returnAmount", "return_amount", "Float"),
    ("rrDate", "rr_date", "String"),
    ("rrdId", "rrd_id", "Float"),
    ("saleDt", "sale_dt", "String"),
    ("salePercent", "sale_percent", "Float"),
    ("salePriceAffiliatedDiscountPrc", "sale_price_affiliated_discount_prc", "Float"),
    ("salePricePromocodeDiscountPrc", "sale_price_promocode_discount_prc", "Float"),
    ("salePriceWholesaleDiscountPrc", "sale_price_wholesale_discount_prc", "Float"),
    ("sellerOperName", "seller_oper_name", "String"),
    ("sellerPromo", "seller_promo", "Float"),
    ("sellerPromoDiscount", "seller_promo_discount", "Float"),
    ("sellerPromoId", "seller_promo_id", "Float"),
    ("shkId", "shk_id", "Float"),
    ("sku", "sku", "String"),
    ("spp", "spp", "Float"),
    ("srid", "srid", "String"),
    ("srvDbs", "srv_dbs", "Boolean"),
    ("stickerId", "sticker_id", "String"),
    ("subjectName", "subject_name", "String"),
    ("supRatingUp", "sup_rating_up", "Float"),
    ("techSize", "tech_size", "String"),
    ("title", "title", "String"),
    ("trbxId", "trbx_id", "String"),
    ("utdUcdDate", "utd_ucd_date", "String"),
    ("utdUcdNumber", "utd_ucd_number", "String"),
    ("uuidPromocode", "uuid_promocode", "String"),
    ("vendorCode", "vendor_code", "String"),
    ("vw", "vw", "Float"),
    ("vwNds", "vw_nds", "Float"),
    ("warehouseLogisticsCoeff", "warehouse_logistics_coeff", "Float"),
    ("wibesDiscountPercent", "wibes_discount_percent", "Float"),
]


class AgentRecommendation(Base):
    """Рекомендация агента для HITL-очереди (AGENT_CORE_ARCH_SPEC §5.1).

    Тенант-изоляция: ``shop_id`` → ``shops.user_id`` (формат ``user_<id>``).
    JSON-поля хранятся как Text (``*_json``), как и в остальных моделях.
    Все datetime — naive UTC (SQLite не хранит tzinfo).
    """

    __tablename__ = "agent_recommendations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','approved','applying','applied','rejected','expired','failed')",
            name="chk_agent_rec_status",
        ),
        CheckConstraint("priority IN ('high','medium','low')", name="chk_agent_rec_priority"),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="chk_agent_rec_confidence"),
        Index("idx_agent_rec_shop_status", "shop_id", "status"),
        Index("idx_agent_rec_sku_marketplace", "sku", "marketplace"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    recommendation_id: Mapped[str] = mapped_column(String(30), nullable=False, unique=True)
    shop_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("shops.id", ondelete="CASCADE"), nullable=False, index=True
    )
    #: Тенант (multi-tenancy, RLS). NULL для старых записей (обратная совместимость).
    tenant_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)

    sku: Mapped[str] = mapped_column(String(50), nullable=False)
    marketplace: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    product_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    priority: Mapped[str] = mapped_column(String(10), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    ttl_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=24)

    action_type: Mapped[str] = mapped_column(String(30), nullable=False)
    action_description: Mapped[str] = mapped_column(Text, nullable=False)
    old_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    new_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    change_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    unit: Mapped[str | None] = mapped_column(String(10), nullable=True)

    expected_revenue_delta: Mapped[float | None] = mapped_column(Float, nullable=True)
    expected_margin_delta: Mapped[float | None] = mapped_column(Float, nullable=True)
    expected_units_delta: Mapped[float | None] = mapped_column(Float, nullable=True)
    timeframe_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    confidence_band_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    provenance_json: Mapped[str] = mapped_column(Text, nullable=False)
    risks_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")

    trigger_event_id: Mapped[str | None] = mapped_column(String(30), nullable=True)
    trigger_event_type: Mapped[str | None] = mapped_column(String(60), nullable=True)

    generated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    failed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    decided_by: Mapped[str | None] = mapped_column(String(50), nullable=True)
    decision_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    rejection_category: Mapped[str | None] = mapped_column(String(30), nullable=True)

    marketplace_request_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    marketplace_response_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
        onupdate=lambda: datetime.now(UTC).replace(tzinfo=None),
    )


class AgentAction(Base):
    """Факт исполнения рекомендации и результат последующего измерения.

    Ссылка на AgentRecommendation по recommendation_id (строка, не PK).
    tenant_id и shop_id денормализованы из рекомендации для индексации.
    Все datetime — naive UTC (SQLite не хранит tzinfo).
    """

    __tablename__ = "agent_actions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','applying','applied','failed',"
            "'rolled_back','measurement_pending','measured','measurement_failed')",
            name="chk_agent_action_status",
        ),
        CheckConstraint(
            "evaluation_window_days IS NULL OR evaluation_window_days > 0",
            name="chk_agent_action_window_positive",
        ),
        Index("idx_agent_action_status_applied", "status", "applied_at"),
        Index("idx_agent_action_shop_applied", "shop_id", "applied_at"),
        Index("idx_agent_action_rec", "recommendation_id"),
        UniqueConstraint("idempotency_key", name="uq_agent_action_idempotency"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # recommendation_id — уникальный строковый ключ AgentRecommendation;
    # PK самой рекомендации — integer id.
    recommendation_id: Mapped[str] = mapped_column(
        String(30),
        ForeignKey("agent_recommendations.recommendation_id", ondelete="CASCADE"),
        nullable=False,
    )

    # Денормализация для индексации/изоляции запросов; при создании копируется
    # с рекомендации после проверки прав пользователя.
    shop_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("shops.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    tenant_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)

    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="pending", index=True
    )

    # Цена, подтверждённо применённая к SKU в маркетплейсе.
    applied_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    previous_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)

    # Снимок прогноза в момент применения.
    expected_revenue_delta: Mapped[Decimal | None] = mapped_column(
        Numeric(16, 2), nullable=True
    )
    expected_margin_delta: Mapped[Decimal | None] = mapped_column(
        Numeric(16, 2), nullable=True
    )
    evaluation_window_days: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # NULL означает "не измерено/данных недостаточно", а не нулевой эффект.
    actual_revenue_delta: Mapped[Decimal | None] = mapped_column(
        Numeric(16, 2), nullable=True
    )
    actual_margin_delta: Mapped[Decimal | None] = mapped_column(
        Numeric(16, 2), nullable=True
    )
    observed_revenue: Mapped[Decimal | None] = mapped_column(
        Numeric(16, 2), nullable=True
    )
    counterfactual_revenue: Mapped[Decimal | None] = mapped_column(
        Numeric(16, 2), nullable=True
    )

    measurement_status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="pending"
    )
    measurement_method: Mapped[str | None] = mapped_column(String(40), nullable=True)
    measurement_confidence: Mapped[Decimal | None] = mapped_column(
        Numeric(5, 4), nullable=True
    )
    measurement_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=False), nullable=True
    )
    measured_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=False), nullable=True
    )
    measurement_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)

    idempotency_key: Mapped[str] = mapped_column(String(100), nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False), nullable=False,
        default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False), nullable=False,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
        onupdate=lambda: datetime.now(UTC).replace(tzinfo=None),
    )


class AiUsageDaily(Base):
    """Счётчик AI-вызовов агента: магазин × календарный день (S6).

    Дневная квота — per-tier, per-shop, per-day: тариф задаёт потолок
    (``AI_DAILY_LIMITS``), счёт ведётся отдельно по каждому магазину, чтобы
    второй магазин не съедал квоту первого.

    ``day`` — дата UTC (``Date``), а не datetime: смена суток сама обнуляет
    квоту, отдельная задача очистки не нужна. Уникальность ``(shop_id, day)``
    делает инкремент атомарным UPSERT-ом, без гонки «прочитал-прибавил-записал».

    Считаются только реальные вызовы LLM: заглушка без ``OPENROUTER_API_KEY``
    квоту не расходует.
    """

    __tablename__ = "ai_usage_daily"
    __table_args__ = (
        UniqueConstraint("shop_id", "day", name="uq_ai_usage_daily_shop_day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    shop_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("shops.id", ondelete="CASCADE"), nullable=False, index=True
    )
    #: Тенант (multi-tenancy, RLS). NULL для старых записей (обратная совместимость).
    tenant_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class GlobalSyncRun(Base):
    """Durable owner-scoped state for a dashboard-wide marketplace sync."""

    __tablename__ = "global_sync_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('syncing','complete','partial','error','interrupted')",
            name="chk_global_sync_run_status",
        ),
        Index(
            "uq_global_sync_runs_active_user",
            "user_id",
            unique=True,
            sqlite_where=text("status = 'syncing'"),
            postgresql_where=text("status = 'syncing'"),
        ),
        Index("ix_global_sync_runs_user_started", "user_id", "started_at"),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="syncing")
    shops_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_shop_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    heartbeat_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class OutboxEvent(Base):
    """Transactional Outbox: задача на отправку, записанная в той же транзакции,
    что и бизнес-событие (подготовка v1.3: Celery + Redis).

    Паттерн закрывает гонку «запись в БД прошла, а в очередь не попала»: пока
    нет Celery, строка просто лежит со статусом ``pending`` и ждёт релера.
    Продюсер пишет её внутри своей транзакции — если транзакция откатилась,
    задачи в очереди не будет (в отличие от публикации после коммита).

    Колонки и статусы по требованию v1.3 prep:

    * ``event_type`` — тип задачи для Celery, например ``price_action``;
    * ``payload`` — аргументы задачи. JSON, а не ``Text``: тип объявлен явно,
      поэтому Celery-продюсер читает объект без ``json.loads``, а Alembic-дамп
      для PostgreSQL получит настоящий JSON-тип. SQLite хранит его как TEXT —
      драйвер сам сериализует dict и разбирает его обратно в dict;
    * ``status`` — ``pending`` → ``published`` | ``failed`` (``CheckConstraint``);
    * ``published_at`` — NULL, пока событие не ушло в очередь.

    Запись в таблицу появляется через ``Base.metadata.create_all``; отдельной
    Alembic-миграцией эта модель не сопровождается (архитектурная подготовка).
    """

    __tablename__ = "outbox_events"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','published','failed')",
            name="chk_outbox_event_status",
        ),
        Index("idx_outbox_status_created", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


def _as_float(value: Any) -> float | None:
    """WB присылает деньги строкой («1 234,56»). None — когда поля нет.

    Пустое поле становится None, а НЕ 0.0: ноль и «нет данных» — разные
    вещи, и путать их в юнит-экономике нельзя.
    """
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).replace("\u00a0", "").replace(" ", "").replace(",", ".")
    if not text or text in {"-", "—", "null", "None"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def parse_finance_row(row: dict) -> dict:
    """Строка ответа WB → колонки модели. Незнакомые поля не теряются.

    WB присылает деньги строкой и не присылает поля, которых нет в отчёте за
    период; оба случая дают None и остаются в `raw_data`.
    """
    out: dict[str, Any] = {}
    for api_name, col, sa_type in _FINANCE_FIELD_MAP:
        raw = row.get(api_name)
        out[col] = _as_float(raw) if sa_type == "Float" else raw
    return out


def finance_row_key(row: dict) -> tuple:
    """Ключ строки отчёта для дедупликации.

    При повторном синке тот же отчёт придёт с тем же `rrdId` — берём его как
    основной ключ. Если WB не прислал `rrdId`, склеиваем поля строки: иначе
    штрафы и удержания удвоятся.
    """

    # Значение → строка ключа. Один и тот же rrdId приходит из сырого ответа
    # WB как int (3133920368588), а из to_dict() модели — как float
    # (3133920368588.0): без нормализации '3133920368588' != '3133920368588.0'.
    # Тогда _persist_finance_rows ищет существующую строку по одному ключу,
    # а строит по другому — и повторный синк удваивает штрафы и хранение.
    def norm(value: Any) -> str:
        if isinstance(value, bool):
            return str(value)
        if isinstance(value, int):
            return str(value)
        if isinstance(value, float):
            return str(int(value)) if value.is_integer() else repr(value)
        return str(value)

    def pick(*names: str) -> str:
        for name in names:
            if row.get(name) is not None:
                return norm(row[name])
        return ""

    row = {**row}
    if row.get("rrdId") is None and row.get("rrd_id") is not None:
        row["rrdId"] = row["rrd_id"]

    rrd = pick("rrdId")
    if rrd:
        return (rrd,)
    return (
        pick("docTypeName"),
        pick("nmId"),
        pick("rrDate", "saleDt"),
        pick("orderUid"),
        pick("forPay", "penalty", "paidStorage", "deliveryService"),
        pick("shkId", "sku"),
    )



# ── Инициализация БД ────────────────────────────────────────────────────────


async def create_db(db_path: str | Path) -> None:
    """Создаёт таблицы, если их нет, и применяет идемпотентные миграции."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    from sqlalchemy import event

    @event.listens_for(engine.sync_engine, "connect")
    def _set_pragma(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await _run_migrations(conn)
    await engine.dispose()


async def _run_migrations(conn) -> None:
    """Идемпотентные миграции для SQLite (ALTER TABLE ADD COLUMN)."""
    from sqlalchemy import text

    # Миграция: журнал истории себестоимости. Таблицы нет в старых БД,
    # а `create_all` её не создаёт — только новые таблицы из метаданных,
    # поэтому проверяем наличие в information_schema.
    result = await conn.execute(
        text("SELECT name FROM sqlite_master WHERE type='table' AND name='cost_history'")
    )
    if result.first() is None:
        await conn.execute(text(
            "CREATE TABLE cost_history ("
            "id INTEGER NOT NULL PRIMARY KEY, "
            "sku_id INTEGER NOT NULL, "
            "old_cost NUMERIC(12, 2) NOT NULL, "
            "new_cost NUMERIC(12, 2) NOT NULL, "
            "changed_by INTEGER, "
            "changed_at DATETIME NOT NULL, "
            "reason VARCHAR(500), "
            "components_json TEXT, "
            "FOREIGN KEY(sku_id) REFERENCES products (id) ON DELETE CASCADE, "
            "FOREIGN KEY(changed_by) REFERENCES users (id) ON DELETE SET NULL)"
            ")"
        ))
        await conn.execute(text("CREATE INDEX ix_cost_history_sku_id ON cost_history (sku_id)"))

    # Миграция: advert_costs — рекламные расходы WB (из /adv/v3/fullstats)
    result = await conn.execute(
        text("SELECT name FROM sqlite_master WHERE type='table' AND name='advert_costs'")
    )
    if result.first() is None:
        await conn.execute(text(
            "CREATE TABLE advert_costs ("
            "id INTEGER NOT NULL PRIMARY KEY, "
            "user_id INTEGER NOT NULL, "
            "shop_uid VARCHAR(100) NOT NULL, "
            "date VARCHAR(10) NOT NULL, "
            "campaign_id INTEGER NOT NULL, "
            "spend NUMERIC(12, 2) NOT NULL DEFAULT 0, "
            "views INTEGER NOT NULL DEFAULT 0, "
            "clicks INTEGER NOT NULL DEFAULT 0, "
            "created_at DATETIME NOT NULL, "
            "FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE)"
        ))
        await conn.execute(text("CREATE INDEX ix_advert_costs_user_id ON advert_costs (user_id)"))
        await conn.execute(text("CREATE INDEX ix_advert_costs_shop_uid ON advert_costs (shop_uid)"))

    # SQLite may contain legacy text owner keys written into the INTEGER-affinity
    # column. Normalize only user_N values that map to a real users.id row.
    await conn.execute(text(
        """
        UPDATE advert_costs
        SET user_id = CAST(substr(CAST(user_id AS TEXT), 6) AS INTEGER)
        WHERE CAST(user_id AS TEXT) GLOB 'user_[0-9]*'
          AND substr(CAST(user_id AS TEXT), 6) <> ''
          AND substr(CAST(user_id AS TEXT), 6) NOT GLOB '*[^0-9]*'
          AND EXISTS (
              SELECT 1 FROM users
              WHERE users.id = CAST(substr(CAST(advert_costs.user_id AS TEXT), 6) AS INTEGER)
          )
        """
    ))

    # Миграция: subscriptions.is_recurring + subscriptions.payment_method_id
    result = await conn.execute(text("PRAGMA table_info(subscriptions)"))
    sub_columns = {row[1] for row in result.fetchall()}

    # Миграция: marketplace_orders.record_type (order|sale)
    result = await conn.execute(text("PRAGMA table_info(marketplace_orders)"))
    mo_columns = {row[1] for row in result.fetchall()}
    if "record_type" not in mo_columns:
        await conn.execute(
            text("ALTER TABLE marketplace_orders ADD COLUMN record_type VARCHAR(10)")
        )
    # Миграция: marketplace_orders seller_price_basis / buyer_paid_price /
    # price_basis_status (финансовый рефакторинг, docs/FINANCIAL_ENGINE_REFACTORING_PLAN.md §8.1).
    # priceWithDisc → seller_price_basis, finishedPrice → buyer_paid_price; NULL = данных нет.
    for _col_name, _col_type in (
        ("seller_price_basis", "FLOAT"),
        ("buyer_paid_price", "FLOAT"),
        ("price_basis_status", "VARCHAR(32)"),
        ("fulfillment_model", "VARCHAR(32)"),
        ("fulfillment_variant", "VARCHAR(40)"),
        ("model_resolution", "VARCHAR(16)"),
        ("model_evidence", "VARCHAR(512)"),
        ("vendor_model_value", "VARCHAR(128)"),
        ("source_operation", "VARCHAR(160)"),
        ("source_platform", "VARCHAR(40)"),
        ("delivery_route", "VARCHAR(80)"),
    ):
        if _col_name not in mo_columns:
            await conn.execute(
                text(f"ALTER TABLE marketplace_orders ADD COLUMN {_col_name} {_col_type}")
            )

    if "is_recurring" not in sub_columns:
        await conn.execute(
            text("ALTER TABLE subscriptions ADD COLUMN is_recurring BOOLEAN DEFAULT 0")
        )
    if "payment_method_id" not in sub_columns:
        await conn.execute(
            text("ALTER TABLE subscriptions ADD COLUMN payment_method_id VARCHAR(255)")
        )

    # Миграция: users.last_password_change (§14 S5 — revoked token on password change)
    result = await conn.execute(text("PRAGMA table_info(users)"))
    user_columns = {row[1] for row in result.fetchall()}

    if "last_password_change" not in user_columns:
        await conn.execute(
            text("ALTER TABLE users ADD COLUMN last_password_change TIMESTAMP")
        )

    # Миграция: users — 152-ФЗ (is_deleted, deleted_at, consent_revoked_at, name)
    result = await conn.execute(text("PRAGMA table_info(users)"))
    user_columns = {row[1] for row in result.fetchall()}

    for col_name, col_type in [
        ("is_deleted", "BOOLEAN DEFAULT 0"),
        ("deleted_at", "TIMESTAMP"),
        ("consent_revoked_at", "TIMESTAMP"),
        ("name", "VARCHAR(255)"),
        ("agreed_to_terms", "BOOLEAN DEFAULT 0"),  # 152-ФЗ: согласие на ПД
        ("pdn_consent", "BOOLEAN DEFAULT 0"),  # 152-ФЗ: согласие на обработку ПД
        ("marketing_consent", "BOOLEAN DEFAULT 0"),  # 152-ФЗ: согласие на рекламу
    ]:
        if col_name not in user_columns:
            await conn.execute(
                text(f"ALTER TABLE users ADD COLUMN {col_name} {col_type}")
            )

    # Миграция: webhook_events.yookassa_payment_id (audit trail)
    result = await conn.execute(text("PRAGMA table_info(webhook_events)"))
    webhook_columns = {row[1] for row in result.fetchall()}

    if "yookassa_payment_id" not in webhook_columns:
        await conn.execute(
            text("ALTER TABLE webhook_events ADD COLUMN yookassa_payment_id VARCHAR(64)")
        )
        await conn.execute(
            text("CREATE INDEX ix_webhook_events_yookassa_payment_id ON webhook_events (yookassa_payment_id)")
        )

    # Миграция: users.is_blocked (§14 S5 — блокировка пользователя)
    result = await conn.execute(text("PRAGMA table_info(users)"))
    user_columns = {row[1] for row in result.fetchall()}

    if "is_blocked" not in user_columns:
        await conn.execute(
            text("ALTER TABLE users ADD COLUMN is_blocked BOOLEAN DEFAULT 0")
        )

    # Миграция: payments.error_message (§14 S1 — причина неудачного Init).
    # Без колонки свежая БД падает с 500 при первом же создании платежа.
    result = await conn.execute(text("PRAGMA table_info(payments)"))
    payment_columns = {row[1] for row in result.fetchall()}

    for col_name, col_type in [
        ("error_message", "TEXT"),
        ("tbank_payment_id", "VARCHAR(64)"),
        ("provider", "VARCHAR(20) DEFAULT 'yookassa'"),
    ]:
        if col_name not in payment_columns:
            await conn.execute(
                text(f"ALTER TABLE payments ADD COLUMN {col_name} {col_type}")
            )

    # Миграция: xray_runs.error_message (причина неудачного X-Ray прогона)
    result = await conn.execute(text("PRAGMA table_info(xray_runs)"))
    xray_columns = {row[1] for row in result.fetchall()}

    if "error_message" not in xray_columns:
        await conn.execute(
            text("ALTER TABLE xray_runs ADD COLUMN error_message VARCHAR(500)")
        )

    # Миграция: user_actions — новые поля для recommendation tracking
    result = await conn.execute(text("PRAGMA table_info(user_actions)"))
    ua_columns = {row[1] for row in result.fetchall()}

    for col_name, col_type in [
        ("user_id", "INTEGER"),
        ("recommendation_type", "VARCHAR(50)"),
        ("sku_ref", "VARCHAR(100)"),
        ("suggested_value", "TEXT"),
        ("applied_value", "TEXT"),
        ("created_at", "TIMESTAMP"),
        ("outcome_7d", "TIMESTAMP"),
        ("outcome_14d", "TIMESTAMP"),
        ("outcome_30d", "TIMESTAMP"),
    ]:
        if col_name not in ua_columns:
            await conn.execute(
                text(f"ALTER TABLE user_actions ADD COLUMN {col_name} {col_type}")
            )

    # Миграция: shops — Connect 2.0 (S4): user-facing name, ротация ключа,
    # стадии синхронизации и soft-delete. Без этих колонок свежая БД падает
    # с OperationalError при первом же SELECT из shops.
    result = await conn.execute(text("PRAGMA table_info(shops)"))
    shop_columns = {row[1] for row in result.fetchall()}

    for col_name, col_type in [
        ("name", "VARCHAR(255)"),
        ("expires_at", "TIMESTAMP"),
        ("sync_stage", "INTEGER DEFAULT 0"),
        ("last_synced_at", "TIMESTAMP"),
        ("last_error", "VARCHAR(500)"),
        ("deleted_at", "TIMESTAMP"),
    ]:
        if col_name not in shop_columns:
            await conn.execute(
                text(f"ALTER TABLE shops ADD COLUMN {col_name} {col_type}")
            )

    # Миграция: reviews.author_name + reviews.photos_json (умные отзывы)
    result = await conn.execute(text("PRAGMA table_info(reviews)"))
    review_columns = {row[1] for row in result.fetchall()}

    if "author_name" not in review_columns:
        await conn.execute(
            text("ALTER TABLE reviews ADD COLUMN author_name VARCHAR(255)")
        )
    if "photos_json" not in review_columns:
        await conn.execute(
            text("ALTER TABLE reviews ADD COLUMN photos_json TEXT")
        )

    # Миграция: MasterProduct — объединение одинаковых товаров на разных МП.
    # Таблицу создаёт `create_all`, но старые БД уже существуют, поэтому
    # DDL идемпотентен (IF NOT EXISTS) и не зависит от порядка вызовов.
    await conn.execute(text(
        "CREATE TABLE IF NOT EXISTS master_products ("
        "id INTEGER NOT NULL, "
        "user_id INTEGER NOT NULL, "
        "name VARCHAR(500) NOT NULL, "
        "master_sku VARCHAR(128) NOT NULL, "
        "cost_json TEXT, "
        "created_at DATETIME NOT NULL, "
        "PRIMARY KEY (id), "
        "CONSTRAINT uq_master_user_sku UNIQUE (user_id, master_sku), "
        "FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE)"
    ))
    await conn.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_master_products_user_id "
        "ON master_products (user_id)"
    ))

    result = await conn.execute(text("PRAGMA table_info(products)"))
    product_columns = {row[1] for row in result.fetchall()}

    if "master_id" not in product_columns:
        # SQLite разрешает ADD COLUMN с REFERENCES, пока DEFAULT = NULL.
        await conn.execute(text(
            "ALTER TABLE products ADD COLUMN master_id INTEGER "
            "REFERENCES master_products (id) ON DELETE SET NULL"
        ))
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_products_master_id ON products (master_id)"
        ))

    if "vendor_code" not in product_columns:
        await conn.execute(text(
            "ALTER TABLE products ADD COLUMN vendor_code VARCHAR(64)"
        ))
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_products_vendor_code ON products (vendor_code)"
        ))


def get_engine(db_path: str | Path):
    """Возвращает async engine для БД с PRAGMA FK enforcement + WAL.

    SQLite PRAGMA не персистентен — ставится per-connection через event listener.
    FK enforcement включает ON DELETE CASCADE из схемы.
    WAL — для параллельной записи без database is locked.
    """
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    from sqlalchemy import event

    @event.listens_for(engine.sync_engine, "connect")
    def _set_pragma(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.close()

    return engine


def get_session_maker(engine) -> async_sessionmaker[AsyncSession]:
    """Возвращает session maker для БД."""
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)