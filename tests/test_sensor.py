"""Unit tests for CovaU HA sensors."""

from __future__ import annotations

from unittest.mock import MagicMock

from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy

from custom_components.covau_ha.const import DOMAIN
from custom_components.covau_ha.sensor import (
    CURRENCY_AUD,
    CovauBillingCycleDaySensor,
    CovauCostPerDaySensor,
    CovauCurrentCycleCostSensor,
    CovauCycleUsageTotalSensor,
    CovauDailyPeakCostSensor,
    CovauDailyPeakUsageSensor,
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
