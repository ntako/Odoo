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
