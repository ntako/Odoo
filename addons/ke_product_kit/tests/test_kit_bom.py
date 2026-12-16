from odoo.exceptions import UserError
from odoo.tests import Form, TransactionCase, tagged

from ..services import kit_bom


@tagged('post_install', '-at_install')
class TestKitBom(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Product = cls.env['product.product']
        cls.comp_a = Product.create({'name': 'ZZK Totanara A', 'default_code': 'ZZK-900001', 'is_storable': True})
        cls.comp_b = Product.create({'name': 'ZZK Totanara B', 'default_code': 'ZZK-900002', 'is_storable': True})
        cls.comp_c = Product.create({'name': 'ZZK Totanara C', 'default_code': 'ZZK-900003', 'is_storable': True})
        cls.kit = Product.create({'name': 'ZZK Set 3 totanare', 'default_code': 'ZZK-900001-900002-900003',
                                  'is_storable': True})
        cls.kit_missing = Product.create({'name': 'ZZK Set incompleto', 'default_code': 'ZZK-900001-900009',
                                          'is_storable': True})
        cls.warehouse = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1)
        cls.stock = cls.warehouse.lot_stock_id

    def _qty(self, product):
        return sum(self.env['stock.quant'].search([
            ('product_id', '=', product.id), ('location_id', 'child_of', self.stock.id),
        ]).mapped('quantity'))

    def _wizard(self, products):
        return self.env['ke.kit.bom.wizard'].with_context(
            active_model='product.product', active_ids=products.ids,
        ).create({})

    def test_split_code(self):
        self.assertEqual(kit_bom.split_kit_code('SUDP-538126-538122-538125'),
                         ['SUDP-538126', 'SUDP-538122', 'SUDP-538125'])
        self.assertEqual(kit_bom.split_kit_code('SACAR-34911-50303B'), ['SACAR-34911', 'SACAR-50303B'])
        self.assertEqual(kit_bom.split_kit_code('SUDP-538126'), [])
        self.assertEqual(kit_bom.split_kit_code(False), [])

    def test_preview_and_create(self):
        wiz = self._wizard(self.kit | self.kit_missing | self.comp_a)
        by_product = {l.product_id: l for l in wiz.line_ids}
        self.assertEqual(by_product[self.kit].state, 'ok')
        self.assertTrue(by_product[self.kit].create_bom)
        self.assertEqual(by_product[self.kit_missing].state, 'missing')
        self.assertEqual(by_product[self.kit_missing].missing, 'ZZK-900009')
        self.assertEqual(by_product[self.comp_a].state, 'not_kit')

        wiz.action_create()
        bom = self.env['mrp.bom'].search([('product_tmpl_id', '=', self.kit.product_tmpl_id.id)])
        self.assertEqual(len(bom), 1)
        self.assertEqual(bom.type, 'normal')
        self.assertEqual(bom.bom_line_ids.product_id, self.comp_a | self.comp_b | self.comp_c)
        self.assertEqual(set(bom.bom_line_ids.mapped('product_qty')), {1.0})
        # Il kit NON diventa un "kit" Odoo: tiene la sua giacenza.
        self.assertFalse(self.kit.is_kits)
        self.assertFalse(self.kit_missing.bom_ids)

        # Una seconda volta: c'è già la distinta.
        self.assertEqual(self._wizard(self.kit).line_ids.state, 'has_bom')

    def test_assemble_unbuild_and_sell_component(self):
        self._wizard(self.kit).action_create()
        bom = self.kit.bom_ids
        Quant = self.env['stock.quant']
        for comp in self.comp_a | self.comp_b | self.comp_c:
            Quant._update_available_quantity(comp, self.stock, 5)
        # Kit già confezionati in giacenza (come FBA/Cavallino): si può ancora.
        Quant._update_available_quantity(self.kit, self.stock, 4)
        self.assertEqual(self._qty(self.kit), 4)

        # Assemblaggio di 2 kit.
        mo_form = Form(self.env['mrp.production'])
        mo_form.product_id = self.kit
        mo_form.bom_id = bom
        mo_form.product_qty = 2
        mo = mo_form.save()
        mo.action_confirm()
        mo.button_mark_done()
        self.assertEqual(mo.state, 'done')
        self.assertEqual(self._qty(self.kit), 6)
        self.assertEqual(self._qty(self.comp_a), 3)

        # Smontaggio di 1 kit: tornano i pezzi singoli.
        unbuild = self.env['mrp.unbuild'].create({
            'product_id': self.kit.id, 'bom_id': bom.id, 'product_qty': 1,
        })
        unbuild.action_unbuild()
        self.assertEqual(self._qty(self.kit), 5)
        self.assertEqual(self._qty(self.comp_b), 4)

        # Vendita di un componente da solo.
        partner = self.env['res.partner'].create({'name': 'ZZK Cliente'})
        so = self.env['sale.order'].create({
            'partner_id': partner.id, 'warehouse_id': self.warehouse.id,
            'order_line': [(0, 0, {'product_id': self.comp_c.id, 'product_uom_qty': 1})],
        })
        so.action_confirm()
        picking = so.picking_ids
        picking.move_ids.quantity = 1
        picking.move_ids.picked = True
        picking.button_validate()
        self.assertEqual(self._qty(self.comp_c), 3)
        self.assertEqual(self._qty(self.kit), 5)

    def test_create_missing_components(self):
        categ = self.env['product.category'].create({'name': 'ZZK Totanare'})
        kit = self.env['product.product'].create({
            'name': 'ZZK – KIT 2/3/4 Pezzi Totanare Egi Vedova #2.5', 'default_code': 'ZZK-7771301-7771304',
            'is_storable': True, 'categ_id': categ.id,
        })
        false_kit = self.env['product.product'].create({'name': 'ZZK Amo', 'default_code': 'ZZK-900001-2'})
        # Kit senza nessun componente: compare comunque fra i candidati;
        # codice + confezione no.
        candidates = kit_bom.kit_candidates(self.env)
        self.assertIn(kit, candidates)
        self.assertNotIn(self.env['product.product'].search([('default_code', '=', 'ZZK-SPRO-146521-1000')]), candidates)

        wiz = self._wizard(kit | false_kit)
        line = wiz.line_ids.filtered(lambda l: l.product_id == kit)
        self.assertEqual(line.state, 'missing')
        self.assertFalse(line.create_bom)
        line.create_bom = True
        wiz.action_prepare_components()
        self.assertEqual(wiz.component_ids.mapped('code'), ['ZZK-7771301', 'ZZK-7771304'])
        self.assertEqual(wiz.component_ids[0].name, 'ZZK – Totanare Egi Vedova #2.5 – ZZK-7771301')
        wiz.component_ids[0].name = 'ZZK Totanara Vedova #2.5 nera'
        wiz.action_create_components()
        comp = self.env['product.product'].search([('default_code', '=', 'ZZK-7771301')])
        self.assertEqual(comp.name, 'ZZK Totanara Vedova #2.5 nera')
        self.assertEqual(comp.categ_id, categ)
        self.assertTrue(comp.is_storable)
        self.assertFalse(comp.barcode)
        self.assertFalse(wiz.component_ids)
        self.assertEqual(line.state, 'ok')
        wiz.action_create()
        self.assertEqual(kit.bom_ids.bom_line_ids.product_id.mapped('default_code'),
                         ['ZZK-7771301', 'ZZK-7771304'])

        # Codice + confezione: rifiutato.
        wiz2 = self._wizard(false_kit)
        wiz2.line_ids.create_bom = True
        with self.assertRaises(UserError):
            wiz2.action_prepare_components()

    def test_components_from_screen(self):
        """Come dalla schermata: le colonne in sola lettura passano dal form."""
        kit = self.env['product.product'].create({
            'name': 'ZZK Set Totanare Ragno', 'default_code': 'ZZK-6661301-6661304', 'is_storable': True,
        })
        form = Form(self.env['ke.kit.bom.wizard'].with_context(
            active_model='product.product', active_ids=kit.ids))
        with form.line_ids.edit(0) as line:
            line.create_bom = True
        wiz = form.save()
        self.assertEqual(wiz.line_ids.missing, 'ZZK-6661301, ZZK-6661304')
        wiz.action_prepare_components()

        form = Form(wiz)
        with form.component_ids.edit(0) as comp:
            comp.name = 'ZZK Totanara Ragno #2.5 col. 01'
        wiz = form.save()
        wiz.action_create_components()
        self.assertEqual(wiz.line_ids.state, 'ok')

        form = Form(wiz)
        wiz = form.save()
        wiz.action_create()
        self.assertEqual(kit.bom_ids.bom_line_ids.product_id.mapped('name'),
                         ['ZZK Totanara Ragno #2.5 col. 01', 'ZZK Totanare Ragno – ZZK-6661304'])
