"""Config flow for CovaU HA."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import CovauApiError, CovauAuthError, CovauClient, parse_time_windows
from .const import (
    CONF_ACCOUNT_NO,
    CONF_FIT_LOW_RATE,
    CONF_FIT_LOW_WINDOW,
    CONF_FIT_PEAK_WINDOW,
    CONF_GST_INCLUSIVE,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_STATISTICS_BACKFILL_DAYS,
    CONF_STATISTICS_MODE,
    DEFAULT_FIT_LOW_RATE,
    DEFAULT_FIT_LOW_WINDOW,
    DEFAULT_FIT_PEAK_WINDOW,
    DEFAULT_GST_INCLUSIVE,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DEFAULT_STATISTICS_BACKFILL_DAYS,
    DEFAULT_STATISTICS_MODE,
    DOMAIN,
    MAX_SCAN_INTERVAL_MINUTES,
    MAX_STATISTICS_BACKFILL_DAYS,
    MIN_SCAN_INTERVAL_MINUTES,
    MIN_STATISTICS_BACKFILL_DAYS,
    STATISTICS_MODES,
)

_LOGGER = logging.getLogger(__name__)

_PASSWORD_SELECTOR = selector.TextSelector(
    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
)


class CovauConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for CovaU HA."""

    VERSION = 1

    async def _async_validate_credentials(
        self, account_no: str, password: str
    ) -> dict[str, str]:
        """Validate CovaU portal credentials and return any form errors."""
        errors: dict[str, str] = {}
        client = CovauClient(session=async_create_clientsession(self.hass))
        try:
            await client.authenticate(account_no, password, remember_me=False)
        except CovauAuthError:
            errors["base"] = "invalid_auth"
        except CovauApiError as err:
            _LOGGER.warning("CovaU connection failure during config flow: %s", err)
            errors["base"] = "cannot_connect"
        except Exception:  # noqa: BLE001 - HA config flow maps unexpected errors.
            _LOGGER.exception("Unexpected CovaU setup failure")
            errors["base"] = "unknown"
        finally:
            await client.logout()
        return errors

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial setup step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            account_no = str(user_input[CONF_ACCOUNT_NO]).strip()
            password = str(user_input[CONF_PASSWORD])

            await self.async_set_unique_id(account_no)
            self._abort_if_unique_id_configured()

            errors = await self._async_validate_credentials(account_no, password)
            if not errors:
                return self.async_create_entry(
                    title=f"CovaU ({account_no})",
                    data={
                        CONF_ACCOUNT_NO: account_no,
                        CONF_PASSWORD: password,
                    },
                )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ACCOUNT_NO): str,
                    vol.Required(CONF_PASSWORD): _PASSWORD_SELECTOR,
                }
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle re-authentication when stored credentials fail."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm updated credentials for re-authentication."""
        errors: dict[str, str] = {}
        reauth_entry = self._get_reauth_entry()
        account_no = str(reauth_entry.data[CONF_ACCOUNT_NO])

        if user_input is not None:
            password = str(user_input[CONF_PASSWORD])
            errors = await self._async_validate_credentials(account_no, password)
            if not errors:
                return self.async_update_reload_and_abort(
                    reauth_entry,
                    data_updates={CONF_PASSWORD: password},
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            description_placeholders={"account_no": account_no},
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PASSWORD): _PASSWORD_SELECTOR,
                }
            ),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle reconfiguration of an existing CovaU entry."""
        errors: dict[str, str] = {}
        reconfigure_entry = self._get_reconfigure_entry()
        current_account_no = str(reconfigure_entry.data[CONF_ACCOUNT_NO])

        if user_input is not None:
            account_no = str(user_input[CONF_ACCOUNT_NO]).strip()
            password = str(user_input[CONF_PASSWORD])

            await self.async_set_unique_id(account_no)
            self._abort_if_unique_id_mismatch(reason="wrong_account")

            errors = await self._async_validate_credentials(account_no, password)
            if not errors:
                return self.async_update_reload_and_abort(
                    reconfigure_entry,
                    data_updates={
                        CONF_ACCOUNT_NO: account_no,
                        CONF_PASSWORD: password,
                    },
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ACCOUNT_NO, default=current_account_no): str,
                    vol.Required(CONF_PASSWORD): _PASSWORD_SELECTOR,
                }
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> CovauOptionsFlow:
        """Return the options flow for this handler."""
        return CovauOptionsFlow()


class CovauOptionsFlow(OptionsFlow):
    """Handle options for CovaU HA."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage CovaU HA options."""
        errors: dict[str, str] = {}

        if user_input is not None:
            fit_peak_window = str(
                user_input.get(CONF_FIT_PEAK_WINDOW, DEFAULT_FIT_PEAK_WINDOW) or ""
            ).strip()
            fit_low_window = str(
                user_input.get(CONF_FIT_LOW_WINDOW, DEFAULT_FIT_LOW_WINDOW) or ""
            ).strip()
            fit_low_rate = float(
                user_input.get(CONF_FIT_LOW_RATE, DEFAULT_FIT_LOW_RATE)
            )

            try:
                parse_time_windows(fit_peak_window)
            except ValueError:
                errors[CONF_FIT_PEAK_WINDOW] = "invalid_fit_window"

            try:
                parse_time_windows(fit_low_window)
            except ValueError:
                errors[CONF_FIT_LOW_WINDOW] = "invalid_fit_window"

            if not errors:
                return self.async_create_entry(
                    title="",
                    data={
                        CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                        CONF_GST_INCLUSIVE: bool(user_input[CONF_GST_INCLUSIVE]),
                        CONF_STATISTICS_MODE: str(user_input[CONF_STATISTICS_MODE]),
                        CONF_STATISTICS_BACKFILL_DAYS: int(
                            user_input[CONF_STATISTICS_BACKFILL_DAYS]
                        ),
                        CONF_FIT_PEAK_WINDOW: fit_peak_window,
                        CONF_FIT_LOW_WINDOW: fit_low_window,
                        CONF_FIT_LOW_RATE: round(fit_low_rate, 4),
                    },
                )

        options = self.config_entry.options
        current_values = user_input if user_input is not None else options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_SCAN_INTERVAL,
                        default=int(
                            current_values.get(
                                CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_MINUTES
                            )
                        ),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=MIN_SCAN_INTERVAL_MINUTES,
                            max=MAX_SCAN_INTERVAL_MINUTES,
                            step=5,
                            unit_of_measurement="min",
                            mode=selector.NumberSelectorMode.BOX,
                        )
                    ),
                    vol.Required(
                        CONF_GST_INCLUSIVE,
                        default=bool(
                            current_values.get(
                                CONF_GST_INCLUSIVE, DEFAULT_GST_INCLUSIVE
                            )
                        ),
                    ): selector.BooleanSelector(),
                    vol.Required(
                        CONF_STATISTICS_MODE,
                        default=str(
                            current_values.get(
                                CONF_STATISTICS_MODE, DEFAULT_STATISTICS_MODE
                            )
                        ),
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=list(STATISTICS_MODES),
                            translation_key="statistics_mode",
                            mode=selector.SelectSelectorMode.DROPDOWN,
                        )
                    ),
                    vol.Required(
                        CONF_STATISTICS_BACKFILL_DAYS,
                        default=int(
                            current_values.get(
                                CONF_STATISTICS_BACKFILL_DAYS,
                                DEFAULT_STATISTICS_BACKFILL_DAYS,
                            )
                        ),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=MIN_STATISTICS_BACKFILL_DAYS,
                            max=MAX_STATISTICS_BACKFILL_DAYS,
                            step=1,
                            unit_of_measurement="days",
                            mode=selector.NumberSelectorMode.BOX,
                        )
                    ),
                    vol.Optional(
                        CONF_FIT_PEAK_WINDOW,
                        default=str(
                            current_values.get(
                                CONF_FIT_PEAK_WINDOW, DEFAULT_FIT_PEAK_WINDOW
                            )
                            or ""
                        ),
                    ): selector.TextSelector(),
                    vol.Optional(
                        CONF_FIT_LOW_WINDOW,
                        default=str(
                            current_values.get(
                                CONF_FIT_LOW_WINDOW, DEFAULT_FIT_LOW_WINDOW
                            )
                            or ""
                        ),
                    ): selector.TextSelector(),
                    vol.Optional(
                        CONF_FIT_LOW_RATE,
                        default=float(
                            current_values.get(
                                CONF_FIT_LOW_RATE, DEFAULT_FIT_LOW_RATE
                            )
                        ),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=0,
                            max=100,
                            step=0.01,
                            unit_of_measurement="c/kWh",
                            mode=selector.NumberSelectorMode.BOX,
                        )
                    ),
                }
            ),
            errors=errors,
        )
