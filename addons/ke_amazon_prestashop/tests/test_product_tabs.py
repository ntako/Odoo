"""Scheda PrestaShop subito dopo Amazon, su prodotto e variante (2026-12-21)."""
from lxml import etree

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestProductTabs(TransactionCase):

    def test_prestashop_right_after_amazon(self):
        for model, xmlid in (('product.template', 'product.product_template_only_form_view'),
                             ('product.product', 'product.product_normal_form_view')):
            arch = etree.fromstring(self.env[model].get_view(self.env.ref(xmlid).id, 'form')['arch'])
            pages = [p.get('name') for p in arch.xpath('//notebook/page')]
            self.assertEqual(pages.count('prestashop_tab'), 1, model)
            self.assertEqual(pages.index('prestashop_tab'), pages.index('amazon_tab') + 1, model)
