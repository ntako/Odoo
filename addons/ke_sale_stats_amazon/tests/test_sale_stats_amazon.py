"""
Statistiche ↔ Amazon (2026-12-29): commissione stimata dall'annuncio, resi Amazon registrati una volta
sola e contati sulla riga, team dei marketplace nel canale Amazon, transito come merce in viaggio.
"""
from datetime import datetime

from odoo.tests.common import TransactionCase, tagged

from odoo.addons.ke_amazon_sync.services.sync_engine import SyncEngine
from odoo.addons.ke_amazon_sync.tests.common import no_commit
from odoo.addons.ke_sale_stats.services import stats


class _Client:
    def __init__(self, marketplace_id):
        self.marketplace_id = marketplace_id


@tagged('post_install', '-at_install')
class TestSaleStatsAmazon(TransactionCase):

    def setUp(self):
        super().setUp()
        self.today = stats.local_today(self.env)
        self.mp = self.env.ref('ke_amazon_sync.amazon_marketplace_it')
        self.mp.active = True
        self.team = self.mp._sales_team()
        self.team.ke_channel_id = False
        self.product = self.env['product.product'].create({
            'name': 'ZZ Esca', 'default_code': 'ZZ-ESCA', 'type': 'consu', 'is_storable': True,
            'standard_price': 3.0})
        self.Listing = self.env['ke.amazon.listing']
        self.listing = self.Listing.create({
            'product_id': self.product.id, 'marketplace_id': self.mp.id, 'sku': 'ZZ-ESCA+',
            'fee_total': 2.5, 'fee_date': datetime.now()})
        partner = self.env['res.partner'].create({'name': 'Amazon Customer'})
        self.order = self.env['sale.order'].create({
            'partner_id': partner.id, 'team_id': self.team.id, 'x_amazon_order_id': '405-ZZ-1',
            'x_amazon_marketplace_id': self.mp.id,
            'order_line': [(0, 0, {'product_id': self.product.id, 'product_uom_qty': 2, 'price_unit': 10.0,
                                   'x_amazon_sku': 'ZZ-ESCA+'})],
        })
        self.order.action_confirm()
        self.order.date_order = datetime(self.today.year, self.today.month, self.today.day, 12, 0)
        self.env['ke.sale.channel']._ke_assign()

    def test_team_channel_and_fee(self):
        amazon = self.env.ref('ke_sale_stats.channel_amazon')
        self.assertEqual(self.team.ke_channel_id, amazon)
        self.assertTrue(amazon.warehouse_ids or not self.env.company.amazon_fba_warehouse_id)
        row = stats.sales_summary(self.env, self.today, 30, [amazon.id])[self.product.id]
        self.assertAlmostEqual(row['fee'], 5.0, msg='2,5 € × 2 pezzi')
        self.assertAlmostEqual(row['margin'], 20.0 - 6.0 - 5.0)
        # Stima con errore: non vale, la riga torna "senza commissione".
        self.listing.fee_error = 'QuotaExceeded'
        row = stats.sales_summary(self.env, self.today, 30, [amazon.id])[self.product.id]
        self.assertEqual(row['lines_no_fee'], 1)
        self.assertIsNone(row['margin'])
        # Un altro annuncio della stessa variante sul marketplace (SKU senza "+") con stima valida.
        self.Listing.create({'product_id': self.product.id, 'marketplace_id': self.mp.id, 'sku': 'ZZ-ESCA',
                             'fee_total': 3.0, 'fee_date': datetime.now()})
        row = stats.sales_summary(self.env, self.today, 30, [amazon.id])[self.product.id]
        self.assertAlmostEqual(row['fee'], 6.0)

    def test_returns_once_and_on_line(self):
        engine = SyncEngine(self.env, _Client(self.mp.marketplace_id))
        self.enterContext(no_commit(self.env))
        log = self.env['ke.amazon.sync.log'].create({'name': 'ZZ resi', 'sync_type': 'returns'})
        rows = [
            {'order-id': '405-ZZ-1', 'sku': 'ZZ-ESCA+', 'asin': 'B0ZZ', 'quantity': '1',
             'return-date': '2026-12-20T10:00:00+00:00', 'license-plate-number': 'LPNZZ1',
             'detailed-disposition': 'SELLABLE', 'reason': 'UNWANTED_ITEM'},
            {'order-id': '999-NON-IN-ODOO', 'sku': 'ZZ-ESCA+', 'quantity': '1',
             'return-date': '2026-12-21T10:00:00+00:00', 'license-plate-number': 'LPNZZ2'},
        ]
        self.assertEqual(engine.process_returns_report_rows(log, rows), (1, 1, 0))
        Return = self.env['ke.amazon.return']
        ret = Return.search([('amazon_order_id', '=', '405-ZZ-1')])
        self.assertEqual(ret.sale_line_id, self.order.order_line)
        self.assertEqual(ret.quantity, 1)
        self.assertTrue(self.order.x_amazon_has_return)
        orphan = Return.search([('amazon_order_id', '=', '999-NON-IN-ODOO')])
        self.assertEqual(orphan.product_id, self.product, 'ordine non in Odoo: prodotto dallo SKU')
        notes = len(self.order.message_ids)
        # Rilanciato (o arrivato dal report di un altro marketplace del pool): nessun doppione, nessuna nota.
        self.assertEqual(engine.process_returns_report_rows(log, rows), (0, 0, 0))
        self.assertEqual(Return.search_count([('amazon_order_id', 'in', ['405-ZZ-1', '999-NON-IN-ODOO'])]), 2)
        self.assertEqual(len(self.order.message_ids), notes)
        row = stats.sales_summary(self.env, self.today, 30)[self.product.id]
        self.assertEqual(row['returned'], 1)

    def test_transit_and_source(self):
        params = self.env['ir.config_parameter'].sudo()
        fba = self.env['stock.warehouse'].create({'name': 'ZZ FBA', 'code': 'ZZF'})
        self.env.company.amazon_fba_warehouse_id = fba
        transit = self.env['stock.location'].create({
            'name': 'In transito verso Amazon', 'usage': 'internal', 'location_id': fba.view_location_id.id})
        params.set_param('ke_amazon_sync.transit_location_id', transit.id)
        self.env['ke.sale.channel']._ke_assign()
        self.assertTrue(transit.ke_stats_transit)
        Stock = self.env['ke.sale.stats.stock']
        self.assertEqual(Stock._ke_stock_source(fba), 'external')
        main = self.env['stock.warehouse'].search([('id', '!=', fba.id)], limit=1)
        self.assertEqual(Stock._ke_stock_source(main), 'odoo')
