"""Unit tests for CovaU HA sensors."""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock

from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant

from custom_components.covau_ha.const import CONF_GST_INCLUSIVE, DOMAIN
from custom_components.covau_ha.sensor import (
    CURRENCY_AUD,
    CovauBillingCycleDaySensor,
    CovauCostPerDaySensor,
    CovauCurrentCycleCostSensor,
    CovauCurrentTariffSensor,
    CovauCycleUsageTotalSensor,
    CovauDailyOffPeakEvUsageSensor,
    CovauDailyOffPeakFreeUsageSensor,
    CovauDailyPeakCostSensor,
    CovauDailyPeakUsageSensor,
    CovauTariffRateSensor,
    async_setup_entry,
)


def _make_coordinator_and_entry() -> tuple[MagicMock, ConfigEntry]:
    entry = ConfigEntry(entry_id="entry_1", title="CovaU (SYNTH001)")
    coordinator = MagicMock()
    coordinator.last_update_success = True
    coordinator.data = {
        "services": {
            "100001": {
                "account": {"id": "100001", "text": "POWER - 1 Test St"},
                "rate_details": {"siteDetails": {"tcoDesc": "Test Freedom Plan"}},
                "usage_summary": {
                    "unitsPerDay": 45.2,
                    "costPerDay": 3.5,
                    "currentCost": 14.0,
                    "projectedCost": 105.0,
                    "lastInvoiceAmount": 98.5,
                    "periodDays": 30.0,
                    "currentDays": 4.0,
                    "uomCode": "kWh",
                    "lastInvoiceDate": "01 Nov",
                    "nextInvoiceDate": "01 Dec",
                    "warningMessage": None,
                    "usageMessage": "All good",
                },
                "daily_usage_totals": {
                    "peak": 12.5,
                    "off_peak": 32.7,
                    "standard_fit": 5.0,
                    "peak_cost": 5.0,
                    "off_peak_cost": 4.5,
                    "standard_fit_credit": -0.25,
                    "supply_charge_cost": 4.75,
                },
            }
        }
    }
    return coordinator, entry


def test_sensor_device_info_per_service_hides_address_and_tco_blurb() -> None:
    coordinator, entry = _make_coordinator_and_entry()
    sensor = CovauCycleUsageTotalSensor(coordinator, entry, "100001")

    assert sensor._attr_unique_id == "entry_1_100001_cycle_usage_total"
    info = sensor.device_info
    assert info.identifiers == {(DOMAIN, "entry_1_100001")}
    assert info.manufacturer == "CovaU"
    assert info.name == "CovaU Power"
    assert info.model == "Electricity"
    assert "Test St" not in (info.name or "")


def test_sensor_device_info_numbers_multiple_same_type_services() -> None:
    coordinator, entry = _make_coordinator_and_entry()
    coordinator.data["services"]["100002"] = {
        "account": {"id": "100002", "text": "POWER - 2 Another St"},
    }
    first = CovauCycleUsageTotalSensor(coordinator, entry, "100001")
    second = CovauCycleUsageTotalSensor(coordinator, entry, "100002")

    assert first.device_info.name == "CovaU Power 1"
    assert second.device_info.name == "CovaU Power 2"


def test_sensor_classes_and_units() -> None:
    coordinator, entry = _make_coordinator_and_entry()

    cycle_usage = CovauCycleUsageTotalSensor(coordinator, entry, "100001")
    assert cycle_usage._attr_device_class == SensorDeviceClass.ENERGY
    assert cycle_usage._attr_state_class == SensorStateClass.TOTAL
    assert cycle_usage.native_unit_of_measurement == UnitOfEnergy.KILO_WATT_HOUR
    assert cycle_usage.native_value == 45.2

    cost_per_day = CovauCostPerDaySensor(coordinator, entry, "100001")
    assert cost_per_day._attr_device_class == SensorDeviceClass.MONETARY
    assert getattr(cost_per_day, "_attr_state_class", None) is None
    assert cost_per_day._attr_native_unit_of_measurement == CURRENCY_AUD

    cycle_cost = CovauCurrentCycleCostSensor(coordinator, entry, "100001")
    assert cycle_cost._attr_device_class == SensorDeviceClass.MONETARY
    assert cycle_cost._attr_state_class == SensorStateClass.TOTAL
    assert cycle_cost._attr_native_unit_of_measurement == CURRENCY_AUD

    billing_day = CovauBillingCycleDaySensor(coordinator, entry, "100001")
    assert billing_day._attr_state_class == SensorStateClass.MEASUREMENT
    assert billing_day.native_value == 4

    peak_usage = CovauDailyPeakUsageSensor(coordinator, entry, "100001")
    assert peak_usage._attr_device_class == SensorDeviceClass.ENERGY
    assert peak_usage._attr_state_class == SensorStateClass.TOTAL
    assert peak_usage.native_value == 12.5

    peak_cost = CovauDailyPeakCostSensor(coordinator, entry, "100001")
    assert peak_cost._attr_device_class == SensorDeviceClass.MONETARY
    assert peak_cost._attr_state_class == SensorStateClass.TOTAL
    assert peak_cost.native_value == 5.0


def test_setup_entry_adds_tariff_and_multitier_sensors() -> None:
    coordinator, entry = _make_coordinator_and_entry()
    entry.runtime_data = coordinator
    service = coordinator.data["services"]["100001"]
    service["usage_period"] = {
        "start_date": "2026-12-03",
        "end_date": "2026-12-14",
    }
    service["daily_usage_totals"].update(
        {
            "off_peak_ev": 18.5,
            "off_peak_free": 42.0,
            "off_peak_ev_cost": None,
            "off_peak_free_cost": None,
            "peak_cost": None,
        }
    )
    service["rates"] = [
        {
            "slug": "daily_supply_charge",
            "usage_desc": "Daily Supply Charge",
            "unit_desc": "c/Day",
            "unit_rate_ex_gst": 120.0,
            "unit_rate_inc_gst": 132.0,
            "effective_rate": 132.0,
            "gst_included": True,
            "start_date": "01/08/2026",
            "end_date": None,
        },
        {
            "slug": "ev_off_peak_usage_step_1",
            "usage_desc": "EV Off Peak Usage - Step 1",
            "unit_desc": "c/kWh",
            "unit_rate_ex_gst": 14.0,
            "unit_rate_inc_gst": 15.4,
            "effective_rate": 15.4,
            "gst_included": True,
            "start_date": "01/08/2026",
            "end_date": None,
        },
        {
            "slug": "feed_in_peak_step_1",
            "usage_desc": "Feed-in Peak - Step 1",
            "unit_desc": "c/kWh",
            "unit_rate_ex_gst": -10.0,
            "unit_rate_inc_gst": None,
            "effective_rate": -10.0,
            "gst_included": False,
            "start_date": "01/08/2026",
            "end_date": None,
        },
    ]

    added = []
    asyncio.run(async_setup_entry(HomeAssistant(), entry, added.extend))

    # 3 always-registered account billing sensors (unavailable until billing loads)
    # + 9 always-on base + 3 populated base costs (peak_cost is None so skipped)
    # + 2 multi-tier usage (EV + Free; costs skipped when None)
    # + 3 tariff rates + 1 current electricity price + 1 current FiT price
    assert len(added) == 22
    assert not any(isinstance(e, CovauDailyPeakCostSensor) for e in added)
    assert any(isinstance(e, CovauCurrentTariffSensor) for e in added)

    ev_sensor = next(
        e for e in added if isinstance(e, CovauDailyOffPeakEvUsageSensor)
    )
    assert ev_sensor.native_value == 18.5
    assert ev_sensor.extra_state_attributes == {
        "period_start_date": "2026-12-03",
        "period_end_date": "2026-12-14",
        "last_finalised_date": None,
    }

    free_sensor = next(
        e for e in added if isinstance(e, CovauDailyOffPeakFreeUsageSensor)
    )
    assert free_sensor.native_value == 42.0

    tariff_sensors = [e for e in added if isinstance(e, CovauTariffRateSensor)]
    assert len(tariff_sensors) == 3
    by_slug = {s._rate_slug: s for s in tariff_sensors}
    assert by_slug["daily_supply_charge"].native_value == 132.0
    assert by_slug["daily_supply_charge"].native_unit_of_measurement == "c/Day"
    assert by_slug["daily_supply_charge"]._attr_name == "Tariff Daily Supply Charge"
    assert by_slug["feed_in_peak_step_1"].native_value == -10.0
    assert by_slug["feed_in_peak_step_1"].native_unit_of_measurement == "c/kWh"
    assert by_slug["feed_in_peak_step_1"].extra_state_attributes["gst_included"] is False


def test_tariff_rate_sensor_respects_gst_exclusive_option() -> None:
    coordinator, entry = _make_coordinator_and_entry()
    entry.options = {CONF_GST_INCLUSIVE: False}
    coordinator.data["services"]["100001"]["rates"] = [
        {
            "slug": "peak_usage_step_1",
            "usage_desc": "Peak Usage - Step 1",
            "unit_desc": "c/kWh",
            "unit_rate_ex_gst": 38.18,
            "unit_rate_inc_gst": 41.998,
            "effective_rate": 41.998,
            "gst_included": True,
            "start_date": "01/08/2026",
            "end_date": None,
        }
    ]

    sensor = CovauTariffRateSensor(
        coordinator,
        entry,
        "100001",
        "peak_usage_step_1",
        "Peak Usage - Step 1",
        "c/kWh",
    )

    assert sensor.native_value == 38.18
    assert sensor.extra_state_attributes["gst_included"] is False
    assert sensor.extra_state_attributes["unit_rate_inc_gst"] == 41.998


def test_current_tariff_sensor_reports_aud_per_kwh_for_active_hour() -> None:
    coordinator, entry = _make_coordinator_and_entry()
    # conftest.py sets dt_util.now() to 2026-12-14 12:00 UTC (Monday, hour 12)
    coordinator.data["services"]["100001"]["tariff_schedule"] = {
        "weekday": {str(h): ("off_peak_free" if h == 12 else "peak") for h in range(24)},
        "weekend": {str(h): "off_peak" for h in range(24)},
    }
    coordinator.data["services"]["100001"]["rates"] = [
        {
            "slug": "free_usage_step_1",
            "usage_desc": "Free Usage - Step 1",
            "unit_desc": "c/kWh",
            "unit_rate_ex_gst": 0.0,
            "unit_rate_inc_gst": None,
        },
        {
            "slug": "peak_usage_step_1",
            "usage_desc": "Peak Usage - Step 1",
            "unit_desc": "c/kWh",
            "unit_rate_ex_gst": 38.18,
            "unit_rate_inc_gst": 41.998,
        },
    ]

    sensor = CovauCurrentTariffSensor(coordinator, entry, "100001")
    assert sensor._attr_native_unit_of_measurement == "AUD/kWh"
    assert sensor.native_value == 0.0
    assert sensor.extra_state_attributes["tariff_period"] == "Free Usage"
    assert sensor.extra_state_attributes["active_hour"] == 12


def test_account_billing_sensors_created_and_populated() -> None:
    from datetime import date

    from custom_components.covau_ha.sensor import (
        CovauAccountBalanceSensor,
        CovauInvoiceDueDateSensor,
        CovauLastPaymentAmountSensor,
    )

    coordinator, entry = _make_coordinator_and_entry()
    entry.runtime_data = coordinator
    coordinator.data["billing"] = {
        "billCycle": "Actual Reads Only",
        "customerBalance": 42.5,
        "invoiceDate": "2026-12-03",
        "invoiceDueDate": "2026-12-22",
        "invoiceAmount": 210.0,
        "lastReceiptAmount": 167.5,
        "lastReceiptDate": "2026-12-04",
    }
    coordinator.data["transactions"] = [
        {
            "transType": "Receipt",
            "transDate": "2026-12-04",
            "amount": -167.5,
            "descr": "Receipt - BPAY",
        },
        {
            "transType": "Invoice",
            "transDate": "2026-12-03",
            "amount": 210.0,
            "descr": "Invoice - 202612/0001",
        },
    ]

    added = []
    asyncio.run(async_setup_entry(HomeAssistant(), entry, added.extend))

    balance = next(e for e in added if isinstance(e, CovauAccountBalanceSensor))
    due_date = next(e for e in added if isinstance(e, CovauInvoiceDueDateSensor))
    last_payment = next(
        e for e in added if isinstance(e, CovauLastPaymentAmountSensor)
    )

    assert balance.device_info.name == "CovaU Account"
    assert balance.device_info.model == "Account"
    assert balance.native_value == 42.5
    assert balance._attr_device_class == SensorDeviceClass.MONETARY
    assert len(balance.extra_state_attributes["recent_transactions"]) == 2

    assert due_date.native_value == date(2026, 12, 22)
    assert due_date._attr_device_class == SensorDeviceClass.DATE
    assert due_date.extra_state_attributes["invoice_amount"] == 210.0

    assert last_payment.native_value == 167.5
    assert last_payment.extra_state_attributes["last_payment_date"] == "2026-12-04"
    assert (
        last_payment.extra_state_attributes["last_payment_description"]
        == "Receipt - BPAY"
    )


def test_current_fit_price_sensor_and_gating(monkeypatch) -> None:
    from datetime import datetime

    from homeassistant.util import dt as dt_util

    from custom_components.covau_ha.const import (
        CONF_FIT_LOW_RATE,
        CONF_FIT_LOW_WINDOW,
        CONF_FIT_PEAK_WINDOW,
    )
    from custom_components.covau_ha.sensor import CovauCurrentFitPriceSensor

    coordinator, entry = _make_coordinator_and_entry()
    entry.runtime_data = coordinator

    # Without FiT rates, CovauCurrentFitPriceSensor is not created.
    added_no_fit = []
    asyncio.run(async_setup_entry(HomeAssistant(), entry, added_no_fit.extend))
    assert not any(isinstance(e, CovauCurrentFitPriceSensor) for e in added_no_fit)

    # Add SolarMax-style FiT rates and configure Peak + Low/Zero windows.
    coordinator.data["services"]["100001"]["rates"] = [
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
    ]
    entry.options = {
        CONF_FIT_PEAK_WINDOW: "18:00-21:00",
        CONF_FIT_LOW_WINDOW: "11:00-14:00",
        CONF_FIT_LOW_RATE: 0.0,
    }

    added_with_fit = []
    asyncio.run(async_setup_entry(HomeAssistant(), entry, added_with_fit.extend))
    fit_sensor = next(
        e for e in added_with_fit if isinstance(e, CovauCurrentFitPriceSensor)
    )
    assert fit_sensor._attr_native_unit_of_measurement == "AUD/kWh"
    assert fit_sensor._transition_minutes() == [0]

    monkeypatch.setattr(dt_util, "now", lambda: datetime(2026, 12, 15, 19, 0))
    assert fit_sensor.native_value == 0.15
    assert fit_sensor.extra_state_attributes["fit_period"] == "Feed-in Peak"

    monkeypatch.setattr(dt_util, "now", lambda: datetime(2026, 12, 15, 12, 0))
    assert fit_sensor.native_value == 0.0
    assert fit_sensor.extra_state_attributes["fit_period"] == "Feed-in Zero"

    monkeypatch.setattr(dt_util, "now", lambda: datetime(2026, 12, 15, 15, 0))
    assert fit_sensor.native_value == 0.05
    assert fit_sensor.extra_state_attributes["fit_period"] == "Feed-in Off-Peak"
