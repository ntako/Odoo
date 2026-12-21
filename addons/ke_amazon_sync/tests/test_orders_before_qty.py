"""
Ordini prima delle quantità (2026-12-18): la sync prezzi/quantità importa prima gli
ordini; import Amazon fallito = solo prezzi. Nessuna chiamata Amazon: thread, client
e import degli ordini sono sostituiti da versioni finte.
"""
from contextlib import contextmanager
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, tagged

from odoo.addons.ke_amazon_sync.services import orders_before_qty as obq
from odoo.addons.ke_amazon_sync.services.sync_engine import SyncEngine
from .common import no_commit


class _FakeClient:
    def __init__(self, env=None, marketplace_id=None):
        self.marketplace_id = marketplace_id
        self.sent = {}

    def patch_quantity(self, sku, product_type, qty):
        self.sent[sku] = qty


@tagged('post_install', '-at_install')
class TestOrdersBeforeQty(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Log = self.env['ke.amazon.sync.log']
        self.Log.search([('sync_type', '=', 'price_qty'), ('state', '=', 'running')]).state = 'done'
        self.params = self.env['ir.config_parameter'].sudo()
        self.params.set_param('ke_amazon_sync.orders_import_state', 'idle')
        self.env['ke.amazon.marketplace'].create({
            'name': 'ZZT OBQ', 'code': 'ZZOB', 'marketplace_id': 'ZZT_OBQ', 'active': True})
        self.tmpl = self.env['product.template'].create({
            'name': 'ZZT OBQ', 'type': 'consu', 'is_storable': True, 'x_amazon_sku': 'ZZ-OBQ', 'x_amazon_asin': 'B0ZZOBQ',
            'x_amazon_fulfillment': 'fbm', 'x_amazon_product_type': 'PRODUCT', 'x_amazon_sync_qty': True,
            'x_amazon_sync_price': False})
        self.log = self.Log.create({'name': 'zz pq', 'sync_type': 'price_qty', 'state': 'running'})
        self.steps = []

    def _import_thread(self, state):
        def fake(this, db, uid, ctx, log_id):
            self.steps.append('ordini')
            self.Log.browse(log_id).write({'state': state, 'error_summary': state == 'error' and 'report non pronto'})
            self.params.set_param('ke_amazon_sync.orders_import_state', 'idle')
            self.env.flush_all()
        return patch.object(type(self.Log), '_thread_import_orders', fake)

    def test_orders_imported_then_ok(self):
        with no_commit(self.env), self._import_thread('done'):
            self.assertTrue(obq.import_orders_first(self.env, self.log))
        self.assertEqual(self.steps, ['ordini'])
        self.assertIn('Ordini Amazon importati', self.log.log_lines)
        self.assertEqual(self.params.get_param('ke_amazon_sync.orders_import_incremental'), '1')

    def test_failed_import_blocks_quantities(self):
        with no_commit(self.env), self._import_thread('error'):
            self.assertFalse(obq.import_orders_first(self.env, self.log))
        self.assertIn('report non pronto', self.log.log_lines)

    def test_nothing_to_send_no_import(self):
        with patch.object(obq, 'has_fbm_quantities', lambda env, product_ids=None: False), self._import_thread('done'):
            self.assertTrue(obq.import_orders_first(self.env, self.log))
        self.assertFalse(self.steps)

    def _running_import(self, incremental):
        running = self.Log.create({'name': 'zz ord', 'sync_type': 'import_orders', 'state': 'running'})
        self.params.set_param('ke_amazon_sync.orders_import_state', 'running')
        self.params.set_param('ke_amazon_sync.orders_import_log_id', str(running.id))
        self.params.set_param('ke_amazon_sync.orders_import_incremental', incremental)
        self.env.flush_all()

        def ends(seconds):
            self.steps.append('attesa')
            running.state = 'done'
            self.params.set_param('ke_amazon_sync.orders_import_state', 'idle')
            self.env.flush_all()
        return patch.object(obq.time, 'sleep', ends)

    def test_waits_for_running_incremental_import(self):
        with no_commit(self.env), self._import_thread('done'), self._running_import('1'):
            self.assertTrue(obq.import_orders_first(self.env, self.log))
        self.assertEqual(self.steps, ['attesa'], 'vale quello già in corso')

    def test_history_import_does_not_count(self):
        with no_commit(self.env), self._import_thread('done'), self._running_import(''):
            self.assertTrue(obq.import_orders_first(self.env, self.log))
        self.assertEqual(self.steps, ['attesa', 'ordini'], 'storico: poi serve quello incrementale')

    def test_running_import_never_ends(self):
        with no_commit(self.env), self._import_thread('done'), self._running_import('1'), \
                patch.object(obq, 'wait_until', lambda *a, **k: False):
            self.assertFalse(obq.import_orders_first(self.env, self.log))
        self.assertFalse(self.steps)

    def test_engine_skips_quantities(self):
        client = _FakeClient()
        with no_commit(self.env), patch.object(SyncEngine, '_is_primary_marketplace', lambda s: True):
            others = self.env['product.template'].search([
                ('id', '!=', self.tmpl.id), '|', ('x_amazon_sync_qty', '=', True), ('x_amazon_sync_price', '=', True)])
            others.write({'x_amazon_sync_qty': False, 'x_amazon_sync_price': False})
            SyncEngine(self.env, client).sync_prices_and_quantities(self.log, send_qty=False)
            self.assertFalse(client.sent)
            self.assertIn('non inviata', self.log.log_lines)
            SyncEngine(self.env, client).sync_prices_and_quantities(self.log)
        self.assertEqual(client.sent, {'ZZ-OBQ': 0})

    def _run_thread(self, import_state):
        @contextmanager
        def same_cursor():
            yield self.env.cr

        class _Registry:
            def __init__(self, db):
                self.cursor = same_cursor

        def fake_sync(engine, log_rec, send_qty=True, send_price=True, product_ids=None):
            self.steps.append(f'quantita={send_qty}')
            return 1, 0
        with no_commit(self.env), self._import_thread(import_state), \
                patch('odoo.modules.registry.Registry', _Registry), \
                patch('odoo.addons.ke_amazon_sync.services.sp_api_client.SpApiClient', _FakeClient), \
                patch.object(SyncEngine, 'sync_prices_and_quantities', fake_sync):
            self.env['res.config.settings']._thread_sync_price_qty(
                self.env.cr.dbname, self.env.uid, {}, self.log.id)

    def test_thread_orders_then_quantities(self):
        self._run_thread('done')
        self.assertEqual(self.steps[:2], ['ordini', 'quantita=True'])
        self.assertEqual(self.log.state, 'done')

    def test_thread_failed_import_is_visible(self):
        self._run_thread('error')
        self.assertEqual(self.steps[:2], ['ordini', 'quantita=False'])
        self.assertEqual(self.log.state, 'error')
        self.assertIn('non inviate', self.log.error_summary)

    def test_cron_runs_in_background_once(self):
        Settings = type(self.env['res.config.settings'])
        module = 'odoo.addons.ke_amazon_sync.models.amazon_sync_log.SpApiClient'
        fake = type('C', (_FakeClient,), {'validate_credentials': lambda s: True})
        self.log.state = 'done'
        with no_commit(self.env), patch(module, fake), patch.object(Settings, '_start_thread') as start, \
                patch('odoo.addons.ke_amazon_sync.services.sp_api_client.amazon_writes_enabled', lambda env: True):
            self.Log._cron_sync_prices_quantities()
            self.assertEqual(start.call_args[0][0], '_thread_sync_price_qty')
            self.Log._cron_sync_prices_quantities()
            self.assertEqual(start.call_count, 1, 'una alla volta')
            with patch.object(Settings, '_validate_credentials', lambda s: True), self.assertRaises(UserError):
                self.env['res.config.settings'].create({}).action_run_sync_prices_quantities()
