# CovaU HA

A custom [Home Assistant](https://www.home-assistant.io/) integration that pulls billing, usage, and tariff data from the [CovaU](https://www.myaccount.covau.com.au) customer portal into Home Assistant sensors.

> **Status:** Active community fork of [`pvandenh/covau_ha`](https://github.com/pvandenh/covau_ha), maintained by `@Maximo101` (modified December 2026 under GPL-3.0). The CovaU portal has no public/documented API — this integration talks to the same internal endpoints the customer web portal uses, reverse-engineered from browser traffic. Endpoints may change without notice.

## Features

- Logs in to the CovaU customer portal using your account number and password (cookie-based session, automatic re-authentication on expiry, plus Home Assistant Reauth and Reconfigure flows)
- Automatically discovers all billable sites/services on your account and creates a dedicated Home Assistant device per service
- Polls every 30 minutes and exposes the following sensors **per service**:

| Sensor | Description | Unit |
|---|---|---|
| Current Cycle Usage | Total usage consumed so far in the current billing cycle | kWh |
| Average Cost Per Day | Average daily cost for the current billing cycle | AUD |
| Current Cycle Cost | Cost accrued so far in the current billing cycle | AUD |
| Projected Cycle Cost | Projected cost for the full current billing cycle | AUD |
| Last Invoice Amount | Amount of the most recent invoice | AUD |
| Today's Billing Day | Day number within the current billing cycle (e.g. 12 of 30), whole number | — |
| Period Peak Usage | Total peak usage over the current billing period | kWh |
| Period Off-Peak Usage | Total off-peak usage over the current billing period | kWh |
| Period Standard FiT | Total standard feed-in (solar export) over the current billing period | kWh |
| Period Peak Cost | Total peak cost over the current billing period | AUD |
| Period Off-Peak Cost | Total off-peak cost over the current billing period | AUD |
| Period Standard FiT Credit | Total solar export credit over the current billing period (negative-or-zero) | AUD |
| Period Supply Charge Cost | Total supply charge cost over the current billing period | AUD |

The **Today's Billing Day** sensor also exposes `period_days`, `last_invoice_date`, `next_invoice_date`, `warning_message`, and `usage_message` as extra attributes.

The **Current Cycle Usage** sensor also exposes `billing_cycle_day_counter` as an extra attribute — see [Known limitations](#known-limitations) for why this can lag the usage total by roughly a day.

## Installation

### HACS (recommended)

1. Open HACS in your Home Assistant instance.
2. Click **⋮ → Custom repositories**.
3. Add `https://github.com/Maximo101/covau_ha` with category **Integration**.
4. Search for **CovaU Energy Dashboard** and install it.
5. Restart Home Assistant.
6. Go to **Settings → Devices & Services → Add integration** and search for **CovaU**.

### Manual

Download the `covau_ha` folder from `custom_components/` and place it in your `<config>/custom_components/` directory, then restart Home Assistant.

## Known limitations

- The CovaU login response body and a few endpoints (`customer/billing`, `Customer/transactions`) haven't been fully mapped yet — they're wired up in the client but not yet surfaced as sensors.
- No refresh-token flow is implemented; the integration simply re-logs in with your stored credentials when the session expires.
- **Cycle usage/cost data lags by roughly a day.** CovaU's billing-cycle day counter (**Today's Billing Day**) appears to count today as an elapsed day, but the usage/cost totals only reflect fully finalised meter reads — so on day 3 of your cycle, the totals may only cover 2 days of data. Treat **Current Cycle Usage** and the **Period ...** sensors as "as of the most recently finalised meter day," not "as of right now."
- Since this relies on an undocumented, internal API, a portal-side change could break the integration until it's updated.

## Diagnostics & privacy

Sensitive fields (login credentials, account numbers, session cookies, meter/site IDs, and customer PII such as name, address, phone, and email) are redacted before being included in Home Assistant diagnostics downloads.

## Credits & Licence

- Originally created by [`pvandenh`](https://github.com/pvandenh/covau_ha).
- Maintained and extended in this fork by [`@Maximo101`](https://github.com/Maximo101/covau_ha) (modified 2026-12-14).
- Released under the [GNU General Public License v3.0](LICENSE).

## Disclaimer

This is an unofficial, community-built integration and is not affiliated with or endorsed by CovaU. Use at your own risk.
