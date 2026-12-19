"""
Full Import di un solo marketplace senza modificare i prodotti già presenti (2026-12-19, Germania):
nomi, famiglie e prodotti singoli restano, si aggiungono annunci e famiglie nuove.
"""
from unittest.mock import patch

from odoo.tests.common import TransactionCase, tagged

from odoo.addons.ke_amazon_sync.services.sp_api_client import SpApiClient

from .common import FakeSpApiClient, make_report_row, no_commit


@tagged('post_install', '-at_install')
class TestSingleMarketplaceImport(TransactionCase):

    def setUp(self):
        super().setUp()
        from odoo.addons.ke_amazon_sync.services.sync_engine import SyncEngine
        self.SyncEngine = SyncEngine
        Lang = self.env['res.lang']
        for code in ('it_IT', 'de_DE'):
            Lang._activate_lang(code)
        self.env = self.env(context=dict(self.env.context, lang='it_IT'))
        Marketplace = self.env['ke.amazon.marketplace']
        Marketplace.search([]).write({'active': False})
        langs = {code: self.env['res.lang'].search([('code', '=', code)]).id for code in ('it_IT', 'de_DE')}
        self.it = Marketplace.create({
            'name': 'ZZS IT', 'code': 'ZZSI', 'marketplace_id': 'ZZS_IT', 'active': True, 'sequence': 1,
            'lang_id': langs['it_IT']})
        self.de = Marketplace.create({
            'name': 'ZZS DE', 'code': 'ZZSD', 'marketplace_id': 'ZZS_DE', 'active': True, 'sequence': 2,
            'lang_id': langs['de_DE']})
        self.env['ir.config_parameter'].sudo().set_param('ke_amazon_sync.marketplace_id', 'ZZS_IT')
        self._import('ZZS_IT', {'B0ZZSA0001': 'B0ZZSPAR01', 'B0ZZSA0002': 'B0ZZSPAR01'}, [
            make_report_row('ZZS-A1', asin='B0ZZSA0001', name='Canna Test (Blu)'),
            make_report_row('ZZS-A2', asin='B0ZZSA0002', name='Canna Test (Rosso)'),
            make_report_row('ZZS-S1', asin='B0ZZSS0001', name='Forbici Test'),
        ])
        self.family = self._template('B0ZZSPAR01')
        self.simple = self.env['product.product'].search([('default_code', '=', 'ZZS-S1')]).product_tmpl_id
        self.manual = self.env['product.template'].create({
            'name': 'Guadino a mano', 'default_code': 'GUA-1', 'barcode': '8051234567890',
            'standard_price': 7.5, 'list_price': 20})

    def _template(self, parent_asin):
        return self.env['product.template'].search([('x_amazon_parent_asin', '=', parent_asin)])

    def _import(self, marketplace_id, parents, rows, keep=False, eans=None):
        eng = self.SyncEngine(self.env, FakeSpApiClient(parents, ean_by_asin=eans, marketplace_id=marketplace_id))
        eng.keep_structure = keep
        log = self.env['ke.amazon.sync.log'].create({'name': 'ZZS', 'sync_type': 'full_import'})
        with no_commit(self.env):
            eng.full_import_report_rows(log, rows, 0, len(rows), True)
        self.assertEqual(log.products_error, 0, log.log_lines)
        self.env.flush_all()
        self.env.invalidate_all()
        return log

    def _german_import(self, keep=True):
        # In Germania: famiglia raggruppata in modo diverso, le forbici e il guadino in una famiglia.
        return self._import('ZZS_DE', {
            'B0ZZSA0001': 'B0ZZSPARDE', 'B0ZZSA0002': 'B0ZZSPARDE', 'B0ZZSS0001': 'B0ZZSPARD2',
            'B0ZZSM0001': 'B0ZZSPARD3', 'B0ZZSN0001': 'B0ZZSPARD4', 'B0ZZSN0002': 'B0ZZSPARD4',
        }, [
            make_report_row('ZZS-A1', asin='B0ZZSA0001', name='Angelrute Test (Blau)', price='31'),
            make_report_row('ZZS-A2', asin='B0ZZSA0002', name='Angelrute Test (Rot)', price='32'),
            make_report_row('ZZS-S1', asin='B0ZZSS0001', name='Schere Test (Schwarz)', price='33'),
            make_report_row('ZZS-M1', asin='B0ZZSM0001', name='Kescher Test (Gross)', price='34'),
            make_report_row('ZZS-N1', asin='B0ZZSN0001', name='Anzug Test (M)', price='120'),
            make_report_row('ZZS-N2', asin='B0ZZSN0002', name='Anzug Test (L)', price='120'),
        ], keep=keep, eans={'B0ZZSM0001': '8051234567890'})

    def _listing(self, sku):
        return self.env['ke.amazon.listing'].search([('marketplace_id', '=', self.de.id), ('sku', '=', sku)])

    def test_existing_products_untouched_and_new_family_created(self):
        name, variants = self.family.name, self.family.product_variant_ids
        prices = (self.family.list_price, self.simple.list_price)
        log = self._german_import()
        # Famiglia già importata: stesso nome, stesse varianti, annunci tedeschi aggiunti.
        self.assertEqual(self.family.name, name)
        self.assertEqual(self.family.product_variant_ids, variants)
        self.assertFalse(self._template('B0ZZSPARDE'))
        self.assertEqual(self._listing('ZZS-A1').product_id, variants.filtered(lambda v: v.x_amazon_sku == 'ZZS-A1'))
        # Prodotto singolo: resta singolo, nome italiano intatto, testo tedesco aggiunto.
        self.assertEqual(self.simple.name, 'Forbici Test')
        self.assertFalse(self.simple.x_amazon_parent_asin)
        self.assertIn('Schere', self.simple.with_context(lang='de_DE').name)
        self.assertEqual(self._listing('ZZS-S1').product_id, self.simple.product_variant_id)
        # Prodotto a mano con lo stesso EAN: niente unione né archiviazione.
        self.assertTrue(self.manual.active)
        self.assertEqual((self.manual.name, self.manual.barcode, self.manual.default_code, self.manual.standard_price),
                         ('Guadino a mano', '8051234567890', 'GUA-1', 7.5))
        self.assertEqual(self._listing('ZZS-M1').product_id, self.manual.product_variant_id)
        self.assertEqual((self.family.list_price, self.simple.list_price, self.manual.list_price), prices + (20,))
        # Famiglia nuova creata con le sue varianti.
        self.assertEqual(len(self._template('B0ZZSPARD4').product_variant_ids), 2)
        self.assertEqual(log.log_lines.count('DA VERIFICARE'), 2, log.log_lines)
        self.assertIn(f'id={self.manual.id}', log.log_lines)

    def test_new_family_has_one_size_attribute(self):
        """Famiglia nuova da un marketplace tedesco: un attributo solo, una variante per taglia."""
        sizes = {'ZZS-T1': 'M', 'ZZS-T2': 'L', 'ZZS-T3': 'XL'}
        attr = self.env['product.template']._ke_attribute_for_label('Taglia')
        attr.with_context(lang='de_DE').name = 'Größe'
        with patch('odoo.addons.ke_amazon_sync.services.sync_engine._get_variant_attr_info',
                   lambda product, catalog: ('Taglia', sizes[product['sku']])):
            log = self._import('ZZS_DE', {f'B0ZZST000{i}': 'B0ZZSPARD5' for i in (1, 2, 3)}, [
                make_report_row(f'ZZS-T{i}', asin=f'B0ZZST000{i}', name='Thermoanzug Test') for i in (1, 2, 3)
            ], keep=True)
        family = self._template('B0ZZSPARD5')
        self.assertEqual(family.attribute_line_ids.attribute_id, attr, log.log_lines)
        self.assertEqual({v.x_amazon_sku: v.product_template_attribute_value_ids.mapped('name')
                          for v in family.product_variant_ids}, {sku: [size] for sku, size in sizes.items()})
        self.assertNotIn('ERRORE', log.log_lines)

    def test_names_only_in_imported_language(self):
        name = self.family.name
        self._german_import()
        self.env['ke.amazon.listing'].search([('marketplace_id', '=', self.it.id)]).write(
            {'item_name': 'Canna Test Nuova'})
        self.SyncEngine(self.env, None).recompute_family_names(only_marketplaces=self.de)
        self.env.invalidate_all()
        self.assertEqual(self.family.name, name)
        self.assertIn('Angelrute', self.family.with_context(lang='de_DE').name)

    def test_normal_import_keeps_italian_name_on_promotion(self):
        """Import normale: il singolo diventa famiglia come prima, ma col nome italiano."""
        self._german_import(keep=False)
        self.assertEqual(self.simple.x_amazon_parent_asin, 'B0ZZSPARD2')
        self.assertEqual(self.simple.name, 'Forbici Test')
        self.assertIn('Schere', self.simple.with_context(lang='de_DE').name)

    def test_family_without_attributes_keeps_its_variant(self):
        family = self.env['product.template'].create({'name': 'Famiglia senza attributi', 'x_amazon_parent_asin': 'B0ZZSPARX1'})
        variant = family.product_variant_id
        variant.write({'x_amazon_sku': 'ZZS-X1', 'x_amazon_asin': 'B0ZZSX0001', 'default_code': 'ZZS-X1'})
        log = self._import('ZZS_DE', {'B0ZZSX0002': 'B0ZZSPARX1'},
                           [make_report_row('ZZS-X2', asin='B0ZZSX0002', name='Neue Variante (XL)')], keep=True)
        self.assertEqual(family.product_variant_ids, variant)
        self.assertEqual((variant.x_amazon_sku, variant.x_amazon_asin, variant.default_code),
                         ('ZZS-X1', 'B0ZZSX0001', 'ZZS-X1'))
        self.assertIn('DA VERIFICARE', log.log_lines)

    def test_brands_and_categories_only_on_new_products(self):
        from odoo.addons.ke_amazon_sync.services.category_map import CategoryMapper
        self.simple.write({'x_amazon_brand': 'ZZS Marca', 'x_amazon_category': 'ZZS Categoria',
                           'ke_brand_id': False})
        self.env['ke.amazon.category.map'].create({
            'name': 'ZZS Categoria', 'categ_id': self.env['product.category'].create({'name': 'ZZS Dest'}).id})
        self.simple.categ_id = CategoryMapper(self.env).default_category()
        before = self.simple.categ_id
        self.env.flush_all()
        self.SyncEngine(self.env, None).assign_brands_from_amazon(created_after='2999-01-01')
        CategoryMapper(self.env).assign(created_after='2999-01-01')
        self.assertFalse(self.simple.ke_brand_id)
        self.assertEqual(self.simple.categ_id, before)

    def test_wizard_starts_only_chosen_marketplaces(self):
        params = self.env['ir.config_parameter'].sudo()
        Log = self.env['ke.amazon.sync.log']
        for key, _label in Log.EXCLUSIVE_SYNCS:
            params.set_param(f'ke_amazon_sync.{key}', 'idle')
        wizard = self.env['ke.amazon.full.import'].create({})
        self.assertEqual(wizard.marketplace_ids, self.it | self.de)
        self.assertFalse(wizard.keep_structure)
        wizard.marketplace_ids = self.de
        self.assertTrue(wizard.keep_structure, 'proposto quando non sono tutti')
        with no_commit(self.env), patch.object(SpApiClient, 'validate_credentials', lambda self: True), \
                patch.object(type(Log), '_start_thread') as start:
            wizard.action_start()
        start.assert_called_once()
        self.assertEqual(params.get_param('ke_amazon_sync.import_marketplace_queue'), str(self.de.id))
        self.assertEqual(params.get_param('ke_amazon_sync.import_keep_structure'), 'True')
