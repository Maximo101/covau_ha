"""Unit tests for CovaU HA Long-Term Statistics backfill helpers."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
import sys
import types
from typing import Any

from homeassistant.core import HomeAssistant

from custom_components.covau_ha.statistics import (
    aggregate_daily_readings_by_day,
    aggregate_interval_readings_by_hour,
    async_import_service_statistics,
    build_cumulative_points,
    build_statistic_id,
)

AEDT = timezone(timedelta(hours=11))


def test_build_statistic_id_sanitises_service_id() -> None:
    assert build_statistic_id("100001", "peak") == "covau_ha:100001_peak"
    assert (
        build_statistic_id("Site-A/01", "off_peak_ev")
        == "covau_ha:site_a_01_off_peak_ev"
    )


def test_aggregate_interval_readings_by_hour_handles_dst_and_cutoff() -> None:
    readings = [
        # Two 5-minute buckets in the same local hour (2026-12-12 01:00 AEDT -> 12-11 14:00 UTC)
        {
            "category": "Off Peak - EV",
            "readDatetime": "12/12/2026 01:00:00",
            "readValue": "0.1250",
        },
        {
            "category": "Off Peak - EV",
            "readDatetime": "12/12/2026 01:05:00",
            "readValue": "0.2500",
        },
        # Next local day's midnight hour returned in day D's NEM interval query
        {
            "category": "Off Peak - EV",
            "readDatetime": "12/13/2026 00:00:00",
            "readValue": "0.5000",
        },
        {
            "category": "Standard FiT",
            "readDatetime": "12/12/2026 12:15:00",
            "readValue": "1.2000",
        },
        # Partial "today" reading should be excluded by cutoff_date
        {
            "category": "Peak",
            "readDatetime": "12/14/2026 08:00:00",
            "readValue": "2.0000",
        },
        # Supply charge row ("Daily") has no kWh usage and is ignored
        {
            "category": "Daily",
            "readDatetime": "12/12/2026 00:00:00",
            "readValue": "0.0000",
        },
    ]

    buckets = aggregate_interval_readings_by_hour(
        readings, AEDT, cutoff_date=date(2026, 12, 14)
    )

    assert "peak" not in buckets
    assert "daily" not in buckets
    assert buckets["off_peak_ev"] == {
        datetime(2026, 12, 11, 14, 0, tzinfo=timezone.utc): 0.375,
        datetime(2026, 12, 12, 13, 0, tzinfo=timezone.utc): 0.5,
    }
    assert buckets["standard_fit"] == {
        datetime(2026, 12, 12, 1, 0, tzinfo=timezone.utc): 1.2,
    }


def test_aggregate_interval_readings_by_hour_separates_dst_fallback_hour() -> None:
    from zoneinfo import ZoneInfo

    sydney = ZoneInfo("Australia/Sydney")
    # 2026-04-05 is Australia/Sydney DST fall-back (02:00 occurs twice: AEDT UTC+11 then AEST UTC+10)
    readings = [
        {
            "category": "Off Peak",
            "readDatetime": "04/05/2026 02:00:00",
            "readValue": "0.5000",
        },
        {
            "category": "Off Peak",
            "readDatetime": "04/05/2026 02:00:00",
            "readValue": "0.7500",
        },
    ]

    buckets = aggregate_interval_readings_by_hour(
        readings, sydney, cutoff_date=date(2026, 4, 6)
    )

    assert buckets["off_peak"] == {
        datetime(2026, 4, 4, 15, 0, tzinfo=timezone.utc): 0.5,
        datetime(2026, 4, 4, 16, 0, tzinfo=timezone.utc): 0.75,
    }


def test_aggregate_daily_readings_by_day_respects_cutoff() -> None:
    readings = [
        {"category": "Peak", "readDatetime": "12/12/2026 00:00:00", "readValue": "10.5"},
        {"category": "Peak", "readDatetime": "12/13/2026 00:00:00", "readValue": "8.25"},
        {"category": "Peak", "readDatetime": "12/14/2026 00:00:00", "readValue": "1.0"},
    ]

    buckets = aggregate_daily_readings_by_day(
        readings, AEDT, cutoff_date=date(2026, 12, 14)
    )

    assert buckets["peak"] == {
        datetime(2026, 12, 11, 13, 0, tzinfo=timezone.utc): 10.5,
        datetime(2026, 12, 12, 13, 0, tzinfo=timezone.utc): 8.25,
    }


def test_build_cumulative_points_continues_from_last_recorded_sum() -> None:
    t1 = datetime(2026, 12, 11, 14, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc)
    t3 = datetime(2026, 12, 11, 16, 0, tzinfo=timezone.utc)

    points = build_cumulative_points(
        {t3: 2.5, t1: 1.0, t2: 1.5},
        last_start=t1,
        last_sum=10.0,
    )

    assert points == [
        (t2, 1.5, 11.5),
        (t3, 2.5, 14.0),
    ]


def test_async_import_service_statistics_submits_external_statistics(
    monkeypatch: Any,
) -> None:
    submitted: list[tuple[Any, list[Any]]] = []

    rec_mod = types.ModuleType("homeassistant.components.recorder")
    rec_models = types.ModuleType("homeassistant.components.recorder.models")
    rec_stats = types.ModuleType("homeassistant.components.recorder.statistics")

    class _FakeRecorder:
        async def async_add_executor_job(self, func: Any, *args: Any) -> Any:
            return func(*args)

    class _StatisticMeanType:
        NONE = 0

    def _statistic_metadata(**kwargs: Any) -> dict[str, Any]:
        return kwargs

    def _statistic_data(**kwargs: Any) -> dict[str, Any]:
        return kwargs

    t1 = datetime(2026, 12, 11, 14, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc)

    def _get_last_statistics(
        hass: Any,
        number_of_stats: int,
        statistic_id: str,
        convert_units: bool,
        types_set: set[str],
    ) -> dict[str, list[dict[str, Any]]]:
        return {
            statistic_id: [
                {"start": t1.timestamp(), "sum": 5.0},
            ]
        }

    def _async_add_external_statistics(
        hass: Any, metadata: Any, stats: list[Any]
    ) -> None:
        submitted.append((metadata, stats))

    rec_mod.get_instance = lambda hass: _FakeRecorder()  # type: ignore[attr-defined]
    rec_models.StatisticData = _statistic_data  # type: ignore[attr-defined]
    rec_models.StatisticMeanType = _StatisticMeanType  # type: ignore[attr-defined]
    rec_models.StatisticMetaData = _statistic_metadata  # type: ignore[attr-defined]
    rec_stats.get_last_statistics = _get_last_statistics  # type: ignore[attr-defined]
    rec_stats.async_add_external_statistics = _async_add_external_statistics  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "homeassistant.components.recorder", rec_mod)
    monkeypatch.setitem(
        sys.modules, "homeassistant.components.recorder.models", rec_models
    )
    monkeypatch.setitem(
        sys.modules, "homeassistant.components.recorder.statistics", rec_stats
    )

    imported = asyncio.run(
        async_import_service_statistics(
            HomeAssistant(),
            seq_product_item_id="100001",
            device_name="CovaU Power",
            buckets_by_category={"peak": {t1: 1.0, t2: 2.25}},
        )
    )

    assert imported == 1
    assert len(submitted) == 1
    metadata, rows = submitted[0]
    assert metadata["statistic_id"] == "covau_ha:100001_peak"
    assert metadata["name"] == "CovaU Power Peak Usage"
    assert metadata["unit_class"] == "energy"
    assert metadata["unit_of_measurement"] == "kWh"
    assert metadata["has_sum"] is True
    assert metadata["mean_type"] == 0
    assert rows == [{"start": t2, "state": 2.25, "sum": 7.25}]
