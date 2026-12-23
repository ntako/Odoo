"""
Scorta unica: ordini PrestaShop importati prima di inviare le quantità FBM ad
Amazon (2026-12-18). Nessuna chiamata a PrestaShop né ad Amazon.
"""
from unittest.mock import patch

from odoo.tests.common import TransactionCase, tagged

from odoo.addons.ke_amazon_sync.services import orders_before_qty as obq
from odoo.addons.ke_amazon_sync.tests.common import no_commit


@tagged('post_install', '-at_install')
class TestPsOrdersBeforeQty(TransactionCase):

    def setUp(self):
        super().setUp()
        self.shop = self.env['stock.warehouse'].create({'name': 'ZZ Sede PS', 'code': 'ZZPS'})
        self.other = self.env['stock.warehouse'].create({'name': 'ZZ FBM PS', 'code': 'ZZPF'})
        self.env['ir.config_parameter'].sudo().set_param('ke_prestashop_sync.warehouse_id', str(self.shop.id))
        self.PsLog = self.env['ke.prestashop.sync.log']
        self.PsLog.search([('state', 'in', ('queued', 'running'))]).state = 'cancelled'
        self.log = self.env['ke.amazon.sync.log'].create({'name': 'zz', 'sync_type': 'price_qty', 'state': 'running'})

    def _run(self, fbm, result='done'):
        self.env.company.amazon_fbm_warehouse_id = fbm

        def queue_runs(seconds):
            self.PsLog.search([('state', '=', 'queued')]).state = result
        before = self.PsLog.search_count([])
        with no_commit(self.env), patch.object(type(self.PsLog), '_get_client', lambda s, **k: True), \
                patch.object(type(self.PsLog), '_wake_queue_runner', lambda s: None), \
                patch.object(obq.time, 'sleep', queue_runs):
            self.log._import_other_channel_orders(self.log)
        return self.PsLog.search_count([]) - before

    def test_single_stock_imports_shop_orders(self):
        self.assertEqual(self._run(self.shop), 1)
        self.assertIn('Ordini PrestaShop importati', self.log.log_lines)

    def test_shop_error_is_only_a_warning(self):
        self.assertEqual(self._run(self.shop, 'error'), 1)
        self.assertIn('ATTENZIONE', self.log.log_lines)

    def test_separate_warehouses_skip(self):
        self.assertEqual(self._run(self.other), 0)
        self.assertFalse(self.log.log_lines)


@tagged('post_install', '-at_install')
class TestPsStockAfterAmazonOrders(TransactionCase):
    """Ordini Amazon nuovi → sync quantità del sito subito, con scorta unica (2026-12-23)."""

    def setUp(self):
        super().setUp()
        self.shop = self.env['stock.warehouse'].create({'name': 'ZZ Sede PS2', 'code': 'ZZP2'})
        self.other = self.env['stock.warehouse'].create({'name': 'ZZ FBM PS2', 'code': 'ZZF2'})
        self.env['ir.config_parameter'].sudo().set_param('ke_prestashop_sync.warehouse_id', str(self.shop.id))
        self.env.company.amazon_fbm_warehouse_id = self.shop
        self.PsLog = self.env['ke.prestashop.sync.log']
        self.PsLog.search([('state', 'in', ('queued', 'running'))]).state = 'cancelled'
        self.log = self.env['ke.amazon.sync.log'].create(
            {'name': 'zz', 'sync_type': 'import_orders', 'state': 'done', 'products_created': 2})

    def _queue(self, **kwargs):
        with no_commit(self.env), patch.object(type(self.PsLog), '_wake_queue_runner', lambda s: None):
            self.PsLog.enqueue('sync_stock', 'sync_stock_to_prestashop', **kwargs)

    def _run(self):
        with no_commit(self.env), patch.object(type(self.PsLog), '_get_client', lambda s, **k: True), \
                patch.object(type(self.PsLog), '_wake_queue_runner', lambda s: None):
            self.log._after_orders_imported(self.log)
        return self.PsLog.search([('state', '=', 'queued')], order='id asc').mapped('sync_type')

    def test_new_orders_queue_site_stock_after_shop_orders(self):
        self.assertEqual(self._run(), ['import_orders', 'sync_stock'])
        self.assertIn('Accodata la sync quantità del sito', self.log.log_lines)

    def test_no_new_orders_nothing(self):
        self.log.products_created = 0
        self.assertEqual(self._run(), [])

    def test_separate_warehouses_nothing(self):
        self.env.company.amazon_fbm_warehouse_id = self.other
        self.assertEqual(self._run(), [])

    def test_full_stock_sync_already_queued(self):
        self._queue()
        self.assertEqual(self._run(), ['sync_stock'])
        self.assertIn('già in coda', self.log.log_lines)

    def test_only_a_follow_up_turn_queued(self):
        """Un turno "segue" non basta: i prodotti dei turni già fatti avrebbero la quantità vecchia."""
        self._queue(product_ids=[1, 2])
        self.assertEqual(self._run(), ['sync_stock', 'import_orders', 'sync_stock'])
