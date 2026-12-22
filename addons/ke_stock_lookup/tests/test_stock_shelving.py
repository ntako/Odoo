"""Sposta su scaffale (2026-12-22): etichetta, merce, spostamento dalla merce da sistemare."""
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from ..services.stock_arrival import get_pack_uom

PIECE, PACK, OTHER = '8054391299913', '8054391299920', '8054391299937'


@tagged('post_install', '-at_install')
class TestStockShelving(TransactionCase):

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
        self.shelving = Shelving.browse(Shelving.action_open_scan()['res_id'])

    def _qty(self, product, location):
        return sum(self.env['stock.quant'].search([('product_id', '=', product.id),
                                                   ('location_id', '=', location.id)]).mapped('quantity'))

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

    def test_root_and_unknown(self):
        s = self.shelving
        self.assertEqual(s.action_scan(self.root.barcode or self.root.name), 'ask')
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
