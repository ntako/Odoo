"""Import resi giornaliero (cron_returns_store, 2026-12-30)."""
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

from odoo.addons.ke_amazon_sync.services.sp_api_client import SpApiClient
from .common import no_commit


@tagged('post_install', '-at_install')
class TestReturnsCron(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Log = self.env['ke.amazon.sync.log']
        self.params = self.env['ir.config_parameter'].sudo()
        self.params.set_param('ke_amazon_sync.returns_state', 'idle')

    def test_cron_record(self):
        cron = self.env.ref('ke_amazon_sync.cron_returns_store')
        self.assertTrue(cron.active)
        self.assertEqual((cron.interval_number, cron.interval_type), (1, 'days'))
        self.assertEqual(cron.nextcall.strftime('%H:%M'), '02:40')

    def test_starts_with_automatic_name(self):
        self.env['ke.amazon.marketplace'].create({
            'name': 'Italia test', 'code': 'IT', 'marketplace_id': 'TESTRET1', 'active': True})
        with no_commit(self.env), \
                patch.object(SpApiClient, 'validate_credentials', return_value=True), \
                patch.object(type(self.Log), '_start_thread') as start:
            self.Log._cron_returns_store()
        log = self.Log.search([('sync_type', '=', 'returns')], order='id desc', limit=1)
        self.assertTrue(log.name.startswith('Import Resi Amazon (automatico) — '))
        self.assertEqual(self.params.get_param('ke_amazon_sync.returns_state'), 'running')
        start.assert_called_once()

    def test_skips_when_running(self):
        self.params.set_param('ke_amazon_sync.returns_state', 'running')
        before = self.Log.search_count([('sync_type', '=', 'returns')])
        with patch.object(type(self.Log), 'action_start_returns_report') as start:
            self.Log._cron_returns_store()
        start.assert_not_called()
        self.assertEqual(self.Log.search_count([('sync_type', '=', 'returns')]), before)
