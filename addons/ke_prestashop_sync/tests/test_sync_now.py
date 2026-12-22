""""Sincronizza ora" PrestaShop (2026-12-18) da un utente non amministratore. Nessuna chiamata al negozio."""
import json
from unittest.mock import MagicMock, patch

from lxml import etree

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, tagged

from odoo.addons.ke_prestashop_sync.services.sync_engine import SyncEngine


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

    def test_product_buttons(self):
        """"Aggiorna da sito" / "Aggiorna su sito" sulla scheda prodotto (2026-12-21): solo quel prodotto."""
        Log = self.env['ke.prestashop.sync.log']
        Log.search([('state', 'in', ('queued', 'running'))]).state = 'cancelled'
        brand = self.env['ke.product.brand'].create({'name': 'ZZ Esclusa', 'ps_exclude': True})
        tmpl = self.env['product.template'].create({'name': 'ZZ Sito', 'default_code': 'ZZS1', 'list_price': 5})
        with patch.object(type(Log), '_get_client', lambda s, **k: True), \
                patch.object(self.env.cr, 'commit', lambda: None):
            for vals in ({'ps_sync_enabled': False}, {'ke_brand_id': brand.id}, {'active': False}):
                blocked = tmpl.copy(vals)
                with self.assertRaises(UserError):
                    blocked.action_ps_update_on_site()
            log = Log.browse(tmpl.action_ps_update_on_site()['res_id'])
            self.assertEqual((log.job_method, json.loads(log.job_kwargs)),
                             ('export_products_to_ps', {'product_ids': tmpl.ids, 'force_texts': True,
                                                        'refresh_images': True}))
            self.assertEqual(Log.search([('state', '=', 'queued')], order='id').mapped('sync_type'),
                             ['import_orders', 'export_products'], 'ordini prima della giacenza')
            log = Log.browse(tmpl.action_ps_update_from_site()['res_id'])
            self.assertEqual((log.job_method, json.loads(log.job_kwargs)),
                             ('refresh_products_from_ps', {'product_ids': tmpl.ids}))

    def test_variant_buttons_act_on_the_whole_product(self):
        """Scheda PrestaShop sulla variante: stessi pulsanti, sempre sul prodotto intero (2026-12-21)."""
        Log = self.env['ke.prestashop.sync.log']
        Log.search([('state', 'in', ('queued', 'running'))]).state = 'cancelled'
        attr = self.env['product.attribute'].create({
            'name': 'ZZS Peso', 'value_ids': [(0, 0, {'name': n}) for n in ('A', 'B')]})
        family = self.env['product.template'].create({
            'name': 'ZZ Famiglia', 'list_price': 5,
            'attribute_line_ids': [(0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, attr.value_ids.ids)]})]})
        variant = family.product_variant_ids[1]
        view = self.env.ref('product.product_normal_form_view')
        arch = etree.fromstring(self.env['product.product'].with_user(self.env.ref('base.user_admin')).get_view(
            view.id, 'form')['arch'])
        page = arch.xpath("//page[@name='prestashop_tab']")[0]
        self.assertTrue(page.xpath(".//field[@name='ps_combination_id']"))
        with patch.object(type(Log), '_get_client', lambda s, **k: True), \
                patch.object(self.env.cr, 'commit', lambda: None):
            for name in ('action_ps_update_on_site', 'action_ps_update_from_site'):
                self.assertTrue(page.xpath(f".//button[@name='{name}']"), name)
                log = Log.browse(getattr(variant, name)()['res_id'])
                self.assertEqual(json.loads(log.job_kwargs)['product_ids'], family.ids)

    def test_refresh_fills_only_empty_fields(self):
        tmpl = self.env['product.template'].create({'name': 'ZZ Sito', 'default_code': 'ZZS2', 'list_price': 0})
        other = self.env['product.template'].create({'name': 'ZZ Altro', 'default_code': 'ZZS3', 'list_price': 7})
        client = MagicMock()
        client.find_product_by_reference.return_value = 987654
        client.get_product.return_value = {'reference': 'NO', 'ean13': '8720565022843', 'price': '9.9'}
        engine = SyncEngine(self.env, client)

        def run(record):
            log = Log.create({'name': 'z', 'sync_type': 'import_products', 'state': 'running'})
            with patch.object(self.env.cr, 'commit', lambda: None):
                engine.refresh_products_from_ps(log, record.ids)
            return log
        Log = self.env['ke.prestashop.sync.log']
        self.assertEqual(run(tmpl).state, 'done')
        self.assertEqual((tmpl.ps_product_id, tmpl.name, tmpl.default_code, tmpl.list_price, tmpl.barcode),
                         (987654, 'ZZ Sito', 'ZZS2', 9.9, '8720565022843'))
        log = run(other)
        self.assertEqual(log.state, 'error')
        self.assertIn('già collegato', log.log_lines)
        self.assertFalse(other.ps_product_id)
