import asyncio
import logging
import socket

import sentry_sdk
from pydantic import ValidationError
from redis.exceptions import TimeoutError
from sqlalchemy import select

from core.database.models import Filing
from core.database.session import AsyncSessionLocal
from core.freshness import is_stale
from core.logging_config import get_logger
from core.redis_client import (
    ack,
    consume,
    create_consumer_group,
    dead_letter,
    publish,
    retire_failed_message,
)
from core.schemas.enums import PipelineStatus
from core.schemas.filing import InsiderFiling
from core.sentry_config import init_sentry
from workers.classification.classifier import (
    LLM_CODES,
    MECHANICAL_TRANSACTIONS,
    ModelsUnavailable,
    classify_filing,
    type_label,
)
from workers.classification.history_service import get_insider_history

base_logger = get_logger("classification")
# The ingestion poll interval, so a pause never delays new filings by more than one poll.
QUEUE_PAUSE_SECONDS = 5 * 60


async def process_classifying(message_id: str, filing_ref: dict[str, str]):
    with sentry_sdk.new_scope() as scope:
        scope.set_tag("correlation_id", filing_ref["accession_number"])
        async with AsyncSessionLocal() as session:
            stmt = select(Filing).where(
                Filing.accession_number == filing_ref["accession_number"]
            )
            result = (await session.execute(stmt)).scalar_one()
            log = logging.LoggerAdapter(
                base_logger, extra={"correlation_id": result.accession_number}
            )

            code = result.transaction_code
            if code not in MECHANICAL_TRANSACTIONS and (
                code not in LLM_CODES or is_stale(result.filing_date)
            ):
                # signal_strength stays NULL: nothing judged this filing.
                result.classification = type_label(code, result.is_10b5_1)
                result.classification_reasoning = "not analyzed"
                result.pipeline_status = PipelineStatus.SKIPPED
                await session.commit()
                log.info("filing not analyzed")
                await ack("filing.raw", "classification_group", message_id)
                return

            history = await get_insider_history(
                session=session,
                insider_name=result.insider_name,
                issuer_cik=result.issuer_cik,
                before=result.filing_date,
                current_transaction_code=result.transaction_code,
            )
            filing = InsiderFiling.model_validate(result)

            try:
                classification = await classify_filing(filing, history)
                result.classification = classification.transaction_classification
                result.classification_reasoning = classification.reasoning
                result.signal_strength = classification.signal_strength
                result.pipeline_status = PipelineStatus.CLASSIFIED
                await session.commit()
                log.info(
                    "filing classified",
                    extra={
                        "signal_strength": result.signal_strength.value,
                        "transaction_classification": result.classification.value,
                    },
                )
                await publish(
                    "filing.classified", {"accession_number": filing.accession_number}
                )

            except ValidationError as e:
                await dead_letter(
                    message=filing_ref["accession_number"],
                    error=str(e),
                    stream="filing.raw",
                    retries=1,
                )
                log.exception("classification failed, sending to dead letter")
                await session.rollback()

            await ack("filing.raw", "classification_group", message_id)


async def raw_filings_consumer():
    base_logger.info("classification worker started")
    await create_consumer_group("filing.raw", "classification_group")
    while True:
        try:
            response = await consume(
                groupname="classification_group",
                consumername=socket.gethostname(),
                stream="filing.raw",
                block=4000,
            )
            if not response:
                continue
        except TimeoutError:
            continue

        messages = response[0][1]
        waits = []  # one entry per filing sent back to the queue
        for message_id, fields in messages:
            try:
                await process_classifying(message_id, fields)

            except ModelsUnavailable as e:
                # Publish before ack, so a crash in between cannot lose the filing.
                # shortcut: each retry adds a stream entry and nothing trims the stream,
                # replace with the rule baseline fallback (FB-45).
                await publish("filing.raw", fields)
                await ack("filing.raw", "classification_group", message_id)
                waits.append(e.retry_in)

            except Exception as e:  # noqa: BLE001 - one bad message must not stop the loop
                await retire_failed_message(
                    "filing.raw", "classification_group", message_id, fields, e
                )

        # Pause only if nothing in the batch could be handled, to avoid a busy loop.
        if len(waits) == len(messages):
            wait_seconds = min(min(waits), QUEUE_PAUSE_SECONDS)
            base_logger.warning(
                "groq unavailable, waiting", extra={"wait_seconds": wait_seconds}
            )
            await asyncio.sleep(wait_seconds)


if __name__ == "__main__":
    init_sentry("classification")
    asyncio.run(raw_filings_consumer())
