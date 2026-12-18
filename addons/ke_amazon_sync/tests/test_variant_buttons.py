"""Pulsanti della scheda Amazon dalla scheda di una variante (2026-12-18)."""
import base64
from unittest.mock import MagicMock, patch

from lxml import etree

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

_PIXEL = base64.b64encode(base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=='))
_ENGINE = 'odoo.addons.ke_amazon_sync.services.sync_engine'


@tagged('post_install', '-at_install')
class TestVariantButtons(TransactionCase):

    def setUp(self):
        super().setUp()
        attr = self.env['product.attribute'].create({
            'name': 'ZZB Peso', 'value_ids': [(0, 0, {'name': n}) for n in ('A', 'B')]})
        self.family = self.env['product.template'].create({
            'name': 'ZZB Famiglia',
            'attribute_line_ids': [(0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, attr.value_ids.ids)]})]})
        self.first, self.second = self.family.product_variant_ids
        self.first.x_amazon_asin, self.second.x_amazon_asin = 'B0ZZB00001', 'B0ZZB00002'

    def test_every_tab_button_exists_on_the_variant(self):
        view = self.env.ref('product.product_normal_form_view')
        arch = etree.fromstring(self.env['product.product'].get_view(view.id, 'form')['arch'])
        names = {b.get('name') for b in arch.xpath("//page[@name='amazon_tab']//button[@type='object']")}
        self.assertIn('action_amazon_download_image', names)
        self.assertEqual([n for n in names if not hasattr(type(self.first), n)], [])

    def test_image_of_the_variant_asin(self):
        client = MagicMock()
        client.get_catalog_item.return_value = {
            'images': [{'images': [{'variant': 'MAIN', 'link': 'https://x/i.jpg', 'width': 9, 'height': 9}]}]}
        self.family.image_1920 = _PIXEL
        with patch.object(type(self.family), '_get_sp_client', lambda s: client), \
                patch(f'{_ENGINE}._fetch_image_b64', return_value=_PIXEL):
            self.second.action_amazon_download_image()
        client.get_catalog_item.assert_called_once_with('B0ZZB00002')
        self.assertTrue(self.second.image_variant_1920)
        self.assertFalse(self.first.image_variant_1920)

    def test_family_variant_never_acts_on_a_sibling(self):
        for name in ('action_amazon_publish', 'action_amazon_refresh_from_catalog', 'action_amazon_sync_price_qty'):
            with self.assertRaisesRegex(UserError, 'famiglia'):
                getattr(self.second, name)()
        self.assertEqual(self.second.action_amazon_search_product_type()['context']['default_product_id'],
                         self.family.id)
