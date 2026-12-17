"""Tests for how the Groq quota is spent: which filings get the LLM, and model failover."""

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from groq import RateLimitError

from core.database.models import Filing
from core.schemas.enums import (
    PipelineStatus,
    SignalStrength,
    TransactionClassification,
    TransactionCode,
)
from workers.classification import classifier
from workers.classification import main as classification_main

ACCESSION = "0001234567-26-000123"
ANSWER = json.dumps(
    {
        "signal_strength": "HIGH",
        "transaction_classification": "voluntary_purchase",
        "reasoning": "insider bought",
    }
)


@pytest.fixture(autouse=True)
def fresh_model_state(monkeypatch):
    monkeypatch.setattr(classifier, "_blocked_until", {})
    monkeypatch.setattr(classifier, "_backoff", {})


def refusal(retry_after: str | None = None) -> RateLimitError:
    headers = {} if retry_after is None else {"retry-after": retry_after}
    request = httpx.Request("POST", "https://api.groq.com")
    response = httpx.Response(429, headers=headers, request=request)
    return RateLimitError("rate limited", response=response, body=None)


def completion() -> MagicMock:
    return MagicMock(choices=[MagicMock(message=MagicMock(content=ANSWER))])


def fake_groq(monkeypatch, *outcomes) -> AsyncMock:
    create = AsyncMock(side_effect=list(outcomes))
    monkeypatch.setattr(classifier.client.chat.completions, "create", create)
    return create


def models_called(create: AsyncMock) -> list[str]:
    return [c.kwargs["model"] for c in create.await_args_list]


async def test_refused_call_tries_the_second_model(monkeypatch):
    create = fake_groq(monkeypatch, refusal("600"), completion())

    assert await classifier._call_groq([]) == ANSWER
    assert models_called(create) == list(classifier.MODELS)


async def test_blocked_model_is_not_called_again_before_its_retry_after(monkeypatch):
    create = fake_groq(monkeypatch, refusal("600"), completion(), completion())

    await classifier._call_groq([])
    await classifier._call_groq([])

    assert models_called(create)[2] == classifier.MODELS[1]


async def test_both_refusing_raises_with_the_shortest_wait_and_stops_calling(
    monkeypatch,
):
    create = fake_groq(monkeypatch, refusal("900"), refusal("120"))

    for _ in range(2):
        with pytest.raises(classifier.ModelsUnavailable) as error:
            await classifier._call_groq([])

    assert error.value.retry_in == pytest.approx(120, abs=1)
    assert create.await_count == 2


async def test_wait_doubles_when_groq_sends_no_retry_after(monkeypatch):
    fake_groq(monkeypatch, refusal(), refusal())
    model = classifier.MODELS[0]

    with pytest.raises(classifier.ModelsUnavailable):
        await classifier._call_groq([])

    assert classifier._backoff[model] == 2 * classifier.INITIAL_BACKOFF_SECONDS


@pytest.mark.parametrize("code", list(classifier.MECHANICAL_TRANSACTIONS))
async def test_rule_codes_keep_their_noise_result_without_calling_groq(
    monkeypatch, code
):
    create = fake_groq(monkeypatch)
    filing = MagicMock(accession_number=ACCESSION, transaction_code=code)

    result = await classifier.classify_filing(filing, MagicMock())

    assert result == classifier.MECHANICAL_TRANSACTIONS[code]
    assert result.signal_strength == SignalStrength.NOISE
    create.assert_not_awaited()


@pytest.mark.parametrize(
    ("code", "is_10b5_1", "label"),
    [
        (TransactionCode.P, False, TransactionClassification.voluntary_purchase),
        (TransactionCode.S, True, TransactionClassification.planned_sale),
        (TransactionCode.S, False, TransactionClassification.other),
        (TransactionCode.M, False, TransactionClassification.option_exercise),
        (TransactionCode.G, False, TransactionClassification.gift),
        (TransactionCode.J, False, TransactionClassification.other),
    ],
)
def test_type_label(code, is_10b5_1, label):
    assert classifier.type_label(code, is_10b5_1) == label


@pytest.mark.parametrize(
    ("code", "age", "label"),
    [
        (
            TransactionCode.M,
            timedelta(),
            TransactionClassification.option_exercise,
        ),
        (
            TransactionCode.P,
            timedelta(hours=25),
            TransactionClassification.voluntary_purchase,
        ),
    ],
    ids=["not a buy or sell", "buy older than a day"],
)
async def test_filing_without_llm_is_saved_as_skipped(monkeypatch, code, age, label):
    filing = Filing(
        accession_number=ACCESSION,
        filing_date=datetime.now(timezone.utc) - age,
        transaction_code=code,
        total_value=Decimal(1000),
        is_10b5_1=False,
    )
    session = MagicMock(commit=AsyncMock())
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=False)
    session.execute = AsyncMock(
        return_value=MagicMock(scalar_one=MagicMock(return_value=filing))
    )
    monkeypatch.setattr(classification_main, "AsyncSessionLocal", lambda: session)
    classify, publish, ack = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(classification_main, "classify_filing", classify)
    monkeypatch.setattr(classification_main, "publish", publish)
    monkeypatch.setattr(classification_main, "ack", ack)

    await classification_main.process_classifying(
        "1-0", {"accession_number": ACCESSION}
    )

    assert filing.signal_strength is None
    assert filing.pipeline_status == PipelineStatus.SKIPPED
    assert filing.classification == label
    assert filing.classification_reasoning == "not analyzed"
    session.commit.assert_awaited_once()
    classify.assert_not_awaited()
    publish.assert_not_awaited()
    ack.assert_awaited_once_with("filing.raw", "classification_group", "1-0")
