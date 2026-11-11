/** @odoo-module **/
/*
 * SITA PAY Dashboard v2 — enhanced copy of the original OWL dashboard.
 * The original (sita_payment_integration.Dashboard) is left untouched.
 *
 * Data comes from one RPC (sita.pay.dashboard.v2.get_dashboard_data) instead of
 * ~12 + N(hotels) read_group calls, and charts use Odoo's bundled Chart.js
 * instead of the external Google Charts loader.
 */
import {Component, onWillStart, onWillUnmount, toRaw, useRef, useState, useEffect} from "@odoo/owl";
import {registry} from "@web/core/registry";
import {useService} from "@web/core/utils/hooks";
import {loadBundle} from "@web/core/assets";
import {deserializeDateTime, formatDateTime} from "@web/core/l10n/dates";

const {DateTime} = luxon;

// Categorical slots (fixed order, colour follows the currency, never its rank).
const SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"];
// Status colours: reserved for transaction state, always shown with a label.
const STATE_COLORS = {
    not_processed: "#8591a7",
    pending: "#eda100",
    done: "#1f9d55",
    failed: "#d64545",
    expired: "#a3adc2",
    refunded: "#6250d6",
    partially_refunded: "#9085e9",
};
const STATE_ORDER = ["not_processed", "pending", "done", "partially_refunded", "refunded", "failed", "expired"];
const COLLECTED_STATES = ["done", "partially_refunded", "refunded"];

const PRESETS = [
    {key: "this_month", label: "This month"},
    {key: "last_month", label: "Last month"},
    {key: "last_30", label: "Last 30 days"},
    {key: "this_quarter", label: "This quarter"},
    {key: "ytd", label: "Year to date"},
    {key: "custom", label: "Custom"},
];

function presetRange(key) {
    const today = DateTime.local().startOf("day");
    switch (key) {
        case "last_month": {
            const s = today.minus({months: 1}).startOf("month");
            return [s, s.endOf("month")];
        }
        case "last_30":
            return [today.minus({days: 29}), today];
        case "this_quarter":
            return [today.startOf("quarter"), today];
        case "ytd":
            return [today.startOf("year"), today];
        case "this_month":
        default:
            return [today.startOf("month"), today];
    }
}

export class DashboardV2 extends Component {
    static template = "sita_payment_integration.DashboardV2";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.model = "sita.pay.dashboard.v2";
        this.presets = PRESETS;
        this.stateColors = STATE_COLORS;

        const [from, to] = presetRange("this_month");
        this.state = useState({
            loading: true,
            error: false,
            options: {companies: [], currencies: [], banks: []},
            filters: {
                preset: "this_month",
                date_from: from.toISODate(),
                date_to: to.toISODate(),
                company_id: 0,
                currency_id: 0,
                bank_name: "",
            },
            chartCurrency: null,
            data: null,
        });

        this.trendRef = useRef("trendChart");
        this.statusRef = useRef("statusChart");
        this.hotelRef = useRef("hotelChart");
        this.bankRef = useRef("bankChart");
        this.charts = {};

        onWillStart(async () => {
            await loadBundle("web.chartjs_lib");
            this.state.options = await this.orm.call(this.model, "get_filter_options", []);
            await this.load();
        });
        useEffect(
            () => {
                this.renderCharts();
            },
            () => [this.state.data, this.state.chartCurrency]
        );
        onWillUnmount(() => this.destroyCharts());
    }

    // ------------------------------------------------------------------ data
    get rpcFilters() {
        const f = this.state.filters;
        return {
            date_from: f.date_from,
            date_to: f.date_to,
            company_ids: f.company_id ? [parseInt(f.company_id)] : [],
            currency_id: parseInt(f.currency_id) || false,
            bank_name: f.bank_name || false,
        };
    }

    async load() {
        this.state.loading = true;
        this.state.error = false;
        try {
            const data = await this.orm.call(this.model, "get_dashboard_data", [this.rpcFilters]);
            const currencies = data.trend.series.map((s) => s.currency);
            if (!currencies.includes(this.state.chartCurrency)) {
                this.state.chartCurrency = currencies[0] || null;
            }
            this.state.data = data;
        } catch (e) {
            this.state.error = e.message || String(e);
            throw e;
        } finally {
            this.state.loading = false;
        }
    }

    // --------------------------------------------------------------- filters
    async onPreset(key) {
        this.state.filters.preset = key;
        if (key !== "custom") {
            const [from, to] = presetRange(key);
            this.state.filters.date_from = from.toISODate();
            this.state.filters.date_to = to.toISODate();
            await this.load();
        }
    }

    async onDateChange(field, ev) {
        if (!ev.target.value) {
            return;
        }
        this.state.filters.preset = "custom";
        this.state.filters[field] = ev.target.value;
        await this.load();
    }

    async onFilter(field, ev) {
        this.state.filters[field] = ev.target.value;
        if (field === "company_id" && !this.bankOptions.some((b) => b.id === this.state.filters.bank_name)) {
            // The selected bank isn't configured for this hotel: drop it.
            this.state.filters.bank_name = "";
        }
        await this.load();
    }

    /** Banks/gateways are configured per company: only show those of the selected hotel. */
    get bankOptions() {
        const companyId = parseInt(this.state.filters.company_id);
        const banks = this.state.options.banks;
        return companyId ? banks.filter((b) => b.company_ids.includes(companyId)) : banks;
    }

    async resetFilters() {
        Object.assign(this.state.filters, {company_id: 0, currency_id: 0, bank_name: ""});
        await this.onPreset("this_month");
    }

    setChartCurrency(name) {
        this.state.chartCurrency = name;
    }

    // ------------------------------------------------------------ formatting
    fmtAmount(value, digits = 0) {
        return (value || 0).toLocaleString("en-US", {
            minimumFractionDigits: digits,
            maximumFractionDigits: digits,
        });
    }

    fmtCompact(value) {
        return (value || 0).toLocaleString("en-US", {notation: "compact", maximumFractionDigits: 1});
    }

    fmtDate(value) {
        return value ? formatDateTime(deserializeDateTime(value), {format: "dd MMM yyyy HH:mm"}) : "";
    }

    fmtRelative(value) {
        return value ? deserializeDateTime(value).toRelative() : "";
    }

    changeClass(change) {
        if (change === null || change === undefined) {
            return "text-muted";
        }
        return change >= 0 ? "o_sp2_up" : "o_sp2_down";
    }

    changeLabel(change) {
        if (change === null || change === undefined) {
            return "no prior data";
        }
        return `${change >= 0 ? "▲" : "▼"} ${Math.abs(change)}% vs previous period`;
    }

    get periodLabel() {
        const p = this.state.data && this.state.data.period;
        if (!p) {
            return "";
        }
        const f = (d) => DateTime.fromISO(d).toFormat("dd MMM yyyy");
        return `${f(p.date_from)} – ${f(p.date_to)}`;
    }

    get statusRows() {
        const st = this.state.data.status;
        return STATE_ORDER.filter((s) => s in st.counts).map((s) => ({
            key: s,
            label: st.labels[s],
            count: st.counts[s],
            pct: st.total ? Math.round((st.counts[s] / st.total) * 100) : 0,
        }));
    }

    get maxFailure() {
        return Math.max(1, ...this.state.data.failure_reasons.map((r) => r.count));
    }

    currencyColor(name) {
        const all = this.state.options.currencies.map((c) => c.name);
        const idx = all.indexOf(name);
        return SERIES[(idx >= 0 ? idx : 0) % SERIES.length];
    }

    // ------------------------------------------------------------ drill-down
    openTransactions(name, extraDomain = []) {
        this.action.doAction({
            type: "ir.actions.act_window",
            name,
            res_model: "transaction",
            views: [
                [false, "list"],
                [false, "form"],
            ],
            domain: [...this.state.data.base_domain, ...extraDomain],
            target: "current",
        });
    }

    get periodVerifiedDomain() {
        const p = this.state.data.period;
        return [
            ["verified_on", ">=", p.start_utc],
            ["verified_on", "<=", p.end_utc],
        ];
    }

    openCollected(currencyId) {
        this.openTransactions("Collected payments", [
            ["state", "in", COLLECTED_STATES],
            ["currency_id", "=", currencyId],
            ...this.periodVerifiedDomain,
        ]);
    }

    openRefunds(currencyId) {
        this.openTransactions("Refunds", [
            ["state", "in", ["refunded", "partially_refunded"]],
            ["currency_id", "=", currencyId],
            ...this.periodVerifiedDomain,
        ]);
    }

    openState(stateKey) {
        const p = this.state.data.period;
        this.openTransactions(`Links: ${this.state.data.status.labels[stateKey]}`, [
            ["state", "=", stateKey],
            ["created_on", ">=", p.start_utc],
            ["created_on", "<=", p.end_utc],
        ]);
    }

    openExpiring() {
        const now = DateTime.utc();
        const fmt = (d) => d.toFormat("yyyy-MM-dd HH:mm:ss");
        this.openTransactions("Links expiring in 24h", [
            ["state", "in", ["not_processed", "pending"]],
            ["expire_on", ">", fmt(now)],
            ["expire_on", "<=", fmt(now.plus({hours: 24}))],
        ]);
    }

    openRecord(id) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "transaction",
            res_id: id,
            views: [[false, "form"]],
            target: "current",
        });
    }

    // ---------------------------------------------------------------- charts
    destroyCharts() {
        for (const chart of Object.values(this.charts)) {
            chart.destroy();
        }
        this.charts = {};
    }

    cssVar(name, fallback) {
        const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
        return v || fallback;
    }

    baseOptions(extra = {}) {
        const grid = "rgba(133,145,167,0.18)";
        const ink = this.cssVar("--body-color", "#52514e");
        return {
            responsive: true,
            maintainAspectRatio: false,
            animation: {duration: 250},
            plugins: {
                legend: {display: false, labels: {color: ink}},
                tooltip: {
                    callbacks: {
                        label: (ctx) => {
                            const v = ctx.parsed.x !== undefined && extra.indexAxis === "y" ? ctx.parsed.x : ctx.parsed.y;
                            return ` ${ctx.dataset.label}: ${this.fmtAmount(v, 0)}`;
                        },
                    },
                },
            },
            scales: {
                x: {grid: {display: extra.indexAxis === "y", color: grid}, ticks: {color: ink}},
                y: {grid: {display: extra.indexAxis !== "y", color: grid}, ticks: {color: ink}, beginAtZero: true},
            },
            ...extra,
        };
    }

    renderCharts() {
        // Chart.js instruments its data arrays: never hand it OWL reactive proxies.
        const data = toRaw(this.state.data);
        if (!data || typeof Chart === "undefined") {
            return;
        }
        this.destroyCharts();
        const cur = this.state.chartCurrency;
        const color = this.currencyColor(cur);

        // 12-month trend for the selected currency (one axis: amounts only).
        const s = data.trend.series.find((x) => x.currency === cur);
        if (this.trendRef.el && s) {
            this.charts.trend = new Chart(this.trendRef.el, {
                type: "bar",
                data: {
                    labels: data.trend.labels,
                    datasets: [
                        {
                            label: `Collected (${cur})`,
                            data: s.amounts,
                            backgroundColor: color,
                            borderRadius: 4,
                            maxBarThickness: 36,
                        },
                    ],
                },
                options: this.baseOptions({
                    plugins: {
                        legend: {display: false},
                        tooltip: {
                            callbacks: {
                                label: (ctx) =>
                                    ` ${this.fmtAmount(ctx.parsed.y)} ${cur} · ${s.counts[ctx.dataIndex]} payments`,
                            },
                        },
                    },
                    scales: {
                        x: {grid: {display: false}},
                        y: {beginAtZero: true, ticks: {callback: (v) => this.fmtCompact(v)}},
                    },
                }),
            });
        }

        // Link status distribution (count by state for links created in period).
        if (this.statusRef.el) {
            const rows = this.statusRows.filter((r) => r.count);
            this.charts.status = new Chart(this.statusRef.el, {
                type: "doughnut",
                data: {
                    labels: rows.map((r) => r.label),
                    datasets: [
                        {
                            data: rows.map((r) => r.count),
                            backgroundColor: rows.map((r) => STATE_COLORS[r.key]),
                            borderWidth: 2,
                            borderColor: this.cssVar("--o-view-background-color", "#fff"),
                        },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    cutout: "68%",
                    plugins: {legend: {display: false}},
                    onClick: (_e, els) => els.length && this.openState(rows[els[0].index].key),
                },
            });
        }

        // Horizontal bars: amount per hotel / bank in selected currency.
        const hbar = (ref, key, rows, onClick) => {
            const list = rows.filter((r) => r.by_currency[cur]).slice(0, 10);
            if (!ref.el) {
                return;
            }
            this.charts[key] = new Chart(ref.el, {
                type: "bar",
                data: {
                    labels: list.map((r) => r.name),
                    datasets: [
                        {
                            label: cur,
                            data: list.map((r) => r.by_currency[cur]),
                            backgroundColor: color,
                            borderRadius: 4,
                            maxBarThickness: 22,
                        },
                    ],
                },
                options: this.baseOptions({
                    indexAxis: "y",
                    onClick: (_e, els) => els.length && onClick(list[els[0].index]),
                    scales: {
                        x: {beginAtZero: true, ticks: {callback: (v) => this.fmtCompact(v)}},
                        y: {grid: {display: false}},
                    },
                }),
            });
        };
        hbar(this.hotelRef, "hotel", data.by_hotel, async (row) => {
            await this.onFilter("company_id", {target: {value: row.id}});
        });
        hbar(this.bankRef, "bank", data.by_bank, async (row) => {
            if (row.id) {
                this.state.filters.bank_name = row.id;
                await this.load();
            }
        });
    }
}

registry.category("actions").add("sita_payment_integration.DashboardV2", DashboardV2);
