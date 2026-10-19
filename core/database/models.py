import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    BigInteger,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from core.database.session import Base
from core.schemas.enums import (
    AcquiredDisposed,
    PipelineStatus,
    SignalStrength,
    TransactionClassification,
    TransactionCode,
)


class Filing(Base):
    __tablename__ = "filings"
    id: Mapped[str] = mapped_column(
        String, primary_key=True, default=lambda: str(uuid.uuid4()), index=True
    )
    accession_number: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    filing_date: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    issuer_name: Mapped[str]
    issuer_ticker: Mapped[str]
    issuer_cik: Mapped[str]
    insider_name: Mapped[str]
    insider_title: Mapped[str]
    transaction_code: Mapped[TransactionCode | None] = mapped_column(Enum(TransactionCode))
    shares_traded: Mapped[Decimal | None]
    price_per_share: Mapped[Decimal | None]
    total_value: Mapped[Decimal | None]
    shares_owned_after: Mapped[Decimal | None]
    is_10b5_1: Mapped[bool]
    signal_strength: Mapped[SignalStrength] = mapped_column(
        Enum(SignalStrength), nullable=True
    )
    classification: Mapped[TransactionClassification] = mapped_column(
        Enum(TransactionClassification), nullable=True
    )
    classification_reasoning: Mapped[str] = mapped_column(nullable=True)
    enriched: Mapped[bool] = mapped_column(default=False)
    summary: Mapped[str] = mapped_column(nullable=True)
    chromadb_collection: Mapped[str] = mapped_column(nullable=True)
    pipeline_status: Mapped[PipelineStatus] = mapped_column(
        Enum(PipelineStatus), default=PipelineStatus.INGESTED
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), onupdate=func.now(), nullable=True
    )
    transactions: Mapped[list["Transaction"]] = relationship(
        order_by="Transaction.row_index",
        passive_deletes=True,
        cascade="all, delete-orphan",
    )


class Transaction(Base):
    __tablename__ = "transactions"
    id: Mapped[str] = mapped_column(
        String, primary_key=True, default=lambda: str(uuid.uuid4())
    )
    filing_id: Mapped[str] = mapped_column(ForeignKey("filings.id", ondelete="CASCADE"))
    row_index: Mapped[int]
    transaction_date: Mapped[date]
    transaction_code: Mapped[TransactionCode] = mapped_column(Enum(TransactionCode))
    acquired_disposed: Mapped[AcquiredDisposed] = mapped_column(Enum(AcquiredDisposed))
    shares: Mapped[Decimal]
    price_per_share: Mapped[Decimal | None]
    shares_owned_after: Mapped[Decimal | None]
    __table_args__ = (
        UniqueConstraint(
            "filing_id", "row_index", name="uq_transactions_filing_id_row_index"
        ),
    )


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(
        String, primary_key=True, default=lambda: str(uuid.uuid4()), index=True
    )
    telegram_chat_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    username: Mapped[str | None] = mapped_column(nullable=True)
    watchlist: Mapped[list] = mapped_column(JSON, default=list)
    alerts_all: Mapped[bool] = mapped_column(default=True)
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class InsiderProfile(Base):
    __tablename__ = "insider_profiles"

    id: Mapped[str] = mapped_column(
        String, primary_key=True, default=lambda: str(uuid.uuid4()), index=True
    )
    insider_name: Mapped[str]
    issuer_cik: Mapped[str]
    total_filings: Mapped[int] = mapped_column(Integer, default=0)
    last_purchase_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    last_sale_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    purchase_count_12m: Mapped[int] = mapped_column(Integer, default=0)
    sale_count_12m: Mapped[int] = mapped_column(Integer, default=0)
    largest_transaction_value: Mapped[Decimal | None] = mapped_column(
        Numeric, nullable=True
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), onupdate=func.now(), nullable=True
    )
