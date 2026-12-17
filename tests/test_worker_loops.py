"""Tests that a failing message is retired without stopping the worker loops."""

from unittest.mock import AsyncMock, MagicMock, call

import pytest

from core import redis_client
from workers.classification import main as classification_main
from workers.classification.classifier import ModelsUnavailable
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


async def test_refused_filings_go_back_to_the_queue_before_the_ack(
    monkeypatch, stream_calls
):
    order = []
    publish = AsyncMock(side_effect=lambda *_: order.append("publish"))
    ack = AsyncMock(side_effect=lambda *_: order.append("ack"))
    patch_loop(
        monkeypatch,
        classification_main,
        "process_classifying",
        AsyncMock(side_effect=[ModelsUnavailable(900), ModelsUnavailable(120)]),
    )
    monkeypatch.setattr(classification_main, "publish", publish)
    monkeypatch.setattr(classification_main, "ack", ack)
    sleep = AsyncMock()
    monkeypatch.setattr(classification_main.asyncio, "sleep", sleep)

    with pytest.raises(StopLoop):
        await classification_main.raw_filings_consumer()

    assert order == ["publish", "ack", "publish", "ack"]
    publish.assert_any_await("filing.raw", {"accession_number": "a"})
    sleep.assert_awaited_once_with(120)
    stream_calls.dead_letter.assert_not_awaited()


@pytest.mark.parametrize(
    ("outcomes", "expected_sleeps"),
    [
        ([ModelsUnavailable(900), None], []),
        ([ModelsUnavailable(900), ModelsUnavailable(900)], [call(300)]),
    ],
    ids=["something got through, no pause", "long limit is capped at one poll"],
)
async def test_pauses_only_when_the_whole_batch_is_waiting(
    monkeypatch, outcomes, expected_sleeps
):
    patch_loop(
        monkeypatch,
        classification_main,
        "process_classifying",
        AsyncMock(side_effect=outcomes),
    )
    monkeypatch.setattr(classification_main, "publish", AsyncMock())
    monkeypatch.setattr(classification_main, "ack", AsyncMock())
    sleep = AsyncMock()
    monkeypatch.setattr(classification_main.asyncio, "sleep", sleep)

    with pytest.raises(StopLoop):
        await classification_main.raw_filings_consumer()

    assert sleep.await_args_list == expected_sleeps
