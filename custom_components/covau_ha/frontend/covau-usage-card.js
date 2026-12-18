/**
 * CovaU Usage Breakdown — Built-in Lovelace card for CovaU HA.
 *
 * Auto-discovers covau_ha:* Long-Term Statistics via Home Assistant's
 * recorder WebSocket API and renders a stacked bar chart matching the
 * CovaU customer portal (zero external dependencies, light/dark theme aware).
 */

const CARD_TAG = "covau-usage-card";
const EDITOR_TAG = "covau-usage-card-editor";

// Match longest suffixes first so "_off_peak" is never mis-parsed as "_peak".
const TIER_SUFFIXES = [
  ["off_peak_ev", "_off_peak_ev"],
  ["off_peak_free", "_off_peak_free"],
  ["off_peak", "_off_peak"],
  ["standard_fit", "_standard_fit"],
  ["peak", "_peak"],
];

function parseCovauStatId(statId) {
  if (!statId || !statId.startsWith("covau_ha:")) return null;
  const body = statId.slice("covau_ha:".length);
  for (const [tierKey, suffix] of TIER_SUFFIXES) {
    if (body.endsWith(suffix) && body.length > suffix.length) {
      return {
        serviceId: body.slice(0, -suffix.length),
        tierKey,
      };
    }
  }
  return null;
}

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

const TIERS = [
  { key: "peak", label: "Peak", color: "#152242", darkColor: "#5c7fd6" },
  { key: "off_peak", label: "Off-Peak", color: "#f59e0b" },
  { key: "off_peak_ev", label: "EV Off-Peak", color: "#38bdf8" },
  { key: "off_peak_free", label: "Free Usage", color: "#1d8cf8" },
  { key: "standard_fit", label: "Standard FiT", color: "#00a843" },
];

const TIER_BY_KEY = Object.fromEntries(TIERS.map((t) => [t.key, t]));

function parseTimestampMs(raw) {
  if (typeof raw === "number") {
    return raw > 1e12 ? raw : raw * 1000;
  }
  const parsed = Date.parse(raw);
  return Number.isNaN(parsed) ? 0 : parsed;
}

function formatDayShort(ms) {
  const d = new Date(ms);
  return d.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

function formatDayFull(ms) {
  const d = new Date(ms);
  return d.toLocaleDateString(undefined, {
    weekday: "short",
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

function localDayKey(ms) {
  const d = new Date(ms);
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
}

function formatHourShort(ms) {
  const d = new Date(ms);
  const h = d.getHours();
  if (h === 0) {
    return formatDayShort(ms);
  }
  return `${String(h).padStart(2, "0")}:00`;
}

function formatHourFull(ms) {
  const d = new Date(ms);
  return d.toLocaleString(undefined, {
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

function niceCeiling(maxVal) {
  if (!maxVal || maxVal <= 0) return 10;
  const exp = Math.pow(10, Math.floor(Math.log10(maxVal)));
  const frac = maxVal / exp;
  let nice = 10;
  if (frac <= 1.2) nice = 1.2;
  else if (frac <= 1.5) nice = 1.5;
  else if (frac <= 2) nice = 2;
  else if (frac <= 3) nice = 3;
  else if (frac <= 4) nice = 4;
  else if (frac <= 5) nice = 5;
  else if (frac <= 6) nice = 6;
  else if (frac <= 8) nice = 8;
  return nice * exp;
}

class CovauUsageCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {};
    this._hass = null;
    this._activePeriod = "day";
    this._hiddenTiers = new Set();
    this._services = {};
    this._selectedServiceId = null;
    this._userSelectedServiceId = null;
    this._buckets = [];
    this._activeTierKeys = [];
    this._loading = false;
    this._error = null;
    this._lastFetchKey = null;
    this._lastFetchTime = 0;
    this._resizeObserver = null;
    this._chartWidth = 640;
  }

  static getConfigElement() {
    return document.createElement(EDITOR_TAG);
  }

  static getStubConfig() {
    return {
      title: "CovaU Usage Breakdown",
      period: "day",
      days_to_show: 14,
      hourly_days: 2,
      height: 320,
    };
  }

  setConfig(config) {
    this._config = {
      title: "CovaU Usage Breakdown",
      period: "day",
      days_to_show: 14,
      hourly_days: 2,
      height: 320,
      service_id: "",
      ...(config || {}),
    };
    this._activePeriod = this._config.period === "hour" ? "hour" : "day";
    this._userSelectedServiceId = null;
    this._lastFetchKey = null;
    this._render();
    if (this._hass) {
      this._loadData(true);
    }
  }

  _tierColor(key) {
    const tier = TIER_BY_KEY[key];
    if (!tier) return "#888";
    const isDark = Boolean(this._hass?.themes?.darkMode);
    return isDark && tier.darkColor ? tier.darkColor : tier.color;
  }

  set hass(hass) {
    this._hass = hass;
    const now = Date.now();
    // Refresh at most once every 5 minutes unless config/period changed.
    if (!this._lastFetchTime || now - this._lastFetchTime > 300000) {
      this._loadData(false);
    }
  }

  getCardSize() {
    return 6;
  }

  getGridOptions() {
    return {
      columns: 12,
      min_columns: 6,
      rows: 6,
      min_rows: 4,
    };
  }

  connectedCallback() {
    if (!this._resizeObserver && typeof ResizeObserver !== "undefined") {
      this._resizeObserver = new ResizeObserver((entries) => {
        for (const entry of entries) {
          const w = Math.floor(entry.contentRect.width);
          if (w > 120 && Math.abs(w - this._chartWidth) > 8) {
            this._chartWidth = w;
            this._renderChart();
          }
        }
      });
      this._resizeObserver.observe(this);
    }
    this._render();
    if (this._hass) {
      this._loadData(false);
    }
  }

  disconnectedCallback() {
    if (this._resizeObserver) {
      this._resizeObserver.disconnect();
      this._resizeObserver = null;
    }
  }

  async _discoverServices() {
    const allStats = await this._hass.callWS({
      type: "recorder/list_statistic_ids",
      statistic_type: "sum",
    });
    const services = {};
    if (Array.isArray(allStats)) {
      for (const item of allStats) {
        const sid = item?.statistic_id;
        const parsed = parseCovauStatId(sid);
        if (!parsed) continue;
        const { serviceId, tierKey } = parsed;
        if (!services[serviceId]) {
          services[serviceId] = {
            id: serviceId,
            label: `Service ${serviceId}`,
            tiers: {},
          };
        }
        services[serviceId].tiers[tierKey] = sid;
        const rawName = typeof item?.name === "string" ? item.name.trim() : "";
        if (rawName && services[serviceId].label === `Service ${serviceId}`) {
          const tier = TIER_BY_KEY[tierKey];
          const suffixes = tier
            ? [` ${tier.label} Usage`, ` ${tier.label}`]
            : [];
          let cleaned = rawName;
          for (const sfx of suffixes) {
            if (cleaned.endsWith(sfx) && cleaned.length > sfx.length) {
              cleaned = cleaned.slice(0, -sfx.length).trim();
              break;
            }
          }
          if (cleaned) {
            services[serviceId].label = cleaned;
          }
        }
      }
    }
    return services;
  }

  async _loadData(force) {
    if (!this._hass || this._loading) return;

    const days =
      this._activePeriod === "hour"
        ? Math.min(Math.max(Number(this._config.hourly_days) || 2, 1), 7)
        : Math.min(Math.max(Number(this._config.days_to_show) || 14, 1), 31);
    const activeServiceKey =
      this._userSelectedServiceId || this._config.service_id || "auto";
    const fetchKey = `${activeServiceKey}|${this._activePeriod}|${days}`;
    if (!force && fetchKey === this._lastFetchKey && this._buckets.length > 0) {
      return;
    }

    this._loading = true;
    this._error = null;
    this._render();

    try {
      this._services = await this._discoverServices();
      const serviceIds = Object.keys(this._services);
      if (serviceIds.length === 0) {
        this._selectedServiceId = null;
        this._buckets = [];
        this._activeTierKeys = [];
        this._error =
          "No CovaU Long-Term Statistics found yet. Enable Hourly or Daily statistics import in CovaU HA Options.";
        this._lastFetchKey = fetchKey;
        this._lastFetchTime = Date.now();
        return;
      }

      const preferred = String(
        this._userSelectedServiceId || this._config.service_id || ""
      ).trim();
      this._selectedServiceId =
        preferred && this._services[preferred] ? preferred : serviceIds[0];

      const tierMap = this._services[this._selectedServiceId].tiers;
      const statIds = Object.values(tierMap);
      const idToTier = Object.fromEntries(
        Object.entries(tierMap).map(([k, v]) => [v, k])
      );

      const end = new Date();
      const start = new Date(end.getTime() - days * 24 * 60 * 60 * 1000);
      if (this._activePeriod === "day") {
        start.setHours(0, 0, 0, 0);
      } else {
        start.setMinutes(0, 0, 0);
      }

      const statsResp = await this._hass.callWS({
        type: "recorder/statistics_during_period",
        start_time: start.toISOString(),
        end_time: end.toISOString(),
        statistic_ids: statIds,
        period: this._activePeriod,
        types: ["change"],
      });

      const byTs = new Map();
      const seenTiers = new Set();

      if (statsResp && typeof statsResp === "object") {
        for (const [statId, rows] of Object.entries(statsResp)) {
          const tierKey = idToTier[statId];
          if (!tierKey || !Array.isArray(rows)) continue;
          for (const row of rows) {
            const ts = parseTimestampMs(row.start);
            const val = Number(row.change);
            if (!ts || !Number.isFinite(val) || val <= 0) continue;
            seenTiers.add(tierKey);
            if (!byTs.has(ts)) {
              byTs.set(ts, { ts, values: {} });
            }
            const bucket = byTs.get(ts);
            bucket.values[tierKey] = (bucket.values[tierKey] || 0) + val;
          }
        }
      }

      this._activeTierKeys = TIERS.map((t) => t.key).filter((k) =>
        seenTiers.has(k)
      );
      this._buckets = Array.from(byTs.values()).sort((a, b) => a.ts - b.ts);
      this._lastFetchKey = fetchKey;
      this._lastFetchTime = Date.now();
    } catch (err) {
      this._error = `Failed to load CovaU statistics: ${err?.message || err}`;
    } finally {
      this._loading = false;
      this._render();
    }
  }

  _setPeriod(period) {
    if (this._activePeriod === period) return;
    this._activePeriod = period;
    this._loadData(true);
  }

  _setService(serviceId) {
    if (!serviceId || serviceId === this._selectedServiceId) return;
    this._userSelectedServiceId = serviceId;
    this._loadData(true);
  }

  _toggleTier(tierKey) {
    if (this._hiddenTiers.has(tierKey)) {
      this._hiddenTiers.delete(tierKey);
    } else {
      this._hiddenTiers.add(tierKey);
    }
    this._render();
  }

  _render() {
    if (!this.shadowRoot) return;
    const title = escapeHtml(this._config.title || "CovaU Usage Breakdown");

    const totalForTier = (key) => {
      let sum = 0;
      for (const bucket of this._buckets) {
        const v = bucket.values[key];
        if (v && v > 0) sum += v;
      }
      return sum;
    };

    const kpiHtml = this._activeTierKeys
      .map((key) => {
        const tier = TIER_BY_KEY[key];
        const color = this._tierColor(key);
        const hidden = this._hiddenTiers.has(key);
        const val = totalForTier(key);
        return `
          <button
            class="kpi-item ${hidden ? "is-hidden" : ""}"
            data-tier="${key}"
            title="Click to toggle ${tier.label} (displayed period total)"
          >
            <div class="kpi-value" style="color:${color}">
              ${val.toFixed(1)}<span class="kpi-unit"> kWh</span>
            </div>
            <div class="kpi-label">
              <span class="dot" style="background:${color}"></span>
              <span>${tier.label}</span>
            </div>
          </button>
        `;
      })
      .join("");

    this.shadowRoot.innerHTML = `
      <style>
        :host {
          display: block;
        }
        ha-card {
          padding: 16px;
          overflow: hidden;
          position: relative;
        }
        .header {
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 12px;
          margin-bottom: 12px;
          flex-wrap: wrap;
        }
        .title {
          font-size: 16px;
          font-weight: 500;
          color: var(--primary-text-color);
          margin: 0;
        }
        .header-controls {
          display: inline-flex;
          align-items: center;
          gap: 8px;
          flex-wrap: wrap;
        }
        .service-select {
          background: var(--card-background-color, transparent);
          color: var(--primary-text-color);
          border: 1px solid var(--divider-color, rgba(127,127,127,0.3));
          border-radius: 16px;
          font-size: 12px;
          padding: 4px 10px;
          font-family: inherit;
          cursor: pointer;
        }
        .period-toggle {
          display: inline-flex;
          border: 1px solid var(--divider-color, rgba(127,127,127,0.3));
          border-radius: 16px;
          overflow: hidden;
        }
        .period-btn {
          background: transparent;
          border: none;
          color: var(--secondary-text-color);
          font-size: 12px;
          padding: 4px 12px;
          cursor: pointer;
          font-family: inherit;
        }
        .period-btn.active {
          background: var(--primary-color);
          color: var(--text-primary-color, #fff);
          font-weight: 500;
        }
        .kpi-row {
          display: flex;
          flex-wrap: wrap;
          justify-content: space-between;
          gap: 12px;
          margin-bottom: 12px;
        }
        .kpi-item {
          background: none;
          border: none;
          padding: 2px 4px;
          text-align: left;
          cursor: pointer;
          font-family: inherit;
          transition: opacity 0.15s ease;
        }
        .kpi-item.is-hidden {
          opacity: 0.35;
          text-decoration: line-through;
        }
        .kpi-value {
          font-size: 20px;
          font-weight: 600;
          line-height: 1.2;
        }
        .kpi-unit {
          font-size: 12px;
          font-weight: 400;
          color: var(--secondary-text-color);
        }
        .kpi-label {
          display: flex;
          align-items: center;
          gap: 6px;
          font-size: 12px;
          color: var(--secondary-text-color);
          margin-top: 2px;
        }
        .dot {
          width: 8px;
          height: 8px;
          border-radius: 50%;
          display: inline-block;
        }
        .chart-wrap {
          position: relative;
          width: 100%;
        }
        svg {
          display: block;
          width: 100%;
          overflow: visible;
        }
        .grid-line {
          stroke: var(--divider-color, rgba(127, 127, 127, 0.2));
          stroke-width: 1;
        }
        .day-divider {
          stroke: var(--divider-color, rgba(127, 127, 127, 0.45));
          stroke-width: 1;
          stroke-dasharray: 3 3;
        }
        .axis-label {
          fill: var(--secondary-text-color);
          font-size: 11px;
        }
        .axis-label.day-label {
          fill: var(--primary-text-color);
          font-weight: 600;
        }
        .axis-title {
          fill: var(--secondary-text-color);
          font-size: 11px;
          font-weight: 500;
        }
        .bar-group {
          cursor: pointer;
        }
        .bar-group:hover rect.bar-seg {
          filter: brightness(1.08);
        }
        .tooltip {
          position: absolute;
          pointer-events: none;
          background: var(--card-background-color, #fff);
          color: var(--primary-text-color, #111);
          border: 1px solid var(--divider-color, rgba(127, 127, 127, 0.35));
          border-radius: 8px;
          padding: 8px 10px;
          font-size: 12px;
          box-shadow: 0 4px 14px rgba(0, 0, 0, 0.18);
          opacity: 0;
          transition: opacity 0.12s ease;
          z-index: 10;
          min-width: 155px;
        }
        .tooltip.visible {
          opacity: 1;
        }
        .tt-date {
          font-weight: 600;
          margin-bottom: 6px;
          border-bottom: 1px solid var(--divider-color, rgba(127,127,127,0.25));
          padding-bottom: 4px;
        }
        .tt-row {
          display: flex;
          justify-content: space-between;
          align-items: center;
          gap: 12px;
          margin: 2px 0;
        }
        .tt-left {
          display: flex;
          align-items: center;
          gap: 6px;
        }
        .tt-total {
          margin-top: 6px;
          padding-top: 4px;
          border-top: 1px solid var(--divider-color, rgba(127,127,127,0.25));
          font-weight: 600;
          display: flex;
          justify-content: space-between;
        }
        .status-msg {
          padding: 28px 12px;
          text-align: center;
          color: var(--secondary-text-color);
          font-size: 13px;
        }
      </style>
      <ha-card>
        <div class="header">
          <h2 class="title">${title}</h2>
          <div class="header-controls">
            ${
              Object.keys(this._services).length > 1
                ? `<select class="service-select" aria-label="Service">${Object.values(
                    this._services
                  )
                    .map(
                      (svc) =>
                        `<option value="${escapeHtml(svc.id)}" ${
                          svc.id === this._selectedServiceId ? "selected" : ""
                        }>${escapeHtml(svc.label || `Service ${svc.id}`)}</option>`
                    )
                    .join("")}</select>`
                : ""
            }
            <div class="period-toggle" role="group" aria-label="Chart granularity">
              <button class="period-btn ${this._activePeriod === "day" ? "active" : ""}" data-period="day">Daily</button>
              <button class="period-btn ${this._activePeriod === "hour" ? "active" : ""}" data-period="hour">Hourly</button>
            </div>
          </div>
        </div>
        ${this._activeTierKeys.length ? `<div class="kpi-row">${kpiHtml}</div>` : ""}
        <div class="chart-wrap">
          ${
            this._loading && !this._buckets.length
              ? `<div class="status-msg">Loading CovaU usage statistics…</div>`
              : this._error
                ? `<div class="status-msg">${escapeHtml(this._error)}</div>`
                : !this._buckets.length
                  ? `<div class="status-msg">No usage data available for the selected period.</div>`
                  : `<div class="svg-host"></div><div class="tooltip"></div>`
          }
        </div>
      </ha-card>
    `;

    this.shadowRoot
      .querySelector(".service-select")
      ?.addEventListener("change", (e) => this._setService(e.target.value));
    this.shadowRoot.querySelectorAll(".period-btn").forEach((btn) => {
      btn.addEventListener("click", () => this._setPeriod(btn.dataset.period));
    });
    this.shadowRoot.querySelectorAll(".kpi-item").forEach((btn) => {
      btn.addEventListener("click", () => this._toggleTier(btn.dataset.tier));
    });

    this._renderChart();
  }

  _renderChart() {
    const host = this.shadowRoot?.querySelector(".svg-host");
    const tooltip = this.shadowRoot?.querySelector(".tooltip");
    if (!host || !tooltip || !this._buckets.length) return;

    const visibleTiers = this._activeTierKeys.filter(
      (k) => !this._hiddenTiers.has(k)
    );
    const width = Math.max(this._chartWidth - 32, 260);
    const height = Math.min(Math.max(Number(this._config.height) || 320, 200), 520);
    const margin = { top: 10, right: 12, bottom: 52, left: 48 };
    const plotW = width - margin.left - margin.right;
    const plotH = height - margin.top - margin.bottom;

    let maxTotal = 0;
    for (const b of this._buckets) {
      let sum = 0;
      for (const k of visibleTiers) {
        sum += b.values[k] || 0;
      }
      if (sum > maxTotal) maxTotal = sum;
    }
    const yMax = niceCeiling(maxTotal);
    const yTicks = 5;

    const gridParts = [];
    for (let i = 0; i <= yTicks; i++) {
      const val = (yMax / yTicks) * i;
      const y = margin.top + plotH - (val / yMax) * plotH;
      gridParts.push(
        `<line class="grid-line" x1="${margin.left}" x2="${margin.left + plotW}" y1="${y.toFixed(1)}" y2="${y.toFixed(1)}" />`
      );
      gridParts.push(
        `<text class="axis-label" x="${margin.left - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end">${val.toFixed(val < 10 ? 1 : 0)}</text>`
      );
    }

    const n = this._buckets.length;
    const slotW = plotW / n;
    const barW = Math.max(Math.min(slotW * 0.65, 42), 3);
    const maxLabels = Math.max(Math.floor(plotW / 38), 4);
    const labelStep = Math.max(Math.ceil(n / maxLabels), 1);

    const barParts = [];
    const dividerParts = [];
    const labelParts = [];

    // In Hourly view, always mark every local calendar day boundary so users
    // can tell which day each group of hourly bars belongs to, even when
    // labelStep skips 00:00.
    const dayBoundaryIndices = new Set();
    if (this._activePeriod === "hour") {
      let prevDay = null;
      this._buckets.forEach((bucket, idx) => {
        const day = localDayKey(bucket.ts);
        if (day !== prevDay) {
          dayBoundaryIndices.add(idx);
          prevDay = day;
        }
      });
    }
    const minBoundaryGap = Math.max(1, Math.ceil(labelStep / 2));

    this._buckets.forEach((bucket, idx) => {
      const slotX = margin.left + slotW * idx;
      const cx = slotX + slotW / 2;
      const x = cx - barW / 2;
      let cumVal = 0;
      const segs = [];

      if (this._activePeriod === "hour" && idx > 0 && dayBoundaryIndices.has(idx)) {
        dividerParts.push(
          `<line class="day-divider" x1="${slotX.toFixed(1)}" x2="${slotX.toFixed(1)}" y1="${margin.top}" y2="${margin.top + plotH}" />`
        );
      }

      for (const key of visibleTiers) {
        const val = bucket.values[key] || 0;
        if (val <= 0) continue;
        const yBottom = margin.top + plotH - (cumVal / yMax) * plotH;
        cumVal += val;
        const yTop = margin.top + plotH - (cumVal / yMax) * plotH;
        const segH = Math.max(yBottom - yTop, 1);
        const color = this._tierColor(key);
        segs.push(
          `<rect class="bar-seg" x="${x.toFixed(1)}" y="${yTop.toFixed(1)}" width="${barW.toFixed(1)}" height="${segH.toFixed(1)}" fill="${color}" rx="1.5" />`
        );
      }

      // Full-height transparent hit area makes hovering narrow bars effortless.
      barParts.push(`
        <g class="bar-group" data-idx="${idx}">
          <rect x="${slotX.toFixed(1)}" y="${margin.top}" width="${slotW.toFixed(1)}" height="${plotH}" fill="transparent" />
          ${segs.join("")}
        </g>
      `);

      const ly = margin.top + plotH + 14;
      if (this._activePeriod === "hour") {
        if (dayBoundaryIndices.has(idx)) {
          const lbl = formatDayShort(bucket.ts);
          labelParts.push(
            `<text class="axis-label day-label" transform="translate(${cx.toFixed(1)}, ${ly}) rotate(-45)" text-anchor="end">${lbl}</text>`
          );
        } else if (idx % labelStep === 0 || idx === n - 1) {
          let nearBoundary = false;
          for (const bIdx of dayBoundaryIndices) {
            if (Math.abs(idx - bIdx) <= minBoundaryGap) {
              nearBoundary = true;
              break;
            }
          }
          if (!nearBoundary) {
            const lbl = formatHourShort(bucket.ts);
            labelParts.push(
              `<text class="axis-label" transform="translate(${cx.toFixed(1)}, ${ly}) rotate(-45)" text-anchor="end">${lbl}</text>`
            );
          }
        }
      } else if (idx % labelStep === 0 || idx === n - 1) {
        const lbl = formatDayShort(bucket.ts);
        labelParts.push(
          `<text class="axis-label" transform="translate(${cx.toFixed(1)}, ${ly}) rotate(-45)" text-anchor="end">${lbl}</text>`
        );
      }
    });

    const yTitleX = 13;
    const yTitleY = margin.top + plotH / 2;

    host.innerHTML = `
      <svg viewBox="0 0 ${width} ${height}" height="${height}">
        <text class="axis-title" transform="translate(${yTitleX}, ${yTitleY.toFixed(1)}) rotate(-90)" text-anchor="middle">Consumption (kWh)</text>
        ${gridParts.join("")}
        ${dividerParts.join("")}
        ${barParts.join("")}
        ${labelParts.join("")}
      </svg>
    `;

    const wrap = this.shadowRoot.querySelector(".chart-wrap");
    const showTooltip = (idx, clientX, clientY) => {
      const bucket = this._buckets[idx];
      if (!bucket) return;
      const dateStr =
        this._activePeriod === "hour"
          ? formatHourFull(bucket.ts)
          : formatDayFull(bucket.ts);
      let total = 0;
      const rows = visibleTiers
        .map((key) => {
          const val = bucket.values[key] || 0;
          if (val <= 0) return "";
          total += val;
          const tier = TIER_BY_KEY[key];
          const color = this._tierColor(key);
          return `
            <div class="tt-row">
              <span class="tt-left">
                <span class="dot" style="background:${color}"></span>
                <span>${tier.label}</span>
              </span>
              <span>${val.toFixed(2)} kWh</span>
            </div>
          `;
        })
        .join("");

      tooltip.innerHTML = `
        <div class="tt-date">${dateStr}</div>
        ${rows || `<div class="tt-row"><span>No usage</span><span>0.00 kWh</span></div>`}
        <div class="tt-total"><span>Total</span><span>${total.toFixed(2)} kWh</span></div>
      `;
      tooltip.classList.add("visible");

      const rect = wrap.getBoundingClientRect();
      const ttW = tooltip.offsetWidth || 170;
      let left = clientX - rect.left + 12;
      if (left + ttW > rect.width) {
        left = Math.max(clientX - rect.left - ttW - 12, 4);
      }
      const top = Math.max(clientY - rect.top - 24, 4);
      tooltip.style.left = `${left}px`;
      tooltip.style.top = `${top}px`;
    };

    const hideTooltip = () => tooltip.classList.remove("visible");

    host.querySelectorAll(".bar-group").forEach((g) => {
      const idx = Number(g.dataset.idx);
      g.addEventListener("mousemove", (ev) => showTooltip(idx, ev.clientX, ev.clientY));
      g.addEventListener("mouseenter", (ev) => showTooltip(idx, ev.clientX, ev.clientY));
      g.addEventListener("mouseleave", hideTooltip);
      g.addEventListener("click", (ev) => showTooltip(idx, ev.clientX, ev.clientY));
    });
  }
}

class CovauUsageCardEditor extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {};
    this._hass = null;
    this._serviceIds = [];
  }

  setConfig(config) {
    this._config = {
      title: "CovaU Usage Breakdown",
      period: "day",
      days_to_show: 14,
      hourly_days: 2,
      height: 320,
      service_id: "",
      ...(config || {}),
    };
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    if (hass && !this._serviceIds.length) {
      hass
        .callWS({ type: "recorder/list_statistic_ids", statistic_type: "sum" })
        .then((items) => {
          const ids = new Set();
          if (Array.isArray(items)) {
            for (const item of items) {
              const parsed = parseCovauStatId(item?.statistic_id);
              if (parsed) ids.add(parsed.serviceId);
            }
          }
          this._serviceIds = Array.from(ids);
          this._render();
        })
        .catch(() => {});
    }
  }

  _emit(patch) {
    this._config = { ...this._config, ...patch };
    this.dispatchEvent(
      new CustomEvent("config-changed", {
        detail: { config: this._config },
        bubbles: true,
        composed: true,
      })
    );
  }

  _render() {
    if (!this.shadowRoot) return;
    const serviceField =
      this._serviceIds.length > 1
        ? `
          <label>
            <span>Service</span>
            <select id="service_id">
              <option value="">Auto (first service)</option>
              ${this._serviceIds
                .map(
                  (id) =>
                    `<option value="${escapeHtml(id)}" ${this._config.service_id === id ? "selected" : ""}>Service ${escapeHtml(id)}</option>`
                )
                .join("")}
            </select>
          </label>
        `
        : "";

    this.shadowRoot.innerHTML = `
      <style>
        .form {
          display: grid;
          gap: 12px;
          padding: 8px 0;
        }
        label {
          display: grid;
          gap: 4px;
          font-size: 13px;
          color: var(--primary-text-color);
        }
        input, select {
          padding: 8px;
          border-radius: 6px;
          border: 1px solid var(--divider-color, #ccc);
          background: var(--card-background-color, #fff);
          color: var(--primary-text-color, #111);
          font-family: inherit;
          font-size: 14px;
        }
      </style>
      <div class="form">
        <label>
          <span>Title</span>
          <input id="title" type="text" value="${escapeHtml(this._config.title || "")}" />
        </label>
        <label>
          <span>Default View</span>
          <select id="period">
            <option value="day" ${this._config.period !== "hour" ? "selected" : ""}>Daily</option>
            <option value="hour" ${this._config.period === "hour" ? "selected" : ""}>Hourly</option>
          </select>
        </label>
        <label>
          <span>Daily Days to Show (1–31)</span>
          <input id="days_to_show" type="number" min="1" max="31" value="${Math.min(Math.max(Number(this._config.days_to_show) || 14, 1), 31)}" />
        </label>
        <label>
          <span>Hourly Days to Show (1–7)</span>
          <input id="hourly_days" type="number" min="1" max="7" value="${Math.min(Math.max(Number(this._config.hourly_days) || 2, 1), 7)}" />
        </label>
        <label>
          <span>Chart Height (px)</span>
          <input id="height" type="number" min="200" max="520" step="10" value="${Math.min(Math.max(Number(this._config.height) || 320, 200), 520)}" />
        </label>
        ${serviceField}
      </div>
    `;

    this.shadowRoot.getElementById("title")?.addEventListener("change", (e) => {
      this._emit({ title: e.target.value });
    });
    this.shadowRoot.getElementById("period")?.addEventListener("change", (e) => {
      this._emit({ period: e.target.value });
    });
    this.shadowRoot
      .getElementById("days_to_show")
      ?.addEventListener("change", (e) => {
        const val = Math.min(Math.max(Number(e.target.value) || 14, 1), 31);
        this._emit({ days_to_show: val });
      });
    this.shadowRoot
      .getElementById("hourly_days")
      ?.addEventListener("change", (e) => {
        const val = Math.min(Math.max(Number(e.target.value) || 2, 1), 7);
        this._emit({ hourly_days: val });
      });
    this.shadowRoot.getElementById("height")?.addEventListener("change", (e) => {
      const val = Math.min(Math.max(Number(e.target.value) || 320, 200), 520);
      this._emit({ height: val });
    });
    this.shadowRoot
      .getElementById("service_id")
      ?.addEventListener("change", (e) => {
        this._emit({ service_id: e.target.value });
      });
  }
}

if (!customElements.get(CARD_TAG)) {
  customElements.define(CARD_TAG, CovauUsageCard);
}
if (!customElements.get(EDITOR_TAG)) {
  customElements.define(EDITOR_TAG, CovauUsageCardEditor);
}

window.customCards = window.customCards || [];
if (!window.customCards.some((c) => c.type === CARD_TAG)) {
  window.customCards.push({
    type: CARD_TAG,
    name: "CovaU Usage Breakdown",
    description:
      "Stacked daily or hourly energy usage chart built from CovaU Long-Term Statistics.",
    preview: true,
  });
}
