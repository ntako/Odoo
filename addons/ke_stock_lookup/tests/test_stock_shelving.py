"""Sposta su scaffale e Inventario a scaffale (2026-12-22): etichetta, merce, merce da sistemare."""
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from ..services.stock_arrival import get_pack_uom

PIECE, PACK, OTHER = '8054391299913', '8054391299920', '8054391299937'


class ShelfCase(TransactionCase):
    """Magazzino di prova: filo 15 in un'ubicazione vecchia, 3 in CAV/Arundo, 4 in ZZS01-01-2; ami 2 in CAV/Arundo."""

    def setUp(self):
        super().setUp()
        self.env.user.group_ids |= self.env.ref('stock.group_stock_manager') | self.env.ref('uom.group_uom')
        Shelving = self.env['ke.stock.shelving']
        self.wh = Shelving.new({}).warehouse_id
        self.root = self.wh.lot_stock_id
        Location = self.env['stock.location']
        self.old = Location.create({'name': 'ZZ-M1-R1-S1-DX', 'location_id': self.root.id})
        self.shelf1 = Location.create({'name': 'ZZS01-01-1', 'barcode': 'ZZS01-01-1', 'location_id': self.root.id})
        self.shelf2 = Location.create({'name': 'ZZS01-01-2', 'barcode': 'ZZS01-01-2', 'location_id': self.root.id})
        Product = self.env['product.product']
        self.line = Product.create({'name': 'ZZS Filo', 'default_code': 'ZZS-1', 'is_storable': True,
                                    'barcode': PIECE})
        self.hook = Product.create({'name': 'ZZS Ami', 'default_code': 'ZZS-2', 'is_storable': True,
                                    'barcode': OTHER})
        pack = get_pack_uom(self.env, self.line, 10)
        self.line.product_tmpl_id.uom_ids = pack
        self.env['product.uom'].create({'product_id': self.line.id, 'uom_id': pack.id, 'barcode': PACK})
        Quant = self.env['stock.quant']
        Quant._update_available_quantity(self.line, self.old, 15)
        Quant._update_available_quantity(self.line, self.root, 3)
        Quant._update_available_quantity(self.line, self.shelf2, 4)
        Quant._update_available_quantity(self.hook, self.root, 2)

    def _qty(self, product, location):
        return sum(self.env['stock.quant'].search([('product_id', '=', product.id),
                                                   ('location_id', '=', location.id)]).mapped('quantity'))


@tagged('post_install', '-at_install')
class TestStockShelving(ShelfCase):

    def setUp(self):
        super().setUp()
        Shelving = self.env['ke.stock.shelving']
        self.shelving = Shelving.browse(Shelving.action_open_scan()['res_id'])

    def test_shelve_from_old_and_root(self):
        s = self.shelving
        self.assertEqual(s.action_scan(PIECE), 'ask', 'prima l\'etichetta')
        self.assertFalse(s.line_ids)
        self.assertEqual(s.action_scan('zzs01-01-1'), 'times')
        self.assertEqual(s.location_id, self.shelf1)
        self.assertEqual(s.action_scan(PACK), 'ok')
        self.assertEqual(s.action_scan('3x' + PIECE), 'ok')
        self.assertEqual(s.action_scan('5x'), 'times')
        self.assertEqual(s.action_scan(PIECE), 'ok')
        self.assertEqual(s.line_ids.counted, 18, '10 + 3 + 5: tutto quello da sistemare (15 + 3)')
        self.assertEqual(s.action_scan(PIECE), 'warn', 'il 19° non c\'è da sistemare')
        s.action_undo()
        self.assertEqual(s.line_ids.counted, 18)
        self.assertEqual(s.action_scan('ZZS01-01-2'), 'times')
        self.assertEqual(s.scan_times, 5, 'il moltiplicatore resta anche cambiando ubicazione (2026-12-28)')
        s.action_reset_times()
        self.assertEqual(s.action_scan(OTHER), 'ok')
        s.line_ids.filtered(lambda l: l.product_id == self.hook).counted = 5
        self.assertEqual(self.shelving.action_open_scan()['res_id'], s.id, 'la lettura aperta si riprende')
        s.action_apply()
        self.assertEqual(s.state, 'done')
        self.assertEqual((self._qty(self.line, self.shelf1), self._qty(self.line, self.old),
                          self._qty(self.line, self.root)), (18, 0, 0))
        self.assertEqual(self._qty(self.line, self.shelf2), 4, 'la merce già su uno scaffale non si tocca')
        self.assertEqual((self._qty(self.hook, self.shelf2), self._qty(self.hook, self.root)), (2, 0))
        hook_line = s.line_ids.filtered(lambda l: l.product_id == self.hook)
        self.assertEqual(hook_line.moved, 2)
        self.assertIn('3 non trovati', s.result)
        self.assertEqual(self.line.qty_available, 22, 'spostamenti: il totale non cambia')
        with self.assertRaises(UserError):
            s.action_scan(PIECE)
        self.assertNotEqual(self.env['ke.stock.shelving'].action_open_scan()['res_id'], s.id)

    def test_read_as(self):
        """"Leggo" (2026-12-28): con Confezioni l'EAN del pezzo conta la confezione, con Pezzi un pezzo."""
        self.line.product_uom_ids.unlink()
        s = self.shelving
        s.action_scan('ZZS01-01-1')
        self.assertEqual(s.action_scan(PIECE), 'ask')
        s.action_skip()
        s.read_as = 'pack'
        self.assertEqual(s.action_scan(PIECE), 'ok')
        self.assertIn('come confezione da 10', s.message)
        s.read_as = 'piece'
        self.assertEqual(s.action_scan(PIECE), 'ok')
        self.assertEqual(s.line_ids.counted, 11)

    def test_root_and_unknown(self):
        s = self.shelving
        self.assertEqual(s.action_scan(self.root.barcode or self.root.name), 'ask')
        self.assertEqual(s.action_scan('ZZ-M1-R1-S1-DX'), 'ask', 'le ubicazioni vecchie non sono una destinazione')
        self.assertFalse(s.location_id)
        s.action_scan('ZZS01-01-1')
        self.assertEqual(s.action_scan('8054391299944'), 'ask')
        self.assertEqual(s.pending, 'unknown')
        self.assertEqual(s.action_scan(PIECE), 'ask', 'prima si risponde')
        s.pending_product_id = self.hook
        with self.assertRaises(UserError):
            s.action_register()  # il pezzo ha già un EAN
        s.pending_pieces = 6
        s.action_register()
        self.assertEqual((s.line_ids.product_id, s.line_ids.counted, s.message_ok), (self.hook, 6, False),
                         'confezione da 6 registrata, ma da sistemare ce ne sono 2')

    def test_reserved_not_moved(self):
        self.env['stock.quant']._update_reserved_quantity(self.hook, self.root, 2)
        s = self.shelving
        s.action_scan('ZZS01-01-1')
        self.assertEqual(s.action_scan(OTHER), 'warn', 'i pezzi riservati per ordini non sono da sistemare')
        s.action_apply()
        self.assertEqual((self._qty(self.hook, self.root), self._qty(self.hook, self.shelf1)), (2, 0))


@tagged('post_install', '-at_install')
class TestShelfCount(ShelfCase):

    def _count(self, env=None):
        Count = (env or self.env)['ke.stock.shelf.count']
        return Count.browse(Count.action_open_scan()['res_id'])

    def _rows(self, count):
        return {(l.location_id.name, l.product_id.default_code): (l.expected, l.counted) for l in count.line_ids}

    def test_more_and_new(self):
        c = self._count()
        self.assertEqual(c.action_scan('ZZS01-01-2'), 'times')
        self.assertEqual(self._rows(c), {('ZZS01-01-2', 'ZZS-1'): (4, 0)}, 'le righe di quello che Odoo dà lì')
        self.assertEqual(c.action_scan('6x' + PIECE), 'ok', '2 in più, presi da sistemare')
        c.action_scan('ZZS01-01-1')
        self.assertEqual(c.action_scan(OTHER), 'ok')
        c.line_ids.filtered(lambda l: l.product_id == self.hook).counted = 5
        self.assertEqual(c.action_scan(OTHER), 'warn', '6 contro 2 da sistemare: servirebbe una rettifica')
        c.action_undo()
        c.action_apply()
        self.assertEqual(c.state, 'done')
        self.assertEqual((self._qty(self.line, self.shelf2), self._qty(self.line, self.old)), (6, 13))
        self.assertEqual((self._qty(self.hook, self.shelf1), self._qty(self.hook, self.root)), (5, 0))
        hook = c.line_ids.filtered(lambda l: l.product_id == self.hook)
        self.assertEqual((hook.adjusted, hook.short, hook.taken), (3, 0, f'{self.root.name} 2'))
        self.assertEqual(self.hook.qty_available, 5)

    def test_missing_goes_back(self):
        self.env['stock.quant']._update_reserved_quantity(self.line, self.shelf2, 1)
        c = self._count()
        c.action_scan('ZZS01-01-2')
        c.action_apply()
        self.assertEqual((self._qty(self.line, self.shelf2), self._qty(self.line, self.root)), (1, 6),
                         '3 tornano da sistemare, quello riservato resta')
        self.assertEqual(self.line.qty_available, 22, 'nessuna rettifica per quello che manca')
        self.assertEqual((c.line_ids.back, c.line_ids.short), (3, 1))
        self.assertIn('riservati per ordini', c.result)

    def test_moved_between_shelves(self):
        """Lo stesso prodotto trovato su un altro ripiano: prima torna da sistemare, poi va dove è stato letto."""
        Quant = self.env['stock.quant']
        Quant._update_available_quantity(self.line, self.old, -15)
        Quant._update_available_quantity(self.line, self.root, -3)
        c = self._count()
        c.action_scan('ZZS01-01-1')
        c.action_scan('4x' + PIECE)
        c.action_scan('ZZS01-01-2')
        c.action_apply()
        self.assertEqual((self._qty(self.line, self.shelf1), self._qty(self.line, self.shelf2)), (4, 0))
        self.assertEqual(self.line.qty_available, 4)
        self.assertEqual(sum(c.line_ids.mapped('adjusted')), 0, 'nessuna rettifica')

    def test_user_no_adjust(self):
        user = self.env['res.users'].create({'name': 'ZZ Magazzino', 'login': 'zz_mag_count',
                                             'group_ids': [(6, 0, [self.env.ref('stock.group_stock_user').id])]})
        c = self._count(self.env(user=user))
        c.action_scan('ZZS01-01-1')
        c.action_scan('5x' + OTHER)
        c.action_apply()
        self.assertEqual((self._qty(self.hook, self.shelf1), self.hook.qty_available), (2, 2), 'niente rettifica')
        self.assertEqual(c.line_ids.short, 3)
        self.assertIn('da un responsabile', c.result)


@tagged('post_install', '-at_install')
class TestPutAway(ShelfCase):
    """Metti a posto (2026-12-22): dal ricevimento convalidato."""

    def _receipt(self, *rows):
        ptype = self.wh.in_type_id
        supplier = self.env.ref('stock.stock_location_suppliers')
        picking = self.env['stock.picking'].create({
            'picking_type_id': ptype.id, 'location_id': supplier.id, 'location_dest_id': self.root.id,
            'move_ids': [(0, 0, {'product_id': p.id, 'product_uom_qty': qty, 'product_uom': p.uom_id.id,
                                 'location_id': supplier.id, 'location_dest_id': self.root.id}) for p, qty in rows]})
        picking.action_confirm()
        for move in picking.move_ids:
            move.quantity = move.product_uom_qty
            move.picked = True
        picking.button_validate()
        self.assertEqual(picking.state, 'done')
        return picking

    def test_put_away(self):
        picking = self._receipt((self.hook, 4), (self.line, 2))
        with self.assertRaises(UserError):
            self.env['ke.stock.shelving'].action_open_picking(self._receipt_draft())
        s = self.env['ke.stock.shelving'].browse(picking.action_ke_put_away()['res_id'])
        todo = {t.product_id: (t.received, t.usual) for t in s.todo_ids}
        self.assertEqual(todo, {self.hook: (4, False), self.line: (2, 'ZZS01-01-2')})
        s.action_scan('ZZS01-01-1')
        self.assertEqual(s.action_scan('4x' + OTHER), 'ok')
        self.assertEqual(s.action_scan('3x' + PIECE), 'warn', 'ne sono arrivati 2')
        s.action_undo()
        self.assertEqual(s.action_scan('2x' + PIECE), 'ok')
        self.assertEqual(set(s.todo_ids.mapped('status')), {'done'})
        s.action_apply()
        self.assertEqual((self._qty(self.hook, self.shelf1), self._qty(self.line, self.shelf1)), (4, 2))
        self.assertEqual((self._qty(self.line, self.root), self._qty(self.line, self.old)), (3, 15),
                         'presi da CAV/Arundo, dove è arrivata la merce, non dalle ubicazioni vecchie')
        again = self.env['ke.stock.shelving'].browse(picking.action_ke_put_away()['res_id'])
        self.assertNotEqual(again, s)
        self.assertFalse(again.todo_ids)
        self.assertIn('già tutto a posto', again.message)

    def test_put_away_in_two_times_and_other_product(self):
        picking = self._receipt((self.hook, 4))
        s = self.env['ke.stock.shelving'].browse(picking.action_ke_put_away()['res_id'])
        s.action_scan('ZZS01-01-1')
        self.assertEqual(s.action_scan(PIECE), 'warn', 'non è in questo ricevimento')
        s.action_undo()
        s.action_scan('3x' + OTHER)
        self.assertEqual(s.todo_ids.status, 'part')
        s.action_apply()
        second = self.env['ke.stock.shelving'].browse(picking.action_ke_put_away()['res_id'])
        self.assertEqual((second.todo_ids.product_id, second.todo_ids.received, second.todo_ids.usual),
                         (self.hook, 1, 'ZZS01-01-1'))

    def _receipt_draft(self):
        ptype = self.wh.in_type_id
        return self.env['stock.picking'].create({'picking_type_id': ptype.id})
