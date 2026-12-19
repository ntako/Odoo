"""
Varianti delle famiglie da catalogo fornitore e import Amazon (2026-12-19, import della Germania): niente
doppioni, e unione di quelli già creati.
"""
from unittest.mock import patch

from odoo.tests.common import TransactionCase, tagged

from .common import FakeSpApiClient, make_report_row, no_commit

ATTR_INFO = 'odoo.addons.ke_amazon_sync.services.sync_engine._get_variant_attr_info'


@tagged('post_install', '-at_install')
class TestCatalogMerge(TransactionCase):

    def setUp(self):
        super().setUp()
        from odoo.addons.ke_amazon_sync.services.sync_engine import SyncEngine
        self.SyncEngine = SyncEngine
        self.env['res.lang']._activate_lang('de_DE')
        Marketplace = self.env['ke.amazon.marketplace']
        Marketplace.search([]).write({'active': False})
        self.de = Marketplace.create({
            'name': 'ZZC DE', 'code': 'ZZCD', 'marketplace_id': 'ZZC_DE', 'active': True, 'sequence': 2,
            'lang_id': self.env['res.lang'].search([('code', '=', 'de_DE')]).id})
        self.env['ir.config_parameter'].sudo().set_param('ke_amazon_sync.marketplace_id', 'ZZC_IT')
        attr = self.env['product.template']._ke_attribute_for_label('Taglia')
        values = self.env['product.attribute.value']
        for size in ('ZZM', 'ZZL', 'ZZXL'):
            values |= values.create({'attribute_id': attr.id, 'name': size})
        self.family = self.env['product.template'].create({
            'name': 'Completo Catalogo', 'is_storable': True,
            'attribute_line_ids': [(0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, values.ids)]})]})
        self.m, self.l, self.xl = self.family.product_variant_ids
        for variant, code, ean in ((self.m, 'ZZC-1', '4044641996591'), (self.l, 'ZZC-2', '028632996607'),
                                   (self.xl, 'ZZC-3', False)):
            variant.write({'default_code': code, 'barcode': ean, 'standard_price': 54.43})

    def _import(self, parents, rows, keep=True, eans=None):
        eng = self.SyncEngine(self.env, FakeSpApiClient(parents, ean_by_asin=eans, marketplace_id='ZZC_DE'))
        eng.keep_structure = keep
        log = self.env['ke.amazon.sync.log'].create({'name': 'ZZC', 'sync_type': 'full_import'})
        with no_commit(self.env):
            eng.full_import_report_rows(log, rows, 0, len(rows), True)
        self.assertEqual(log.products_error, 0, log.log_lines)
        self.env.flush_all()
        self.env.invalidate_all()
        return log

    def _check_linked(self, log):
        self.assertEqual(log.log_lines.count('COLLEGATO alla variante di catalogo'), 3, log.log_lines)
        self.assertNotIn('CREATO', log.log_lines)
        self.assertEqual(self.family.name, 'Completo Catalogo')
        self.assertEqual(len(self.family.product_variant_ids), 3)
        self.assertEqual(self.family.x_amazon_parent_asin, f'ODOO-FAM-{self.family.id}')
        for variant, code, asin in ((self.m, 'ZZC-1', 'B0ZZCA0001'), (self.l, 'ZZC-2', 'B0ZZCA0002'),
                                    (self.xl, 'ZZC-3', 'B0ZZCA0003')):
            self.assertEqual((variant.default_code, variant.x_amazon_asin), (code, asin))
            self.assertEqual(self.env['ke.amazon.listing'].search([('asin', '=', asin)]).product_id, variant)

    def _rows(self):
        return [make_report_row('ZZC-1+', asin='B0ZZCA0001', name='Anzug (M)'),        # codice
                make_report_row('ZZ-ALTRO', asin='B0ZZCA0002', name='Anzug (L)'),      # solo EAN, con zero davanti
                make_report_row('ZZC-3+', asin='B0ZZCA0003', name='Anzug (XL)')]

    def test_import_links_catalog_variants_as_family(self):
        parents = {f'B0ZZCA000{i}': 'B0ZZCPAR01' for i in (1, 2, 3)}
        for keep in (True, False):
            with self.subTest(keep=keep), self.env.cr.savepoint() as sp:
                self._check_linked(self._import(parents, self._rows(), keep, {'B0ZZCA0002': '0028632996607'}))
                # Secondo giro: niente di nuovo.
                log = self._import(parents, self._rows(), keep, {'B0ZZCA0002': '0028632996607'})
                self.assertNotIn('CREATO', log.log_lines)
                self.assertEqual(len(self.family.product_variant_ids), 3)
                sp.rollback()
                self.env.invalidate_all()

    def test_import_links_catalog_variants_as_simple(self):
        self._check_linked(self._import({}, self._rows(), True, {'B0ZZCA0002': '0028632996607'}))

    def test_different_ean_is_flagged(self):
        log = self._import({}, [make_report_row('ZZC-1+', asin='B0ZZCA0001', name='Anzug')], True,
                           {'B0ZZCA0001': '4044641000000'})
        self.assertIn('DA VERIFICARE (EAN diverso su Amazon)', log.log_lines)
        self.assertEqual(self.m.barcode, '4044641996591')

    def _doubles(self):
        """Doppioni come quelli creati prima della correzione: una famiglia e un prodotto singolo."""
        sizes = {'ZZC-1+': 'M', 'ZZC-2+': 'L', 'ZZC-3+': 'XL'}
        parents = {'B0ZZCA0001': 'B0ZZCPAR01', 'B0ZZCA0002': 'B0ZZCPAR01'}
        rows = [make_report_row(sku, asin=f'B0ZZCA000{i}', name=f'Anzug ({sizes[sku]})')
                for i, sku in enumerate(sizes, 1)]
        with patch(ATTR_INFO, lambda product, catalog: ('Taglia', sizes[product['sku']])), \
                patch.object(self.SyncEngine, '_attach_to_catalog_variant', lambda *a: None):
            self._import(parents, rows)
        doubles = self.env['ke.amazon.listing'].search([('asin', 'like', 'B0ZZCA000')]).product_id
        self.assertEqual(len(doubles), 3)
        self.assertFalse(doubles & self.family.product_variant_ids)
        return doubles

    def test_merge_doubles(self):
        doubles = self._doubles()
        location = self.env['stock.warehouse'].search([], limit=1).lot_stock_id
        double_m = doubles.filtered(lambda p: 'ZZC-1' in (p.default_code or ''))
        self.env['stock.quant']._update_available_quantity(double_m, location, 4)
        order = self.env['sale.order'].create({
            'partner_id': self.env['res.partner'].create({'name': 'ZZC'}).id,
            'order_line': [(0, 0, {'product_id': double_m.id, 'price_unit': 101.61, 'name': 'Titolo Amazon'})]})
        wizard = self.env['ke.amazon.catalog.merge'].create({'created_from': '2000-01-01'})
        wizard.write({'line_ids': [(0, 0, v) for v in wizard._candidates(wizard.created_from)
                                   if v['double_id'] in doubles.ids]})
        self.assertEqual({(l.sku, l.target_id) for l in wizard.line_ids},
                         {('ZZC-1+', self.m), ('ZZC-2+', self.l), ('ZZC-3+', self.xl)})
        self.assertTrue(all(wizard.line_ids.mapped('selected')), wizard.line_ids.mapped('note'))
        wizard.action_merge()
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertNotIn('Non uniti', wizard.result)
        self.assertFalse(any((doubles | doubles.product_tmpl_id.with_context(
            active_test=False).product_variant_ids).mapped('active')))
        self.assertFalse(any(doubles.product_tmpl_id.mapped('active')))
        self.assertEqual((self.m.x_amazon_sku, self.m.x_amazon_asin), ('ZZC-1+', 'B0ZZCA0001'))
        self.assertEqual((self.m.default_code, self.m.barcode, self.m.standard_price),
                         ('ZZC-1', '4044641996591', 54.43))
        self.assertEqual(self.m.with_context(location=location.id).qty_available, 4)
        self.assertEqual((order.order_line.product_id, order.order_line.price_unit, order.order_line.name),
                         (self.m, 101.61, 'Titolo Amazon'))
        self.assertEqual(self.family.name, 'Completo Catalogo')
        self.assertEqual(self.SyncEngine(self.env, None)._find_amazon_product_variant('ZZC-3+', 'B0ZZCA0003'), self.xl)
        # Un import successivo aggiorna le varianti di catalogo, senza ricreare né saltare nulla.
        log = self._import({'B0ZZCA0001': 'B0ZZCPAR01', 'B0ZZCA0002': 'B0ZZCPAR01'},
                           [make_report_row(f'ZZC-{i}+', asin=f'B0ZZCA000{i}', name='Anzug') for i in (1, 2, 3)])
        self.assertNotIn('CREATO', log.log_lines)
        self.assertNotIn('SALTATO', log.log_lines)
        self.assertEqual(len(self.family.product_variant_ids), 3)

    def test_blocked_and_dotted_codes_not_selected(self):
        doubles = self._doubles()
        self.m.x_amazon_asin = 'B0ZZCALTRO'
        double_xl = doubles.filtered(lambda p: 'ZZC-3' in (p.default_code or ''))
        self.env['ke.amazon.listing'].search([('product_id', '=', double_xl.id)]).sku = 'ZZC-3.+'
        double_xl.write({'x_amazon_sku': 'ZZC-3.+'})
        lines = {v['double_id']: v for v in self.env['ke.amazon.catalog.merge']._candidates('2000-01-01')}
        double_m = doubles.filtered(lambda p: 'ZZC-1' in (p.default_code or ''))
        self.assertNotIn(double_m.id, lines, 'la variante di catalogo ha un altro ASIN')
        self.assertFalse(lines[double_xl.id]['selected'])
