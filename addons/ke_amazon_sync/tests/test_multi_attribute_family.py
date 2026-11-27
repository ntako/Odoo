"""Full Import: variante nuova in una famiglia con più attributi veri (2026-11-27), senza combinazioni incrociate."""
from odoo.tests.common import TransactionCase, tagged

from odoo.addons.ke_product_catalog.spec_rules import SPEC_KEYS

from .common import FakeSpApiClient, no_commit


@tagged('post_install', '-at_install')
class TestMultiAttributeFamily(TransactionCase):

    def test_amazon_child_added_as_single_variant(self):
        from odoo.addons.ke_amazon_sync.services.sync_engine import SyncEngine
        Key = self.env['ke.product.spec.key']
        keys = {c: Key._ensure(c, SPEC_KEYS[c][1], SPEC_KEYS[c][0]) for c in ('length', 'rod_power')}
        attr = self.env['product.attribute'].create({'name': 'ZZM Variante', 'create_variant': 'always'})
        values = self.env['product.attribute.value'].create(
            [{'attribute_id': attr.id, 'name': n} for n in ('a', 'b', 'c')])
        tmpl = self.env['product.template'].create({
            'name': 'ZZM Canna', 'type': 'consu',
            'attribute_line_ids': [(0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, values.ids)]})]})
        for variant, (length, power) in zip(tmpl.product_variant_ids, (('2.10 m', 'M'), ('2.10 m', 'H'), ('2.40 m', 'M'))):
            tmpl._ke_set_specs({keys['length']: length, keys['rod_power']: power}, 'supplier', 'en_US', variant=variant)
        tmpl.ke_apply_variant_attributes(['length', 'rod_power'])
        before = tmpl.product_variant_ids
        product = SyncEngine._parse_listing_report({
            'seller-sku': 'ZZM-NEW', 'asin1': 'B0ZZMNEW', 'item-name': 'ZZM Canna 2,70', 'price': '50',
            'fulfillment-channel': 'DEFAULT', 'quantity': '1', 'status': 'Active'})
        eng = SyncEngine(self.env, FakeSpApiClient())
        with no_commit(self.env):
            variant = eng._add_variant_to_template(tmpl, product, 'Variante', 'ZZM-NEW')
        self.assertTrue(variant)
        self.assertEqual(tmpl.product_variant_ids, before | variant, 'una sola variante in più')
        self.assertEqual((variant.x_amazon_asin, variant.x_amazon_sku), ('B0ZZMNEW', 'ZZM-NEW'))
        self.assertEqual(sorted(variant.product_template_attribute_value_ids.mapped('name')), ['ZZM-NEW', 'n/a'])
