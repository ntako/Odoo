"""
Quantità FBA a video (2026-11-26, caso MGP-62M2: Amazon IT 11 disponibili, Odoo listing IT/ES/FR a 0,
"Quantità dichiarata" 7 di un'altra taglia, "Giacenza" della famiglia sulla scheda della variante).
"""
from odoo.tests.common import TransactionCase, tagged

from .common import FakeSpApiClient, no_commit


@tagged('post_install', '-at_install')
class TestFbaQtyDisplay(TransactionCase):

    def setUp(self):
        super().setUp()
        from odoo.addons.ke_amazon_sync.services.sync_engine import SyncEngine
        self.SyncEngine = SyncEngine
        self.warehouse = self.env['stock.warehouse'].create({'name': 'ZZT WH FBA2', 'code': 'ZZTF2'})
        self.env.company.amazon_fba_warehouse_id = self.warehouse.id
        self.marketplace = self.env['ke.amazon.marketplace'].create({
            'name': 'ZZT Pool2', 'code': 'ZZTP2', 'marketplace_id': 'ZZT_POOL2', 'active': True})
        attr = self.env['product.attribute'].create({
            'name': 'ZZT Peso', 'value_ids': [(0, 0, {'name': '1 kg'}), (0, 0, {'name': '2 kg'})]})
        self.tmpl = self.env['product.template'].create({
            'name': 'ZZT piombo sub', 'type': 'consu', 'is_storable': True,
            'attribute_line_ids': [(0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, attr.value_ids.ids)]})]})
        self.first, self.second = self.tmpl.product_variant_ids
        self.first.write({'x_amazon_asin': 'B0ZZM1', 'x_amazon_sku': 'ZZT-M1'})
        self.second.write({'x_amazon_asin': 'B0ZZM2', 'x_amazon_sku': 'ZZT-M2'})

    def _sync(self, items):
        eng = self.SyncEngine(self.env, FakeSpApiClient(marketplace_id='ZZT_POOL2', inventory_items=items))
        log = self.env['ke.amazon.sync.log'].create({'name': 'ZZT fba', 'sync_type': 'sync_fba'})
        with no_commit(self.env):
            eng.sync_fba_quantities_page(log, page_token=None, asin_totals={})
        return log

    def _fba_qty(self, variant):
        return sum(self.env['stock.quant'].search([
            ('product_id', '=', variant.id), ('location_id', '=', self.warehouse.lot_stock_id.id)]).mapped('quantity'))

    def test_template_asin_of_another_size_does_not_steal_the_stock(self):
        # Il template ha l'ASIN della SECONDA taglia: prima la giacenza finiva sulla prima.
        self.tmpl.x_amazon_asin = 'B0ZZM2'
        self._sync([{'sku': 'ZZT-M2', 'asin': 'B0ZZM2', 'qty': 11}])
        self.assertEqual(self._fba_qty(self.second), 11)
        self.assertEqual(self._fba_qty(self.first), 0)

    def test_family_template_asin_without_variant_is_skipped(self):
        self.tmpl.x_amazon_asin = 'B0ZZPARENT'
        log = self._sync([{'sku': 'ZZT-X', 'asin': 'B0ZZPARENT', 'qty': 5}])
        self.assertIn('nessuna delle sue 2 varianti', log.log_lines)
        self.assertEqual(self._fba_qty(self.first), 0)

    def test_full_import_report_does_not_zero_fba_quantities(self):
        row = {'seller-sku': 'ZZT-M2', 'asin1': 'B0ZZM2', 'fulfillment-channel': 'AMAZON_EU', 'quantity': '',
               'price': '29.99', 'status': 'Active', 'item-name': 'ZZT'}
        data = self.SyncEngine._parse_listing_report(row)
        self.assertIsNone(data['qty_available'], 'FBA: il report non dà la quantità')
        fbm = self.SyncEngine._parse_listing_report(dict(row, **{'fulfillment-channel': 'DEFAULT', 'quantity': '3'}))
        self.assertEqual(fbm['qty_available'], 3)
        listing = self.env['ke.amazon.listing'].create({
            'product_id': self.second.id, 'marketplace_id': self.marketplace.id, 'sku': 'ZZT-M2', 'qty': 11})
        eng = self.SyncEngine(self.env, FakeSpApiClient(marketplace_id='ZZT_POOL2'))
        eng._upsert_listing(self.second, dict(data, fulfillment='fba'))
        self.assertEqual(listing.qty, 11, 'il Full Import non azzera più la quantità FBA')

    def test_warehouse_summary_per_variant_and_used_apart(self):
        Quant = self.env['stock.quant'].sudo()
        used = self.env['stock.location'].create({
            'name': 'Usato', 'usage': 'internal', 'location_id': self.warehouse.view_location_id.id})
        self.warehouse.amazon_fba_used_location_id = used
        Quant._update_available_quantity(self.first, self.warehouse.lot_stock_id, 5)
        Quant._update_available_quantity(self.second, self.warehouse.lot_stock_id, 4)
        Quant._update_available_quantity(self.second, used, 2)
        self.assertIn('ZZT WH FBA2: 4 · ZZT WH FBA2 usato: 2', self.second.warehouse_qty_summary)
        self.assertNotIn('ZZT WH FBA2: 9', self.second.warehouse_qty_summary)
        self.assertTrue(self.tmpl.warehouse_qty_summary.startswith('Tutte le 2 varianti'))
        self.assertIn('ZZT WH FBA2: 9 · ZZT WH FBA2 usato: 2', self.tmpl.warehouse_qty_summary)

    def test_pool_quantity_written_on_every_pooled_marketplace(self):
        es = self.env['ke.amazon.marketplace'].create({
            'name': 'ZZT ES', 'code': 'ZZTES', 'marketplace_id': 'ZZT_POOL2_ES', 'active': True})
        listing_es = self.env['ke.amazon.listing'].create({
            'product_id': self.second.id, 'marketplace_id': es.id, 'sku': 'ZZT-M2', 'qty': 0})
        self._sync([{'sku': 'ZZT-M2', 'asin': 'B0ZZM2', 'qty': 11}])
        self.assertEqual(listing_es.qty, 11, 'il pool si legge una volta, ma vale per tutti i suoi marketplace')
