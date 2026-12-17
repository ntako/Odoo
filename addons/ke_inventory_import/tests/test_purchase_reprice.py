from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestPurchaseReprice(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.vendor = cls.env['res.partner'].create({'name': 'ZZR Fornitore'})
        cls.listed = cls.env['product.product'].create({'name': 'ZZR Egi', 'default_code': 'ZZR-1'})
        cls.unlisted = cls.env['product.product'].create({'name': 'ZZR Senza listino', 'default_code': 'ZZR-2'})
        cls.order = cls.env['purchase.order'].create({
            'partner_id': cls.vendor.id,
            'order_line': [
                (0, 0, {'product_id': cls.listed.id, 'product_qty': 5}),
                (0, 0, {'product_id': cls.unlisted.id, 'product_qty': 2, 'price_unit': 7.0}),
            ],
        })

    def test_reprice_after_pricelist_change(self):
        line, manual = self.order.order_line
        self.assertEqual(line.price_unit, 0.0, 'riga aggiunta quando il prodotto non aveva listino')
        # il listino arriva dopo (import), poi si ricalcola
        self.env['product.supplierinfo'].create({
            'partner_id': self.vendor.id, 'product_tmpl_id': self.listed.product_tmpl_id.id,
            'price': 6.2, 'discount': 51.4,
        })
        action = self.order.action_ke_reprice()
        self.assertEqual((line.price_unit, line.discount), (6.2, 51.4))
        self.assertAlmostEqual(line.price_unit_discounted, 6.2 * 0.486)
        self.assertEqual(manual.price_unit, 7.0, 'senza listino il prezzo scritto resta')
        self.assertIn('ZZR-2', action['params']['message'])
        self.assertIn('1 righe su 2', action['params']['message'])

    def test_reprice_overrides_manual_price(self):
        self.env['product.supplierinfo'].create({
            'partner_id': self.vendor.id, 'product_tmpl_id': self.listed.product_tmpl_id.id,
            'price': 6.2, 'discount': 51.4,
        })
        line = self.order.order_line[0]
        line.write({'price_unit': 9.0, 'discount': 10.0})
        self.order.action_ke_reprice()
        self.assertEqual((line.price_unit, line.discount), (6.2, 51.4))
