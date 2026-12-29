"""Avanzamento dei log Amazon (ke_sync_progress, 2026-12-29)."""
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import TransactionCase, tagged

from odoo.addons.ke_amazon_sync.services import orders_before_qty
from .common import no_commit


@tagged('post_install', '-at_install')
class TestAmazonSyncProgress(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Log = self.env['ke.amazon.sync.log']
        self.Log.search([]).write({'state': 'done', 'end_date': fields.Datetime.now() - timedelta(days=2)})

    def _mine(self, key):
        rows = self.env['ke.sync.activity'].get_activities()[key]
        return [r for r in rows if r['model'] == 'ke.amazon.sync.log']

    def test_counters_are_progress(self):
        log = self.Log.create({'name': 'Import ordini test', 'sync_type': 'import_orders', 'state': 'running',
                               'start_date': fields.Datetime.now() - timedelta(minutes=10),
                               'products_created': 300, 'products_updated': 50, 'products_skipped': 50,
                               'progress_total': 1600, 'progress_phase': 'Italia (1/4)'})
        self.assertEqual(log.progress_text, '400 / 1.600')
        self.assertEqual(log.progress_percent, 25.0)
        self.assertTrue(log.progress_eta)
        row = self._mine('active')[0]
        self.assertEqual((row['app'], row['phase'], row['percent']), ('Amazon', 'Italia (1/4)', 25.0))

        # Senza totale (import incrementale): solo il numero, niente barra né stima.
        log.progress_total = 0
        self.assertEqual((log.progress_text, log.progress_percent, log.progress_eta), ('400', 0.0, False))

        log.write({'state': 'done', 'end_date': fields.Datetime.now()})
        self.assertFalse(self._mine('active'))
        recent = self._mine('recent')[0]
        self.assertEqual((recent['phase'], recent['summary']), ('', '300 creati, 50 aggiornati, 50 saltati'))

    def test_fbm_waiting_phase(self):
        """La sync quantità che aspetta un import ordini lo dice nella sua fase."""
        fbm = self.Log.create({'name': 'Quantità FBM test', 'sync_type': 'price_qty', 'state': 'running',
                               'start_date': fields.Datetime.now()})
        params = self.env['ir.config_parameter'].sudo()
        params.set_param('ke_amazon_sync.orders_import_state', 'running')
        phases = []

        def give_up(env, finished, max_minutes=orders_before_qty.WAIT_MAX_MINUTES):
            phases.append(fbm.progress_phase)
            return False

        with no_commit(self.env), patch.object(orders_before_qty, 'refresh', lambda env: None), \
                patch.object(orders_before_qty, 'wait_until', give_up):
            self.assertIsNone(orders_before_qty.import_amazon_orders(self.env, waiting_log=fbm))
        self.assertTrue(phases and phases[0].startswith('In attesa dell\'import ordini in corso'))
