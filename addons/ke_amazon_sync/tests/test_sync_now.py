"""
"Sincronizza ora" (2026-12-18): un utente di logistica (non amministratore) avvia le sync di
tutti i giorni; solo le quantità FBM, mai i prezzi. Nessuna chiamata Amazon: client finto e
thread mai avviati.
"""
from unittest.mock import patch

from odoo import SUPERUSER_ID
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, tagged

from odoo.addons.ke_amazon_sync.services.sync_engine import SyncEngine
from .common import no_commit

_API = 'odoo.addons.ke_amazon_sync.services.sp_api_client'
_WIZ = 'odoo.addons.ke_amazon_sync.wizard.amazon_sync_now_wizard.SpApiClient'


class _Client:
    marketplace_id = None

    def __init__(self, env=None, marketplace_id=None):
        self.calls = []

    def validate_credentials(self):
        return True

    def patch_price(self, sku, product_type, price):
        self.calls.append(('prezzo', sku))

    def patch_quantity(self, sku, product_type, qty):
        self.calls.append(('qty', sku))


@tagged('post_install', '-at_install')
class TestSyncNow(TransactionCase):

    def _user(self, *groups):
        return self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'ZZ Logistica', 'login': 'zz' + groups[-1],
            'group_ids': [(6, 0, [self.env.ref(g).id for g in ('base.group_user',) + groups])]})

    def setUp(self):
        super().setUp()
        params = self.env['ir.config_parameter'].sudo()
        for key in ('orders_import_state', 'fba_sync_state', 'import_state', 'reconcile_state', 'fnsku_import_state'):
            params.set_param(f'ke_amazon_sync.{key}', 'idle')
        self.env['ke.amazon.sync.log'].search([('state', '=', 'running')]).state = 'done'
        self.env['ke.amazon.marketplace'].create({
            'name': 'ZZT Now', 'code': 'ZZNO', 'marketplace_id': 'ZZT_NOW', 'active': True})
        self.user = self._user('stock.group_stock_manager')

    def _press(self, method, user=None, writes=True):
        Log, Settings = type(self.env['ke.amazon.sync.log']), type(self.env['res.config.settings'])
        started = []
        fake = lambda this, name, log_id: started.append((name, this.env.uid, this.env.context.get('ke_only_qty')))
        with no_commit(self.env), patch(_WIZ, _Client), patch(f'{_API}.amazon_writes_enabled', lambda env: writes), \
                patch.object(Log, '_start_thread', fake), patch.object(Settings, '_start_thread', fake), \
                patch.object(Log, '_start_fba_sync_thread', lambda this, log_id: fake(this, 'fba', log_id)):
            action = self.env['ke.amazon.sync.now'].with_user(user or self.user).create({})
            action = getattr(action, method)()
        return started, self.env['ke.amazon.sync.log'].browse(action['res_id'])

    def test_logistics_user_starts_syncs_as_system(self):
        for method, thread, sync_type in (('action_orders', '_thread_import_orders', 'import_orders'),
                                          ('action_fba', 'fba', 'sync_fba'),
                                          ('action_fbm_qty', '_thread_sync_price_qty', 'price_qty')):
            started, log = self._press(method)
            self.assertEqual([s[:2] for s in started], [(thread, SUPERUSER_ID)], method)
            self.assertEqual(log.sync_type, sync_type)
            self.assertIn('ZZ Logistica', log.name)
            self.env['ir.config_parameter'].sudo().set_param('ke_amazon_sync.fba_sync_state', 'idle')

    def test_quantities_never_prices(self):
        self.assertTrue(self._press('action_fbm_qty')[0][0][2])
        self.env['product.template'].search([
            '|', ('x_amazon_sync_qty', '=', True), ('x_amazon_sync_price', '=', True),
        ]).write({'x_amazon_sync_qty': False, 'x_amazon_sync_price': False})
        for sku, qty, ful in (('ZZ-N1', True, 'fbm'), ('ZZ-N2', False, 'fbm'), ('ZZ-N3', True, 'fba')):
            self.env['product.template'].create({
                'name': sku, 'x_amazon_sku': sku, 'x_amazon_asin': 'B0' + sku, 'x_amazon_fulfillment': ful,
                'x_amazon_product_type': 'PRODUCT', 'x_amazon_sync_qty': qty, 'x_amazon_sync_price': True})
        client = _Client()
        log = self.env['ke.amazon.sync.log'].create({'name': 'z', 'sync_type': 'price_qty', 'state': 'running'})
        with no_commit(self.env), patch.object(SyncEngine, '_is_primary_marketplace', lambda s: True):
            SyncEngine(self.env, client).sync_prices_and_quantities(log, send_price=False)
        self.assertEqual(client.calls, [('qty', 'ZZ-N1')])
        self.assertFalse(log.products_error)

    def test_safe_mode_and_permissions(self):
        with self.assertRaises(UserError):
            self._press('action_fbm_qty', writes=False)
        with self.assertRaises(AccessError):
            self._press('action_orders', user=self._user('stock.group_stock_user'))
        menus = self.env['ir.ui.menu'].with_user(self.user)._visible_menu_ids()
        self.assertIn(self.env.ref('ke_amazon_sync.menu_amazon_sync_now').id, menus)
        self.assertNotIn(self.env.ref('ke_amazon_sync.menu_amazon_sync_settings').id, menus)

    def _run_fbm_cron(self, writes=True):
        Log, Settings = type(self.env['ke.amazon.sync.log']), type(self.env['res.config.settings'])
        started = []
        fake = lambda this, name, log_id: started.append((name, this.env.context.get('ke_only_qty'), log_id))
        module = 'odoo.addons.ke_amazon_sync.models.amazon_sync_log.SpApiClient'
        with no_commit(self.env), patch(module, _Client), patch.object(Settings, '_start_thread', fake), \
                patch(f'{_API}.amazon_writes_enabled', lambda env: writes):
            self.env['ke.amazon.sync.log']._cron_sync_fbm_quantities()
        return started

    def test_fbm_cron_sends_only_quantities(self):
        self.env['product.template'].search([('x_amazon_sync_qty', '=', True)]).x_amazon_sync_qty = False
        self.env['ke.amazon.listing'].search([('sync_qty', '=', True)]).sync_qty = False
        self.assertFalse(self._run_fbm_cron(), 'niente da inviare: nessun log')
        self.env['product.template'].create({
            'name': 'ZZ', 'x_amazon_sku': 'ZZ-C1', 'x_amazon_fulfillment': 'fbm', 'x_amazon_sync_qty': True})
        self.assertFalse(self._run_fbm_cron(writes=False), 'modalità sicura')
        started = self._run_fbm_cron()
        self.assertEqual([s[:2] for s in started], [('_thread_sync_price_qty', True)])
        self.assertIn('Quantità FBM', self.env['ke.amazon.sync.log'].browse(started[0][2]).name)
        self.assertFalse(self._run_fbm_cron(), 'una alla volta')

    def test_fbm_checkbox_with_reconcile(self):
        crons = [self.env.ref(f'ke_amazon_sync.{x}') for x in (
            'cron_sync_fbm_quantities', 'cron_reconcile_store', 'cron_sync_prices_quantities')]
        for cron in crons:
            cron.active = False
        self.env['res.config.settings'].create({
            'amazon_cron_fbm_qty_active': True, 'amazon_sync_fbm_qty_interval': 30,
            'amazon_cron_reconcile_active': True}).execute()
        self.assertEqual([c.active for c in crons], [True, True, False])
        self.assertEqual((crons[0].interval_number, crons[0].interval_type), (30, 'minutes'))

    def test_update_on_amazon_only_this_product(self):
        """Pulsante "Aggiorna su Amazon" (2026-12-21): prodotto semplice, famiglia, altro marketplace."""
        def product(sku, **vals):
            return self.env['product.template'].create({
                'name': sku, 'x_amazon_sku': sku, 'x_amazon_asin': 'B0' + sku, 'x_amazon_fulfillment': 'fbm',
                'x_amazon_product_type': 'PRODUCT', **vals})
        on = {'x_amazon_sync_qty': True, 'x_amazon_sync_price': True}
        mine, _other, off = product('ZZ-B1', **on), product('ZZ-B2', **on), product('ZZ-B3')
        attr = self.env['product.attribute'].create({
            'name': 'ZZB', 'value_ids': [(0, 0, {'name': n}) for n in 'AB']})
        family = self.env['product.template'].create({
            'name': 'ZZB', 'x_amazon_parent_asin': 'B0ZZBP', 'x_amazon_product_type': 'PRODUCT',
            'x_amazon_sync_price': True,
            'attribute_line_ids': [(0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, attr.value_ids.ids)]})]})
        for variant, sku in zip(family.product_variant_ids, ('ZZ-FA', 'ZZ-FB')):
            variant.x_amazon_sku = sku
        Settings = type(self.env['res.config.settings'])
        started = []
        fake = lambda this, name, log_id: started.append(dict(this.env.context, uid=this.env.uid))
        with no_commit(self.env), patch(_WIZ, _Client), patch(f'{_API}.amazon_writes_enabled', lambda env: True), \
                patch.object(Settings, '_start_thread', fake):
            with self.assertRaisesRegex(UserError, 'spenta'):
                off.with_user(self.user).action_amazon_sync_price_qty()
            mine.with_user(self.user).with_context(default_type='service').action_amazon_sync_price_qty()
        self.assertEqual((started[0]['ke_product_ids'], started[0]['uid']), (mine.ids, SUPERUSER_ID))
        self.assertNotIn('default_type', started[0])

        log = self.env['ke.amazon.sync.log'].create({'name': 'z', 'sync_type': 'price_qty', 'state': 'running'})
        marketplace = self.env['ke.amazon.marketplace'].search([('code', '=', 'ZZNO')])
        for tmpl in (mine, off):
            self.env['ke.amazon.listing'].create({
                'product_id': tmpl.product_variant_id.id, 'marketplace_id': marketplace.id,
                'sku': tmpl.name + '-L', 'fulfillment': 'fbm', 'sync_qty': True})

        def sent(tmpl, primary):
            client = _Client()
            with no_commit(self.env), patch.object(SyncEngine, '_is_primary_marketplace', lambda s: primary), \
                    patch.object(SyncEngine, '_current_marketplace', lambda s: marketplace):
                SyncEngine(self.env, client).sync_prices_and_quantities(log, product_ids=tmpl.ids)
            return client.calls
        self.assertEqual(sent(mine, True), [('prezzo', 'ZZ-B1'), ('qty', 'ZZ-B1')])
        self.assertEqual(sorted(sent(family, True)), [('prezzo', 'ZZ-FA'), ('prezzo', 'ZZ-FB')])
        self.assertEqual(sent(mine, False), [('qty', 'ZZ-B1-L')])
