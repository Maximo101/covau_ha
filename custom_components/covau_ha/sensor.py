"""Sensor platform for CovaU HA."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import CovauConfigEntry
from .api import (
    build_service_device_name,
    is_consumption_energy_rate,
    is_fit_energy_rate,
    parse_time_windows,
    resolve_current_fit_price,
    resolve_current_tariff,
    service_display_info,
)
from .const import (
    CONF_FIT_LOW_RATE,
    CONF_FIT_LOW_WINDOW,
    CONF_FIT_PEAK_WINDOW,
    CONF_GST_INCLUSIVE,
    DEFAULT_FIT_LOW_RATE,
    DEFAULT_FIT_LOW_WINDOW,
    DEFAULT_FIT_PEAK_WINDOW,
    DEFAULT_GST_INCLUSIVE,
    DOMAIN,
)
from .coordinator import CovauCoordinator

CURRENCY_AUD = "AUD"


def _service_has_ev_tier(service: dict[str, Any]) -> bool:
    """Return True if the service has EV off-peak usage or an EV tariff tier."""
    totals = service.get("daily_usage_totals") or {}
    if (totals.get("off_peak_ev") or 0) > 0:
        return True
    for rate in service.get("rates") or []:
        slug = str(rate.get("slug") or "")
        if "ev_off_peak" in slug or "off_peak_ev" in slug:
            return True
    return False


def _service_has_free_tier(service: dict[str, Any]) -> bool:
    """Return True if the service has free off-peak usage or a free tariff tier."""
    totals = service.get("daily_usage_totals") or {}
    if (totals.get("off_peak_free") or 0) > 0:
        return True
    for rate in service.get("rates") or []:
        slug = str(rate.get("slug") or "")
        if "free_usage" in slug or "off_peak_free" in slug:
            return True
    return False


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CovauConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up CovaU sensors from a config entry."""
    coordinator = entry.runtime_data

    entities: list[SensorEntity] = []

    data = coordinator.data or {}
    if isinstance(data.get("billing"), dict):
        entities.extend(
            [
                CovauAccountBalanceSensor(coordinator, entry),
                CovauInvoiceDueDateSensor(coordinator, entry),
                CovauLastPaymentAmountSensor(coordinator, entry),
            ]
        )

    services = data.get("services", {})
    for seq_product_item_id, service in services.items():
        service_data = service if isinstance(service, dict) else {}
        totals = service_data.get("daily_usage_totals") or {}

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
            ]
        )

        if totals.get("peak_cost") is not None:
            entities.append(
                CovauDailyPeakCostSensor(coordinator, entry, seq_product_item_id)
            )
        if totals.get("off_peak_cost") is not None:
            entities.append(
                CovauDailyOffPeakCostSensor(coordinator, entry, seq_product_item_id)
            )
        if totals.get("standard_fit_credit") is not None:
            entities.append(
                CovauDailyStandardFitCreditSensor(
                    coordinator, entry, seq_product_item_id
                )
            )
        if totals.get("supply_charge_cost") is not None:
            entities.append(
                CovauDailySupplyChargeCostSensor(
                    coordinator, entry, seq_product_item_id
                )
            )

        if _service_has_ev_tier(service_data):
            entities.append(
                CovauDailyOffPeakEvUsageSensor(
                    coordinator, entry, seq_product_item_id
                )
            )
            if totals.get("off_peak_ev_cost") is not None:
                entities.append(
                    CovauDailyOffPeakEvCostSensor(
                        coordinator, entry, seq_product_item_id
                    )
                )

        if _service_has_free_tier(service_data):
            entities.append(
                CovauDailyOffPeakFreeUsageSensor(
                    coordinator, entry, seq_product_item_id
                )
            )
            if totals.get("off_peak_free_cost") is not None:
                entities.append(
                    CovauDailyOffPeakFreeCostSensor(
                        coordinator, entry, seq_product_item_id
                    )
                )

        has_energy_rates = False
        has_fit_rates = False
        for rate in service_data.get("rates") or []:
            slug = str(rate.get("slug") or "")
            usage_desc = str(rate.get("usage_desc") or "")
            unit_desc = str(rate.get("unit_desc") or "")
            if is_consumption_energy_rate(rate):
                has_energy_rates = True
            if is_fit_energy_rate(rate):
                has_fit_rates = True
            if slug and usage_desc:
                entities.append(
                    CovauTariffRateSensor(
                        coordinator,
                        entry,
                        seq_product_item_id,
                        slug,
                        usage_desc,
                        unit_desc,
                    )
                )

        if has_energy_rates:
            entities.append(
                CovauCurrentTariffSensor(coordinator, entry, seq_product_item_id)
            )
        if has_fit_rates:
            entities.append(
                CovauCurrentFitPriceSensor(coordinator, entry, seq_product_item_id)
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
    def _usage_period(self) -> dict[str, Any]:
        return self._service.get("usage_period") or {}

    @property
    def _rates(self) -> list[dict[str, Any]]:
        rates = self._service.get("rates")
        return rates if isinstance(rates, list) else []

    @property
    def device_info(self) -> DeviceInfo:
        """Return a dedicated Home Assistant device per CovaU service."""
        account = self._service.get("account") or {}
        _, model = service_display_info(account)

        services = (self.coordinator.data or {}).get("services") or {}
        accounts = [
            (svc or {}).get("account") or {}
            for svc in services.values()
            if isinstance(svc, dict)
        ]
        device_name = build_service_device_name(
            account, accounts, self._seq_product_item_id
        )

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
            "last_finalised_date": self._usage_period.get("last_finalised_date"),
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
            "period_start_date": self._usage_period.get("start_date"),
            "period_end_date": self._usage_period.get("end_date"),
            "last_finalised_date": self._usage_period.get("last_finalised_date"),
            "warning_message": self._usage_summary.get("warningMessage"),
            "usage_message": self._usage_summary.get("usageMessage"),
        }


class CovauPeriodSensorBase(CovauServiceSensorBase):
    """Base for sensors aggregated over the current billing period."""

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        if not self._usage_period:
            return {}
        return {
            "period_start_date": self._usage_period.get("start_date"),
            "period_end_date": self._usage_period.get("end_date"),
            "last_finalised_date": self._usage_period.get("last_finalised_date"),
        }


class CovauDailyPeakUsageSensor(CovauPeriodSensorBase):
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


class CovauDailyOffPeakUsageSensor(CovauPeriodSensorBase):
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


class CovauDailyOffPeakEvUsageSensor(CovauPeriodSensorBase):
    """Total EV off-peak usage over the current billing period."""

    _attr_translation_key = "period_off_peak_ev_usage"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 2
    _key = "period_off_peak_ev_usage"

    @property
    def native_value(self) -> float | None:
        return self._daily_totals.get("off_peak_ev")


class CovauDailyOffPeakFreeUsageSensor(CovauPeriodSensorBase):
    """Total free off-peak usage over the current billing period."""

    _attr_translation_key = "period_off_peak_free_usage"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 2
    _key = "period_off_peak_free_usage"

    @property
    def native_value(self) -> float | None:
        return self._daily_totals.get("off_peak_free")


class CovauDailyStandardFitSensor(CovauPeriodSensorBase):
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


class CovauDailyPeakCostSensor(CovauPeriodSensorBase):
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


class CovauDailyOffPeakCostSensor(CovauPeriodSensorBase):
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


class CovauDailyOffPeakEvCostSensor(CovauPeriodSensorBase):
    """Total EV off-peak cost over the current billing period, from netAmount."""

    _attr_translation_key = "period_off_peak_ev_cost"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_native_unit_of_measurement = CURRENCY_AUD
    _attr_suggested_display_precision = 2
    _key = "period_off_peak_ev_cost"

    @property
    def native_value(self) -> float | None:
        return self._daily_totals.get("off_peak_ev_cost")


class CovauDailyOffPeakFreeCostSensor(CovauPeriodSensorBase):
    """Total free off-peak cost over the current billing period, from netAmount."""

    _attr_translation_key = "period_off_peak_free_cost"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_native_unit_of_measurement = CURRENCY_AUD
    _attr_suggested_display_precision = 2
    _key = "period_off_peak_free_cost"

    @property
    def native_value(self) -> float | None:
        return self._daily_totals.get("off_peak_free_cost")


class CovauDailyStandardFitCreditSensor(CovauPeriodSensorBase):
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


class CovauDailySupplyChargeCostSensor(CovauPeriodSensorBase):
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


class CovauTariffRateSensor(CovauServiceSensorBase):
    """Dynamic tariff rate sensor sourced from utility/rate-details."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 3

    def __init__(
        self,
        coordinator: CovauCoordinator,
        entry: CovauConfigEntry,
        seq_product_item_id: str,
        rate_slug: str,
        usage_desc: str,
        unit_desc: str,
    ) -> None:
        self._rate_slug = rate_slug
        self._default_unit_desc = unit_desc
        self._attr_name = f"Tariff {usage_desc}"
        super().__init__(coordinator, entry, seq_product_item_id)

    @property
    def _key(self) -> str:
        return f"rate_{self._rate_slug}"

    @property
    def _rate(self) -> dict[str, Any] | None:
        for rate in self._rates:
            if rate.get("slug") == self._rate_slug:
                return rate
        return None

    @property
    def available(self) -> bool:
        return super().available and self._rate is not None

    @property
    def _prefer_gst_inclusive(self) -> bool:
        return bool(
            self._entry.options.get(CONF_GST_INCLUSIVE, DEFAULT_GST_INCLUSIVE)
        )

    @property
    def native_value(self) -> float | None:
        rate = self._rate
        if rate is None:
            return None
        if self._prefer_gst_inclusive:
            inc = rate.get("unit_rate_inc_gst")
            return inc if inc is not None else rate.get("unit_rate_ex_gst")
        ex = rate.get("unit_rate_ex_gst")
        return ex if ex is not None else rate.get("unit_rate_inc_gst")

    @property
    def native_unit_of_measurement(self) -> str | None:
        rate = self._rate
        unit = (rate or {}).get("unit_desc") or self._default_unit_desc
        return str(unit) if unit else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        rate = self._rate
        if rate is None:
            return {}
        if self._prefer_gst_inclusive:
            gst_included = rate.get("unit_rate_inc_gst") is not None
        else:
            gst_included = (
                rate.get("unit_rate_ex_gst") is None
                and rate.get("unit_rate_inc_gst") is not None
            )
        return {
            "usage_desc": rate.get("usage_desc"),
            "unit_desc": rate.get("unit_desc"),
            "unit_rate_ex_gst": rate.get("unit_rate_ex_gst"),
            "unit_rate_inc_gst": rate.get("unit_rate_inc_gst"),
            "gst_included": gst_included,
            "start_date": rate.get("start_date"),
            "end_date": rate.get("end_date"),
        }


class CovauCurrentTariffSensor(CovauServiceSensorBase):
    """Dynamic current electricity tariff rate in AUD/kWh based on time of day."""

    _attr_translation_key = "current_tariff"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = f"{CURRENCY_AUD}/{UnitOfEnergy.KILO_WATT_HOUR}"
    _attr_suggested_display_precision = 4
    _attr_icon = "mdi:currency-usd"
    _key = "current_tariff"

    async def async_added_to_hass(self) -> None:
        """Register an hourly clock listener so tariff transitions happen on the hour."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_track_time_change(
                self.hass,
                self._handle_hour_change,
                minute=0,
                second=1,
            )
        )

    @callback
    def _handle_hour_change(self, _now: datetime) -> None:
        """Refresh entity state at the start of each local hour."""
        self.async_write_ha_state()

    @property
    def _resolved(self) -> dict[str, Any] | None:
        gst_inclusive = bool(
            self._entry.options.get(CONF_GST_INCLUSIVE, DEFAULT_GST_INCLUSIVE)
        )
        schedule = self._service.get("tariff_schedule")
        return resolve_current_tariff(
            schedule,
            self._rates,
            dt_util.now(),
            gst_inclusive=gst_inclusive,
        )

    @property
    def native_value(self) -> float | None:
        resolved = self._resolved
        if resolved is None:
            return None
        return resolved.get("rate_dollars_per_kwh")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        resolved = self._resolved
        if resolved is None:
            return {}
        return {
            "tariff_period": resolved.get("tariff_period"),
            "usage_desc": resolved.get("usage_desc"),
            "rate_cents_per_kwh": resolved.get("rate_cents_per_kwh"),
            "rate_dollars_per_kwh": resolved.get("rate_dollars_per_kwh"),
            "gst_included": resolved.get("gst_included"),
            "schedule_day_type": resolved.get("schedule_day_type"),
            "active_hour": resolved.get("active_hour"),
        }


class CovauCurrentFitPriceSensor(CovauServiceSensorBase):
    """Dynamic current solar Feed-in Tariff (FiT) price in positive AUD/kWh."""

    _attr_translation_key = "current_fit_price"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = f"{CURRENCY_AUD}/{UnitOfEnergy.KILO_WATT_HOUR}"
    _attr_suggested_display_precision = 4
    _attr_icon = "mdi:solar-power"
    _key = "current_fit_price"

    def _transition_minutes(self) -> list[int]:
        """Return sorted minute marks (always including 0) for configured FiT windows."""
        minutes = {0}
        for opt_key in (CONF_FIT_PEAK_WINDOW, CONF_FIT_LOW_WINDOW):
            raw = self._entry.options.get(opt_key)
            if not raw:
                continue
            try:
                for start_min, end_min in parse_time_windows(str(raw)):
                    minutes.add(start_min % 60)
                    minutes.add(end_min % 60)
            except ValueError:
                continue
        return sorted(minutes)

    async def async_added_to_hass(self) -> None:
        """Register a clock listener so FiT transitions update promptly."""
        await super().async_added_to_hass()
        minutes = self._transition_minutes()
        minute_arg: int | list[int] = minutes[0] if len(minutes) == 1 else minutes
        self.async_on_remove(
            async_track_time_change(
                self.hass,
                self._handle_time_change,
                minute=minute_arg,
                second=1,
            )
        )

    @callback
    def _handle_time_change(self, _now: datetime) -> None:
        """Refresh entity state when a FiT window boundary is crossed."""
        self.async_write_ha_state()

    @property
    def _resolved(self) -> dict[str, Any] | None:
        options = self._entry.options
        gst_inclusive = bool(options.get(CONF_GST_INCLUSIVE, DEFAULT_GST_INCLUSIVE))
        peak_window = str(
            options.get(CONF_FIT_PEAK_WINDOW, DEFAULT_FIT_PEAK_WINDOW) or ""
        )
        low_window = str(
            options.get(CONF_FIT_LOW_WINDOW, DEFAULT_FIT_LOW_WINDOW) or ""
        )
        raw_low_rate = options.get(CONF_FIT_LOW_RATE, DEFAULT_FIT_LOW_RATE)
        low_rate_cents = (
            float(raw_low_rate) if raw_low_rate is not None else DEFAULT_FIT_LOW_RATE
        )
        return resolve_current_fit_price(
            self._rates,
            dt_util.now(),
            gst_inclusive=gst_inclusive,
            peak_window=peak_window,
            low_window=low_window,
            low_rate_cents=low_rate_cents,
        )

    @property
    def native_value(self) -> float | None:
        resolved = self._resolved
        if resolved is None:
            return None
        return resolved.get("rate_dollars_per_kwh")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        resolved = self._resolved
        if resolved is None:
            return {}
        return {
            "fit_period": resolved.get("fit_period"),
            "usage_desc": resolved.get("usage_desc"),
            "rate_cents_per_kwh": resolved.get("rate_cents_per_kwh"),
            "rate_dollars_per_kwh": resolved.get("rate_dollars_per_kwh"),
            "gst_included": resolved.get("gst_included"),
            "peak_window": resolved.get("peak_window"),
            "low_window": resolved.get("low_window"),
            "active_hour": resolved.get("active_hour"),
        }


class CovauAccountSensorBase(CovauSensorBase):
    """Base for account-level billing sensors scoped to the CovaU account."""

    def __init__(
        self,
        coordinator: CovauCoordinator,
        entry: CovauConfigEntry,
    ) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_account_{self._key}"

    @property
    def _key(self) -> str:
        raise NotImplementedError

    @property
    def _billing(self) -> dict[str, Any]:
        billing = (self.coordinator.data or {}).get("billing")
        return billing if isinstance(billing, dict) else {}

    @property
    def _transactions(self) -> list[dict[str, Any]]:
        txs = (self.coordinator.data or {}).get("transactions")
        return txs if isinstance(txs, list) else []

    @property
    def device_info(self) -> DeviceInfo:
        """Return a dedicated account-level Home Assistant device for billing."""
        return DeviceInfo(
            identifiers={(DOMAIN, f"{self._entry.entry_id}_account")},
            name="CovaU Account",
            manufacturer="CovaU",
            model="Account",
        )

    @property
    def available(self) -> bool:
        return super().available and bool(self._billing)


class CovauAccountBalanceSensor(CovauAccountSensorBase):
    """Current CovaU customer account balance."""

    _attr_translation_key = "account_balance"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_native_unit_of_measurement = CURRENCY_AUD
    _attr_suggested_display_precision = 2
    _key = "account_balance"

    @property
    def native_value(self) -> float | None:
        return self._billing.get("customerBalance")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        recent = [
            {
                "date": tx.get("transDate"),
                "type": tx.get("transType"),
                "amount": tx.get("amount"),
                "description": tx.get("descr"),
            }
            for tx in self._transactions[:5]
            if isinstance(tx, dict)
        ]
        return {
            "bill_cycle": self._billing.get("billCycle"),
            "invoice_date": self._billing.get("invoiceDate"),
            "invoice_due_date": self._billing.get("invoiceDueDate"),
            "invoice_amount": self._billing.get("invoiceAmount"),
            "last_payment_amount": self._billing.get("lastReceiptAmount"),
            "last_payment_date": self._billing.get("lastReceiptDate"),
            "recent_transactions": recent,
        }


class CovauInvoiceDueDateSensor(CovauAccountSensorBase):
    """Due date for the latest CovaU invoice."""

    _attr_translation_key = "invoice_due_date"
    _attr_device_class = SensorDeviceClass.DATE
    _key = "invoice_due_date"

    @property
    def native_value(self) -> date | None:
        raw = self._billing.get("invoiceDueDate")
        if not raw:
            return None
        try:
            return date.fromisoformat(str(raw))
        except ValueError:
            return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "invoice_date": self._billing.get("invoiceDate"),
            "invoice_amount": self._billing.get("invoiceAmount"),
            "bill_cycle": self._billing.get("billCycle"),
        }


class CovauLastPaymentAmountSensor(CovauAccountSensorBase):
    """Amount of the most recent payment/receipt recorded on the account."""

    _attr_translation_key = "last_payment_amount"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_native_unit_of_measurement = CURRENCY_AUD
    _attr_suggested_display_precision = 2
    _key = "last_payment_amount"

    @property
    def native_value(self) -> float | None:
        return self._billing.get("lastReceiptAmount")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        last_receipt_desc: str | None = None
        for tx in self._transactions:
            if (
                isinstance(tx, dict)
                and str(tx.get("transType") or "").lower() == "receipt"
            ):
                last_receipt_desc = tx.get("descr")
                break
        return {
            "last_payment_date": self._billing.get("lastReceiptDate"),
            "last_payment_description": last_receipt_desc,
        }
