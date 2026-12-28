"""Arrivo merce (2026-12-21): EAN del pezzo e della confezione, codici nuovi, quantità nel ricevimento."""
from odoo.exceptions import UserError
from odoo.tests import Form, TransactionCase, tagged

from ..services.stock_arrival import OPEN_RECEIPTS, get_pack_uom

PIECE, PACK, OTHER, NEW = '8054391234563', '8054391234570', '8054391234587', '8054391234594'


@tagged('post_install', '-at_install')
class TestStockArrival(TransactionCase):

    def setUp(self):
        super().setUp()
        self.wh = self.env['stock.warehouse'].search([('company_id', '=', self.env.company.id)], limit=1)
        self.env.user.group_ids |= self.env.ref('stock.group_stock_manager') | self.env.ref('uom.group_uom')
        Product = self.env['product.product']
        self.line = Product.create({'name': 'ZZA Filo', 'default_code': 'ZZA-1', 'is_storable': True,
                                    'barcode': PIECE, 'standard_price': 1.0})
        self.hook = Product.create({'name': 'ZZA Ami', 'default_code': 'ZZA-2', 'is_storable': True, 'barcode': OTHER})
        self.pack = get_pack_uom(self.env, self.line, 10)
        self.line.product_tmpl_id.uom_ids = self.pack
        self.env['product.uom'].create({'product_id': self.line.id, 'uom_id': self.pack.id, 'barcode': PACK})

    def _picking(self, *rows):
        ptype = self.wh.in_type_id
        picking = self.env['stock.picking'].create({
            'picking_type_id': ptype.id, 'location_id': self.env.ref('stock.stock_location_suppliers').id,
            'location_dest_id': ptype.default_location_dest_id.id,
            'move_ids': [(0, 0, {'product_id': p.id, 'product_uom_qty': qty, 'product_uom': uom.id,
                                 'location_id': self.env.ref('stock.stock_location_suppliers').id,
                                 'location_dest_id': ptype.default_location_dest_id.id}) for p, qty, uom in rows]})
        picking.action_confirm()
        return picking

    def _arrival(self, picking):
        return self.env['ke.stock.arrival'].browse(picking.action_ke_arrival()['res_id'])

    def _counts(self, arrival):
        return {l.product_id: (l.expected, l.counted, l.status) for l in arrival.line_ids}

    def test_pack_and_piece(self):
        picking = self._picking((self.line, 2, self.pack), (self.hook, 5, self.hook.uom_id))
        arrival = self._arrival(picking)
        self.assertEqual(self._counts(arrival)[self.line], (20, 0, 'missing'), 'ordine in confezioni, conta in pezzi')
        self.assertEqual(self._arrival(picking), arrival, 'la conta aperta si riprende')
        self.assertEqual(arrival.action_scan(PACK), 'ok')
        for _i in range(3):
            self.assertEqual(arrival.action_scan(PIECE), 'ok')
        self.assertEqual(self._counts(arrival)[self.line], (20, 13, 'missing'))
        arrival.action_undo()
        self.assertEqual(self._counts(arrival)[self.line][1], 12)
        self.assertEqual(picking.move_ids[0].product_uom_qty, 2, 'fin qui il ricevimento non cambia')
        action = arrival.action_apply()
        self.assertEqual((action['res_id'], arrival.state), (picking.id, 'done'))
        with self.assertRaises(UserError):
            arrival.action_scan(PIECE)
        self.assertEqual(self.line.qty_available, 0, 'si carica solo con Convalida')
        result = picking.button_validate()
        self.assertEqual(result['res_model'], 'stock.backorder.confirmation')
        Form(self.env['stock.backorder.confirmation'].with_context(result['context'])).save().process()
        self.assertEqual((picking.state, self.line.qty_available, self.hook.qty_available), ('done', 12, 0))
        back = picking.backorder_ids
        self.assertEqual({m.product_id: m.product_qty for m in back.move_ids}, {self.line: 8, self.hook: 5})

    def test_not_a_whole_pack(self):
        """7 pezzi di una confezione da 6: nessun arrotondamento."""
        six = get_pack_uom(self.env, self.hook, 6)
        picking = self._picking((self.hook, 2, six))
        arrival = self._arrival(picking)
        arrival.line_ids.counted = 7
        arrival.action_apply()
        picking.with_context(skip_backorder=True).button_validate()
        self.assertEqual(self.hook.qty_available, 7)

    def test_full_count_validates(self):
        picking = self._picking((self.line, 1, self.pack), (self.line, 3, self.line.uom_id))
        arrival = self._arrival(picking)
        self.assertEqual(self._counts(arrival)[self.line][0], 13)
        arrival.action_scan(PACK)
        for _i in range(3):
            arrival.action_scan('ZZA-1')   # anche con il codice interno
        self.assertEqual(arrival.line_ids.status, 'ok')
        arrival.action_apply()
        self.assertTrue(picking.button_validate() is True or picking.state == 'done')
        self.assertEqual((picking.state, self.line.qty_available), ('done', 13))

    def test_unknown_code_is_registered(self):
        picking = self._picking((self.hook, 20, self.hook.uom_id))
        arrival = self._arrival(picking)
        self.assertEqual(arrival.action_scan(NEW), 'ask')
        self.assertEqual(arrival.pending, 'unknown')
        self.assertEqual(arrival.action_scan(OTHER), 'ask', 'prima si risponde')
        self.assertEqual(arrival.line_ids.counted, 0)
        with self.assertRaises(UserError):
            arrival.action_apply()
        with self.assertRaisesRegex(UserError, 'prodotto'):
            arrival.action_register()
        arrival.pending_product_id = self.hook
        with self.assertRaisesRegex(UserError, 'ha già'):
            arrival.action_register()
        arrival.pending_pieces = 10
        arrival.action_register()
        self.assertEqual((arrival.line_ids.counted, arrival.pending), (10, False))
        self.assertEqual(self.hook.product_uom_ids.uom_id, self.pack, 'stessa unità "da 10", non un doppione')
        self.assertEqual(arrival.action_scan('0' + NEW), 'ask', 'codice diverso')
        arrival.action_skip()
        self.assertEqual(arrival.action_scan(NEW), 'ok')
        self.assertEqual(arrival.line_ids.counted, 20)
        self.assertEqual(self.env['product.product'].with_context(ke_stock_lookup=True).name_search(NEW)[0][0],
                         self.hook.id, 'anche Cerca merce lo trova')
        lookup = self.env['ke.stock.lookup'].create({'product_id': self.hook.id})
        self.assertIn(NEW, lookup.packagings)

    def test_same_ean_on_pack_and_piece(self):
        self.line.product_uom_ids.unlink()
        arrival = self._arrival(self._picking((self.line, 2, self.pack)))
        self.assertEqual(arrival.action_scan(PIECE), 'ask')
        self.assertEqual((arrival.pending, arrival.pending_uom_id), ('pack', self.pack))
        arrival.action_count_pack()
        self.assertEqual(arrival.line_ids.pack_uom_id, self.pack, 'la scelta si ricorda')
        self.assertEqual(arrival.action_scan(PIECE), 'ok', 'non si richiede: conta la confezione')
        self.assertEqual(arrival.line_ids.counted, 20)
        self.assertIn('come confezione da 10', arrival.message)
        arrival.action_was_piece()
        self.assertEqual((arrival.line_ids.counted, arrival.line_ids.pack_uom_id, arrival.last_pack),
                         (11, self.pack.browse(), False), '"Era un pezzo": 10 + 1, e si torna a chiedere')
        self.assertEqual(arrival.action_scan(PIECE), 'ask')
        arrival.action_count_piece()
        self.assertEqual(arrival.line_ids.counted, 12)
        self.assertFalse(arrival.line_ids.pack_uom_id, 'il pezzo non si ricorda')
        with self.assertRaises(UserError):
            arrival.action_was_piece()

    def test_remembered_pack_with_times_and_undo(self):
        """2026-12-28: "3x" sull'EAN del pezzo con la confezione ricordata = 3 confezioni; "Era un pezzo" = 3 pezzi."""
        self.line.product_uom_ids.unlink()
        arrival = self._arrival(self._picking((self.line, 60, self.line.uom_id)))
        arrival.action_scan(PIECE)
        arrival.action_count_pack()
        arrival.action_scan('3x' + PIECE)
        self.assertEqual(arrival.line_ids.counted, 40)
        arrival.action_was_piece()
        self.assertEqual(arrival.line_ids.counted, 13)
        arrival.action_undo()
        self.assertEqual(arrival.line_ids.counted, 10, 'Annulla toglie i 3 pezzi corretti')
        self.assertFalse(arrival.last_pack)

    def test_guess_pack_for_the_variant(self):
        """Confezioni da 5 e da 10 sul modello (varianti diverse): si propone la più grande che divide esatti i pezzi
        che mancano."""
        self.line.product_uom_ids.unlink()
        five = get_pack_uom(self.env, self.line, 5)
        self.line.product_tmpl_id.uom_ids |= five
        arrival = self._arrival(self._picking((self.line, 15, self.line.uom_id)))
        arrival.action_scan(PIECE)
        self.assertEqual(arrival.pending_uom_id, five, 'ne mancano 15: da 5')
        arrival.action_skip()
        arrival.line_ids.counted = 5
        arrival.action_scan(PIECE)
        self.assertEqual(arrival.pending_uom_id, self.pack, 'ne mancano 10: da 10')
        arrival.action_skip()
        arrival.line_ids.counted = 12
        arrival.action_scan(PIECE)
        self.assertEqual(arrival.pending_uom_id, five, 'ne mancano 3: nessuna divide, la più piccola')

    def test_second_count_continues(self):
        picking = self._picking((self.line, 2, self.pack), (self.hook, 5, self.hook.uom_id))
        first = self._arrival(picking)
        first.action_scan(PACK)
        first.action_apply()
        second = self._arrival(picking)
        self.assertNotEqual(second, first)
        self.assertEqual({p: c[1] for p, c in self._counts(second).items()}, {self.line: 10, self.hook: 0})
        second.action_scan(PIECE)
        second.action_apply()
        self.assertEqual(sum(picking.move_line_ids.filtered(lambda l: l.product_id == self.line)
                             .mapped('quantity_product_uom')), 11)

    def test_not_ordered(self):
        picking = self._picking((self.hook, 1, self.hook.uom_id))
        arrival = self._arrival(picking)
        arrival.action_scan(OTHER)
        arrival.action_scan(PIECE)
        self.assertIn('NON è in questo ricevimento', arrival.message)
        self.assertEqual(self._counts(arrival)[self.line], (0, 1, 'extra'))
        arrival.action_apply()
        self.assertEqual(picking.move_ids.product_id, self.hook)
        self.assertIn('ZZA Filo', picking.message_ids[0].body)

    def test_rights(self):
        user = self.env['res.users'].create({
            'name': 'ZZA Magazziniere', 'login': 'zza_mag',
            'group_ids': [(6, 0, [self.env.ref('stock.group_stock_user').id])]})
        picking = self._picking((self.hook, 1, self.hook.uom_id))
        arrival = self._arrival(picking.with_user(user)).with_user(user)
        arrival.action_scan(NEW)
        arrival.write({'pending_product_id': self.hook.id, 'pending_pieces': 10})
        with self.assertRaisesRegex(UserError, 'responsabili'):
            arrival.action_register()
        arrival.action_skip()
        arrival.action_scan(OTHER)
        arrival.action_apply()
        self.assertEqual(picking.move_ids.quantity, 1)

    def test_form(self):
        picking = self._picking((self.hook, 1, self.hook.uom_id))
        form = Form(self.env['ke.stock.arrival'])
        form.picking_id = picking
        arrival = form.save()
        self.assertEqual(arrival.line_ids.product_id, self.hook)

    # ── 2026-12-22: moltiplicatore, esiti, apertura dal menu ─────────────────

    def test_times(self):
        picking = self._picking((self.line, 6, self.pack), (self.hook, 5, self.hook.uom_id))
        arrival = self._arrival(picking)
        self.assertEqual(arrival.action_scan('3x'), 'times')
        self.assertEqual(arrival.scan_times, 3)
        self.assertEqual(arrival.action_scan(PACK), 'ok')
        self.assertEqual((self._counts(arrival)[self.line][1], arrival.scan_times), (30, 3),
                         '3 confezioni da 10; il moltiplicatore resta (2026-12-28)')
        self.assertIn('+30 (3 × 10)', arrival.message)
        arrival.action_undo()
        self.assertEqual(self._counts(arrival)[self.line][1], 0, 'si annulla tutta la lettura')
        self.assertEqual(arrival.action_scan('5x' + OTHER), 'ok', 'anche insieme al codice')
        self.assertEqual(self._counts(arrival)[self.hook][1], 5)
        self.assertIn('completo', arrival.message)
        self.assertEqual(arrival.action_scan('2 * ' + OTHER), 'warn')
        self.assertIn('2 IN PIÙ', arrival.message)
        self.assertFalse(arrival.message_ok)
        arrival.action_scan('4x')
        arrival.action_reset_times()
        self.assertEqual(arrival.scan_times, 1)
        self.assertEqual(arrival.action_scan('0x'), 'ask')
        self.assertEqual(arrival.action_scan('1000x'), 'ask')
        self.assertEqual(arrival.scan_times, 1)
        self.assertEqual(arrival.action_scan('2x10'), 'ask', '"2x10" non è un moltiplicatore: potrebbe essere uno SKU')
        self.assertEqual(arrival.pending, 'unknown')
        arrival.action_skip()

    def test_times_buttons(self):
        """Pulsanti ×N (2026-12-28): mandano "Nx"; toccato di nuovo, "1x" toglie il moltiplicatore."""
        arrival = self._arrival(self._picking((self.hook, 50, self.hook.uom_id)))
        self.assertEqual(arrival.action_scan('5x'), 'times')
        self.assertEqual(arrival.scan_times, 5)
        self.assertEqual(arrival.action_scan('1x'), 'times')
        self.assertEqual((arrival.scan_times, arrival.message), (1, 'Moltiplicatore tolto.'))
        arrival.action_scan('10x')
        arrival.action_scan(OTHER)
        self.assertEqual(arrival.line_ids.counted, 10)

    def test_times_with_answer(self):
        """Il moltiplicatore resta finché non si risponde, e vale per la risposta."""
        picking = self._picking((self.hook, 50, self.hook.uom_id))
        arrival = self._arrival(picking)
        arrival.action_scan('4x' + NEW)
        self.assertEqual((arrival.pending, arrival.times_once, arrival.scan_times), ('unknown', 4, 1),
                         'insieme al codice: solo per questa lettura')
        self.assertEqual(arrival.action_scan('2x'), 'ask', 'prima si risponde')
        arrival.write({'pending_product_id': self.hook.id, 'pending_pieces': 10})
        arrival.action_register()
        self.assertEqual((arrival.line_ids.counted, arrival.times_once), (40, 0))
        arrival.action_scan('2x')
        arrival.action_scan('3x' + NEW + '9')
        arrival.action_skip()
        self.assertEqual((arrival.times_once, arrival.scan_times), (0, 2), '"Non contare" lascia quello fisso')
        arrival.action_scan(OTHER)
        self.assertEqual(arrival.line_ids.counted, 42)

    def test_read_as(self):
        """"Leggo" (2026-12-28): Pezzi o Confezioni valgono per tutte le letture, senza chiedere."""
        self.line.product_uom_ids.unlink()
        arrival = self._arrival(self._picking((self.line, 60, self.line.uom_id), (self.hook, 5, self.hook.uom_id)))
        arrival.read_as = 'piece'
        self.assertEqual(arrival.action_scan(PIECE), 'ok')
        self.assertEqual(self._counts(arrival)[self.line][1], 1)
        arrival.read_as = 'pack'
        arrival.action_scan('2x')
        self.assertEqual(arrival.action_scan(PIECE), 'ok')
        self.assertEqual(arrival.action_scan(PIECE), 'ok')
        self.assertEqual(self._counts(arrival)[self.line][1], 41, '1 + 2 × 2 confezioni da 10')
        self.assertIn('come confezione da 10', arrival.message)
        self.assertFalse(arrival.line_ids.filtered(lambda l: l.product_id == self.line).pack_uom_id,
                         'con "Leggo: Confezioni" la riga non ricorda: tornando a Chiedi, si chiede')
        arrival.action_was_piece()
        self.assertEqual(self._counts(arrival)[self.line][1], 23)
        self.assertEqual(arrival.action_scan(OTHER), 'warn', 'gli ami non hanno confezioni')
        self.assertIn('NON ha confezioni', arrival.message)
        self.assertEqual(self._counts(arrival)[self.hook][1], 2)
        arrival.read_as = 'ask'
        self.assertEqual(arrival.action_scan(PIECE), 'ask')

    def test_not_ordered_warns(self):
        arrival = self._arrival(self._picking((self.hook, 1, self.hook.uom_id)))
        self.assertEqual(arrival.action_scan(PIECE), 'warn')
        self.assertIn('NON è in questo ricevimento', arrival.message)

    def test_open_scan(self):
        Arrival = self.env['ke.stock.arrival']
        others = self.env['stock.picking'].search(OPEN_RECEIPTS)
        others.action_cancel()
        action = Arrival.action_open_scan()
        self.assertEqual((action['res_model'], action['view_mode']), ('stock.picking', 'list'), 'nessun ricevimento')
        picking = self._picking((self.hook, 1, self.hook.uom_id))
        action = Arrival.action_open_scan()
        self.assertEqual(action['res_model'], 'ke.stock.arrival', 'uno solo: subito la conta')
        arrival = Arrival.browse(action['res_id'])
        self.assertEqual(arrival.picking_id, picking)
        self.assertEqual(Arrival.action_open_scan()['res_id'], arrival.id, 'e la riprende')
        second = self._picking((self.line, 1, self.line.uom_id))
        action = Arrival.action_open_scan()
        self.assertEqual(action['res_model'], 'stock.picking', 'più di uno: si sceglie')
        listed = self.env['stock.picking'].search(action['domain'])
        self.assertEqual(listed, picking | second)
        self.assertEqual({p: p.ke_arrival_open for p in listed}, {picking: True, second: False})
        self.env['ir.actions.server'].browse(self.env.ref('ke_stock_lookup.action_ke_stock_arrival_open').id).run()
