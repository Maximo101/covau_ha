"""Unit tests for the CovaU API client and parsing helpers."""

from __future__ import annotations

import asyncio
from datetime import date, datetime
from typing import Any

import aiohttp
import pytest

from custom_components.covau_ha.api import (
    CovauApiError,
    CovauAuthError,
    CovauClient,
    CovauSessionExpired,
    _parse_covau_amount,
    build_daily_usage_summary,
    build_tariff_schedule,
    extract_last_finalised_date,
    merge_tariff_schedules,
    normalize_billing,
    normalize_transactions,
    normalize_usage_summary,
    parse_covau_datetime,
    parse_covau_day_month,
    parse_covau_dmy_date,
    parse_rate_details,
    redact_sensitive,
    resolve_billing_cycle_start,
    resolve_current_tariff,
)


class _FakeResponse:
    """Minimal async context manager emulating an aiohttp response."""

    def __init__(
        self,
        *,
        status: int = 200,
        json_data: Any = None,
        content_length: int | None = 10,
        raise_on_json: Exception | None = None,
    ) -> None:
        self.status = status
        self._json_data = json_data
        self.content_length = content_length
        self._raise_on_json = raise_on_json

    async def __aenter__(self) -> _FakeResponse:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    def raise_for_status(self) -> None:
        if self.status >= 400:
            raise aiohttp.ClientResponseError(
                None, (), status=self.status, message="HTTP error"
            )

    async def json(self, content_type: Any = None) -> Any:
        if self._raise_on_json:
            raise self._raise_on_json
        return self._json_data


class _FakeSession:
    """Minimal session stub recording requests and returning queued responses."""

    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []
        self.closed = False

    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        self.calls.append({"method": method, "url": url, **kwargs})
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    async def close(self) -> None:
        self.closed = True


def test_parse_covau_amount() -> None:
    assert _parse_covau_amount("39.16") == 39.16
    assert _parse_covau_amount("$1,234.56") == 1234.56
    assert _parse_covau_amount("None") is None
    assert _parse_covau_amount("none") is None
    assert _parse_covau_amount("") is None
    assert _parse_covau_amount(None) is None
    assert _parse_covau_amount("not-a-number") is None


def test_normalize_usage_summary() -> None:
    raw = {
        "unitsPerDay": "42.50",
        "costPerDay": "$4.10",
        "lastInvoiceAmount": "None",
        "currentCost": "$12.30",
        "projectedCost": "$125.00",
        "periodDays": "30",
        "currentDays": "3",
        "uomCode": "KWh",
        "lastInvoiceDate": "01 Nov",
    }
    normalized = normalize_usage_summary(raw)
    assert normalized is not None
    assert normalized["unitsPerDay"] == 42.5
    assert normalized["costPerDay"] == 4.1
    assert normalized["lastInvoiceAmount"] is None
    assert normalized["currentCost"] == 12.3
    assert normalized["projectedCost"] == 125.0
    assert normalized["periodDays"] == 30.0
    assert normalized["currentDays"] == 3.0
    assert normalized["uomCode"] == "kWh"
    assert normalized["lastInvoiceDate"] == "01 Nov"


def test_build_daily_usage_summary() -> None:
    readings = [
        {"category": "Peak", "readValue": "10.5", "netAmount": "4.20"},
        {"category": "Off-Peak", "readValue": "20.0", "netAmount": "3.00"},
        {"category": "Off Peak", "readValue": "5.5", "netAmount": "0.85"},
        {"category": "Off Peak - EV", "readValue": "12.0", "netAmount": "1.80"},
        {"category": "Off Peak - Free", "readValue": "30.0", "netAmount": "0.00"},
        {"category": "Standard FiT", "readValue": "8.0", "netAmount": "-0.40"},
        {"category": "Daily", "readValue": "0.0000", "netAmount": "1.50"},
    ]
    totals = build_daily_usage_summary(readings)
    assert totals["peak"] == pytest.approx(10.5)
    assert totals["peak_cost"] == pytest.approx(4.20)
    assert totals["off_peak"] == pytest.approx(25.5)
    assert totals["off_peak_cost"] == pytest.approx(3.85)
    assert totals["off_peak_ev"] == pytest.approx(12.0)
    assert totals["off_peak_ev_cost"] == pytest.approx(1.80)
    assert totals["off_peak_free"] == pytest.approx(30.0)
    assert totals["off_peak_free_cost"] == pytest.approx(0.0)
    assert totals["standard_fit"] == pytest.approx(8.0)
    assert totals["standard_fit_credit"] == pytest.approx(-0.40)
    assert totals["supply_charge_cost"] == pytest.approx(1.50)


def test_build_daily_usage_summary_null_net_amount_returns_none() -> None:
    readings = [
        {"category": "Peak", "readValue": "10.0", "netAmount": None},
        {"category": "Off Peak", "readValue": "15.0", "netAmount": None},
        {"category": "Off Peak - EV", "readValue": "8.5", "netAmount": None},
        {"category": "Off Peak - Free", "readValue": "22.0", "netAmount": None},
        {"category": "Standard FiT", "readValue": "6.0", "netAmount": None},
    ]
    totals = build_daily_usage_summary(readings)
    assert totals["peak"] == pytest.approx(10.0)
    assert totals["off_peak"] == pytest.approx(15.0)
    assert totals["off_peak_ev"] == pytest.approx(8.5)
    assert totals["off_peak_free"] == pytest.approx(22.0)
    assert totals["standard_fit"] == pytest.approx(6.0)
    assert totals["peak_cost"] is None
    assert totals["off_peak_cost"] is None
    assert totals["off_peak_ev_cost"] is None
    assert totals["off_peak_free_cost"] is None
    assert totals["standard_fit_credit"] is None
    assert totals["supply_charge_cost"] is None


def test_build_daily_usage_summary_handles_non_list() -> None:
    totals = build_daily_usage_summary({"success": False})  # type: ignore[arg-type]
    assert totals["peak"] == 0.0
    assert totals["off_peak"] == 0.0
    assert totals["off_peak_ev"] == 0.0
    assert totals["off_peak_free"] == 0.0
    assert totals["standard_fit"] == 0.0
    assert totals["peak_cost"] is None
    assert totals["supply_charge_cost"] is None


def test_parse_covau_day_month_and_year_rollover() -> None:
    assert parse_covau_day_month("03 Dec", date(2026, 12, 14)) == date(2026, 12, 3)
    assert parse_covau_day_month("03 Dec", date(2027, 1, 2)) == date(2026, 12, 3)
    assert parse_covau_day_month("None", date(2026, 12, 14)) is None
    assert parse_covau_day_month("not-a-date", date(2026, 12, 14)) is None


def test_resolve_billing_cycle_start() -> None:
    today = date(2026, 12, 14)
    assert resolve_billing_cycle_start(
        {"lastInvoiceDate": "03 Dec", "currentDays": 11.0}, today
    ) == date(2026, 12, 3)
    assert resolve_billing_cycle_start(
        {"lastInvoiceDate": None, "currentDays": 5.0}, today
    ) == date(2026, 12, 10)
    assert resolve_billing_cycle_start(None, today, default_days=31) == date(
        2026, 11, 13
    )


def test_parse_rate_details() -> None:
    raw = {
        "pricings": [
            {
                "usageDesc": "Daily Supply Charge",
                "unitDesc": "c/Day",
                "unitRate": "120.00",
                "unitRateIncGst": "132.000",
                "startDate": "01/08/2026",
                "endDate": None,
            },
            {
                "usageDesc": "Feed-in Peak - Step 1",
                "unitDesc": "c/kWh",
                "unitRate": "-10.00",
                "unitRateIncGst": None,
                "startDate": "01/08/2026",
                "endDate": None,
            },
            {
                "usageDesc": "Free Usage - Step 1",
                "unitDesc": "c/kWh",
                "unitRate": "0.00",
                "unitRateIncGst": None,
                "startDate": "01/08/2026",
                "endDate": None,
            },
        ]
    }
    rates = parse_rate_details(raw)
    assert len(rates) == 3
    assert rates[0]["slug"] == "daily_supply_charge"
    assert rates[0]["unit_desc"] == "c/Day"
    assert rates[0]["effective_rate"] == pytest.approx(132.0)
    assert rates[0]["gst_included"] is True
    assert rates[1]["slug"] == "feed_in_peak_step_1"
    assert rates[1]["unit_desc"] == "c/kWh"
    assert rates[1]["effective_rate"] == pytest.approx(-10.0)
    assert rates[1]["gst_included"] is False
    assert rates[2]["slug"] == "free_usage_step_1"
    assert rates[2]["effective_rate"] == pytest.approx(0.0)
    assert rates[2]["gst_included"] is False


def test_parse_covau_datetime_month_first() -> None:
    parsed = parse_covau_datetime("07/02/2026 00:00:00")
    assert parsed == datetime(2026, 7, 2, 0, 0, 0)


def test_redact_sensitive_case_insensitive_nested() -> None:
    payload = {
        "account_no": "SYNTH001",
        "Password": "secret",
        "customer": {
            "customerName": "Test Person",
            "emailAddress": "test@example.invalid",
            "nmi": "1234567890",
            "siteId": "999999",
        },
        "items": [{"covauToken": "tok", "safeField": "ok"}],
    }
    redacted = redact_sensitive(payload)
    assert redacted["account_no"] == "**REDACTED**"
    assert redacted["Password"] == "**REDACTED**"
    assert redacted["customer"]["customerName"] == "**REDACTED**"
    assert redacted["customer"]["emailAddress"] == "**REDACTED**"
    assert redacted["customer"]["nmi"] == "**REDACTED**"
    assert redacted["customer"]["siteId"] == "**REDACTED**"
    assert redacted["items"][0]["covauToken"] == "**REDACTED**"
    assert redacted["items"][0]["safeField"] == "ok"


def test_authenticate_401_raises_auth_error_not_session_expired() -> None:
    session = _FakeSession([_FakeResponse(status=401)])
    client = CovauClient(session=session)  # type: ignore[arg-type]

    with pytest.raises(CovauAuthError) as exc_info:
        asyncio.run(client.authenticate("SYNTH001", "wrong"))

    assert type(exc_info.value) is CovauAuthError
    assert not isinstance(exc_info.value, CovauSessionExpired)
    assert client.is_authenticated is False


def test_authenticate_success_false_raises_auth_error() -> None:
    session = _FakeSession(
        [_FakeResponse(status=200, json_data={"success": False, "message": "Denied"})]
    )
    client = CovauClient(session=session)  # type: ignore[arg-type]

    with pytest.raises(CovauAuthError, match="Denied"):
        asyncio.run(client.authenticate("SYNTH001", "wrong"))
    assert client.is_authenticated is False


def test_network_error_wrapped_as_covau_api_error() -> None:
    session = _FakeSession([aiohttp.ClientError("network down")])
    client = CovauClient(session=session)  # type: ignore[arg-type]

    with pytest.raises(CovauApiError, match="Error communicating with CovaU"):
        asyncio.run(client.get_customer())


def test_timeout_error_wrapped_as_covau_api_error() -> None:
    session = _FakeSession([TimeoutError("timed out")])
    client = CovauClient(session=session)  # type: ignore[arg-type]

    with pytest.raises(CovauApiError, match="Error communicating with CovaU"):
        asyncio.run(client.get_customer())


def test_get_usage_daily_uses_provided_end_date() -> None:
    session = _FakeSession([_FakeResponse(status=200, json_data=[])])
    client = CovauClient(session=session)  # type: ignore[arg-type]

    asyncio.run(
        client.get_usage_daily("100001", days=10, end_date=date(2026, 12, 14))
    )

    assert len(session.calls) == 1
    assert session.calls[0]["params"] == {
        "seqProductItemId": "100001",
        "startDate": "2026-12-04",
        "endDate": "2026-12-14",
    }


def test_get_usage_daily_uses_explicit_start_date() -> None:
    session = _FakeSession([_FakeResponse(status=200, json_data=[])])
    client = CovauClient(session=session)  # type: ignore[arg-type]

    asyncio.run(
        client.get_usage_daily(
            "100001",
            start_date=date(2026, 12, 3),
            end_date=date(2026, 12, 14),
        )
    )

    assert len(session.calls) == 1
    assert session.calls[0]["params"] == {
        "seqProductItemId": "100001",
        "startDate": "2026-12-03",
        "endDate": "2026-12-14",
    }


def test_build_tariff_schedule_learns_hours_and_fills_solar_gaps() -> None:
    readings = [
        {"category": "Off Peak - EV", "readDatetime": "12/12/2026 01:00:00", "readValue": "0.1"},
        {"category": "Off Peak", "readDatetime": "12/12/2026 07:00:00", "readValue": "0.2"},
        # 09:00 and 10:00 omitted (solar export only) — should gap-fill to off_peak
        {"category": "Standard FiT", "readDatetime": "12/12/2026 09:30:00", "readValue": "0.5"},
        {"category": "Off Peak - Free", "readDatetime": "12/12/2026 11:00:00", "readValue": "1.0"},
        {"category": "Off Peak - Free", "readDatetime": "12/12/2026 12:00:00", "readValue": "1.0"},
        {"category": "Off Peak", "readDatetime": "12/12/2026 14:00:00", "readValue": "0.3"},
        {"category": "Peak", "readDatetime": "12/12/2026 17:00:00", "readValue": "0.4"},
        {"category": "Off Peak", "readDatetime": "12/12/2026 23:00:00", "readValue": "0.1"},
    ]

    schedule = build_tariff_schedule(readings)

    assert schedule["weekend"]["1"] == "off_peak_ev"
    assert schedule["weekend"]["9"] == "off_peak"
    assert schedule["weekend"]["10"] == "off_peak"
    assert schedule["weekend"]["11"] == "off_peak_free"
    assert schedule["weekend"]["17"] == "peak"
    # Weekday falls back to combined schedule when only weekend data is present
    assert schedule["weekday"]["17"] == "peak"


def test_resolve_current_tariff_converts_cents_to_aud_and_respects_gst() -> None:
    schedule = {
        "weekday": {str(h): "off_peak" for h in range(24)},
        "weekend": {str(h): "off_peak" for h in range(24)},
    }
    schedule["weekday"]["12"] = "off_peak_free"
    schedule["weekday"]["18"] = "peak"

    rates = [
        {
            "slug": "free_usage_step_1",
            "usage_desc": "Free Usage - Step 1",
            "unit_desc": "c/kWh",
            "unit_rate_ex_gst": 0.0,
            "unit_rate_inc_gst": None,
        },
        {
            "slug": "free_usage_step_2",
            "usage_desc": "Free Usage - Step 2",
            "unit_desc": "c/kWh",
            "unit_rate_ex_gst": 28.18,
            "unit_rate_inc_gst": 30.998,
        },
        {
            "slug": "peak_usage_step_1",
            "usage_desc": "Peak Usage - Step 1",
            "unit_desc": "c/kWh",
            "unit_rate_ex_gst": 38.18,
            "unit_rate_inc_gst": 41.998,
        },
    ]

    # Monday 12:30 -> Free Usage Step 1 (0.0 AUD/kWh)
    free_res = resolve_current_tariff(
        schedule, rates, datetime(2026, 12, 14, 12, 30), gst_inclusive=True
    )
    assert free_res is not None
    assert free_res["tariff_period"] == "Free Usage"
    assert free_res["rate_dollars_per_kwh"] == 0.0

    # Monday 18:15 -> Peak Step 1 (inc GST vs ex GST)
    peak_inc = resolve_current_tariff(
        schedule, rates, datetime(2026, 12, 14, 18, 15), gst_inclusive=True
    )
    assert peak_inc is not None
    assert peak_inc["tariff_period"] == "Peak"
    assert peak_inc["rate_dollars_per_kwh"] == 0.41998
    assert peak_inc["rate_cents_per_kwh"] == 41.998
    assert peak_inc["gst_included"] is True

    peak_ex = resolve_current_tariff(
        schedule, rates, datetime(2026, 12, 14, 18, 15), gst_inclusive=False
    )
    assert peak_ex is not None
    assert peak_ex["rate_dollars_per_kwh"] == 0.3818
    assert peak_ex["gst_included"] is False


def test_parse_covau_dmy_date_and_billing_transactions_normalisers() -> None:
    assert parse_covau_dmy_date("03/12/2026") == date(2026, 12, 3)
    assert parse_covau_dmy_date("22/12/2026") == date(2026, 12, 22)
    assert parse_covau_dmy_date("None") is None
    assert parse_covau_dmy_date(None) is None

    billing = normalize_billing(
        {
            "billCycle": "Actual Reads Only",
            "customerBalance": "125.5000",
            "invoiceDate": "03/12/2026",
            "invoiceDueDate": "22/12/2026",
            "invoiceAmount": "320.45",
            "lastReceiptAmount": "194.95",
            "lastReceiptDate": "04/12/2026",
            "paymentNumber": "9999999999",
        }
    )
    assert billing is not None
    assert billing["customerBalance"] == 125.5
    assert billing["invoiceAmount"] == 320.45
    assert billing["lastReceiptAmount"] == 194.95
    assert billing["invoiceDate"] == "2026-12-03"
    assert billing["invoiceDueDate"] == "2026-12-22"
    assert billing["lastReceiptDate"] == "2026-12-04"

    txs = normalize_transactions(
        [
            {
                "transId": "111",
                "transDesc": "REC111",
                "transType": "Receipt",
                "transDate": "04/12/2026",
                "amount": "-194.9500",
                "descr": "Receipt - BPAY",
            }
        ]
    )
    assert len(txs) == 1
    assert txs[0]["amount"] == -194.95
    assert txs[0]["transDate"] == "2026-12-04"
    assert txs[0]["descr"] == "Receipt - BPAY"

    redacted = redact_sensitive({"billing": billing, "transactions": txs})
    assert redacted["billing"]["paymentNumber"] == "**REDACTED**"
    assert redacted["transactions"][0]["transId"] == "**REDACTED**"
    assert redacted["transactions"][0]["transDesc"] == "**REDACTED**"


def test_extract_last_finalised_date_respects_cutoff() -> None:
    readings = [
        {"readDatetime": "12/11/2026 00:00:00", "category": "Peak", "readValue": "5.0"},
        {"readDatetime": "12/13/2026 00:00:00", "category": "Peak", "readValue": "4.0"},
        {"readDatetime": "12/14/2026 00:00:00", "category": "Peak", "readValue": "0.0"},
    ]
    assert extract_last_finalised_date(
        readings, cutoff_date=date(2026, 12, 14)
    ) == date(2026, 12, 13)


def test_merge_tariff_schedules_preserves_weekend_on_weekday_update() -> None:
    existing = {
        "weekday": {str(h): "off_peak" for h in range(24)},
        "weekend": {str(h): "off_peak_free" for h in range(24)},
    }
    # Monday-only readings should update Monday hour 17 without erasing weekend
    weekday_only = [
        {"category": "Peak", "readDatetime": "12/14/2026 17:00:00", "readValue": "1.0"}
    ]
    merged = merge_tariff_schedules(existing, weekday_only)
    assert merged["weekday"]["17"] == "peak"
    assert merged["weekend"]["17"] == "off_peak_free"


def test_refresh_session_marks_client_authenticated() -> None:
    session = _FakeSession(
        [
            _FakeResponse(
                status=200,
                json_data={
                    "success": True,
                    "rememberMe": True,
                    "accessTokenExpiresAt": 1797293578,
                    "refreshTokenExpiresAt": 1797358378,
                },
            )
        ]
    )
    client = CovauClient(session=session)
    assert client.is_authenticated is False

    result = asyncio.run(client.refresh_session())
    assert result is not None
    assert result["success"] is True
    assert client.is_authenticated is True


def test_parse_time_windows_and_membership() -> None:
    from custom_components.covau_ha.api import is_in_time_windows, parse_time_windows

    assert parse_time_windows("") == []
    assert parse_time_windows(None) == []
    assert parse_time_windows("18:00-21:00") == [(1080, 1260)]
    assert parse_time_windows("11-14") == [(660, 840)]
    assert parse_time_windows("07:00-09:00, 17:30-24:00") == [
        (420, 540),
        (1050, 1440),
    ]

    wrap = parse_time_windows("22:00-06:00")
    assert is_in_time_windows(datetime(2026, 12, 15, 23, 0), wrap) is True
    assert is_in_time_windows(datetime(2026, 12, 15, 5, 59), wrap) is True
    assert is_in_time_windows(datetime(2026, 12, 15, 6, 0), wrap) is False

    for bad in ("25:00-26:00", "18:00", "18:00-18:00", "abc", "18:60-21:00"):
        with pytest.raises(ValueError):
            parse_time_windows(bad)


def test_resolve_current_fit_price_flat_two_tier_and_three_tier() -> None:
    from custom_components.covau_ha.api import resolve_current_fit_price

    # 1. Flat FiT plan (no windows configured)
    flat_rates = [
        {
            "slug": "standard_feed_in",
            "usage_desc": "Standard Feed-in",
            "unit_desc": "c/kWh",
            "unit_rate_ex_gst": -6.0,
            "unit_rate_inc_gst": None,
        }
    ]
    flat = resolve_current_fit_price(flat_rates, datetime(2026, 12, 15, 13, 0))
    assert flat is not None
    assert flat["fit_period"] == "Flat FiT"
    assert flat["rate_dollars_per_kwh"] == 0.06
    assert flat["rate_cents_per_kwh"] == 6.0

    # 2. SolarMax-style ToU FiT + 3rd midday zero/low window
    tou_rates = [
        {
            "slug": "feed_in_off_peak_step_1",
            "usage_desc": "Feed-in Off Peak - Step 1",
            "unit_desc": "c/kWh",
            "unit_rate_ex_gst": -5.0,
            "unit_rate_inc_gst": None,
        },
        {
            "slug": "feed_in_peak_step_1",
            "usage_desc": "Feed-in Peak - Step 1",
            "unit_desc": "c/kWh",
            "unit_rate_ex_gst": -15.0,
            "unit_rate_inc_gst": None,
        },
        {
            "slug": "feed_in_peak_step_2",
            "usage_desc": "Feed-in Peak - Step 2",
            "unit_desc": "c/kWh",
            "unit_rate_ex_gst": -5.0,
            "unit_rate_inc_gst": None,
        },
    ]

    # Peak window 18:00-21:00 -> 0.15 AUD/kWh (Step 1 preferred over Step 2)
    peak = resolve_current_fit_price(
        tou_rates,
        datetime(2026, 12, 15, 18, 30),
        peak_window="18:00-21:00",
        low_window="11:00-14:00",
        low_rate_cents=0.0,
    )
    assert peak is not None
    assert peak["fit_period"] == "Feed-in Peak"
    assert peak["rate_dollars_per_kwh"] == 0.15

    # Low/Zero 3rd window 11:00-14:00 -> 0.0 AUD/kWh
    zero = resolve_current_fit_price(
        tou_rates,
        datetime(2026, 12, 15, 12, 0),
        peak_window="18:00-21:00",
        low_window="11:00-14:00",
        low_rate_cents=0.0,
    )
    assert zero is not None
    assert zero["fit_period"] == "Feed-in Zero"
    assert zero["rate_dollars_per_kwh"] == 0.0

    # Low 3rd window with non-zero low rate (e.g. 2.0 c/kWh)
    low = resolve_current_fit_price(
        tou_rates,
        datetime(2026, 12, 15, 12, 0),
        peak_window="18:00-21:00",
        low_window="11:00-14:00",
        low_rate_cents=2.0,
    )
    assert low is not None
    assert low["fit_period"] == "Feed-in Low"
    assert low["rate_dollars_per_kwh"] == 0.02

    # Off-peak outside both windows -> 0.05 AUD/kWh
    off_peak = resolve_current_fit_price(
        tou_rates,
        datetime(2026, 12, 15, 21, 0),
        peak_window="18:00-21:00",
        low_window="11:00-14:00",
        low_rate_cents=0.0,
    )
    assert off_peak is not None
    assert off_peak["fit_period"] == "Feed-in Off-Peak"
    assert off_peak["rate_dollars_per_kwh"] == 0.05

    # Non-solar service (no FiT rates) -> None
    assert resolve_current_fit_price([], datetime(2026, 12, 15, 12, 0)) is None


def test_client_blocks_redirects_and_sanitises_error_urls() -> None:
    session = _FakeSession([_FakeResponse(status=302)])
    client = CovauClient(session=session)  # type: ignore[arg-type]

    with pytest.raises(CovauApiError, match="Unexpected redirect"):
        asyncio.run(client.get_customer_accounts())
    assert session.calls[0]["allow_redirects"] is False

    err_session = _FakeSession(
        [
            aiohttp.ClientError(
                "GET https://www.myaccount.covau.com.au/wp-json/covau/v1/usage/daily?seqProductItemId=999999 failed"
            )
        ]
    )
    err_client = CovauClient(session=err_session)  # type: ignore[arg-type]
    with pytest.raises(CovauApiError) as exc_info:
        asyncio.run(err_client.get_usage_daily("999999"))
    assert "999999" not in str(exc_info.value)
    assert "**REDACTED**" in str(exc_info.value)


def test_authenticate_rejects_non_dict_and_logout_is_best_effort() -> None:
    session = _FakeSession(
        [
            _FakeResponse(status=200, json_data="unexpected-html"),
            _FakeResponse(status=200, json_data={"success": True}),
            _FakeResponse(status=404),
        ]
    )
    client = CovauClient(session=session)  # type: ignore[arg-type]

    with pytest.raises(CovauApiError, match="Unexpected login response"):
        asyncio.run(client.authenticate("SYNTH001", "secret", remember_me=False))
    assert client.is_authenticated is False
    assert session.calls[0]["json"]["rememberMe"] is False

    asyncio.run(client.authenticate("SYNTH001", "secret", remember_me=False))
    assert client.is_authenticated is True

    # Best-effort logout swallows 404 and clears is_authenticated
    asyncio.run(client.logout())
    assert client.is_authenticated is False
    assert session.calls[2]["url"].endswith("/wp-json/covau/v1/logout")
