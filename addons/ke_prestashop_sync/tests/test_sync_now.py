""""Sincronizza ora" PrestaShop (2026-12-18) da un utente non amministratore. Nessuna chiamata al negozio."""
from unittest.mock import patch

from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestPsSyncNow(TransactionCase):

    def test_logistics_user_queues_orders_then_stock(self):
        Log = self.env['ke.prestashop.sync.log']
        Log.search([('state', 'in', ('queued', 'running'))]).state = 'cancelled'
        user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'ZZ Logistica', 'login': 'zzpslog',
            'group_ids': [(6, 0, [self.env.ref(g).id for g in ('base.group_user', 'stock.group_stock_manager')])]})
        wizard = self.env['ke.ps.sync.now'].with_user(user).create({})
        queued = lambda: Log.search([('state', '=', 'queued')], order='id').mapped('sync_type')
        with patch.object(type(Log), '_get_client', lambda s, **k: True), \
                patch.object(self.env.cr, 'commit', lambda: None):
            orders = wizard.action_orders()
            self.assertEqual(queued(), ['import_orders'])
            self.assertEqual(Log.browse(orders['res_id']).state, 'queued')
            stock = wizard.action_stock()
            self.assertEqual(queued(), ['import_orders', 'sync_stock'], 'ordini una volta sola, prima delle quantità')
            self.assertEqual(Log.browse(stock['res_id']).sync_type, 'sync_stock')
            self.assertNotIn('res_id', wizard.action_stock(), 'già in coda: si apre l\'elenco')
        self.assertIn(self.env.ref('ke_prestashop_sync.menu_ps_sync_now').id,
                      self.env['ir.ui.menu'].with_user(user)._visible_menu_ids())
