import logging
import math
import time

from groq import AsyncGroq, InternalServerError, RateLimitError
from pydantic import ValidationError

from core.config import settings
from core.logging_config import get_logger
from core.schemas.enums import (
    SignalStrength,
    TransactionClassification,
    TransactionCode,
)
from core.schemas.filing import ClassificationResult, InsiderFiling, InsiderHistory
from workers.classification.prompts import (
    SYSTEM_PROMPT,
    build_corrective_prompt,
    build_user_prompt,
)

base_logger = get_logger("classification")
client = AsyncGroq(api_key=settings.groq_api_key)
json_schema = ClassificationResult.model_json_schema()

# Transactions that happen to an insider rather than by their choice skip the LLM.
MECHANICAL_TRANSACTIONS = {
    TransactionCode.F: ClassificationResult(
        signal_strength=SignalStrength.NOISE,
        transaction_classification=TransactionClassification.tax_disposition,
        reasoning=(
            "Shares withheld automatically to cover taxes on a vesting grant "
            "- not a discretionary trade."
        ),
    ),
    TransactionCode.A: ClassificationResult(
        signal_strength=SignalStrength.NOISE,
        transaction_classification=TransactionClassification.other,
        reasoning="Company stock grant - shares received, not purchased.",
    ),
    TransactionCode.W: ClassificationResult(
        signal_strength=SignalStrength.NOISE,
        transaction_classification=TransactionClassification.other,
        reasoning="Shares inherited by will or estate transfer - not a trading decision.",
    ),
    TransactionCode.Z: ClassificationResult(
        signal_strength=SignalStrength.NOISE,
        transaction_classification=TransactionClassification.other,
        reasoning="Shares moved into or out of a voting trust - ownership unchanged.",
    ),
    TransactionCode.E: ClassificationResult(
        signal_strength=SignalStrength.NOISE,
        transaction_classification=TransactionClassification.other,
        reasoning="A short derivative position expired - no trade was made.",
    ),
    TransactionCode.H: ClassificationResult(
        signal_strength=SignalStrength.NOISE,
        transaction_classification=TransactionClassification.other,
        reasoning="A long derivative position expired or was cancelled - no trade was made.",
    ),
    TransactionCode.L: ClassificationResult(
        signal_strength=SignalStrength.NOISE,
        transaction_classification=TransactionClassification.other,
        reasoning="Small acquisition below the SEC reporting threshold - too minor to signal.",
    ),
}


# Of the codes without a rule, only open-market buys and sells are worth Groq quota.
LLM_CODES = (TransactionCode.P, TransactionCode.S)

# Tried in order; a refused model is skipped until its retry-after passes.
MODELS = ("openai/gpt-oss-120b", "openai/gpt-oss-20b")
INITIAL_BACKOFF_SECONDS = 60
MAX_BACKOFF_SECONDS = 30 * 60
MAX_RETRY_AFTER_SECONDS = 24 * 60 * 60
BACKOFF_FACTOR = 2

# shortcut: kept in memory, so a restart costs one refused call per model.
_blocked_until: dict[str, float] = {}  # model -> time.monotonic() when to call it again
_backoff: dict[str, float] = {}  # model -> next wait when Groq sends no retry-after


class ModelsUnavailable(Exception):
    """Every Groq model is refusing calls.

    Attributes:
        retry_in: Seconds until the first model may be called again.
    """

    def __init__(self, retry_in: float):
        super().__init__(f"no Groq model available for {retry_in:.0f}s")
        self.retry_in = retry_in


def type_label(code: TransactionCode, is_10b5_1: bool) -> TransactionClassification:
    """Name the kind of trade for a filing that neither a rule nor the LLM judges.

    Args:
        code: The filing's SEC transaction code.
        is_10b5_1: Whether the trade followed a pre-arranged plan.

    Returns:
        The classification that follows from the code alone.
    """
    match code:
        case TransactionCode.P:
            return TransactionClassification.voluntary_purchase
        case TransactionCode.S if is_10b5_1:
            return TransactionClassification.planned_sale
        case TransactionCode.M | TransactionCode.X | TransactionCode.O:
            return TransactionClassification.option_exercise
        case TransactionCode.G:
            return TransactionClassification.gift
        case _:
            return TransactionClassification.other


def parse_retry_after(raw_val: str | None) -> float | None:
    """Read a retry-after header.

    Args:
        raw_val: The header value, if Groq sent one.

    Returns:
        Seconds to wait, capped at 24 hours, or None if missing or unusable.
    """
    if raw_val is None:
        return None

    try:
        seconds = float(raw_val)
    except ValueError:
        return None

    if not math.isfinite(seconds) or seconds <= 0:
        return None

    return min(seconds, MAX_RETRY_AFTER_SECONDS)


def _block_model(model: str, error: RateLimitError | InternalServerError) -> None:
    wait = parse_retry_after(error.response.headers.get("retry-after"))
    if wait is None:
        wait = _backoff.get(model, INITIAL_BACKOFF_SECONDS)
        _backoff[model] = min(wait * BACKOFF_FACTOR, MAX_BACKOFF_SECONDS)

    _blocked_until[model] = time.monotonic() + wait
    base_logger.warning(
        "groq model refused",
        extra={"model": model, "error": type(error).__name__, "wait_seconds": wait},
    )


async def _call_groq(messages: list) -> str:
    for model in MODELS:
        if time.monotonic() < _blocked_until.get(model, 0):
            continue

        try:
            chat_completion = await client.chat.completions.create(
                messages=messages,
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": "ClassificationSchema",
                        "schema": json_schema,
                        "strict": True,
                    },
                },
                model=model,
            )
        except (RateLimitError, InternalServerError) as e:
            _block_model(model, e)
            continue

        _backoff.pop(model, None)
        usage = chat_completion.usage
        base_logger.info(
            "groq call complete",
            extra={
                "model": model,
                "prompt_tokens": usage.prompt_tokens,
                "completion_tokens": usage.completion_tokens,
                "total_tokens": usage.total_tokens,
            },
        )
        return chat_completion.choices[0].message.content

    raise ModelsUnavailable(min(_blocked_until.values()) - time.monotonic())


async def classify_filing(
    filing: InsiderFiling, history: InsiderHistory
) -> ClassificationResult:
    log = logging.LoggerAdapter(
        base_logger, extra={"correlation_id": filing.accession_number}
    )

    # Skip the LLM for grants and tax withholding.
    rule_result = MECHANICAL_TRANSACTIONS.get(filing.transaction_code)
    if rule_result is not None:
        log.info("classified by rule, skipped LLM")
        return rule_result.model_copy()

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": build_user_prompt(filing, history)},
    ]

    try:
        response_json = await _call_groq(messages)
        return ClassificationResult.model_validate_json(response_json)

    except ValidationError as e:
        log.warning("classification response failed validation, retrying")
        messages.append(
            {"role": "user", "content": build_corrective_prompt(response_json, str(e))}
        )

    try:
        response_json = await _call_groq(messages)
        return ClassificationResult.model_validate_json(response_json)

    except ValidationError:
        log.exception("classification failed after retry")
        raise
