import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import sentry_sdk
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI
from sqlalchemy.exc import IntegrityError

from core.database.models import Filing, Transaction
from core.database.session import AsyncSessionLocal
from core.logging_config import get_logger
from core.redis_client import get_value, publish, set_value
from core.schemas.filing import InsiderFiling
from core.sentry_config import init_sentry
from ingestion.edgar_poller import poll_new_filings

base_logger = get_logger("ingestion")
since = datetime.now(timezone.utc)
scheduler = AsyncIOScheduler()


@asynccontextmanager
async def ingestion_lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    global since
    init_sentry("ingestion")
    last_stored = await get_value("ingestion:last_polled_timestamp")
    if last_stored:
        since = datetime.fromisoformat(last_stored)
    scheduler.add_job(run_poll_cycle, "interval", minutes=5)
    scheduler.start()
    yield
    scheduler.shutdown()


app = FastAPI(lifespan=ingestion_lifespan)


async def process_filing(filing: InsiderFiling):
    log = logging.LoggerAdapter(
        base_logger, extra={"correlation_id": filing.accession_number}
    )
    log.info("fetched filing")

    with sentry_sdk.new_scope() as scope:
        scope.set_tag("correlation_id", filing.accession_number)
        db_filing = Filing(**filing.model_dump(exclude={"transactions"}))
        for row in filing.transactions:
            db_filing.transactions.append(Transaction(**row.model_dump()))

        async with AsyncSessionLocal() as session:
            session.add(db_filing)
            try:
                await session.commit()
                await publish(
                    "filing.raw", {"accession_number": filing.accession_number}
                )

            except IntegrityError:  # enforcing idempotency,skip on duplicates
                await session.rollback()
                log.debug("duplicate filing, skipping")

            except Exception:
                await session.rollback()
                log.exception("failed to save filing")


async def run_poll_cycle() -> None:
    global since  # call to use the global variable initalized above
    filings = await poll_new_filings(since)  # get the list of new filings
    for filing in filings:
        await process_filing(filing)
    since = datetime.now(timezone.utc)
    await set_value("ingestion:last_polled_timestamp", since.isoformat())
    base_logger.info("poll complete", extra={"filings_found": len(filings)})


@app.get("/health")
async def health_check() -> dict[str, str]:
    return {"status": "healthy"}


@app.post("/poll")
async def manual_poll() -> dict[str, str]:
    await run_poll_cycle()
    return {"status": "success"}
