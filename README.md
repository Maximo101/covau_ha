# CovaU HA

A custom [Home Assistant](https://www.home-assistant.io/) integration that pulls billing, usage, and tariff data from the [CovaU](https://www.myaccount.covau.com.au) customer portal into Home Assistant sensors.

> **Status:** Early release (v0.1.0). The CovaU portal has no public/documented API — this integration talks to the same internal endpoints the customer web portal uses, reverse-engineered from browser traffic. Endpoints may change without notice.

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
| Period EV Off-Peak Usage | Total EV off-peak usage over the current billing period *(when on plan)* | kWh |
| Period Free Usage | Total free off-peak usage over the current billing period *(when on plan)* | kWh |
| Period Standard FiT | Total standard feed-in (solar export) over the current billing period | kWh |
| Period Peak Cost | Total peak cost over the current billing period | AUD |
| Period Off-Peak Cost | Total off-peak cost over the current billing period | AUD |
| Period Standard FiT Credit | Total solar export credit over the current billing period (negative-or-zero) | AUD |
| Period Supply Charge Cost | Total supply charge cost over the current billing period | AUD |
| Tariff *(dynamic per plan)* | Current tariff rates (e.g. Daily Supply Charge, Peak, Off-Peak, EV Off-Peak, Free Usage, Feed-in) | c/kWh or c/Day |
| Current Tariff | Dynamic active electricity tariff rate for the current hour (auto-learned from your plan's interval data; ready for the Energy Dashboard) | AUD/kWh |

The **Today's Billing Day** sensor also exposes `period_days`, `last_invoice_date`, `next_invoice_date`, `period_start_date`, `period_end_date`, `warning_message`, and `usage_message` as extra attributes.

The **Current Cycle Usage** sensor also exposes `billing_cycle_day_counter` as an extra attribute — see [Known limitations](#known-limitations) for why this can lag the usage total by roughly a day.

## Options

Click **Configure** on the CovaU HA integration entry to customise:

- **Polling interval** (15–1440 minutes, default `30`).
- **Display tariff rates including GST** (default enabled; disable to show GST-exclusive rates where available).
- **Historical Long-Term Statistics import** (`Hourly` default, `Daily`, or `Disabled`).
- **Initial hourly backfill window** (1–31 finalised days, default `14`).

## Historical Charts & Energy Dashboard

![CovaU Daily Usage Breakdown](docs/usage.png)

When **Historical Long-Term Statistics import** is enabled, CovaU HA imports finalised usage per tariff tier as external Home Assistant Long-Term Statistics (`covau_ha:<service_id>_peak`, `covau_ha:<service_id>_off_peak`, `covau_ha:<service_id>_off_peak_ev`, `covau_ha:<service_id>_off_peak_free`, and `covau_ha:<service_id>_standard_fit`).

- **Energy Dashboard:** In **Settings → Dashboards → Energy**, add the consumption statistics (`Peak Usage`, `Off-Peak Usage`, `EV Off-Peak Usage`, `Free Usage`) under **Grid consumption** and `Standard FiT` under **Return to grid**.
- **Stacked Bar Chart Card (ApexCharts Card, optional):** To reproduce the CovaU portal's exact stacked bar chart with matching colours and daily totals, install **ApexCharts Card** from HACS / Marketplace and use:

```yaml
type: custom:apexcharts-card
header:
  show: true
  title: CovaU Daily Usage Breakdown
graph_span: 14d
span:
  end: day
apex_config:
  chart:
    stacked: true
    height: 360
  plotOptions:
    bar:
      columnWidth: 65%
  xaxis:
    type: datetime
    labels:
      show: true
      format: d MMM
      rotate: -45
      rotateAlways: true
  tooltip:
    shared: true
    intersect: false
    x:
      format: ddd d MMM yyyy
  yaxis:
    title:
      text: Consumption (kWh)
series:
  - entity: covau_ha:<service_id>_peak
    name: Peak
    type: column
    color: "#152242"
    statistics:
      type: change
      period: day
      align: start
  - entity: covau_ha:<service_id>_off_peak
    name: Off-Peak
    type: column
    color: "#f59e0b"
    statistics:
      type: change
      period: day
      align: start
  - entity: covau_ha:<service_id>_off_peak_ev
    name: EV Off-Peak
    type: column
    color: "#38bdf8"
    statistics:
      type: change
      period: day
      align: start
  - entity: covau_ha:<service_id>_off_peak_free
    name: Free Usage
    type: column
    color: "#1d8cf8"
    statistics:
      type: change
      period: day
      align: start
  - entity: covau_ha:<service_id>_standard_fit
    name: Standard FiT
    type: column
    color: "#00a843"
    statistics:
      type: change
      period: day
      align: start
```

- **Built-in Bar Chart Card (no custom cards):** Alternatively, use Home Assistant's native **Statistics Graph** card (grouped bars):

```yaml
type: statistics-graph
title: CovaU Daily Usage Breakdown
chart_type: bar
period: day
days_to_show: 14
stat_types:
  - change
entities:
  - entity: covau_ha:<service_id>_peak
    name: Peak
  - entity: covau_ha:<service_id>_off_peak
    name: Off-Peak
  - entity: covau_ha:<service_id>_off_peak_ev
    name: EV Off-Peak
  - entity: covau_ha:<service_id>_off_peak_free
    name: Free Usage
  - entity: covau_ha:<service_id>_standard_fit
    name: Standard FiT
```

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

- The CovaU login response body and a few endpoints (`customer/billing`, `Customer/transactions`) haven't been fully mapped yet — they're wired up in the client but not yet surfaced as sensors.
- No refresh-token flow is implemented; the integration simply re-logs in with your stored credentials when the session expires.
- **Cycle usage/cost data lags by roughly a day.** CovaU's billing-cycle day counter (**Today's Billing Day**) appears to count today as an elapsed day, but the usage/cost totals only reflect fully finalised meter reads — so on day 3 of your cycle, the totals may only cover 2 days of data. Treat **Current Cycle Usage** and the **Period ...** sensors as "as of the most recently finalised meter day," not "as of right now."
- Since this relies on an undocumented, internal API, a portal-side change could break the integration until it's updated.

## Diagnostics & privacy

Sensitive fields (login credentials, account numbers, session cookies, meter/site IDs, and customer PII such as name, address, phone, and email) are redacted before being included in Home Assistant diagnostics downloads.

## Credits & Licence

- Originally created by [`pvandenh`](https://github.com/pvandenh/covau_ha).
- Maintained and contributed to by the community (modified 2026-12-14). Contributors: [`Maximo101`](https://github.com/Maximo101).
- Released under the [GNU General Public License v3.0](LICENSE).

## Disclaimer

This is an unofficial, community-built integration and is not affiliated with or endorsed by CovaU. Use at your own risk.
