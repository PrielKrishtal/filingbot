import asyncio
import logging
import socket

import sentry_sdk
from redis.exceptions import TimeoutError
from sqlalchemy import select
from telegram import Bot
from telegram.error import TelegramError

from core.config import settings
from core.database.models import Filing, User
from core.database.session import AsyncSessionLocal
from core.freshness import is_stale
from core.logging_config import get_logger
from core.redis_client import (
    ack,
    consume,
    create_consumer_group,
    dead_letter,
    retire_failed_message,
)
from core.schemas.enums import PipelineStatus, SignalStrength
from core.sentry_config import init_sentry
from workers.notification.message_builder import build_alert_message

base_logger = get_logger("notification")
bot = Bot(token=settings.telegram_bot_token)


async def process_notification(message_id: str, filing_ref: dict[str, str]) -> None:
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
            alertable = result.signal_strength in (
                SignalStrength.HIGH,
                SignalStrength.MEDIUM,
            )
            if alertable and not is_stale(result.filing_date):
                try:
                    message = build_alert_message(result)
                    stmt = select(
                        User.telegram_chat_id, User.alerts_all, User.watchlist
                    )
                    users = (await session.execute(stmt)).all()
                    num_users_sent = 0

                    for users_chat_id, users_alert_all, users_watchlist in users:
                        if (not users_alert_all and result.issuer_ticker.upper() not in users_watchlist):
                            continue

                        try:
                            await bot.send_message(
                                chat_id=users_chat_id, text=message, parse_mode="HTML"
                            )
                            num_users_sent += 1

                        except TelegramError as error:
                            log.error(
                                f"skipping notification of chat id:{users_chat_id} due to {error}"
                            )
                            continue

                    result.pipeline_status = PipelineStatus.NOTIFIED
                    await session.commit()
                    log.info(
                        "alert sent",
                        extra={
                            "signal_strength": result.signal_strength.value,
                            "recipients": num_users_sent,
                        },
                    )

                except (TypeError, AttributeError) as e:
                    await dead_letter(
                        message=filing_ref["accession_number"],
                        error=str(e),
                        stream="filing.classified",
                        retries=1,
                    )
                    log.exception("notification failed, sending to dead letter")
                    await session.rollback()

            else:
                # LOW, NOISE, or too old to be worth an alert.
                result.pipeline_status = PipelineStatus.SKIPPED
                await session.commit()
                log.info(
                    "filing skipped",
                    extra={"signal_strength": result.signal_strength.value},
                )

            await ack("filing.classified", "notification_group", message_id)


async def classified_filings_consumer():
    base_logger.info("notification worker started")
    await create_consumer_group("filing.classified", "notification_group")
    await bot.initialize()

    while True:
        try:
            response = await consume(
                groupname="notification_group",
                consumername=socket.gethostname(),
                stream="filing.classified",
                block=4000,
            )
            if not response:
                continue
        except TimeoutError:
            continue

        messages = response[0][1]
        for message_id, fields in messages:
            try:
                await process_notification(message_id, fields)
            except Exception as e:  # noqa: BLE001 - one bad message must not stop the loop
                await retire_failed_message(
                    "filing.classified", "notification_group", message_id, fields, e
                )


if __name__ == "__main__":
    init_sentry("notification")
    asyncio.run(classified_filings_consumer())
