"""
Quantità FBM inviata ad Amazon (2026-12-18): giacenza del magazzino FBM meno i
riservati meno il margine di sicurezza, uguale in tutti i percorsi; con scorta
unica (FBM = Generale) Amazon non scrive la giacenza fisica. Nessuna chiamata
Amazon: client finto scritto a mano.
"""
from unittest.mock import patch

from odoo.tests.common import TransactionCase, tagged

from odoo.addons.ke_amazon_sync.services.fbm_quantity import fbm_qty, fbm_qty_by_variant
from odoo.addons.ke_amazon_sync.services.sync_engine import SyncEngine
from .common import no_commit


class _QtyClient:
    def __init__(self, marketplace_id=None):
        self.marketplace_id = marketplace_id
        self.sent = {}

    def patch_quantity(self, sku, product_type, qty):
        self.sent[sku] = qty


@tagged('post_install', '-at_install')
class TestFbmQuantity(TransactionCase):

    def setUp(self):
        super().setUp()
        Warehouse = self.env['stock.warehouse']
        self.main = Warehouse.create({'name': 'ZZ Sede', 'code': 'ZZSE'})
        self.other = Warehouse.create({'name': 'ZZ Altro', 'code': 'ZZAL'})
        company = self.env.company
        company.amazon_default_warehouse_id = self.main
        company.amazon_fbm_warehouse_id = self.main
        self.env['ir.config_parameter'].sudo().search([('key', '=', 'ke_amazon_sync.fbm_safety_qty')]).unlink()
        self.product = self._product('ZZ-FBM-1')

    def _product(self, sku):
        return self.env['product.template'].create({
            'name': sku, 'type': 'consu', 'is_storable': True, 'default_code': sku,
            'x_amazon_sku': sku, 'x_amazon_asin': 'B0' + sku.replace('-', ''), 'x_amazon_fulfillment': 'fbm',
            'x_amazon_product_type': 'PRODUCT', 'x_amazon_sync_qty': True, 'x_amazon_sync_price': False,
        }).product_variant_id

    def _stock(self, qty, warehouse=None, product=None):
        self.env['stock.quant']._update_available_quantity(
            product or self.product, (warehouse or self.main).lot_stock_id, qty)

    def _sell(self, qty):
        order = self.env['sale.order'].create({
            'partner_id': self.env['res.partner'].create({'name': 'ZZ Cliente'}).id,
            'warehouse_id': self.main.id,
            'order_line': [(0, 0, {'product_id': self.product.id, 'product_uom_qty': qty})]})
        order.action_confirm()
        return order

    def _margin(self, qty):
        self.env['res.config.settings'].create({'amazon_fbm_safety_qty': qty}).execute()

    def test_reserved_and_margin(self):
        self._stock(3)
        self._stock(50, self.other)
        self.assertEqual(fbm_qty(self.env, self.product), 2, 'margine predefinito 1, altro magazzino escluso')
        self._sell(1)
        self.assertEqual(fbm_qty(self.env, self.product), 1)
        self._sell(2)
        self.assertEqual(fbm_qty(self.env, self.product), 0, 'mai sotto zero')

    def test_margin_setting_accepts_zero(self):
        self._stock(1)
        self.assertEqual(fbm_qty(self.env, self.product), 0, 'ultimo pezzo non in vendita su Amazon')
        self._margin(0)
        self.assertEqual(self.env['res.config.settings'].create({}).amazon_fbm_safety_qty, 0)
        self.assertEqual(fbm_qty(self.env, self.product), 1)

    def test_no_fbm_warehouse_and_no_stock(self):
        self._stock(3)
        self._stock(4, self.other)
        self.env.company.amazon_fbm_warehouse_id = False
        empty = self._product('ZZ-FBM-2')
        self.assertEqual(fbm_qty_by_variant(self.env, self.product | empty), {self.product.id: 6, empty.id: 0})

    def test_sync_sends_net_quantity(self):
        self._stock(5)
        self._sell(1)
        mp = self.env.ref('ke_amazon_sync.amazon_marketplace_it')
        client = _QtyClient(mp.marketplace_id)
        # Solo il prodotto di prova: gli altri della copia non c'entrano.
        self.env['product.template'].search([
            ('x_amazon_sku', '!=', False), ('id', '!=', self.product.product_tmpl_id.id),
            '|', ('x_amazon_sync_qty', '=', True), ('x_amazon_sync_price', '=', True),
        ]).write({'x_amazon_sync_qty': False, 'x_amazon_sync_price': False})
        log = self.env['ke.amazon.sync.log'].create({'name': 'zz', 'sync_type': 'price_qty', 'state': 'running'})
        engine = SyncEngine(self.env, client)
        with no_commit(self.env), patch.object(SyncEngine, '_is_primary_marketplace', lambda s: True):
            engine.sync_prices_and_quantities(log)
        self.assertEqual(client.sent, {'ZZ-FBM-1': 3})

    def test_product_button_ignores_other_warehouses(self):
        self._stock(5)
        self._stock(50, self.other)
        client = _QtyClient()
        log = self.env['ke.amazon.sync.log'].create({'name': 'zz', 'sync_type': 'price_qty', 'state': 'running'})
        with no_commit(self.env), patch.object(SyncEngine, '_is_primary_marketplace', lambda s: True):
            SyncEngine(self.env, client).sync_prices_and_quantities(
                log, product_ids=self.product.product_tmpl_id.ids)
        self.assertEqual(client.sent, {'ZZ-FBM-1': 4})

    def test_single_stock_not_seeded_from_amazon(self):
        engine = SyncEngine(self.env, None)
        quants = lambda: self.env['stock.quant'].search([('product_id', '=', self.product.id)])
        engine._init_product_warehouse_quant(self.product, 'fbm', 7)
        self.assertFalse(quants(), 'scorta unica: nessuna giacenza da Amazon')
        self.product.product_tmpl_id.x_amazon_qty = 7
        log = self.env['ke.amazon.sync.log'].create({'name': 'zz', 'sync_type': 'seed_fbm_stock', 'state': 'running'})
        with no_commit(self.env):
            self.assertEqual(engine.seed_fbm_stock_from_amazon_qty(log), (0, 0, 0))
        self.assertEqual(log.state, 'error')
        self.assertFalse(quants())
        self.env.company.amazon_fbm_warehouse_id = self.other
        engine._init_product_warehouse_quant(self.product, 'fbm', 7)
        self.assertEqual(quants().location_id, self.other.lot_stock_id, 'magazzini separati: come prima')
