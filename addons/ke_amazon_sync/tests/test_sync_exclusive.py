"""
Spunte delle automazioni e sync esclusive (2026-11-27): spunta per le giacenze FBA,
riconciliazione e sync prezzi/quantità mai insieme, Full Import / riconciliazione /
giacenze FBA / Import FNSKU una alla volta, intervalli applicati ai cron.
Nessuna chiamata Amazon: credenziali e avvio dei thread sono sostituiti.
"""
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, tagged

from odoo.addons.ke_amazon_sync.services.sp_api_client import SpApiClient


@tagged('post_install', '-at_install')
class TestSyncExclusive(TransactionCase):

    def setUp(self):
        super().setUp()
        self.params = self.env['ir.config_parameter'].sudo()
        for key, _label in self.env['ke.amazon.sync.log'].EXCLUSIVE_SYNCS:
            self.params.set_param(f'ke_amazon_sync.{key}', 'idle')
        self.env['ke.amazon.marketplace'].create({
            'name': 'ZZT Excl', 'code': 'ZZTX', 'marketplace_id': 'ZZT_EXCL', 'active': True})
        self.cron_fba = self.env.ref('ke_amazon_sync.cron_sync_fba_quantities')
        self.cron_rec = self.env.ref('ke_amazon_sync.cron_reconcile_store')
        self.cron_pq = self.env.ref('ke_amazon_sync.cron_sync_prices_quantities')
        patcher = patch.object(SpApiClient, 'validate_credentials', lambda self: True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _running(self, key):
        self.params.set_param(f'ke_amazon_sync.{key}', 'running')

    def test_other_running_sync_ignores_itself(self):
        SyncLog = self.env['ke.amazon.sync.log']
        self._running('fba_sync_state')
        self.assertIsNone(SyncLog._other_running_sync('fba_sync_state'))
        self.assertEqual(SyncLog._other_running_sync('reconcile_state'), 'Sync giacenze FBA')

    def test_fba_cron_waits_for_reconcile(self):
        SyncLog = self.env['ke.amazon.sync.log']
        self._running('reconcile_state')
        with patch.object(type(SyncLog), 'action_start_sync_fba_quantities') as start:
            SyncLog._cron_sync_fba_quantities_store()
        start.assert_not_called()
        self.params.set_param('ke_amazon_sync.reconcile_state', 'idle')
        with patch.object(type(SyncLog), 'action_start_sync_fba_quantities') as start:
            SyncLog._cron_sync_fba_quantities_store()
        start.assert_called_once()

    def test_fba_manual_refused_during_full_import(self):
        self._running('import_state')
        with self.assertRaisesRegex(UserError, 'Full Import'):
            self.env['ke.amazon.sync.log'].action_start_sync_fba_quantities()

    def test_reconcile_not_started_during_fba(self):
        self._running('fba_sync_state')
        self.assertIsNone(self.env['ke.amazon.sync.log'].action_start_reconcile())
        with self.assertRaisesRegex(UserError, 'Sync giacenze FBA'):
            self.env['res.config.settings'].create({}).action_run_reconcile_store()

    def test_full_import_refused_during_fnsku(self):
        self._running('fnsku_import_state')
        with self.assertRaisesRegex(UserError, 'Import FNSKU'):
            self.env['ke.amazon.sync.log'].action_start_full_import()

    def test_fba_checkbox_drives_cron_and_interval(self):
        self.cron_fba.active = False
        settings = self.env['res.config.settings'].create({
            'amazon_cron_fba_active': True, 'amazon_sync_fba_interval': 8})
        settings.execute()
        self.assertTrue(self.cron_fba.active)
        self.assertEqual((self.cron_fba.interval_number, self.cron_fba.interval_type), (8, 'hours'))
        self.assertTrue(self.env['res.config.settings'].create({}).amazon_cron_fba_active)

    def test_reconcile_unticks_price_qty(self):
        settings = self.env['res.config.settings'].new({
            'amazon_cron_price_qty_active': True, 'amazon_cron_reconcile_active': True})
        result = settings._onchange_reconcile_excludes_price_qty()
        self.assertFalse(settings.amazon_cron_price_qty_active)
        self.assertIn('warning', result)
        settings = self.env['res.config.settings'].new({
            'amazon_cron_price_qty_active': True, 'amazon_cron_reconcile_active': True})
        settings._onchange_price_qty_excludes_reconcile()
        self.assertFalse(settings.amazon_cron_reconcile_active)

    def test_both_saved_together_is_refused(self):
        self.cron_rec.active = self.cron_pq.active = False
        settings = self.env['res.config.settings'].create({
            'amazon_cron_price_qty_active': True, 'amazon_cron_reconcile_active': True})
        with self.assertRaisesRegex(UserError, 'non possono essere attive insieme'):
            settings.execute()
