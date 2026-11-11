# -*- coding: utf-8 -*-
"""Server-side aggregation for the enhanced SITA PAY dashboard (v2).

The original OWL dashboard computes everything in the browser with one RPC per
month and per hotel. This model returns everything the v2 dashboard needs in a
single call, using ``_read_group`` so record rules and multi-company rules on
``transaction`` still apply to the current user.
"""
from datetime import datetime, time, timedelta

import pytz
from dateutil.relativedelta import relativedelta

from odoo import api, fields, models

# A transaction that was successfully paid at some point, even if refunded later.
COLLECTED_STATES = ('done', 'partially_refunded', 'refunded')
REFUND_STATES = ('partially_refunded', 'refunded')
OPEN_STATES = ('not_processed', 'pending')


class SitaPayDashboardV2(models.AbstractModel):
    _name = 'sita.pay.dashboard.v2'
    _description = 'SITA PAY Dashboard (v2) data provider'

    # ------------------------------------------------------------------ helpers
    def _to_utc(self, day, end=False):
        """Local date (user tz) -> naive UTC datetime at start/end of day."""
        tz = pytz.timezone(self.env.user.tz or 'Africa/Cairo')
        local = tz.localize(datetime.combine(day, time.max if end else time.min))
        return local.astimezone(pytz.utc).replace(tzinfo=None)

    def _active_companies(self):
        """Hotels = the companies currently active in Odoo's company switcher
        (allowed_company_ids sent by the web client)."""
        return self.env.companies

    def _base_domain(self, filters):
        domain = []
        allowed = self._active_companies().ids
        company_ids = [int(c) for c in (filters.get('company_ids') or []) if c and int(c) in allowed]
        domain.append(('company_id', 'in', company_ids or allowed))
        if filters.get('currency_id'):
            domain.append(('currency_id', '=', int(filters['currency_id'])))
        if filters.get('bank_name'):
            domain.append(('account_id.bank_name', '=', filters['bank_name']))
        return domain

    @staticmethod
    def _pct_change(current, previous):
        if not previous:
            return None
        return round((current - previous) / previous * 100.0, 1)

    # --------------------------------------------------------------- filters
    @api.model
    def get_filter_options(self):
        companies = self._active_companies()
        # Banks / gateways are configured per company in Account Manager, so only
        # offer the active accounts that exist for the active companies.
        Account = self.env['account_manager'].sudo()
        bank_labels = dict(Account._fields['bank_name']._description_selection(self.env))
        banks = {}
        for bank_name, company in Account._read_group(
                [('company_id', 'in', companies.ids), ('bank_name', '!=', False)],
                ['bank_name', 'company_id']):
            entry = banks.setdefault(bank_name, {
                'id': bank_name, 'name': bank_labels.get(bank_name, bank_name), 'company_ids': []})
            entry['company_ids'].append(company.id)
        Tx = self.env['transaction']
        used_currencies = Tx._read_group(
            [('company_id', 'in', companies.ids)], ['currency_id'], ['__count'])
        return {
            'companies': [{'id': c.id, 'name': c.name} for c in companies.sorted('name')],
            'currencies': [{'id': cur.id, 'name': cur.name, 'symbol': cur.symbol}
                           for cur, _count in used_currencies if cur],
            'banks': sorted(banks.values(), key=lambda b: b['name']),
        }

    # ------------------------------------------------------------------ data
    @api.model
    def get_dashboard_data(self, filters):
        filters = filters or {}
        Tx = self.env['transaction']
        today = fields.Date.context_today(self)
        date_from = fields.Date.to_date(filters.get('date_from')) or today.replace(day=1)
        date_to = fields.Date.to_date(filters.get('date_to')) or today
        if date_to < date_from:
            date_from, date_to = date_to, date_from
        span = (date_to - date_from).days + 1
        prev_to = date_from - timedelta(days=1)
        prev_from = prev_to - timedelta(days=span - 1)

        start, end = self._to_utc(date_from), self._to_utc(date_to, end=True)
        p_start, p_end = self._to_utc(prev_from), self._to_utc(prev_to, end=True)
        base = self._base_domain(filters)

        def collected(s, e):
            return base + [('state', 'in', COLLECTED_STATES),
                           ('verified_on', '>=', s), ('verified_on', '<=', e)]

        # ---- KPIs per currency (current vs previous period of same length)
        def by_currency(domain, aggregates):
            return {cur.id: vals for cur, *vals in
                    Tx._read_group(domain, ['currency_id'], aggregates)}

        cur_rows = Tx._read_group(collected(start, end), ['currency_id'],
                                  ['amount:sum', '__count'])
        prev = by_currency(collected(p_start, p_end), ['amount:sum', '__count'])
        refunds = by_currency(
            collected(start, end) + [('state', 'in', REFUND_STATES)],
            ['order_refunded_amount:sum', '__count'])

        kpis = []
        for cur, amount, count in cur_rows:
            if not cur:
                continue
            p_amount, p_count = prev.get(cur.id, (0.0, 0))
            r_amount, r_count = refunds.get(cur.id, (0.0, 0))
            kpis.append({
                'currency_id': cur.id,
                'currency': cur.name,
                'symbol': cur.symbol,
                'amount': amount,
                'count': count,
                'avg_ticket': amount / count if count else 0.0,
                'refunded_amount': r_amount,
                'refunded_count': r_count,
                'net_amount': amount - r_amount,
                'amount_change': self._pct_change(amount, p_amount),
                'count_change': self._pct_change(count, p_count),
                'prev_amount': p_amount,
            })
        kpis.sort(key=lambda k: -k['amount'])

        # ---- Link funnel: links created in period, by current state
        created_domain = base + [('created_on', '>=', start), ('created_on', '<=', end)]
        state_labels = dict(Tx._fields['state']._description_selection(self.env))
        funnel = {s: 0 for s in state_labels}
        for state, count in Tx._read_group(created_domain, ['state'], ['__count']):
            funnel[state] = count
        links_total = sum(funnel.values())
        paid_links = sum(funnel[s] for s in COLLECTED_STATES)
        closed = paid_links + funnel.get('failed', 0) + funnel.get('expired', 0)
        status = {
            'labels': state_labels,
            'counts': funnel,
            'total': links_total,
            'success_rate': round(paid_links / closed * 100.0, 1) if closed else None,
            'conversion_rate': round(paid_links / links_total * 100.0, 1) if links_total else None,
        }

        # ---- 12-month trend (ending at date_to's month), per currency
        trend_start_day = (date_to.replace(day=1) - relativedelta(months=11))
        trend_rows = Tx._read_group(
            base + [('state', 'in', COLLECTED_STATES),
                    ('verified_on', '>=', self._to_utc(trend_start_day)),
                    ('verified_on', '<=', end)],
            ['verified_on:month', 'currency_id'], ['amount:sum', '__count'])
        months = [trend_start_day + relativedelta(months=i) for i in range(12)]
        month_keys = [m.strftime('%Y-%m') for m in months]
        series = {}
        for month, cur, amount, count in trend_rows:
            if not cur or not month:
                continue
            key = month.strftime('%Y-%m')
            s = series.setdefault(cur.id, {'currency': cur.name,
                                           'amounts': [0.0] * 12, 'counts': [0] * 12})
            if key in month_keys:
                idx = month_keys.index(key)
                s['amounts'][idx] += amount
                s['counts'][idx] += count
        trend = {
            'labels': [m.strftime('%b %Y') for m in months],
            'series': sorted(series.values(), key=lambda s: -sum(s['amounts'])),
        }

        # ---- Breakdown by hotel and by bank/gateway, per currency
        def breakdown(groupby, key_fn):
            rows = Tx._read_group(collected(start, end), [groupby, 'currency_id'],
                                  ['amount:sum', '__count'])
            out = {}
            for key, cur, amount, count in rows:
                if not cur:
                    continue
                key_id, label = key_fn(key)
                entry = out.setdefault(key_id, {'id': key_id, 'name': label,
                                                'by_currency': {}, 'count': 0})
                entry['by_currency'][cur.name] = entry['by_currency'].get(cur.name, 0.0) + amount
                entry['count'] += count
            return sorted(out.values(), key=lambda e: -e['count'])

        by_hotel = breakdown('company_id', lambda c: (c.id, c.name or 'Undefined'))
        bank_labels = dict(self.env['account_manager']._fields['bank_name']
                           ._description_selection(self.env))
        by_bank = breakdown('account_id', lambda a: (
            a.bank_name or False, bank_labels.get(a.bank_name, 'Undefined')))

        # ---- Failure reasons in period
        failures = Tx._read_group(
            base + [('state', '=', 'failed'),
                    '|', '&', ('failed_on', '>=', start), ('failed_on', '<=', end),
                    '&', '&', ('failed_on', '=', False),
                    ('created_on', '>=', start), ('created_on', '<=', end)],
            ['error_cause'], ['__count'], order='__count desc', limit=6)
        failure_reasons = [{'reason': cause or 'Not reported', 'count': count}
                           for cause, count in failures]

        # ---- Action items: open links expiring in next 24h
        now = fields.Datetime.now()
        expiring_domain = base + [('state', 'in', OPEN_STATES),
                                  ('expire_on', '>', now),
                                  ('expire_on', '<=', now + timedelta(hours=24))]
        expiring = Tx.search(expiring_domain, order='expire_on asc', limit=8)

        recent = Tx.search(collected(start, end), order='verified_on desc', limit=8)

        def tx_row(t):
            return {
                'id': t.id, 'name': t.name, 'guest': t.client_name or '',
                'hotel': t.company_id.name, 'amount': t.amount,
                'currency': t.currency_id.name, 'bank': t.bank_name or '',
                'state': t.state, 'state_label': state_labels.get(t.state, t.state),
                'verified_on': fields.Datetime.to_string(t.verified_on) if t.verified_on else False,
                'expire_on': fields.Datetime.to_string(t.expire_on) if t.expire_on else False,
            }

        return {
            'period': {
                'date_from': fields.Date.to_string(date_from),
                'date_to': fields.Date.to_string(date_to),
                'prev_from': fields.Date.to_string(prev_from),
                'prev_to': fields.Date.to_string(prev_to),
                'start_utc': fields.Datetime.to_string(start),
                'end_utc': fields.Datetime.to_string(end),
            },
            'kpis': kpis,
            'status': status,
            'trend': trend,
            'by_hotel': by_hotel,
            'by_bank': by_bank,
            'failure_reasons': failure_reasons,
            'expiring': [tx_row(t) for t in expiring],
            'expiring_count': Tx.search_count(expiring_domain),
            'recent': [tx_row(t) for t in recent],
            'base_domain': base,
        }
