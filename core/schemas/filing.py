from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from core.schemas.enums import (
    AcquiredDisposed,
    SignalStrength,
    TransactionClassification,
    TransactionCode,
)


class TransactionRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    row_index: int
    transaction_date: date
    transaction_code: TransactionCode
    acquired_disposed:AcquiredDisposed
    shares:Decimal
    price_per_share: Decimal | None
    shares_owned_after: Decimal | None


class InsiderFiling(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    accession_number: str
    filing_date: datetime                                   
    issuer_name: str                                      
    issuer_ticker: str                                    
    issuer_cik: str
    insider_name: str
    insider_title: str
    is_10b5_1: bool
    transactions: list[TransactionRow]= Field(min_length=1)


class PrimaryAction(BaseModel):
    transaction_code: TransactionCode
    acquired_disposed: AcquiredDisposed
    shares: Decimal
    total_value: Decimal | None
    avg_price: Decimal | None
    shares_owned_after: Decimal | None
    mixed_direction: bool = False


class InsiderHistory(BaseModel):
    total_prior_filings: int = 0
    days_since_last_trade: int | None = None
    purchase_count_12m: int = 0
    sale_count_12m: int = 0
    largest_prior_value: Decimal | None = None
    is_first_purchase_after_sales: bool


class ClassificationResult(BaseModel):
    model_config = ConfigDict(extra="forbid") 
    signal_strength: SignalStrength
    transaction_classification: TransactionClassification
    reasoning: str