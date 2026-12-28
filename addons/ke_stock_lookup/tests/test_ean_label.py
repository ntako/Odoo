"""Etichetta EAN dalla scheda prodotto (2026-12-28): contenuto, codice del produttore, controlli, PDF."""
from odoo.exceptions import UserError
from odoo.tests import Form, TransactionCase, tagged

from ..services import ean_label as svc
from ..services.stock_arrival import get_pack_uom

PIECE, RED, BOX = '8054391234560', '8054391234577', '18054391234567'


@tagged('post_install', '-at_install')
class TestEanLabel(TransactionCase):

    def setUp(self):
        super().setUp()
        self.env.user.group_ids |= self.env.ref('stock.group_stock_user') | self.env.ref('uom.group_uom')
        self.product = self.env['product.product'].create({
            'name': 'ZZE Galleggiante Sensation', 'default_code': 'TUB-12345XX', 'barcode': PIECE,
            'is_storable': True})

    def _wizard(self, product=None):
        action = (product or self.product).action_ke_ean_label()
        return self.env['ke.stock.ean.label'].browse(action['res_id'])

    def test_manufacturer_code(self):
        Product = self.env['product.product']
        self.assertEqual(svc.manufacturer_code(self.product), '12345XX')
        self.assertEqual(svc.manufacturer_code(Product.new({'default_code': 'PFS-1004767'})), '1004767')
        self.assertEqual(svc.manufacturer_code(Product.new({'default_code': 'C4C-AB12'})), 'AB12')
        self.assertEqual(svc.manufacturer_code(Product.new({'default_code': 'AB12'})), 'AB12', 'senza prefisso: com\'è')
        self.assertEqual(svc.manufacturer_code(Product.new({'default_code': 'TUB-'})), 'TUB-', 'solo prefisso: com\'è')
        partner = self.env['res.partner'].create({'name': 'ZZE Fornitore'})
        plain = Product.create({'name': 'ZZE Senza', 'default_code': 'ARTICOLO1',
                                'seller_ids': [(0, 0, {'partner_id': partner.id, 'product_code': 'F-998'})]})
        self.assertEqual(svc.manufacturer_code(plain), 'F-998', 'senza prefisso: il codice del fornitore')

    def test_check_digit(self):
        self.assertTrue(svc.ean_check_ok(PIECE))
        self.assertTrue(svc.ean_check_ok('028632022740'), 'UPC da 12 cifre')
        self.assertFalse(svc.ean_check_ok('8054391234564'))
        self.assertEqual(svc.symbology('028632022740'), ('EAN13', '002863202274'), 'UPC: stesse barre dell\'EAN-13')
        self.assertEqual(svc.symbology(BOX)[0], 'Code128', 'GTIN-14 della scatola')
        self.assertIsNone(svc.symbology('8054391234564'))

    def test_barcode_bars_exact_module(self):
        svg = str(svc.barcode_svg(PIECE))
        self.assertIn('width="23.75mm"', svg, 'EAN-13: 95 moduli da 0,25 mm')
        self.assertEqual(svg.count('<rect'), 30)
        self.assertNotIn('viewbox', svg.lower())

    def test_label_and_pdf(self):
        wizard = self._wizard()
        self.assertFalse(wizard.warning)
        self.assertIn('Cod. <b>12345XX</b>', wizard.preview)
        self.assertIn('ZZE Galleggiante Sensation', wizard.preview)
        wizard.copies = 3
        action = wizard.action_print()
        self.assertEqual(action['report_name'], 'ke_stock_lookup.report_ean_label_document')
        html, _ = self.env['ir.actions.report']._render_qweb_html(
            'ke_stock_lookup.report_ean_label_document', wizard.ids)
        html = html.decode()
        self.assertEqual(html.count('page-break-after:always'), 2, '3 etichette, nessuna pagina vuota in coda')
        self.assertEqual(html.count(PIECE), 3)
        self.assertNotIn('<link', html, 'nessun foglio di stile per URL')
        self.assertNotIn('/report/barcode/', html)

    def test_variant_and_pack(self):
        color = self.env['product.attribute'].create({'name': 'ZZE Colore', 'value_ids': [
            (0, 0, {'name': 'Rosso'}), (0, 0, {'name': 'Verde'})]})
        template = self.env['product.template'].create({'name': 'ZZE Ami', 'attribute_line_ids': [
            (0, 0, {'attribute_id': color.id, 'value_ids': [(6, 0, color.value_ids.ids)]})]})
        red = template.product_variant_ids.filtered(lambda p: p.product_template_attribute_value_ids.name == 'Rosso')
        red.write({'barcode': RED, 'default_code': 'PFS-777'})
        box = get_pack_uom(self.env, red, 10)
        template.uom_ids = box
        self.env['product.uom'].create({'product_id': red.id, 'uom_id': box.id, 'barcode': BOX})
        wizard = self._wizard(red)
        self.assertEqual((wizard.product_id, wizard.variant_count, wizard.pack_count), (red, 2, 1))
        self.assertIn('Rosso', wizard.preview)
        wizard.pack_id = red.product_uom_ids
        self.assertIn('Rosso · Confezione da 10', wizard.preview)
        self.assertIn(BOX, wizard.preview)
        from_template = self.env['ke.stock.ean.label'].browse(template.action_ke_ean_label()['res_id'])
        self.assertEqual(from_template.product_tmpl_id, template)

    def test_no_ean_or_wrong_check_digit(self):
        self.product.barcode = False
        wizard = self._wizard()
        self.assertIn('non ha un EAN', wizard.warning)
        with self.assertRaises(UserError):
            wizard.action_print()
        self.product.barcode = '8054391234564'
        wizard = self._wizard()
        self.assertIn('cifra di controllo sbagliata', wizard.warning)
        wizard = self._wizard()
        self.product.barcode = PIECE
        wizard.copies = 0
        with self.assertRaises(UserError):
            wizard.action_print()

    def test_form_and_button(self):
        with Form(self.env['ke.stock.ean.label'].with_context(default_product_tmpl_id=self.product.product_tmpl_id.id,
                                                              default_product_id=self.product.id)) as form:
            form.copies = 2
        arch = self.env['product.template'].get_view(view_type='form')['arch']
        self.assertIn('action_ke_ean_label', arch)
