# CovaU HA

A custom [Home Assistant](https://www.home-assistant.io/) integration that pulls billing, usage, and tariff data from the [CovaU](https://www.myaccount.covau.com.au) customer portal into Home Assistant sensors.

> **Status:** v0.2.0. The CovaU portal has no public/documented API — this integration talks to the same internal endpoints the customer web portal uses, reverse-engineered from browser traffic. Endpoints may change without notice.

## Features

- Logs in to the CovaU customer portal using your account number and password (cookie-based session with lightweight token refresh via `/security/refresh`, automatic re-authentication fallback, plus Home Assistant Reauth and Reconfigure flows)
- Automatically discovers all billable sites/services on your account and creates a dedicated Home Assistant device per service, plus a **CovaU Account** device for account-level billing
- Polls every 30 minutes (customisable via Options) and exposes the following sensors:

#### Account-level billing & control entities (`CovaU Account`)

| Entity | Description | Unit |
|---|---|---|
| Account&nbsp;Balance | Current customer account balance (with `recent_transactions`, `bill_cycle`, and invoice/payment attributes) | AUD |
| Invoice&nbsp;Due&nbsp;Date | Due date of the latest invoice | Date |
| Last&nbsp;Payment&nbsp;Amount | Amount of the most recent receipt/payment (with `last_payment_date` and `last_payment_description`) | AUD |
| Refresh&nbsp;Data *(button)* | Triggers an immediate poll of CovaU portal data | — |
| Re-import&nbsp;Statistics&nbsp;&amp;&nbsp;Tariffs *(button)* | Clears cached tariff/statistics throttles and forces a full re-import | — |

#### Service-level sensors *(per service)*

| Sensor | Description | Unit |
|---|---|---|
| Current&nbsp;Cycle&nbsp;Usage | Total usage consumed so far in the current billing cycle | kWh |
| Average&nbsp;Cost&nbsp;Per&nbsp;Day | Average daily cost for the current billing cycle | AUD |
| Current&nbsp;Cycle&nbsp;Cost | Cost accrued so far in the current billing cycle | AUD |
| Projected&nbsp;Cycle&nbsp;Cost | Projected cost for the full current billing cycle | AUD |
| Last&nbsp;Invoice&nbsp;Amount | Amount of the most recent invoice | AUD |
| Today's&nbsp;Billing&nbsp;Day | Day number within the current billing cycle (e.g. 12 of 30), whole number | — |
| Period&nbsp;Usage *(varies&nbsp;per&nbsp;plan)* | Billing-period usage breakdown by tier (e.g. Peak, Off-Peak, EV Off-Peak, Free Usage) | kWh |
| Period&nbsp;Feed-in *(varies&nbsp;per&nbsp;plan)* | Billing-period solar export (e.g. Standard FiT) | kWh |
| Period&nbsp;Costs&nbsp;&amp;&nbsp;Credits *(varies&nbsp;per&nbsp;plan)* | Billing-period tier costs, solar FiT credit (negative-or-zero), and supply charge cost *(when populated by CovaU)* | AUD |
| Tariff&nbsp;Rates *(varies&nbsp;per&nbsp;plan)* | Current plan tariff rates (e.g. Daily Supply Charge, Peak, Off-Peak, EV Off-Peak, Free Usage, Feed-in) | c/kWh or c/Day |
| Current&nbsp;Electricity&nbsp;Price | Dynamic active electricity tariff rate for the current hour (auto-learned from your plan's interval data; ready for the Energy Dashboard) | AUD/kWh |
| Current&nbsp;FiT&nbsp;Price *(solar&nbsp;plans)* | Dynamic active solar Feed-in Tariff export price in positive `AUD/kWh` (automatic for flat FiT; supports optional Peak and 3rd Low/Zero windows in Options) | AUD/kWh |

The **Today's Billing Day** sensor also exposes `period_days`, `last_invoice_date`, `next_invoice_date`, `period_start_date`, `period_end_date`, `last_finalised_date`, `warning_message`, and `usage_message` as extra attributes.

The **Current Cycle Usage** sensor also exposes `billing_cycle_day_counter` and `last_finalised_date` as extra attributes — see [Known limitations](#known-limitations) for why this can lag the usage total by roughly a day.

## Options

Click **Configure** on the CovaU HA integration entry to customise:

- **Polling interval** (15–1440 minutes, default `30`).
- **Display tariff rates including GST** (default enabled; disable to show GST-exclusive rates where available).
- **Historical Long-Term Statistics import** (`Hourly` default, `Daily`, or `Disabled`).
- **Initial hourly backfill window** (1–31 finalised days, default `14`).
- **Peak FiT window (optional, 24h)** — e.g. `18:00-21:00` for Time-of-Use solar export plans (rate is pulled automatically from CovaU; leave blank for flat FiT plans).
- **Low/zero FiT window (optional, 24h)** & **Low/zero FiT rate (c/kWh)** — optional 3rd FiT period (e.g. `11:00-14:00` at `0.0 c/kWh` for a midday solar sponge / free-energy window).

## Historical Charts & Energy Dashboard

![CovaU Usage Breakdown](docs/usage.png)

When **Historical Long-Term Statistics import** is enabled, CovaU HA imports finalised usage per tariff tier as external Home Assistant Long-Term Statistics (`covau_ha:<service_id>_peak`, `covau_ha:<service_id>_off_peak`, `covau_ha:<service_id>_off_peak_ev`, `covau_ha:<service_id>_off_peak_free`, and `covau_ha:<service_id>_standard_fit`).

### Adding the Built-in Dashboard Card

CovaU HA bundles its own **CovaU Usage Breakdown** card — no YAML, service ID lookup, or third-party frontend cards required:

1. Open any Home Assistant dashboard and click **Edit** (pencil icon) → **Add Card**.
2. Switch to the **By card** tab and search for **CovaU**.
3. Click **CovaU Usage Breakdown** — it automatically discovers your CovaU Long-Term Statistics and renders the stacked bar chart with CovaU's colours, a **Daily / Hourly** toggle, an automatic service switcher for multi-service accounts, clickable legend filters, and hover tooltips showing combined totals.
4. Click **Save** (or customise the title, default view, days to show, chart height, or service in the visual card editor).

![Adding the CovaU Usage Breakdown card](docs/card.png)

![CovaU Hourly Usage Breakdown](docs/hourly.png)

### Energy Dashboard

In **Settings → Dashboards → Energy**, add your consumption statistics (`Peak Usage`, `Off-Peak Usage`, `EV Off-Peak Usage`, `Free Usage`) under **Grid consumption** — selecting **Current Electricity Price** (`AUD/kWh`) under **Use an entity with current price** — and add `Standard FiT` under **Return to grid** with **Current FiT Price** (`AUD/kWh`).

## Installation

### Home Assistant Marketplace (recommended)

1. In Home Assistant, go to **Settings → Marketplace → Add from link** (or in HACS, click **⋮ → Custom repositories** with category **Integration**).
2. Add `https://github.com/pvandenh/covau_ha`.
3. Search for **CovaU Energy Dashboard** and install it.
4. Restart Home Assistant.
5. Go to **Settings → Devices & Services → Add integration** and search for **CovaU**.

### Manual

Download the `covau_ha` folder from `custom_components/` and place it in your `<config>/custom_components/` directory, then restart Home Assistant.

## Known limitations

- **Cycle usage/cost data lags by roughly a day.** CovaU's billing-cycle day counter (**Today's Billing Day**) counts today as an elapsed day, while the usage/cost totals only reflect finalised smart-meter reads — so on day 3 of your cycle, the totals may only cover 2 days of data. Check the `last_finalised_date` attribute on **Current Cycle Usage**, **Today's Billing Day**, and the **Period ...** sensors to see the exact date covered.
- **Per-tier period costs vary by plan.** Some CovaU accounts return `null` for `netAmount` on daily usage rows; on those accounts, per-tier period cost sensors are automatically omitted while overall cycle cost and tariff rate sensors remain populated.
- **Unofficial portal API.** Since this relies on CovaU's undocumented internal portal endpoints, a portal-side change could break the integration until it's updated.

## Diagnostics & privacy

Sensitive fields (login credentials, account numbers, session cookies, meter/site IDs, and customer PII such as name, address, phone, and email) are redacted before being included in Home Assistant diagnostics downloads.

## Credits & Licence

- Originally created by [`pvandenh`](https://github.com/pvandenh/covau_ha).
- Maintained and contributed to by the community. PRs welcome, as long as you have tested your changes thoroughly.
- Released under the [GNU General Public License v3.0](LICENSE).

## Disclaimer

This is an unofficial, community-built integration and is not affiliated with or endorsed by CovaU. Use at your own risk.
