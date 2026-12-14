"""Long-Term Statistics backfill helpers for CovaU HA."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timezone, tzinfo
import logging
import re
from typing import Any

from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant

from .api import (
    _parse_covau_amount,
    normalize_usage_category,
    parse_covau_datetime,
)
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

STATISTIC_CATEGORIES: dict[str, str] = {
    "peak": "Peak Usage",
    "off_peak": "Off-Peak Usage",
    "off_peak_ev": "EV Off-Peak Usage",
    "off_peak_free": "Free Usage",
    "standard_fit": "Standard FiT",
}


def build_statistic_id(seq_product_item_id: str, category_key: str) -> str:
    """Return a valid Home Assistant external statistic_id for a service tier."""
    clean_id = re.sub(r"[^a-z0-9_]+", "_", str(seq_product_item_id).lower()).strip("_")
    return f"{DOMAIN}:{clean_id}_{category_key}"


def aggregate_interval_readings_by_hour(
    readings: list[dict[str, Any]] | None,
    local_tz: tzinfo,
    *,
    cutoff_date: date | None = None,
) -> dict[str, dict[datetime, float]]:
    """Aggregate 5-minute usage/interval readings into UTC top-of-hour buckets.

    CovaU returns readDatetime in local wall-clock time (MM/DD/YYYY HH:MM:SS),
    and during daylight saving time a single NEM interval query can span
    01:00 on day D through 00:55 on day D+1. Grouping by local hour before
    converting to UTC preserves exact hourly totals across DST boundaries.
    """
    buckets: dict[str, dict[datetime, float]] = defaultdict(lambda: defaultdict(float))
    if not isinstance(readings, list):
        return {}

    seen_naive_ts: dict[str, set[datetime]] = defaultdict(set)

    for row in readings:
        if not isinstance(row, dict):
            continue
        category = normalize_usage_category(row.get("category"))
        if category not in STATISTIC_CATEGORIES:
            continue
        raw_dt = row.get("readDatetime")
        if not raw_dt:
            continue
        try:
            naive_dt = parse_covau_datetime(str(raw_dt))
        except (ValueError, TypeError):
            continue

        # On DST fall-back mornings, the ambiguous local hour (e.g. 02:00-02:55)
        # appears twice in chronological order; assign fold=1 to the second pass
        # so the two UTC hours are not collapsed together.
        fold = 1 if naive_dt in seen_naive_ts[category] else 0
        seen_naive_ts[category].add(naive_dt)

        local_dt = naive_dt.replace(tzinfo=local_tz, fold=fold)
        if cutoff_date is not None and local_dt.date() >= cutoff_date:
            continue

        value = _parse_covau_amount(row.get("readValue"))
        if value is None:
            continue

        hour_utc = local_dt.replace(minute=0, second=0, microsecond=0).astimezone(
            timezone.utc
        )
        buckets[category][hour_utc] += value

    return {
        category: {ts: round(total, 4) for ts, total in sorted(hours.items())}
        for category, hours in buckets.items()
        if hours
    }


def aggregate_daily_readings_by_day(
    readings: list[dict[str, Any]] | None,
    local_tz: tzinfo,
    *,
    cutoff_date: date | None = None,
) -> dict[str, dict[datetime, float]]:
    """Aggregate usage/daily readings into UTC midnight-local buckets."""
    buckets: dict[str, dict[datetime, float]] = defaultdict(lambda: defaultdict(float))
    if not isinstance(readings, list):
        return {}

    for row in readings:
        if not isinstance(row, dict):
            continue
        category = normalize_usage_category(row.get("category"))
        if category not in STATISTIC_CATEGORIES:
            continue
        raw_dt = row.get("readDatetime")
        if not raw_dt:
            continue
        try:
            naive_dt = parse_covau_datetime(str(raw_dt))
        except (ValueError, TypeError):
            continue

        local_dt = naive_dt.replace(tzinfo=local_tz)
        if cutoff_date is not None and local_dt.date() >= cutoff_date:
            continue

        value = _parse_covau_amount(row.get("readValue"))
        if value is None:
            continue

        day_utc = local_dt.replace(
            hour=0, minute=0, second=0, microsecond=0
        ).astimezone(timezone.utc)
        buckets[category][day_utc] += value

    return {
        category: {ts: round(total, 4) for ts, total in sorted(days.items())}
        for category, days in buckets.items()
        if days
    }


def build_cumulative_points(
    buckets: dict[datetime, float],
    *,
    last_start: datetime | None = None,
    last_sum: float = 0.0,
) -> list[tuple[datetime, float, float]]:
    """Build strictly newer (start_utc, state_delta, cumulative_sum) tuples."""
    running_sum = float(last_sum)
    points: list[tuple[datetime, float, float]] = []
    for start_ts, value in sorted(buckets.items()):
        if last_start is not None and start_ts <= last_start:
            continue
        delta = round(float(value), 4)
        running_sum = round(running_sum + delta, 4)
        points.append((start_ts, delta, running_sum))
    return points


def _parse_recorder_start(raw_start: Any) -> datetime | None:
    """Convert a recorder StatisticsRow start value to a UTC datetime."""
    if isinstance(raw_start, (int, float)):
        return datetime.fromtimestamp(raw_start, tz=timezone.utc)
    if isinstance(raw_start, datetime):
        return raw_start.astimezone(timezone.utc)
    return None


async def async_get_latest_statistic_time(
    hass: HomeAssistant,
    seq_product_item_id: str,
) -> datetime | None:
    """Return the latest UTC statistic start timestamp recorded for a service."""
    try:
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.statistics import get_last_statistics

        recorder_instance = get_instance(hass)
    except (ImportError, KeyError, RuntimeError):
        return None

    latest: datetime | None = None
    for category_key in STATISTIC_CATEGORIES:
        statistic_id = build_statistic_id(seq_product_item_id, category_key)
        last_stats = await recorder_instance.async_add_executor_job(
            get_last_statistics, hass, 1, statistic_id, True, {"sum"}
        )
        rows = last_stats.get(statistic_id) if isinstance(last_stats, dict) else None
        if not rows:
            continue
        start_dt = _parse_recorder_start(rows[0].get("start"))
        if start_dt is not None and (latest is None or start_dt > latest):
            latest = start_dt
    return latest


async def async_import_service_statistics(
    hass: HomeAssistant,
    *,
    seq_product_item_id: str,
    device_name: str,
    buckets_by_category: dict[str, dict[datetime, float]],
) -> int:
    """Import external Long-Term Statistics for a CovaU service.

    Returns the number of new statistic rows submitted to the recorder.
    """
    if not buckets_by_category:
        return 0

    try:
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.models import (
            StatisticData,
            StatisticMeanType,
            StatisticMetaData,
        )
        from homeassistant.components.recorder.statistics import (
            async_add_external_statistics,
            get_last_statistics,
        )

        recorder_instance = get_instance(hass)
    except (ImportError, KeyError, RuntimeError):
        _LOGGER.debug(
            "Recorder is unavailable; skipping CovaU long-term statistics import"
        )
        return 0

    imported_points = 0
    for category_key, buckets in buckets_by_category.items():
        label = STATISTIC_CATEGORIES.get(category_key)
        if not label or not buckets:
            continue

        statistic_id = build_statistic_id(seq_product_item_id, category_key)
        last_stats = await recorder_instance.async_add_executor_job(
            get_last_statistics, hass, 1, statistic_id, True, {"sum"}
        )
        rows = last_stats.get(statistic_id) if isinstance(last_stats, dict) else None

        last_start: datetime | None = None
        last_sum = 0.0
        if rows:
            last_start = _parse_recorder_start(rows[0].get("start"))
            last_sum = float(rows[0].get("sum") or 0.0)

        points = build_cumulative_points(
            buckets, last_start=last_start, last_sum=last_sum
        )
        if not points:
            continue

        metadata = StatisticMetaData(
            mean_type=StatisticMeanType.NONE,
            has_sum=True,
            name=f"{device_name} {label}",
            source=DOMAIN,
            statistic_id=statistic_id,
            unit_class="energy",
            unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        )
        stat_rows = [
            StatisticData(start=start_ts, state=state, sum=total_sum)
            for start_ts, state, total_sum in points
        ]
        async_add_external_statistics(hass, metadata, stat_rows)
        imported_points += len(stat_rows)

    return imported_points
