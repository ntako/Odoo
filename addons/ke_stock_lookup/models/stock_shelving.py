"""
Letture per ubicazione (2026-12-22): si legge l'etichetta dell'ubicazione (S12-01-3R, BN04…), poi i codici della merce.
Due schermate con la stessa lettura (ke.stock.location.scan):
  "Sposta su scaffale" (ke.stock.shelving): i pezzi letti vanno lì, presi dalla merce "da sistemare" (CAV/Arundo e
  ubicazioni vecchie senza codice a barre);
  "Inventario a scaffale" (ke.stock.shelf.count, models/stock_shelf_count.py): quello letto è tutto quello che c'è.
Come Arrivo merce: modelli veri, la lettura resta se il telefono si spegne e si riprende.
"""
from odoo import api, fields, models
from odoo.exceptions import UserError

from ..services import stock_arrival as scan
from ..services import stock_lookup as lookup
from ..services import stock_shelving as svc


class StockLocationScan(models.AbstractModel):
    _name = 'ke.stock.location.scan'
    _description = 'Lettura per ubicazione'
    _order = 'id desc'
    _title = 'Lettura'

    name = fields.Char('Nome', compute='_compute_name')
    user_id = fields.Many2one('res.users', 'Utente', required=True, readonly=True, index=True,
                              default=lambda self: self.env.user)
    warehouse_id = fields.Many2one('stock.warehouse', 'Magazzino', required=True, readonly=True,
                                   default=lambda self: lookup.physical_warehouse(self.env))
    location_id = fields.Many2one('stock.location', 'Ubicazione', readonly=True,
                                  help='L\'ultima etichetta letta: la merce letta dopo va qui.')
    scan_code = fields.Char('Codice', store=False, readonly=False, compute='_compute_scan_code')
    message = fields.Char('Ultima lettura', readonly=True)
    message_ok = fields.Boolean(readonly=True)
    result = fields.Text('Esito', readonly=True)
    last_qty = fields.Float(readonly=True)
    scan_times = fields.Integer('Moltiplicatore', default=1, readonly=True,
                                help='Ogni lettura conta tante volte, finché non lo si toglie (2026-12-28).')
    times_once = fields.Integer(readonly=True, help='"5x" insieme al codice: solo per quella lettura (e la sua '
                                                    'risposta), poi torna il moltiplicatore fisso.')
    read_as = fields.Selection(scan.READ_AS, 'Leggo', default='ask', required=True,
                               help='Per l\'EAN del pezzo che è anche quello della confezione: Chiedi ogni volta, '
                                    'oppure conta sempre Pezzi o sempre Confezioni.')

    pending = fields.Selection([('pack', 'Pezzo o confezione?'), ('many', 'Più prodotti con questo codice'),
                                ('unknown', 'Codice sconosciuto')], readonly=True)
    pending_code = fields.Char('Codice letto', readonly=True)
    pending_product_id = fields.Many2one('product.product', 'Prodotto')
    pending_product_ids = fields.Many2many('product.product', compute='_compute_pending_ids')
    pending_uom_id = fields.Many2one('uom.uom', 'Confezione')
    pending_uom_ids = fields.Many2many('uom.uom', compute='_compute_pending_ids')
    pending_pieces = fields.Integer('Pezzi contenuti', default=1)

    # Nei modelli veri: state ('draft' = in lettura), line_ids e last_line_id (righe con location_id, product_id,
    # counted).

    def _compute_name(self):
        for rec in self:
            rec.name = f'{self._title} {rec.user_id.name or ""} {fields.Date.to_string(rec.create_date) or ""}'

    def _compute_scan_code(self):
        self.scan_code = False

    @api.depends('pending', 'pending_code', 'pending_product_id')
    def _compute_pending_ids(self):
        Product = self.env['product.product']
        for rec in self:
            rec.pending_product_ids = scan.resolve(self.env, rec.pending_code, Product)[1] \
                if rec.pending == 'many' else Product
            rec.pending_uom_ids = scan.packs_without_ean(rec.pending_product_id)

    def _check_open(self):
        self.ensure_one()
        if self.state != 'draft':
            raise UserError('Questa lettura è già stata chiusa.')

    def _check_pending(self, kind):
        self._check_open()
        if self.pending not in kind:
            raise UserError('Non c\'è nessuna lettura in sospeso.')
        if not self.pending_product_id:
            raise UserError('Scegli il prodotto.')

    @api.model
    def _no_pending(self):
        return {'pending': False, 'pending_code': False, 'pending_product_id': False, 'pending_uom_id': False,
                'pending_pieces': 1, 'times_once': 0}

    def _line(self, product, location):
        """Riga del prodotto nell'ubicazione: quella che c'è o una nuova."""
        line = self.line_ids.filtered(lambda l: l.product_id == product and l.location_id == location)[:1]
        return line or self.line_ids.create({self._fields['line_ids'].inverse_name: self.id,
                                             'product_id': product.id, 'location_id': location.id})

    # ── Letture ──────────────────────────────────────────────────────────────

    def action_scan(self, code):
        """Una lettura: etichetta di un'ubicazione o codice di un prodotto. Esiti come in Arrivo merce."""
        self._check_open()
        code = (code or '').strip()
        if not code:
            return 'ok'
        if self.pending:
            self.write({'message_ok': False,
                        'message': f'{code} non letto: prima rispondi per il codice {self.pending_code}.'})
            return 'ask'
        location = svc.find_location(self.env, code, self.warehouse_id)
        if location:
            return self._scan_location(location)
        times, code = scan.split_times(code)
        if times is not None:
            if not 1 <= times <= scan.MAX_TIMES:
                self.write({'message_ok': False, 'scan_times': 1,
                            'message': f'Moltiplicatore da 1 a {scan.MAX_TIMES}: scrivi per esempio "5x".'})
                return 'ask'
            if code:
                self.times_once = times
            else:
                # Da solo (o il pulsante ×N): resta per tutte le letture, anche cambiando ubicazione (2026-12-28).
                self.scan_times = times
                self.write({'message_ok': True, 'message': False if times > 1 else 'Moltiplicatore tolto.'})
                return 'times'
        if not self.location_id:
            self.write({'message_ok': False, 'times_once': 0,
                        'message': f'{code}: leggi prima l\'etichetta dell\'ubicazione.'})
            return 'ask'
        kind, products, qty = scan.resolve(self.env, code, self.env['product.product'])
        if kind == 'ok':
            return self._read(products, qty, no_pack=self.read_as == 'pack' and qty == 1)
        if kind == 'pack' and self.read_as == 'piece':
            return self._read(products, 1.0)
        if kind == 'pack' and self.read_as == 'pack':
            uom = scan.packs_without_ean(products)[:1]
            return self._read(products, scan.pieces(uom, products), pack=uom)
        product = products if kind == 'pack' else products.browse()
        self.write({'pending': kind, 'pending_code': code, 'pending_product_id': product.id, 'pending_pieces': 1,
                    'pending_uom_id': scan.packs_without_ean(product)[:1].id, 'message': False})
        return 'ask'

    def _scan_location(self, location):
        if not location.barcode or location == svc.stock_root(self.warehouse_id):
            self.write({'message_ok': False, 'message': f'{location.complete_name} non è uno scaffale: leggi '
                                                        'l\'etichetta di un\'ubicazione nuova (per esempio S12-01-3R).'})
            return 'ask'
        self.write({'location_id': location.id, 'message_ok': True,
                    'message': f'Ubicazione {location.name}: ora leggi la merce.'})
        self._location_read(location)
        return 'times'

    def _location_read(self, location):
        """Dopo la lettura di un'etichetta (per l'inventario: le righe di quello che Odoo dà lì)."""

    def _read(self, product, qty, pack=None, no_pack=False):
        """
        Aggiunge 'qty' pezzi (per il moltiplicatore, che resta) nell'ubicazione letta; 'ok' o 'warn' da _read_check.
        'pack': contato come quella confezione; 'no_pack': con "Leggo: Confezioni" un prodotto senza confezioni.
        """
        times = max(self.times_once or self.scan_times, 1)
        total = qty * times
        line = self._line(product, self.location_id)
        line.counted += total
        how = f'+{total:g} ({times} × {qty:g})' if times > 1 else f'+{total:g}'
        if pack:
            how += f' come {pack.name.lower()}'
        ok, note = self._read_check(line)
        if no_pack:
            ok, note = False, note + scan.NO_PACK_NOTE
        self.write({'last_line_id': line.id, 'last_qty': total, 'message_ok': ok,
                    'message': f'{how} {product.display_name} → {self.location_id.name}: {line.counted:g}{note}',
                    **self._no_pending()})
        return 'ok' if ok else 'warn'

    def _read_check(self, line):
        """(va bene, nota per il messaggio) dopo una lettura."""
        return True, ''

    def action_count_piece(self):
        self._check_pending(('pack', 'many'))
        self._read(self.pending_product_id, 1.0)

    def action_count_pack(self):
        self._check_pending(('pack',))
        if not self.pending_uom_id:
            raise UserError('Scegli la confezione.')
        self._read(self.pending_product_id, scan.pieces(self.pending_uom_id, self.pending_product_id),
                   pack=self.pending_uom_id)

    def action_register(self):
        self._check_pending(('unknown',))
        product, number = self.pending_product_id, self.pending_pieces
        scan.register_ean(self.env, product, self.pending_code, number)
        self._read(product, number)

    def action_skip(self):
        self._check_open()
        self.write({'message': f'{self.pending_code}: non letto.', 'message_ok': False, **self._no_pending()})

    def action_reset_times(self):
        self._check_open()
        self.write({'scan_times': 1, 'message': 'Moltiplicatore tolto.', 'message_ok': True})

    def action_undo(self):
        self._check_open()
        line = self.last_line_id
        if not line:
            raise UserError('Nessuna lettura da annullare.')
        line.counted = max(0.0, line.counted - self.last_qty)
        self.write({'message': f'Annullata: {line.product_id.display_name}, ora {line.counted:g} in '
                               f'{line.location_id.name}.', 'message_ok': True, 'last_line_id': False, 'last_qty': 0.0})
        if not line.counted and self._drop_on_undo(line):
            line.unlink()

    def _drop_on_undo(self, line):
        return True

    def _check_apply(self):
        self._check_open()
        if self.pending:
            raise UserError(f'Prima rispondi per il codice {self.pending_code}.')
        if any(l.counted < 0 for l in self.line_ids):
            raise UserError('I pezzi letti non possono essere negativi.')

    def _open(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'view_mode': 'form',
                'views': [(False, 'form')], 'res_id': self.id, 'target': 'current', 'name': self._title}

    @api.model
    def action_open_scan(self):
        """Dal menu: riprende la lettura aperta dell'utente, se no ne comincia una."""
        rec = self.search([('user_id', '=', self.env.uid), ('state', '=', 'draft')], limit=1) or self.create({})
        return rec._open()

    def action_new(self):
        return self.action_open_scan()


class StockShelving(models.Model):
    _name = 'ke.stock.shelving'
    _inherit = 'ke.stock.location.scan'
    _description = 'Sposta su scaffale'
    _title = 'Sposta su scaffale'

    state = fields.Selection([('draft', 'In lettura'), ('done', 'Spostato')], 'Stato', default='draft', readonly=True)
    line_ids = fields.One2many('ke.stock.shelving.line', 'shelving_id', string='Merce')
    last_line_id = fields.Many2one('ke.stock.shelving.line', readonly=True, ondelete='set null')
    # "Metti a posto" (2026-12-22): la lettura parte da un ricevimento convalidato e ne mostra l'elenco.
    picking_id = fields.Many2one('stock.picking', 'Ricevimento', readonly=True, index=True, ondelete='set null')
    todo_ids = fields.One2many('ke.stock.shelving.todo', 'shelving_id', string='Da mettere a posto')

    def _read_check(self, line):
        product = line.product_id
        wanted = sum(self.line_ids.filtered(lambda l: l.product_id == product).mapped('counted'))
        if self.picking_id:
            todo = self.todo_ids.filtered(lambda t: t.product_id == product)
            if not todo:
                return False, ' — NON è in questo ricevimento'
            if wanted > todo.received + 1e-6:
                return False, f' — da mettere a posto {todo.received:g}: {wanted - todo.received:g} IN PIÙ'
        free = svc.free_to_shelve(self.env, product, self.warehouse_id, self.env['stock.location'])
        if wanted > free + 1e-6:
            return False, f' — da sistemare ce ne sono solo {free:g}'
        if self.picking_id:
            return True, f' di {todo.received:g}'
        return True, ''

    def action_apply(self):
        """Sposta i pezzi letti. Quelli che non si trovano da sistemare restano da controllare (non si inventano)."""
        self._check_apply()
        lines = self.line_ids.filtered(lambda l: l.counted > 0)
        if not lines:
            raise UserError('Non hai ancora letto nessun prodotto.')
        short = []
        with self.env.cr.savepoint():
            for line in lines:
                moved, taken = svc.shelve(self.env, line.product_id, line.location_id, line.counted, self.warehouse_id,
                                          root_first=bool(self.picking_id))
                line.write({'moved': moved, 'taken': svc.taken_text(taken)})
                if moved < line.counted:
                    short.append(f'{line.product_id.display_name} in {line.location_id.name}: '
                                 f'{line.counted - moved:g} non trovati da sistemare')
        self.write({'state': 'done', 'message': False, 'result': (
            f'Spostati {sum(lines.mapped("moved")):g} pezzi di {len(lines.product_id)} prodotti.' +
            ('\nDa controllare (merce in più rispetto a Odoo, o già su un altro scaffale):\n' + '\n'.join(short)
             if short else ''))})
        return self._open()

    @api.model
    def action_open_picking(self, picking):
        """"Metti a posto" sul ricevimento: riprende la lettura aperta di quel ricevimento o ne comincia una."""
        picking.ensure_one()
        if picking.state != 'done' or picking.picking_type_code != 'incoming':
            raise UserError(f'{picking.name}: si mette a posto un ricevimento convalidato.')
        rec = self.search([('picking_id', '=', picking.id), ('state', '=', 'draft')], limit=1)
        if not rec:
            # Una lettura aperta per utente: quella senza ricevimento (o di un altro) resta, si chiude prima.
            open_rec = self.search([('user_id', '=', self.env.uid), ('state', '=', 'draft')], limit=1)
            if open_rec and open_rec.line_ids:
                raise UserError('Hai una lettura di "Sposta su scaffale" ancora aperta: finiscila con "Sposta" '
                                '(o togli le righe) prima di mettere a posto un ricevimento.')
            rec = open_rec or self.create({})
            # Più volte: quello già spostato con le letture chiuse di questo ricevimento non si rimette.
            left = svc.received_by_product(picking)
            for line in self.search([('picking_id', '=', picking.id), ('state', '=', 'done')]).line_ids:
                left[line.product_id] = left.get(line.product_id, 0.0) - line.moved
            rec.write({'picking_id': picking.id, 'location_id': False, 'todo_ids': [(5, 0, 0)] + [
                (0, 0, {'product_id': product.id, 'received': qty, 'usual': ', '.join(
                    svc.usual_locations(self.env, product, rec.warehouse_id).mapped('name')) or False})
                for product, qty in left.items() if qty > 1e-6]})
            if not rec.todo_ids:
                rec.message = f'{picking.name}: è già tutto a posto.'
        return rec._open()


class StockShelvingTodo(models.Model):
    _name = 'ke.stock.shelving.todo'
    _description = 'Metti a posto: prodotto del ricevimento'
    _order = 'usual, id'

    shelving_id = fields.Many2one('ke.stock.shelving', required=True, ondelete='cascade', index=True)
    product_id = fields.Many2one('product.product', 'Prodotto', required=True, readonly=True)
    barcode = fields.Char(related='product_id.barcode', string='EAN')
    received = fields.Float('Da mettere a posto', digits='Product Unit', readonly=True,
                            help='Pezzi arrivati con il ricevimento, meno quelli già messi a posto le volte prima.')
    placed = fields.Float('Messi a posto', digits='Product Unit', compute='_compute_placed')
    usual = fields.Char('Di solito in', readonly=True,
                        help='Ubicazioni nuove dove il prodotto c\'era già quando è cominciata la lettura.')
    status = fields.Selection([('todo', 'Da fare'), ('part', 'In parte'), ('done', 'A posto'), ('over', 'In più')],
                              'Esito', compute='_compute_placed')

    @api.depends('shelving_id.line_ids.counted', 'received')
    def _compute_placed(self):
        for todo in self:
            todo.placed = sum(todo.shelving_id.line_ids.filtered(
                lambda l: l.product_id == todo.product_id).mapped('counted'))
            todo.status = ('todo' if not todo.placed else 'part' if todo.placed < todo.received - 1e-6
                           else 'over' if todo.placed > todo.received + 1e-6 else 'done')


class StockShelvingLine(models.Model):
    _name = 'ke.stock.shelving.line'
    _description = 'Sposta su scaffale: prodotto'
    _order = 'id'

    shelving_id = fields.Many2one('ke.stock.shelving', required=True, ondelete='cascade', index=True)
    location_id = fields.Many2one('stock.location', 'Ubicazione', required=True, readonly=True)
    product_id = fields.Many2one('product.product', 'Prodotto', required=True, readonly=True)
    barcode = fields.Char(related='product_id.barcode', string='EAN')
    counted = fields.Float('Pezzi', digits='Product Unit', help='Pezzi letti. Si può correggere a mano.')
    moved = fields.Float('Spostati', digits='Product Unit', readonly=True)
    taken = fields.Char('Presi da', readonly=True)
    state = fields.Selection(related='shelving_id.state')


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    def action_ke_put_away(self):
        """"Metti a posto" sul ricevimento convalidato (2026-12-22)."""
        self.ensure_one()
        return self.env['ke.stock.shelving'].action_open_picking(self)
