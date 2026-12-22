"""Cerca merce (2026-12-16): ricerca per codice, quantità, spostamenti e prezzo."""
from odoo.exceptions import UserError
from odoo.tests import Form, TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestStockLookup(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Product = self.env['product.product']
        self.wh = self.env['stock.warehouse'].search([('company_id', '=', self.env.company.id)], limit=1)
        self.env['ir.config_parameter'].sudo().set_param('ke_amazon_sync.default_warehouse_id', self.wh.id)
        Loc = self.env['stock.location']
        self.shelf_a = Loc.create({'name': 'ZZL-A', 'location_id': self.wh.lot_stock_id.id, 'barcode': 'ZZLOC-A'})
        self.shelf_b = Loc.create({'name': 'ZZL-B', 'location_id': self.wh.lot_stock_id.id})
        self.product = self.Product.create({'name': 'ZZL Zzqartificiale', 'default_code': 'ZZL-1', 'is_storable': True,
                                            'barcode': '724049300001', 'list_price': 10.0})
        self.env['stock.quant']._update_available_quantity(self.product, self.shelf_a, 5)

    def _form(self, product=None):
        form = Form(self.env['ke.stock.lookup'])
        if product:
            form.product_id = product
        return form

    def test_find_by_codes(self):
        Lookup = self.Product.with_context(ke_stock_lookup=True)
        for code in ('0724049300001', '724049300001', 'zzl-1'):
            self.assertEqual([r[0] for r in Lookup.name_search(code)], [self.product.id], code)
        self.product.default_code = 'ZZL-2+'
        self.assertEqual(Lookup.name_search('ZZL-2')[0][0], self.product.id, 'codice con il "+" Amazon')
        self.env['product.supplierinfo'].create({'partner_id': self.env.company.partner_id.id,
                                                 'product_tmpl_id': self.product.product_tmpl_id.id,
                                                 'product_code': 'FORN-77'})
        self.assertEqual(Lookup.name_search('FORN-77')[0][0], self.product.id)
        self.assertEqual(Lookup.name_search('Zzqartificiale')[0][0], self.product.id, 'per nome: ricerca normale')

    def test_shows_locations_and_corrects(self):
        form = self._form(self.product)
        self.assertEqual(form.total_qty, 5)
        self.assertEqual(form.price, 10.0)
        self.assertEqual(len(form.line_ids), 1)
        with form.line_ids.edit(0) as line:
            self.assertEqual((line.location_id, line.quantity), (self.shelf_a, 5))
            line.new_quantity = 4
            line.move_qty = 3
            line.move_to_id = self.shelf_b
        with form.line_ids.new() as line:
            line.location_id = self.env['stock.location'].create(
                {'name': 'ZZL-C', 'location_id': self.wh.lot_stock_id.id})
            line.new_quantity = 2
        form.price = 12.5
        result = form.save().action_save()

        qty = lambda loc: sum(self.env['stock.quant'].search(
            [('product_id', '=', self.product.id), ('location_id', '=', loc.id)]).mapped('quantity'))
        self.assertEqual((qty(self.shelf_a), qty(self.shelf_b)), (1, 3))
        self.assertEqual(self.product.qty_available, 6)
        self.assertEqual(self.product.lst_price, 12.5)
        self.assertIn('Salvato', result['context']['default_message'])
        again = Form(self.env['ke.stock.lookup'].with_context(result['context']))
        self.assertEqual(sorted(again.line_ids._records, key=lambda r: r['quantity'])[0]['quantity'], 1)

    def test_variant_price_stays_on_variant(self):
        attr = self.env['product.attribute'].create({
            'name': 'ZZL Colore', 'value_ids': [(0, 0, {'name': n}) for n in ('Rosso', 'Blu')]})
        tmpl = self.env['product.template'].create({
            'name': 'ZZL Famiglia', 'list_price': 8.0, 'is_storable': True,
            'attribute_line_ids': [(0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, attr.value_ids.ids)]})]})
        red, blue = tmpl.product_variant_ids
        form = self._form(red)
        form.price = 9.0
        form.save().action_save()
        self.assertEqual((red.lst_price, blue.lst_price, tmpl.list_price), (9.0, 8.0, 8.0))

    def test_reserved_and_rights(self):
        quant = self.env['stock.quant'].search([('product_id', '=', self.product.id),
                                                ('location_id', '=', self.shelf_a.id)])
        quant.reserved_quantity = 3
        form = self._form(self.product)
        with form.line_ids.edit(0) as line:
            line.move_qty = 3
            line.move_to_id = self.shelf_b
        with self.assertRaisesRegex(UserError, 'liberi'):
            form.save().action_save()
        form = self._form(self.product)
        with form.line_ids.edit(0) as line:
            line.new_quantity = 2
        with self.assertRaisesRegex(UserError, 'riservati'):
            form.save().action_save()
        quant.reserved_quantity = 0

        user = self.env['res.users'].create({
            'name': 'ZZL Magazziniere', 'login': 'zzl_mag',
            'group_ids': [(6, 0, [self.env.ref('stock.group_stock_user').id])]})
        form = Form(self.env['ke.stock.lookup'].with_user(user))
        form.product_id = self.product
        with form.line_ids.edit(0) as line:
            line.new_quantity = 1
        with self.assertRaisesRegex(UserError, 'responsabili'):
            form.save().action_save()
        self.assertEqual(self.product.qty_available, 5)

    def test_open_product(self):
        wizard = self.env['ke.stock.lookup'].create({'product_id': self.product.id})
        action = wizard.action_open_product()
        self.assertEqual((action['res_model'], action['res_id']), ('product.template', self.product.product_tmpl_id.id))
        with self.assertRaises(UserError):
            self.env['ke.stock.lookup'].create({}).action_open_product()

    def test_open_variant(self):
        attr = self.env['product.attribute'].create({
            'name': 'ZZL Peso', 'value_ids': [(0, 0, {'name': n}) for n in ('1', '2')]})
        tmpl = self.env['product.template'].create({'name': 'ZZL Piombi', 'attribute_line_ids': [
            (0, 0, {'attribute_id': attr.id, 'value_ids': [(6, 0, attr.value_ids.ids)]})]})
        variant = tmpl.product_variant_ids[1]
        action = self.env['ke.stock.lookup'].create({'product_id': variant.id}).action_open_product()
        self.assertEqual((action['res_model'], action['res_id']), ('product.product', variant.id))

    def test_search_by_and_same_code(self):
        other = self.Product.create({'name': 'ZZL Altro', 'default_code': '724049300001', 'barcode': 'ZZL-1'})
        third = self.Product.create({'name': 'ZZL-1 nel nome', 'default_code': 'ZZL-1B'})

        def ids(code, by):
            Lookup = self.Product.with_context(ke_stock_lookup=True, ke_stock_lookup_by=by)
            return [r[0] for r in Lookup.name_search(code)]
        self.assertEqual(ids('724049300001', 'all'), [self.product.id, other.id], 'stesso codice: si sceglie')
        self.assertEqual(ids('724049300001', 'ean'), [self.product.id])
        self.assertEqual(ids('724049300001', 'sku'), [other.id])
        self.assertEqual(ids('0493000', 'ean'), [self.product.id], 'parte dell\'EAN')
        self.assertEqual(ids('ZZL-1', 'sku'), [self.product.id, third.id], 'esatto prima, poi chi lo contiene')
        self.assertEqual(ids('Zzqartificiale', 'sku'), [], 'mai per nome')
        row = self.Product.with_context(ke_stock_lookup=True).web_name_search('zzl-1b', {'display_name': {}})[0]
        self.assertNotIn('EAN', row['display_name'])
        row = self.Product.with_context(ke_stock_lookup=True, ke_stock_lookup_by='ean').web_name_search(
            '724049300001', {'display_name': {}})[0]
        self.assertIn('EAN 724049300001', row['__formatted_display_name'])
        wizard = self.env['ke.stock.lookup'].create({'search_by': 'sku'})
        self.assertEqual(wizard.action_new_search()['context']['default_search_by'], 'sku')

    def test_counted_quantity_replaces_and_message_stays(self):
        self.env['stock.quant']._update_available_quantity(self.product, self.shelf_a, 3)
        form = self._form(self.product)
        with form.line_ids.edit(0) as line:
            self.assertEqual(line.quantity, 8)
            line.new_quantity = 12
        result = form.save().action_save()
        self.assertEqual(self.product.qty_available, 12, 'la quantità contata sostituisce, non si somma')
        again = Form(self.env['ke.stock.lookup'].with_context(**result['context']))
        self.assertIn('8 → 12', again.message)
        self.assertEqual(again.total_qty, 12)
        again.product_id = self.Product.create({'name': 'ZZL altro', 'is_storable': True})
        self.assertFalse(again.message, 'altro prodotto: messaggio tolto')

    def test_scan_code_field(self):
        """Campo "Codice" con suono (2026-12-22): trovato, nessuno, più prodotti, modifiche da salvare."""
        wiz = self.env['ke.stock.lookup'].create({})
        self.assertEqual(wiz.action_scan('0724049300001'), 'ok')
        self.assertEqual((wiz.product_id, wiz.line_ids.location_id, wiz.line_ids.quantity),
                         (self.product, self.shelf_a, 5))
        self.assertEqual(wiz.action_scan('ZZL-NESSUNO'), 'warn')
        self.assertEqual(wiz.product_id, self.product, 'il prodotto trovato prima resta')
        wiz.line_ids.new_quantity = 4
        self.assertEqual(wiz.action_scan('ZZL-1'), 'ask', 'prima si salva la quantità cambiata')
        self.assertIn('Salva', wiz.message)
        wiz.line_ids.new_quantity = 5
        self.Product.create({'name': 'ZZL Doppio', 'default_code': 'ZZL-2', 'barcode': '724049300002'})
        self.Product.create({'name': 'ZZL Doppio bis', 'default_code': 'ZZL-3', 'barcode': '0724049300002'})
        self.assertEqual(wiz.action_scan('724049300002'), 'ask')
        self.assertIn('2 prodotti', wiz.message)
