from odoo import api, fields, models

from ..services import stats

PERIODS = [('7', '7 giorni'), ('30', '30 giorni'), ('90', '90 giorni')]


class SaleStatsReport(models.TransientModel):
    """
    "Andamento vendite" (2026-12-29): si scelgono canali, team, livello e periodo, "Calcola" apre l'elenco
    (ke.sale.stats.report.line), con ricerca, raggruppamenti ed esportazione. Tutti i numeri vengono da
    services/stats.py.
    """
    _name = 'ke.sale.stats.report'
    _description = 'Andamento vendite'

    date_to = fields.Date('Fino al', required=True, default=lambda self: stats.local_today(self.env),
                          help='Ultimo giorno compreso: "7 giorni" sono questo giorno e i 6 prima.')
    channel_ids = fields.Many2many('ke.sale.channel', string='Canali', help='Vuoto: tutti i canali.')
    team_ids = fields.Many2many('crm.team', string='Team (marketplace)',
                                help='Vuoto: tutti i team dei canali scelti. Es. solo Amazon IT.')
    level = fields.Selection([('variant', 'Variante'), ('template', 'Modello')], string='Livello',
                             required=True, default='variant',
                             help='Variante: ogni colore e misura a sé, come si riordina. Modello: le varianti '
                                  'insieme, per vedere la tendenza dell\'articolo.')
    period = fields.Selection(PERIODS, string='Periodo per ricavi e margini', required=True, default='30')
    line_ids = fields.One2many('ke.sale.stats.report.line', 'report_id', string='Righe')

    def _ke_product_info(self, keys):
        """{chiave: codice, fornitore, categoria} delle varianti (o dei modelli), letti tutti insieme."""
        if self.level == 'variant':
            records = self.env['product.product'].with_context(active_test=False).browse(keys)
        else:
            records = self.env['product.template'].with_context(active_test=False).browse(keys)
        info = {}
        for rec in records:
            tmpl = rec if self.level == 'template' else rec.product_tmpl_id
            info[rec.id] = {'default_code': rec.default_code or False,
                            'seller_id': tmpl.seller_ids[:1].partner_id.id or False,
                            'categ_id': tmpl.categ_id.id or False}
        return info

    def action_compute(self):
        self.ensure_one()
        self.line_ids.unlink()
        period = int(self.period)
        sales = stats.sales_summary(self.env, self.date_to, period, self.channel_ids.ids, self.team_ids.ids,
                                    self.level)
        channels = self.channel_ids or self.env['ke.sale.channel'].search([])
        has_fees = any(channels.mapped('has_fees'))
        if self.level == 'variant':
            product_ids = list(sales)
        else:
            product_ids = self.env['product.product'].with_context(active_test=False).search(
                [('product_tmpl_id', 'in', list(sales))]).ids
        warehouses = stats.sale_warehouse_ids(self.env, self.channel_ids.ids)
        stock = stats.stock_split(self.env, product_ids, warehouses, self.level)
        info = self._ke_product_info(list(sales))
        vals = []
        for key, row in sales.items():
            stock_sales, stock_other, stock_transit = stock.get(key, (0.0, 0.0, 0.0))
            revenue = row['revenue']
            margin = row['margin']
            vals.append({
                'report_id': self.id,
                'product_id': key if self.level == 'variant' else False,
                'product_tmpl_id': row['product_tmpl_id'],
                **info.get(key, {}),
                **{f'orders_{n}': row[f'orders_{n}'] for n in stats.WINDOWS},
                **{f'qty_{n}': row[f'qty_{n}'] for n in stats.WINDOWS},
                'qty_day': row['qty_day'],
                'qty_period': row['qty_period'],
                'revenue': revenue,
                'cost': row['cost'] if not row['lines_no_cost'] else 0.0,
                'fee': row['fee'] if not row['lines_no_fee'] else 0.0,
                'margin': margin or 0.0,
                'margin_ok': margin is not None,
                'margin_pct': (margin / revenue * 100.0) if margin is not None and revenue else 0.0,
                'returned': row['returned'],
                'return_pct': (row['returned'] / row['qty_period'] * 100.0) if row['qty_period'] else 0.0,
                'no_cost': bool(row['lines_no_cost']),
                'no_fee': bool(row['lines_no_fee']) and has_fees,
                'level': row['level'],
                'stock_sales': stock_sales,
                'stock_other': stock_other,
                'stock_transit': stock_transit,
            })
        self.env['ke.sale.stats.report.line']._ke_insert(vals)
        filters = ', '.join(self.channel_ids.mapped('name') + self.team_ids.mapped('name')) or 'tutti i canali'
        return {
            'type': 'ir.actions.act_window',
            'name': 'Andamento vendite — %s (%s, al %s)' % (
                filters, dict(self._fields['level'].selection)[self.level], self.date_to.strftime('%d/%m/%Y')),
            'res_model': 'ke.sale.stats.report.line',
            'view_mode': 'list',
            'domain': [('report_id', '=', self.id)],
            'context': {'ke_period': self.period},
            'target': 'current',
        }


class SaleStatsReportLine(models.TransientModel):
    _name = 'ke.sale.stats.report.line'
    _description = 'Andamento vendite (riga)'
    _order = 'orders_30 desc, qty_30 desc, id'

    report_id = fields.Many2one('ke.sale.stats.report', required=True, ondelete='cascade', index=True)
    product_id = fields.Many2one('product.product', string='Variante', readonly=True)
    product_tmpl_id = fields.Many2one('product.template', string='Prodotto', readonly=True)
    default_code = fields.Char('Codice', readonly=True)
    seller_id = fields.Many2one('res.partner', string='Fornitore', readonly=True)
    categ_id = fields.Many2one('product.category', string='Categoria', readonly=True)

    orders_7 = fields.Integer('Ordini 7 gg', readonly=True)
    orders_30 = fields.Integer('Ordini 30 gg', readonly=True)
    orders_90 = fields.Integer('Ordini 90 gg', readonly=True)
    qty_7 = fields.Float('Pezzi 7 gg', readonly=True)
    qty_30 = fields.Float('Pezzi 30 gg', readonly=True)
    qty_90 = fields.Float('Pezzi 90 gg', readonly=True)
    qty_day = fields.Float('Pezzi al giorno', readonly=True, digits=(16, 2),
                           help='Pezzi degli ultimi 30 giorni ÷ 30, tutti i giorni, anche quelli senza giacenza. '
                                'La velocità sui soli giorni disponibili arriverà con lo storico delle giacenze.')
    qty_period = fields.Float('Pezzi nel periodo', readonly=True)
    revenue = fields.Float('Ricavo', readonly=True)
    cost = fields.Float('Costo', readonly=True, help='Zero se qualche riga del periodo non ha il costo (vedi "Senza costo").')
    fee = fields.Float('Commissioni stimate', readonly=True)
    margin = fields.Float('Margine operativo stimato', readonly=True,
                          help='Ricavo − costo − commissioni stimate del periodo. Zero e "Margine calcolabile" spento '
                               'se manca il costo o la commissione di qualche riga. Non comprende stoccaggio, '
                               'pubblicità, spedizione e resi.')
    margin_ok = fields.Boolean('Margine calcolabile', readonly=True)
    margin_pct = fields.Float('Margine %', readonly=True, digits=(16, 1), aggregator='avg')
    returned = fields.Float('Resi', readonly=True, help='Pezzi resi delle vendite del periodo.')
    return_pct = fields.Float('Resi %', readonly=True, digits=(16, 1), aggregator='avg')
    no_cost = fields.Boolean('Senza costo', readonly=True)
    no_fee = fields.Boolean('Senza commissione', readonly=True)
    level = fields.Selection(stats.LEVELS, string='Dati', readonly=True,
                             help='Ordini degli ultimi 90 giorni: meno di 5 insufficienti, da 5 a 9 indicativi, '
                                  '10 o più analizzabili.')
    stock_sales = fields.Float('Giacenza del canale', readonly=True,
                               help='Giacenza nei magazzini di vendita dei canali scelti (Amazon: FBA), senza la merce '
                                    'in viaggio.')
    stock_other = fields.Float('Altri magazzini', readonly=True, help='Giacenza negli altri magazzini (es. Cavallino).')
    stock_transit = fields.Float('In viaggio', readonly=True, help='Merce spedita, non ancora vendibile.')

    @api.model
    def _ke_insert(self, vals_list):
        """
        Righe del report scritte con un solo INSERT (2026-12-31): con 3.000 prodotti la create() dell'ORM
        prendeva quasi tutto il tempo di "Calcola" (4,5 s su 4,8 in locale). Le righe sono transitorie e
        nessuno le modifica: niente calcoli né controlli da fare riga per riga. Ogni colonna passa come array
        tipizzato (unnest), con i tipi del database presi dai campi.
        """
        if not vals_list:
            return
        names = sorted({k for vals in vals_list for k in vals})
        now = fields.Datetime.now()
        uid = self.env.uid
        columns, arrays, casts = [], [], []
        for name in names:
            field = self._fields[name]
            columns.append(name)
            arrays.append([field.convert_to_column(vals.get(name, False), self, vals) for vals in vals_list])
            casts.append(f'%s::{field.column_type[1]}[]')
        for name, value in (('create_uid', uid), ('write_uid', uid), ('create_date', now), ('write_date', now)):
            columns.append(name)
            arrays.append([value] * len(vals_list))
            casts.append(f'%s::{self._fields[name].column_type[1]}[]')
        self.flush_model()
        self.env.cr.execute(
            f'INSERT INTO {self._table} ({", ".join(columns)}) SELECT * FROM unnest({", ".join(casts)})', arrays)
        self.invalidate_model()
