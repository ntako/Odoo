"""Specifiche uguali su tutte le varianti: una riga sul prodotto (2026-12-01)."""
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestSpecMerge(TransactionCase):

    def setUp(self):
        super().setUp()
        self.env['res.lang']._activate_lang('it_IT')
        Key = self.env['ke.product.spec.key']
        self.line_type = Key.create({'code': 'zzm_line_type', 'name': 'ZZM Tipo di filo'})
        self.diameter = Key.create({'code': 'zzm_diameter', 'name': 'ZZM Diametro'})
        self.brand = Key.create({'code': 'zzm_brand', 'name': 'ZZM Marca'})
        attr = self.env['product.attribute'].create({'name': 'ZZM Diametro', 'value_ids': [
            (0, 0, {'name': n}) for n in ('0,16', '0,18', '0,20')]})
        self.tmpl = self.env['product.template'].create({'name': 'ZZM Filo', 'attribute_line_ids': [
            (0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, attr.value_ids.ids)]})]})
        self.variants = self.tmpl.product_variant_ids
        for variant, dia in zip(self.variants, ('0,16 mm', '0,18 mm', '0,20 mm')):
            for lang, line_type in (('it_IT', 'Monofilo'), ('en_US', 'Monofilament')):
                self.tmpl._ke_set_specs({self.line_type: line_type, self.diameter: dia}, 'amazon', lang, variant=variant)

    def _rows(self, key):
        return self.env['ke.product.spec'].search([('product_tmpl_id', '=', self.tmpl.id), ('key_id', '=', key.id)])

    def test_common_value_moves_to_product(self):
        removed = self.tmpl._ke_merge_common_specs()
        common = self._rows(self.line_type)
        self.assertEqual(len(common), 1)
        self.assertFalse(common.product_id, 'sul prodotto')
        self.assertEqual((common.with_context(lang='it_IT').value, common.with_context(lang='en_US').value),
                         ('Monofilo', 'Monofilament'), 'tutte le traduzioni')
        self.assertEqual(common.source, 'amazon')
        self.assertEqual(len(self._rows(self.diameter)), 3, 'il diametro cambia: resta per variante')
        self.assertEqual(removed, 2)
        self.assertEqual(self.tmpl._ke_merge_common_specs(), 0, 'di nuovo: niente')

    def test_not_all_variants_or_different_values_stay(self):
        self.env['ke.product.spec'].search([('product_id', '=', self.variants[2].id),
                                             ('key_id', '=', self.line_type.id)]).unlink()
        self.tmpl._ke_merge_common_specs()
        self.assertEqual(len(self._rows(self.line_type)), 2, 'manca su una variante: resta com\'era')

    def test_existing_product_row(self):
        self.tmpl._ke_set_specs({self.brand: 'Namaka'}, 'manual', 'it_IT')
        for variant in self.variants:
            self.tmpl._ke_set_specs({self.brand: 'Namaka'}, 'manual', 'it_IT', variant=variant)
        self.tmpl._ke_set_specs({self.line_type: 'Fluorocarbon'}, 'manual', 'it_IT')
        self.tmpl._ke_merge_common_specs()
        self.assertEqual(len(self._rows(self.brand)), 1, 'uguali a quella del prodotto: tolte')
        self.assertEqual(len(self._rows(self.line_type)), 4, 'il prodotto dice altro: non si tocca niente')

    def test_short_variant_label(self):
        spec = self._rows(self.diameter).filtered(lambda s: s.product_id == self.variants[0])
        self.assertEqual(spec.variant_label, '0,16')

    def test_variant_form_shows_only_its_specs(self):
        self.tmpl._ke_merge_common_specs()
        first = self.variants[0]
        specs = first.ke_variant_spec_ids
        self.assertEqual(sorted(specs.mapped('key_id.code')), ['zzm_diameter', 'zzm_line_type'])
        self.assertEqual(specs.filtered(lambda s: s.key_id == self.diameter).with_context(lang='it_IT').value, '0,16 mm')
        self.assertEqual(specs.filtered(lambda s: s.key_id == self.line_type).scope_label, 'Tutte le varianti')
        self.assertEqual(specs.filtered(lambda s: s.key_id == self.diameter).scope_label, 'Questa variante')
