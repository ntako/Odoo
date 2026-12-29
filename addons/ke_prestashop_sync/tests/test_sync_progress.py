"""Avanzamento a turni (ke_sync_progress, 2026-12-29): i turni "segue" si sommano in una riga sola."""
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import TransactionCase, tagged

from odoo.addons.ke_prestashop_sync.services.sync_engine import SyncEngine
from .test_sync_engine import FakePsClient


@tagged('post_install', '-at_install')
class TestPsSyncProgress(TransactionCase):

    def setUp(self):
        super().setUp()
        patcher = patch.object(self.env.cr, 'commit', lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.Log = self.env['ke.prestashop.sync.log']
        # Solo i log di questo test nella schermata.
        self.Log.search([]).write({'state': 'done', 'end_date': fields.Datetime.now() - timedelta(days=2)})

    def _rows(self):
        return self.env['ke.sync.activity'].get_activities()

    def _mine(self, rows):
        return [r for r in rows if r['model'] == 'ke.prestashop.sync.log']

    def test_turns_are_one_activity(self):
        now = fields.Datetime.now()
        root = self.Log.create({'name': 'Sync Quantità → PS — test', 'sync_type': 'sync_stock', 'state': 'running',
                                'start_date': now - timedelta(minutes=2), 'run_remaining': 100,
                                'progress_total': 100, 'progress_done': 20})
        rows = self._mine(self._rows()['active'])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['text'], '20 / 100')
        self.assertTrue(rows[0]['eta'], 'in corso con un totale: fine stimata')

        # Fine del turno: 80 restanti in un job "segue" legato al primo.
        child_id = self.Log.enqueue('sync_stock', 'sync_stock_to_prestashop', root_log=root,
                                    product_ids=list(range(1, 81)))
        child = self.Log.browse(child_id)
        self.assertEqual(child.root_log_id, root)
        self.assertEqual(child.run_remaining, 80)
        root.write({'state': 'done', 'end_date': now, 'progress_done': 20})
        rows = self._mine(self._rows()['active'])
        self.assertEqual(len(rows), 1, 'primo turno finito e secondo in coda: sempre una riga')
        self.assertEqual((rows[0]['id'], rows[0]['text'], rows[0]['phase']), (child.id, '20 / 100', 'turno 2 di 2'))

        # Turno dal turno: il terzo punta sempre al primo.
        grandchild = self.Log.browse(self.Log.enqueue('sync_stock', 'sync_stock_to_prestashop', root_log=child,
                                                      product_ids=[1]))
        self.assertEqual(grandchild.root_log_id, root)
        grandchild.unlink()

        child.write({'state': 'running', 'start_date': now, 'progress_total': 80, 'progress_done': 30})
        row = self._mine(self._rows()['active'])[0]
        self.assertEqual((row['text'], row['percent']), ('50 / 100', 50.0))

        child.write({'state': 'done', 'end_date': now, 'products_updated': 70})
        root.write({'products_updated': 20})
        data = self._rows()
        self.assertFalse(self._mine(data['active']))
        recent = self._mine(data['recent'])
        self.assertEqual(len(recent), 1, 'finita: una riga con tutti i turni')
        self.assertIn('(2 turni)', recent[0]['name'])
        self.assertEqual(recent[0]['summary'], '90 aggiornati')

    def test_export_turns_link_to_first(self):
        self.env['product.template'].search([]).write({'ps_sync_enabled': False})
        for n in range(3):
            self.env['product.template'].create({'name': f'Avanz {n}', 'default_code': f'AV{n}',
                                                 'list_price': 1.0, 'type': 'consu'})
        self.env['ir.config_parameter'].sudo().set_param('ke_prestashop_sync.export_all', 'True')
        root = self.Log.create({'name': 'Export test', 'sync_type': 'export_products', 'state': 'running',
                                'start_date': fields.Datetime.now()})
        with patch.object(SyncEngine, '_EXPORT_BATCH', 2):
            SyncEngine(self.env, FakePsClient()).export_products_to_ps(root)
        self.assertEqual(root.run_remaining, 3, 'restanti all\'inizio = tutti i candidati, non il lotto')
        child = self.Log.search([('state', '=', 'queued'), ('sync_type', '=', 'export_products')])
        self.assertEqual(child.root_log_id, root)
        self.assertEqual(child.run_remaining, 1)
