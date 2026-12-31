"""
Statistiche di vendita (2026-12-29): finestre 7/30/90 giorni, margine "non calcolabile" senza costo o
senza commissione, canali e team, giacenza del canale / altri magazzini / in viaggio, giacenze serali.
"""
from datetime import datetime, timedelta

from odoo.tests.common import TransactionCase, tagged

from odoo.addons.ke_sale_stats.services import stats


@tagged('post_install', '-at_install')
class TestSaleStats(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.today = stats.local_today(cls.env)
        cls.Channel = cls.env['ke.sale.channel']
        cls.fee_channel = cls.Channel.create({'name': 'ZZ Marketplace', 'code': 'zz_mkt', 'has_fees': True})
        cls.site = cls.Channel.create({'name': 'ZZ Negozio', 'code': 'zz_site', 'name_hints': 'zznegozio'})
        cls.team_mkt = cls.env['crm.team'].create({'name': 'ZZ Mkt IT', 'ke_channel_id': cls.fee_channel.id})
        cls.team_site = cls.env['crm.team'].create({'name': 'ZZNegozio online'})
        cls.wh_main = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1)
        cls.wh_mkt = cls.env['stock.warehouse'].create({'name': 'ZZ Deposito mkt', 'code': 'ZZM'})
        cls.fee_channel.warehouse_ids = cls.wh_mkt
        cls.site.warehouse_ids = cls.wh_main
        cls.transit = cls.env['stock.location'].create({
            'name': 'ZZ In viaggio', 'usage': 'internal', 'location_id': cls.wh_mkt.view_location_id.id,
            'ke_stats_transit': True})
        cls.partner = cls.env['res.partner'].create({'name': 'ZZ Cliente'})
        attr = cls.env['product.attribute'].create({'name': 'ZZ Colore'})
        values = cls.env['product.attribute.value'].create(
            [{'name': n, 'attribute_id': attr.id} for n in ('Rosso', 'Blu')])
        cls.tmpl = cls.env['product.template'].create({
            'name': 'ZZ Artificiale', 'type': 'consu', 'is_storable': True, 'list_price': 10.0,
            'attribute_line_ids': [(0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, values.ids)]})],
        })
        cls.red, cls.blue = cls.tmpl.product_variant_ids
        cls.red.standard_price = 4.0
        cls.nocost = cls.env['product.product'].create({'name': 'ZZ Senza costo', 'type': 'consu',
                                                        'is_storable': True})
        cls.ship = cls.env['product.product'].create({'name': 'ZZ Spedizione', 'type': 'service'})

    def _order(self, team, lines, days_ago=0, confirm=True):
        order = self.env['sale.order'].create({
            'partner_id': self.partner.id, 'team_id': team.id,
            'order_line': [(0, 0, {'product_id': p.id, 'product_uom_qty': q, 'price_unit': price})
                           for p, q, price in lines],
        })
        if confirm:
            order.action_confirm()
        # Mezzogiorno UTC del giorno voluto: lo stesso giorno anche a Roma.
        day = self.today - timedelta(days=days_ago)
        order.date_order = datetime(day.year, day.month, day.day, 12, 0)
        return order

    def test_windows_margin_and_channels(self):
        self._order(self.team_site, [(self.red, 2, 10.0), (self.ship, 1, 5.0)], days_ago=0)
        self._order(self.team_site, [(self.red, 1, 10.0)], days_ago=10)
        self._order(self.team_site, [(self.red, 3, 10.0)], days_ago=60)
        self._order(self.team_site, [(self.red, 9, 10.0)], days_ago=120)   # fuori dai 90 giorni
        self._order(self.team_site, [(self.red, 5, 10.0)], days_ago=1, confirm=False)  # preventivo: non conta
        self.env['ke.sale.channel']._ke_assign()
        self.assertEqual(self.team_site.ke_channel_id, self.site, 'team riconosciuto dal nome')
        row = stats.sales_summary(self.env, self.today, 30, [self.site.id])[self.red.id]
        self.assertEqual((row['orders_7'], row['orders_30'], row['orders_90']), (1, 2, 3))
        self.assertEqual((row['qty_7'], row['qty_30'], row['qty_90']), (2, 3, 6))
        self.assertAlmostEqual(row['revenue'], 30.0)
        self.assertAlmostEqual(row['cost'], 12.0)
        self.assertEqual(row['fee'], 0, 'canale senza commissioni: zero, non mancante')
        self.assertAlmostEqual(row['margin'], 18.0)
        self.assertEqual(row['level'], 'insufficient')
        self.assertNotIn(self.ship.id, stats.sales_summary(self.env, self.today, 30), 'servizi esclusi')

    def test_margin_not_computable(self):
        self._order(self.team_site, [(self.nocost, 1, 10.0)])
        self._order(self.team_mkt, [(self.red, 1, 10.0)])
        sales = stats.sales_summary(self.env, self.today, 30)
        self.assertIsNone(sales[self.nocost.id]['margin'], 'senza costo')
        self.assertEqual(sales[self.nocost.id]['lines_no_cost'], 1)
        self.assertIsNone(sales[self.red.id]['margin'], 'canale con commissioni e nessuna stima')
        self.assertEqual(sales[self.red.id]['lines_no_fee'], 1)
        line = self.env['ke.sale.stats.line'].search([('product_id', '=', self.nocost.id)])
        self.assertFalse(line.margin)
        self.assertEqual(line.no_cost, 1)

    def test_level_and_team_filter(self):
        for i in range(10):
            self._order(self.team_mkt if i % 2 else self.team_site, [(self.blue, 1, 8.0)], days_ago=i)
        self.assertEqual(stats.sales_summary(self.env, self.today)[self.blue.id]['level'], 'ok')
        only_mkt = stats.sales_summary(self.env, self.today, team_ids=[self.team_mkt.id])[self.blue.id]
        self.assertEqual((only_mkt['orders_90'], only_mkt['level']), (5, 'indicative'))
        by_model = stats.sales_summary(self.env, self.today, level='template')
        self.assertEqual(by_model[self.tmpl.id]['orders_90'], 10)

    def _put(self, product, location, qty):
        self.env['stock.quant']._update_available_quantity(product, location, qty)

    def test_report_stock_split(self):
        self._order(self.team_mkt, [(self.red, 1, 10.0)])
        self._order(self.team_site, [(self.blue, 1, 10.0)])
        self._put(self.red, self.wh_mkt.lot_stock_id, 7)
        self._put(self.red, self.wh_main.lot_stock_id, 20)
        self._put(self.red, self.transit, 3)
        report = self.env['ke.sale.stats.report'].create({'channel_ids': [(6, 0, self.fee_channel.ids)]})
        action = report.action_compute()
        lines = self.env['ke.sale.stats.report.line'].search(action['domain'])
        self.assertEqual(lines.product_id, self.red, 'solo le vendite del canale scelto')
        self.assertEqual(lines.categ_id, self.tmpl.categ_id, 'categoria scritta con l\'INSERT unico')
        self.assertEqual(lines.create_uid, self.env.user)
        self.assertEqual((lines.stock_sales, lines.stock_other, lines.stock_transit), (7, 20, 3))
        self.assertFalse(lines.margin_ok)
        self.assertTrue(lines.no_fee)
        model = self.env['ke.sale.stats.report'].create({'level': 'template'})
        lines = self.env['ke.sale.stats.report.line'].search(model.action_compute()['domain'])
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines.product_tmpl_id, self.tmpl)
        self.assertEqual(lines.orders_30, 2)
        self.assertEqual(lines.stock_transit, 3)
        self.assertEqual(lines.stock_sales + lines.stock_other, 27, 'tutti i canali: entrambi i magazzini di vendita')
        self.assertTrue(self.env['ke.sale.stats.report.line'].search(
            self.env.ref('ke_sale_stats.action_sale_stats_report_default').run()['domain']))

    def test_snapshot(self):
        Stock = self.env['ke.sale.stats.stock']
        self._order(self.team_site, [(self.blue, 1, 10.0)], days_ago=5)
        self._put(self.red, self.wh_mkt.lot_stock_id, 4)
        self._put(self.red, self.transit, 2)
        yesterday = self.today - timedelta(days=1)
        stats.write_snapshot(self.env, yesterday)
        red = Stock.search([('date', '=', yesterday), ('product_id', '=', self.red.id)])
        self.assertEqual([(r.warehouse_id, r.qty, r.qty_transit) for r in red], [(self.wh_mkt, 4, 2)])
        blue = Stock.search([('date', '=', yesterday), ('product_id', '=', self.blue.id)])
        self.assertEqual(set(blue.warehouse_id.ids), {self.wh_main.id, self.wh_mkt.id},
                         'venduto e senza giacenza: zero nei magazzini di vendita')
        self.assertFalse(any(blue.mapped('qty')))
        # Il giorno dopo il rosso è finito: c'è la riga a zero (l'esaurimento), non manca.
        self._put(self.red, self.wh_mkt.lot_stock_id, -4)
        self._put(self.red, self.transit, -2)
        Stock._cron_snapshot()
        red = Stock.search([('date', '=', self.today), ('product_id', '=', self.red.id)])
        self.assertEqual([(r.warehouse_id, r.qty, r.qty_transit) for r in red], [(self.wh_mkt, 0, 0)])
        count = Stock.search_count([('date', '=', self.today)])
        Stock._cron_snapshot()
        self.assertEqual(Stock.search_count([('date', '=', self.today)]), count, 'rilanciato: sostituisce')

    def test_fill_missing_costs(self):
        order = self._order(self.team_site, [(self.nocost, 2, 10.0), (self.red, 1, 10.0)])
        line_nocost = order.order_line.filtered(lambda l: l.product_id == self.nocost)
        line_red = order.order_line.filtered(lambda l: l.product_id == self.red)
        self.assertEqual(line_nocost.purchase_price, 0)
        line_red.purchase_price = 3.0  # costo storico: non va toccato
        draft = self._order(self.team_site, [(self.nocost, 1, 10.0)], confirm=False)

        wiz = self.env['ke.sale.stats.cost.fill'].create({})
        self.assertGreaterEqual(wiz.products_missing, 1)
        self.nocost.standard_price = 2.5
        wiz = self.env['ke.sale.stats.cost.fill'].create({})
        self.assertGreaterEqual(wiz.lines_to_fill, 1)
        wiz.action_apply()
        self.assertEqual(wiz.state, 'done')
        self.assertGreaterEqual(wiz.done, 1)
        self.assertEqual(line_nocost.purchase_price, 2.5)
        self.assertEqual(line_red.purchase_price, 3.0)
        self.assertEqual(draft.order_line.purchase_price, 0)  # bozze escluse
        self.env['ke.sale.stats.line']._ke_refresh_pending()
        stat = self.env['ke.sale.stats.line'].search([('order_id', '=', order.id),
                                                      ('product_id', '=', self.nocost.id)])
        self.assertAlmostEqual(stat.cost, 5.0)
        self.assertFalse(stat.no_cost)

    def _stat(self, order):
        return self.env['ke.sale.stats.line'].search([('order_id', '=', order.id)])

    def test_saved_table_follows_changes(self):
        """Tabella salvata (2026-12-31): le modifiche arrivano dalla coda, la ricostruzione dà lo stesso."""
        Line = self.env['ke.sale.stats.line']
        Queue = self.env['ke.sale.stats.queue']
        order = self._order(self.team_mkt, [(self.red, 2, 10.0), (self.ship, 1, 5.0)])
        self.assertTrue(Queue.search_count([('order_id', '=', order.id)]), 'ordine nuovo in coda')
        self.assertFalse(self._stat(order), 'non ancora ricalcolato')
        self.assertGreaterEqual(Line._cron_refresh(), 1)
        self.assertFalse(Queue.search_count([('order_id', '=', order.id)]), 'coda svuotata')
        stat = self._stat(order)
        self.assertEqual((stat.product_id, stat.qty, stat.channel_id), (self.red, 2, self.fee_channel),
                         'solo le merci, con il canale del team')
        self.assertAlmostEqual(stat.revenue, 20.0)
        # Quantità cambiata sulla riga.
        order.order_line.filtered(lambda l: l.product_id == self.red).product_uom_qty = 3
        Line._ke_refresh_pending()
        self.assertEqual(self._stat(order).qty, 3)
        # Canale del team cambiato: gli ordini del team seguono.
        self.team_mkt.ke_channel_id = self.site
        Line._ke_refresh_pending()
        self.assertEqual(self._stat(order).channel_id, self.site)
        # Categoria del prodotto cambiata.
        categ = self.env['product.category'].create({'name': 'ZZ Esche'})
        self.tmpl.categ_id = categ
        Line._ke_refresh_pending()
        self.assertEqual(self._stat(order).categ_id, categ)
        before = sorted((l.sale_line_id.id, l.qty, l.revenue, l.channel_id.id, l.categ_id.id) for l in Line.search([]))
        Line._ke_rebuild()
        after = sorted((l.sale_line_id.id, l.qty, l.revenue, l.channel_id.id, l.categ_id.id) for l in Line.search([]))
        self.assertEqual(before, after, 'ricostruzione completa uguale al ricalcolo per ordine')
        # Ordine annullato: esce dalle statistiche.
        order._action_cancel()
        Line._ke_refresh_pending()
        self.assertFalse(self._stat(order))
        # Riga cancellata da un preventivo rimesso in bozza e riconfermato.
        order.action_draft()
        order.order_line.filtered(lambda l: l.product_id == self.red).unlink()
        order.order_line = [(0, 0, {'product_id': self.blue.id, 'product_uom_qty': 1, 'price_unit': 8.0})]
        order.action_confirm()
        Line._ke_refresh_pending()
        self.assertEqual(self._stat(order).product_id, self.blue)

    def test_open_analysis_refreshes(self):
        order = self._order(self.team_site, [(self.red, 1, 10.0)])
        action = self.env.ref('ke_sale_stats.action_sale_stats_line_open').run()
        self.assertEqual(action['res_model'], 'ke.sale.stats.line')
        self.assertTrue(self._stat(order), 'aprendo l\'analisi gli ordini in coda sono già ricalcolati')
        # Un venditore qualsiasi (non l'amministratore dei test) deve poter aprire la voce di menu.
        seller = self.env['res.users'].create({
            'name': 'ZZ Venditore', 'login': 'zz_venditore',
            'group_ids': [(6, 0, [self.env.ref('sales_team.group_sale_salesman').id])]})
        action = self.env.ref('ke_sale_stats.action_sale_stats_line_open').with_user(seller).run()
        self.assertEqual(action['res_model'], 'ke.sale.stats.line')
        report = self.env['ke.sale.stats.report'].with_user(seller).create({})
        self.assertTrue(report.action_compute()['domain'], 'Andamento vendite anche per il venditore')
