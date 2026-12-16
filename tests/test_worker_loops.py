"""Tests that a failing message is retired without stopping the worker loops."""

from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from groq import RateLimitError

from core import redis_client
from workers.classification import main as classification_main
from workers.notification import main as notification_main

BATCH = [
    ["stream", [("1-0", {"accession_number": "a"}), ("2-0", {"accession_number": "b"})]]
]


class StopLoop(Exception):
    """Raised by the fake consume to end an otherwise endless worker loop."""


@pytest.fixture
def stream_calls(monkeypatch):
    calls = MagicMock(dead_letter=AsyncMock(), ack=AsyncMock())
    monkeypatch.setattr(redis_client, "dead_letter", calls.dead_letter)
    monkeypatch.setattr(redis_client, "ack", calls.ack)
    return calls


def patch_loop(monkeypatch, module, process_name, process):
    monkeypatch.setattr(module, "create_consumer_group", AsyncMock())
    monkeypatch.setattr(module, "consume", AsyncMock(side_effect=[BATCH, StopLoop]))
    monkeypatch.setattr(module, process_name, process)


@pytest.mark.parametrize(
    ("module", "consumer_name", "process_name", "stream", "group"),
    [
        (
            classification_main,
            "raw_filings_consumer",
            "process_classifying",
            "filing.raw",
            "classification_group",
        ),
        (
            notification_main,
            "classified_filings_consumer",
            "process_notification",
            "filing.classified",
            "notification_group",
        ),
    ],
)
async def test_failed_message_is_dead_lettered_and_the_batch_continues(
    monkeypatch, stream_calls, module, consumer_name, process_name, stream, group
):
    monkeypatch.setattr(notification_main, "bot", MagicMock(initialize=AsyncMock()))
    process = AsyncMock(side_effect=[RuntimeError("boom"), None])
    patch_loop(monkeypatch, module, process_name, process)

    with pytest.raises(StopLoop):
        await getattr(module, consumer_name)()

    assert process.await_count == 2
    stream_calls.dead_letter.assert_awaited_once_with(
        message="a", error="RuntimeError: boom", stream=stream, retries=0
    )
    stream_calls.ack.assert_awaited_once_with(stream, group, "1-0")


async def test_rate_limit_still_pauses_instead_of_dead_lettering(
    monkeypatch, stream_calls
):
    response = httpx.Response(
        429,
        headers={"retry-after": "5"},
        request=httpx.Request("POST", "https://api.groq.com"),
    )
    error = RateLimitError("rate limited", response=response, body=None)
    patch_loop(
        monkeypatch,
        classification_main,
        "process_classifying",
        AsyncMock(side_effect=[error, None]),
    )
    sleep = AsyncMock()
    monkeypatch.setattr(classification_main.asyncio, "sleep", sleep)

    with pytest.raises(StopLoop):
        await classification_main.raw_filings_consumer()

    sleep.assert_awaited_once_with(5.0)
    stream_calls.dead_letter.assert_not_awaited()
