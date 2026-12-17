"""Decides when a filing is too old to be worth analyzing or alerting on."""

from datetime import datetime, timedelta, timezone

MAX_ALERT_AGE = timedelta(hours=24)


def is_stale(filing_date: datetime) -> bool:
    """Check whether a filing is older than the alert window.

    Args:
        filing_date: Timezone-aware time the filing appeared on the SEC feed.

    Returns:
        True if it is older than MAX_ALERT_AGE.
    """
    return datetime.now(timezone.utc) - filing_date > MAX_ALERT_AGE
