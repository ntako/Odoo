"""Controllo fattura fornitore (2026-12-28): lettura del CSV Tubertini, esiti per riga, fattura in bozza."""
import base64

from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from ..services import invoice_file

HEADER = 'CodiceArticolo;Descrizione;EAN;Qta;RRP;Valuta;Prezzo;Sconto;Totale;Iva;HS CODE;Paese Origine;\r\n'


def row(code, desc, ean, qty, price, disc, amount, vat=' 22,0'):
    return f'{code};{desc};{ean};{qty};{price};Eur;{price};{disc};{amount};{vat};95079000;CINA;\r\n'


@tagged('post_install', '-at_install')
class TestPurchaseCheck(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tax = cls.company_data['default_tax_purchase']
        cls.tax.amount = 22
        cls.vendor = cls.env['res.partner'].create({'name': 'ZZP Tubertini'})
        Product = cls.env['product.product']
        mk = lambda code, ean: Product.create({
            'name': f'ZZP {code}', 'default_code': code, 'barcode': ean, 'is_storable': True,
            'supplier_taxes_id': [(6, 0, cls.tax.ids)]})
        cls.ok = mk('TUB-24218', '8053831140010')        # nel file "24218XX": ok
        cls.short = mk('TUB-4569606', '8053831516358')   # fatturati 5, arrivato 1
        cls.cheaper = mk('TUB-42700', '8053831528788')   # sconto in fattura migliore
        cls.extra = mk('TUB-21011', '8053831129862')     # arrivato, non in fattura
        cls.pending = mk('TUB-28048', '8053831512916')   # ordinato, non arrivato, non in fattura
        cls.other = mk('TUB-54502', '8053831279963')     # in fattura, non nell'ordine
        cls.gift = mk('TUB-721210C', '8053831517164')    # omaggio
        cls.order = cls.env['purchase.order'].create({
            'partner_id': cls.vendor.id,
            'order_line': [(0, 0, {'product_id': p.id, 'product_qty': q, 'price_unit': price, 'discount': d,
                                   'tax_ids': [(6, 0, cls.tax.ids)]})
                           for p, q, price, d in [(cls.ok, 50, 12.3, 60), (cls.short, 5, 6.2, 51.4),
                                                  (cls.cheaper, 10, 2.5, 46), (cls.extra, 5, 7.1, 60),
                                                  (cls.pending, 15, 16.5, 60)]]})
        cls.order.button_confirm()
        picking = cls.order.picking_ids
        got = {cls.ok: 50, cls.short: 1, cls.cheaper: 10, cls.extra: 5, cls.pending: 0}
        for move in picking.move_ids:
            move.quantity = got[move.product_id]
            move.picked = True
        res = picking.button_validate()
        if isinstance(res, dict) and res.get('res_model'):
            wizard = Form.from_action(cls.env, res).save()
            wizard.process()

    def _check(self, text, **kw):
        check = self.env['ke.purchase.check'].create({
            'purchase_id': self.order.id, 'file': base64.b64encode(text.encode('cp1252')),
            'file_name': 'FT_1_8317.csv', **kw})
        check.action_check()
        return check

    def _text(self):
        return (HEADER + row('24218XX', 'Uc4 Gorilla Black 300+50m D. 0,18mm', '8053831140010', 50, '12,300', '50+20',
                             '246,000')
                + row('4569606', 'Luna Rossa Egi', '8053831516358', 5, '6,200', '46+10', '15,070')
                + row('42700XX', 'Trave T-110', '8053831528788', 10, '2,500', '46+10', '12,150')
                + row('54502XX', 'Tendilenza Concept', '8053831279963', 5, '3,660', '46+10', '8,890')
                + row('721210C', 'Pile Flash sz XL', '8053831517164', 1, '54,000', 'SC.MERCE', '0,000')
                + row('99999XX', 'Articolo sconosciuto', '', 2, '1,000', '', '2,000')
                + row('88888XX', 'Omaggio sconosciuto', '', 1, '9,000', 'SC.MERCE', '0,000'))

    def test_parse(self):
        self.assertEqual(invoice_file.discount('46+10'), (51.4, False))
        self.assertEqual(invoice_file.discount('50+15'), (57.5, False))
        self.assertEqual(invoice_file.discount('50,00'), (50.0, False))
        self.assertEqual(invoice_file.discount('SC.MERCE')[1], True)
        self.assertEqual(invoice_file.number('1.234,56'), 1234.56)
        self.assertEqual(invoice_file.ref_from_filename('FT_1_8317.csv'), '8317')
        with self.assertRaises(UserError):
            invoice_file.discount('10%+netto')
        with self.assertRaises(UserError):
            invoice_file.parse('tubertini_csv', b'Codice;Qta\r\n1;2\r\n')

    def test_statuses(self):
        check = self._check(self._text())
        self.assertEqual(check.invoice_ref, '8317', 'dal nome del file')
        got = {(l.product_id, l.kind): l for l in check.line_ids}
        P = self.env['product.product']
        self.assertEqual(got[self.ok, 'invoice'].status, 'ok', '50+20 è proprio il 60% dell\'ordine')
        self.assertEqual(got[self.ok, 'invoice'].match, 'EAN')
        self.assertEqual(got[self.short, 'invoice'].status, 'missing')
        self.assertIn('ne mancano 4', got[self.short, 'invoice'].note)
        self.assertEqual(got[self.cheaper, 'invoice'].status, 'price')
        self.assertEqual(got[self.other, 'invoice'].status, 'not_ordered')
        self.assertEqual(got[self.gift, 'invoice'].status, 'free')
        unknown = check.line_ids.filtered(lambda l: not l.product_id)
        self.assertEqual(sorted(unknown.mapped('status')), ['free', 'unknown'], 'un omaggio non in Odoo resta omaggio')
        self.assertEqual(got[self.extra, 'order'].status, 'extra')
        self.assertEqual(got[self.pending, 'order'].status, 'pending')
        check.invalidate_recordset(['line_ids'])
        self.assertEqual(check.line_ids.mapped('status')[:3], ['unknown', 'missing', 'extra'],
                         'prima quello che va guardato')
        self.assertEqual(check.amount_lines, 284.11)
        self.assertEqual(check.financial_discount, 14.21, '5% di Tubertini')
        self.assertIn('Prodotto non trovato: 1', check.summary)

    def test_code_without_ean(self):
        text = HEADER + row('42700XX', 'Trave T-110', '', 10, '2,500', '46,00', '13,500')
        check = self._check(text)
        line = check.line_ids.filtered(lambda l: l.kind == 'invoice')
        self.assertEqual((line.product_id, line.match, line.status), (self.cheaper, 'codice', 'ok'))

    def test_bill(self):
        check = self._check(self._text(), invoice_date='2026-12-22', transport_cost=13.0)
        check.document_total = 1.0
        check.action_create_bill()
        bill = check.bill_id
        self.assertEqual((bill.state, bill.move_type, bill.ref, bill.partner_id), ('draft', 'in_invoice', '8317',
                                                                                  self.vendor))
        lines = bill.invoice_line_ids
        ok = lines.filtered(lambda l: l.product_id == self.ok)
        self.assertEqual((ok.quantity, ok.price_unit, ok.discount, ok.price_subtotal), (50, 12.3, 60, 246.0))
        self.assertEqual(ok.purchase_line_id.product_id, self.ok, 'collegata all\'ordine')
        self.assertEqual(ok.tax_ids, self.tax)
        gift = lines.filtered(lambda l: l.product_id == self.gift)
        self.assertEqual((gift.price_subtotal, gift.tax_ids), (0.0, self.tax.browse()), 'omaggio senza IVA')
        other = lines.filtered(lambda l: l.product_id == self.other)
        self.assertFalse(other.purchase_line_id)
        self.assertEqual(other.tax_ids, self.tax)
        disc = lines.filtered(lambda l: l.name.startswith('Sconto finanziario'))
        self.assertEqual((disc.price_subtotal, disc.tax_ids), (-14.21, self.tax))
        self.assertTrue(lines.filtered(lambda l: l.name == 'Spese di trasporto'))
        self.assertAlmostEqual(bill.amount_untaxed, 284.11 - 14.21 + 13.0, places=2)
        self.assertAlmostEqual(check.total_difference, 1.0 - bill.amount_total, places=2)
        short_pol = self.order.order_line.filtered(lambda l: l.product_id == self.short)
        self.assertEqual(short_pol.qty_invoiced, 5, 'fatturati 5 anche se arrivato 1')

        # Rifatto: stessa bozza, righe sostituite; il controllo non conta la sua bozza come "già fatturato".
        check.action_check()
        self.assertEqual(check.line_ids.filtered(lambda l: l.product_id == self.ok).qty_arrived, 50)
        check.action_create_bill()
        self.assertEqual(check.bill_id, bill)
        self.assertEqual(len(bill.invoice_line_ids.filtered(lambda l: l.product_id == self.ok)), 1)

        again = self._check(self._text(), invoice_date='2026-12-22')
        with self.assertRaises(UserError):
            again.action_create_bill()

    def test_align_untaxed(self):
        """Pochi centesimi di differenza con l'imponibile del documento: si corregge lo sconto finanziario; oltre 1 € no."""
        check = self._check(self._text(), invoice_date='2026-12-22', document_untaxed=284.11 - 14.21 - 0.05)
        check.action_create_bill()
        self.assertAlmostEqual(check.bill_untaxed, 284.11 - 14.21 - 0.05, places=2)
        self.assertAlmostEqual(check.financial_discount, 14.26, places=2)
        self.assertIn('Imponibile allineato', check.message_ids[1].body)
        check.action_create_bill()
        self.assertAlmostEqual(check.financial_discount, 14.26, places=2, msg='rifatta: stessa correzione, non doppia')
        far = self._check(self._text(), invoice_date='2026-12-23', invoice_ref='X2', document_untaxed=100.0)
        far.action_create_bill()
        self.assertAlmostEqual(far.financial_discount, 14.21, places=2, msg='differenza grande: non si tocca')

    def test_order_button_and_form(self):
        action = self.order.action_ke_invoice_check()
        self.assertEqual(action['context']['default_purchase_id'], self.order.id)
        with Form(self.env['ke.purchase.check'].with_context(default_purchase_id=self.order.id)) as form:
            self.assertEqual((form.code_prefix, form.code_suffix, form.financial_discount_pct), ('TUB-', 'XX', 5.0))
        new = self.env['ke.purchase.check'].new({'file_name': 'FT_1_9999.csv'})
        new._onchange_file_name()
        self.assertEqual(new.invoice_ref, '9999')
