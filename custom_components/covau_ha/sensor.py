"""Sensor platform for CovaU HA."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import CovauConfigEntry
from .const import DOMAIN
from .coordinator import CovauCoordinator

CURRENCY_AUD = "AUD"

_SERVICE_TYPE_MAP: dict[str, tuple[str, str]] = {
    "power": ("Power", "Electricity"),
    "electricity": ("Power", "Electricity"),
    "elec": ("Power", "Electricity"),
    "gas": ("Gas", "Gas"),
    "water": ("Water", "Water"),
}


def _service_display_info(account: dict[str, Any]) -> tuple[str, str]:
    """Return a clean (label, model) tuple derived from account type without PII."""
    raw_text = str(account.get("text") or "").strip()
    prefix = raw_text.split("-", 1)[0].strip().lower() if raw_text else ""
    return _SERVICE_TYPE_MAP.get(prefix, ("Energy Service", "Energy Service"))


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CovauConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up CovaU sensors from a config entry."""
    coordinator = entry.runtime_data

    entities: list[SensorEntity] = []

    services = (coordinator.data or {}).get("services", {})
    for seq_product_item_id in services:
        entities.extend(
            [
                CovauCycleUsageTotalSensor(coordinator, entry, seq_product_item_id),
                CovauCostPerDaySensor(coordinator, entry, seq_product_item_id),
                CovauCurrentCycleCostSensor(coordinator, entry, seq_product_item_id),
                CovauProjectedCycleCostSensor(coordinator, entry, seq_product_item_id),
                CovauLastInvoiceAmountSensor(coordinator, entry, seq_product_item_id),
                CovauBillingCycleDaySensor(coordinator, entry, seq_product_item_id),
                CovauDailyPeakUsageSensor(coordinator, entry, seq_product_item_id),
                CovauDailyOffPeakUsageSensor(coordinator, entry, seq_product_item_id),
                CovauDailyStandardFitSensor(coordinator, entry, seq_product_item_id),
                CovauDailyPeakCostSensor(coordinator, entry, seq_product_item_id),
                CovauDailyOffPeakCostSensor(coordinator, entry, seq_product_item_id),
                CovauDailyStandardFitCreditSensor(
                    coordinator, entry, seq_product_item_id
                ),
                CovauDailySupplyChargeCostSensor(
                    coordinator, entry, seq_product_item_id
                ),
            ]
        )

    async_add_entities(entities)


class CovauSensorBase(CoordinatorEntity[CovauCoordinator], SensorEntity):
    """Common base for CovaU sensors."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: CovauCoordinator, entry: CovauConfigEntry
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry


class CovauServiceSensorBase(CovauSensorBase):
    """Base for sensors scoped to a single service/site (seqProductItemId)."""

    def __init__(
        self,
        coordinator: CovauCoordinator,
        entry: CovauConfigEntry,
        seq_product_item_id: str,
    ) -> None:
        super().__init__(coordinator, entry)
        self._seq_product_item_id = seq_product_item_id
        # Preserve existing unique_id format so upgrades do not orphan entities.
        self._attr_unique_id = (
            f"{entry.entry_id}_{seq_product_item_id}_{self._key}"
        )

    @property
    def _key(self) -> str:
        raise NotImplementedError

    @property
    def _service(self) -> dict[str, Any]:
        return (self.coordinator.data or {}).get("services", {}).get(
            self._seq_product_item_id, {}
        )

    @property
    def _usage_summary(self) -> dict[str, Any]:
        return self._service.get("usage_summary") or {}

    @property
    def _daily_totals(self) -> dict[str, Any]:
        return self._service.get("daily_usage_totals") or {}

    @property
    def device_info(self) -> DeviceInfo:
        """Return a dedicated Home Assistant device per CovaU service."""
        account = self._service.get("account") or {}
        label, model = _service_display_info(account)

        services = (self.coordinator.data or {}).get("services") or {}
        same_type_ids = [
            service_id
            for service_id, svc in services.items()
            if _service_display_info((svc or {}).get("account") or {})[0] == label
        ]
        if len(same_type_ids) > 1 and self._seq_product_item_id in same_type_ids:
            index = same_type_ids.index(self._seq_product_item_id) + 1
            device_name = f"CovaU {label} {index}"
        else:
            device_name = f"CovaU {label}"

        return DeviceInfo(
            identifiers={
                (DOMAIN, f"{self._entry.entry_id}_{self._seq_product_item_id}")
            },
            name=device_name,
            manufacturer="CovaU",
            model=model,
        )

    @property
    def available(self) -> bool:
        return super().available and bool(self._service)


class CovauCycleUsageTotalSensor(CovauServiceSensorBase):
    """Total usage consumed so far in the current billing cycle."""

    _attr_translation_key = "cycle_usage_total"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2
    _key = "cycle_usage_total"

    @property
    def native_value(self) -> float | None:
        return self._usage_summary.get("unitsPerDay")

    @property
    def native_unit_of_measurement(self) -> str | None:
        uom = self._usage_summary.get("uomCode")
        if not uom or str(uom).lower() == "kwh":
            return UnitOfEnergy.KILO_WATT_HOUR
        return str(uom)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "billing_cycle_day_counter": self._usage_summary.get("currentDays"),
        }


class CovauCostPerDaySensor(CovauServiceSensorBase):
    """Average daily cost for the current billing cycle."""

    _attr_translation_key = "cost_per_day"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_native_unit_of_measurement = CURRENCY_AUD
    _attr_suggested_display_precision = 2
    _key = "cost_per_day"

    @property
    def native_value(self) -> float | None:
        return self._usage_summary.get("costPerDay")


class CovauCurrentCycleCostSensor(CovauServiceSensorBase):
    """Cost accrued so far in the current billing cycle."""

    _attr_translation_key = "current_cycle_cost"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_native_unit_of_measurement = CURRENCY_AUD
    _attr_suggested_display_precision = 2
    _key = "current_cycle_cost"

    @property
    def native_value(self) -> float | None:
        return self._usage_summary.get("currentCost")


class CovauProjectedCycleCostSensor(CovauServiceSensorBase):
    """Projected cost for the full current billing cycle."""

    _attr_translation_key = "projected_cycle_cost"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_native_unit_of_measurement = CURRENCY_AUD
    _attr_suggested_display_precision = 2
    _key = "projected_cycle_cost"

    @property
    def native_value(self) -> float | None:
        return self._usage_summary.get("projectedCost")


class CovauLastInvoiceAmountSensor(CovauServiceSensorBase):
    """Amount of the most recent invoice."""

    _attr_translation_key = "last_invoice_amount"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_native_unit_of_measurement = CURRENCY_AUD
    _attr_suggested_display_precision = 2
    _key = "last_invoice_amount"

    @property
    def native_value(self) -> float | None:
        return self._usage_summary.get("lastInvoiceAmount")


class CovauBillingCycleDaySensor(CovauServiceSensorBase):
    """Day number within the current billing cycle (e.g. 12 of 30)."""

    _attr_translation_key = "todays_billing_day"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _key = "billing_cycle_day"

    @property
    def native_value(self) -> int | None:
        value = self._usage_summary.get("currentDays")
        if value is None:
            return None
        try:
            return int(round(float(value)))
        except (TypeError, ValueError):
            return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "period_days": self._usage_summary.get("periodDays"),
            "last_invoice_date": self._usage_summary.get("lastInvoiceDate"),
            "next_invoice_date": self._usage_summary.get("nextInvoiceDate"),
            "warning_message": self._usage_summary.get("warningMessage"),
            "usage_message": self._usage_summary.get("usageMessage"),
        }


class CovauDailyPeakUsageSensor(CovauServiceSensorBase):
    """Total peak usage over the current billing period."""

    _attr_translation_key = "period_peak_usage"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 2
    _key = "period_peak_usage"

    @property
    def native_value(self) -> float | None:
        return self._daily_totals.get("peak")


class CovauDailyOffPeakUsageSensor(CovauServiceSensorBase):
    """Total off-peak usage over the current billing period."""

    _attr_translation_key = "period_off_peak_usage"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 2
    _key = "period_off_peak_usage"

    @property
    def native_value(self) -> float | None:
        return self._daily_totals.get("off_peak")


class CovauDailyStandardFitSensor(CovauServiceSensorBase):
    """Total standard feed-in (solar export) over the current billing period."""

    _attr_translation_key = "period_standard_fit"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 2
    _key = "period_standard_fit"

    @property
    def native_value(self) -> float | None:
        return self._daily_totals.get("standard_fit")


class CovauDailyPeakCostSensor(CovauServiceSensorBase):
    """Total peak cost over the current billing period, from netAmount."""

    _attr_translation_key = "period_peak_cost"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_native_unit_of_measurement = CURRENCY_AUD
    _attr_suggested_display_precision = 2
    _key = "period_peak_cost"

    @property
    def native_value(self) -> float | None:
        return self._daily_totals.get("peak_cost")


class CovauDailyOffPeakCostSensor(CovauServiceSensorBase):
    """Total off-peak cost over the current billing period, from netAmount."""

    _attr_translation_key = "period_off_peak_cost"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_native_unit_of_measurement = CURRENCY_AUD
    _attr_suggested_display_precision = 2
    _key = "period_off_peak_cost"

    @property
    def native_value(self) -> float | None:
        return self._daily_totals.get("off_peak_cost")


class CovauDailyStandardFitCreditSensor(CovauServiceSensorBase):
    """Total solar export credit over the current billing period.

    Naturally negative-or-zero, since a feed-in credit reduces the bill.
    """

    _attr_translation_key = "period_standard_fit_credit"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_native_unit_of_measurement = CURRENCY_AUD
    _attr_suggested_display_precision = 2
    _key = "period_standard_fit_credit"

    @property
    def native_value(self) -> float | None:
        return self._daily_totals.get("standard_fit_credit")


class CovauDailySupplyChargeCostSensor(CovauServiceSensorBase):
    """Total supply charge cost over the current billing period."""

    _attr_translation_key = "period_supply_charge_cost"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_native_unit_of_measurement = CURRENCY_AUD
    _attr_suggested_display_precision = 2
    _key = "period_supply_charge_cost"

    @property
    def native_value(self) -> float | None:
        return self._daily_totals.get("supply_charge_cost")
