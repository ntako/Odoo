import io

from odoo.tests import HttpCase, TransactionCase, tagged

from ..services import purchase_export


@tagged('post_install', '-at_install')
class TestPurchaseExport(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.vendor = cls.env['res.partner'].create({'name': 'ZZE Fornitore'})
        cls.product = cls.env['product.product'].create({
            'name': 'ZZE Totanara', 'default_code': 'ZZE-22621', 'barcode': '0805383147602',
        })
        cls.env['product.supplierinfo'].create({
            'partner_id': cls.vendor.id, 'product_tmpl_id': cls.product.product_tmpl_id.id,
            'product_code': '22621XX', 'price': 10.0,
        })
        cls.order = cls.env['purchase.order'].create({
            'partner_id': cls.vendor.id,
            'order_line': [
                (0, 0, {'display_type': 'line_section', 'name': 'Sezione', 'product_qty': 0}),
                (0, 0, {'product_id': cls.product.id, 'product_qty': 3, 'price_unit': 10.0, 'discount': 60}),
            ],
        })

    def test_rows(self):
        rows = purchase_export.order_rows(self.order)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row['code'], 'ZZE-22621')
        self.assertEqual(row['supplier_code'], '22621XX')
        self.assertEqual(row['barcode'], '0805383147602')
        self.assertEqual(row['name'], 'ZZE Totanara')
        self.assertEqual(row['qty'], 3)
        self.assertAlmostEqual(row['price_net'], 4.0)
        self.assertAlmostEqual(row['subtotal'], 12.0)
        self.assertEqual(purchase_export.file_name(self.order, 'xlsx'), 'RdP %s.xlsx' % self.order.name)

    def test_files(self):
        rows = purchase_export.order_rows(self.order)
        csv_data = purchase_export.to_csv(rows).decode('utf-8-sig').splitlines()
        self.assertTrue(csv_data[0].startswith('Ordine;Stato;Fornitore;Codice;Codice fornitore;EAN'))
        self.assertIn(';0805383147602;', csv_data[1])
        self.assertIn(';4,00;12,00;', csv_data[1])
        data = purchase_export.to_xlsx(rows)
        self.assertTrue(data.startswith(b'PK'))
        try:
            import openpyxl
        except ImportError:
            return
        sheet = openpyxl.load_workbook(io.BytesIO(data)).active
        self.assertEqual(sheet.cell(2, 6).value, '0805383147602')   # EAN come testo, zero iniziale
        self.assertEqual(sheet.cell(2, 13).value, 12.0)

    def test_action(self):
        action = self.order.action_ke_export_lines('csv')
        self.assertEqual(action['url'], '/ke_inventory_import/purchase_export?ids=%s&fmt=csv' % self.order.id)


@tagged('post_install', '-at_install')
class TestPurchaseExportDownload(HttpCase):

    def test_download(self):
        vendor = self.env['res.partner'].create({'name': 'ZZE Fornitore web'})
        product = self.env['product.product'].create({'name': 'ZZE Amo', 'default_code': 'ZZE-1', 'barcode': '2000000000011'})
        order = self.env['purchase.order'].create({
            'partner_id': vendor.id,
            'order_line': [(0, 0, {'product_id': product.id, 'product_qty': 2, 'price_unit': 5.0})],
        })
        self.env['res.users'].create({
            'name': 'ZZE Acquisti', 'login': 'zze_acquisti', 'password': 'zze_acquisti_test',
            'group_ids': [(6, 0, [self.env.ref('purchase.group_purchase_user').id])],
        })
        self.authenticate('zze_acquisti', 'zze_acquisti_test')
        res = self.url_open('/ke_inventory_import/purchase_export?ids=%s&fmt=xlsx' % order.id)
        self.assertEqual(res.status_code, 200)
        self.assertIn('spreadsheetml', res.headers['Content-Type'])
        self.assertIn('RdP', res.headers['Content-Disposition'])
        self.assertTrue(res.content.startswith(b'PK'))
        res = self.url_open('/ke_inventory_import/purchase_export?ids=%s&fmt=csv' % order.id)
        self.assertIn(';2000000000011;', res.content.decode('utf-8-sig'))


@tagged('post_install', '-at_install')
class TestCsvFileDownload(HttpCase):

    def test_download(self):
        content = 'Codice;Descrizione\n4569502;Luna Verde Egi “3,5”\n'.encode('cp1252')
        record = self.env['inventory.csv.file'].create({
            'name': 'ZZD listino', 'file_name': 'Tubertini nuovo 0,01.csv',
            'file_data': __import__('base64').b64encode(content),
        })
        action = record.action_download()
        self.assertEqual(action['type'], 'ir.actions.act_url')
        self.assertIn('/web/content/inventory.csv.file/%d/file_data/' % record.id, action['url'])
        self.env['res.users'].create({
            'name': 'ZZD Magazzino', 'login': 'zzd_magazzino', 'password': 'zzd_magazzino_pw',
            'group_ids': [(4, self.env.ref('stock.group_stock_user').id)],
        })
        self.authenticate('zzd_magazzino', 'zzd_magazzino_pw')
        response = self.url_open(action['url'])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, content, 'il file torna identico, byte per byte')
        self.assertIn('attachment', response.headers.get('Content-Disposition', ''))
        self.assertIn('Tubertini', response.headers.get('Content-Disposition', ''))


@tagged('post_install', '-at_install')
class TestPurchaseReportEan(TransactionCase):

    def test_ean_in_reports(self):
        vendor = self.env['res.partner'].create({'name': 'ZZP Fornitore'})
        product = self.env['product.product'].create({'name': 'ZZP Egi', 'barcode': '8056769003143'})
        order = self.env['purchase.order'].create({
            'partner_id': vendor.id,
            'order_line': [(0, 0, {'product_id': product.id, 'product_qty': 5, 'price_unit': 6.2})],
        })
        for report in ('purchase.report_purchase_quotation', 'purchase.action_report_purchase_order'):
            html = self.env['ir.actions.report']._render_qweb_html(report, order.ids)[0].decode()
            self.assertIn('EAN', html, report)
            self.assertIn('8056769003143', html, report)
