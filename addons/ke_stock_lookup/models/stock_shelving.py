"""
"Sposta su scaffale" (2026-12-22): si legge l'etichetta dell'ubicazione (S12-01-3R, BN04…), poi i codici della merce
che ci si mette; "Sposta" porta i pezzi letti in quelle ubicazioni, presi dalla merce "da sistemare" (CAV/Arundo e
ubicazioni vecchie senza codice a barre). Serve per mettere a posto la merce ricevuta e per passare dallo schema
vecchio a quello nuovo. Come Arrivo merce: un modello vero, la lettura resta se il telefono si spegne.
"""
from odoo import api, fields, models
from odoo.exceptions import UserError

from ..services import stock_arrival as scan
from ..services import stock_lookup as lookup
from ..services import stock_shelving as svc


class StockShelving(models.Model):
    _name = 'ke.stock.shelving'
    _description = 'Sposta su scaffale'
    _order = 'id desc'

    name = fields.Char('Nome', compute='_compute_name')
    user_id = fields.Many2one('res.users', 'Utente', required=True, readonly=True, index=True,
                              default=lambda self: self.env.user)
    warehouse_id = fields.Many2one('stock.warehouse', 'Magazzino', required=True, readonly=True,
                                   default=lambda self: lookup.physical_warehouse(self.env))
    state = fields.Selection([('draft', 'In lettura'), ('done', 'Spostato')], 'Stato', default='draft', readonly=True)
    location_id = fields.Many2one('stock.location', 'Ubicazione', readonly=True,
                                  help='L\'ultima etichetta letta: la merce letta dopo va qui.')
    scan_code = fields.Char('Codice', store=False, readonly=False, compute='_compute_scan_code')
    message = fields.Char('Ultima lettura', readonly=True)
    message_ok = fields.Boolean(readonly=True)
    result = fields.Text('Esito', readonly=True)
    line_ids = fields.One2many('ke.stock.shelving.line', 'shelving_id', string='Merce')
    last_line_id = fields.Many2one('ke.stock.shelving.line', readonly=True, ondelete='set null')
    last_qty = fields.Float(readonly=True)
    scan_times = fields.Integer('Moltiplicatore', default=1, readonly=True)

    pending = fields.Selection([('pack', 'Pezzo o confezione?'), ('many', 'Più prodotti con questo codice'),
                                ('unknown', 'Codice sconosciuto')], readonly=True)
    pending_code = fields.Char('Codice letto', readonly=True)
    pending_product_id = fields.Many2one('product.product', 'Prodotto')
    pending_product_ids = fields.Many2many('product.product', compute='_compute_pending_ids')
    pending_uom_id = fields.Many2one('uom.uom', 'Confezione')
    pending_uom_ids = fields.Many2many('uom.uom', compute='_compute_pending_ids')
    pending_pieces = fields.Integer('Pezzi contenuti', default=1)

    def _compute_name(self):
        for rec in self:
            rec.name = f'Sposta su scaffale {rec.user_id.name or ""} {fields.Date.to_string(rec.create_date) or ""}'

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
            raise UserError('Questa lettura è già stata spostata.')

    def _check_pending(self, kind):
        self._check_open()
        if self.pending not in kind:
            raise UserError('Non c\'è nessuna lettura in sospeso.')
        if not self.pending_product_id:
            raise UserError('Scegli il prodotto.')

    @api.model
    def _no_pending(self):
        return {'pending': False, 'pending_code': False, 'pending_product_id': False, 'pending_uom_id': False,
                'pending_pieces': 1}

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
            return self._set_location(location)
        times, code = scan.split_times(code)
        if times is not None:
            if not 1 <= times <= scan.MAX_TIMES:
                self.write({'message_ok': False, 'scan_times': 1,
                            'message': f'Moltiplicatore da 1 a {scan.MAX_TIMES}: scrivi per esempio "5x".'})
                return 'ask'
            self.scan_times = times
            if not code:
                self.write({'message_ok': True, 'message': False if times > 1 else 'Moltiplicatore tolto.'})
                return 'times'
        if not self.location_id:
            self.write({'message_ok': False, 'scan_times': 1,
                        'message': f'{code}: leggi prima l\'etichetta dell\'ubicazione dove metti la merce.'})
            return 'ask'
        kind, products, qty = scan.resolve(self.env, code, self.env['product.product'])
        if kind == 'ok':
            return self._add(products, qty)
        product = products if kind == 'pack' else products.browse()
        self.write({'pending': kind, 'pending_code': code, 'pending_product_id': product.id, 'pending_pieces': 1,
                    'pending_uom_id': scan.packs_without_ean(product)[:1].id, 'message': False})
        return 'ask'

    def _set_location(self, location):
        if location == svc.stock_root(self.warehouse_id):
            self.write({'message_ok': False, 'message': f'{location.complete_name} è la merce da sistemare: leggi '
                                                        'l\'etichetta di uno scaffale.'})
            return 'ask'
        self.write({'location_id': location.id, 'scan_times': 1, 'message_ok': True,
                    'message': f'Ubicazione {location.name}: ora leggi la merce.'})
        return 'times'

    def _add(self, product, qty):
        """Aggiunge 'qty' pezzi (per il moltiplicatore) nell'ubicazione letta. 'warn' se non ce n'è abbastanza da
        sistemare."""
        times = max(self.scan_times, 1)
        total = qty * times
        Line = self.env['ke.stock.shelving.line']
        line = self.line_ids.filtered(lambda l: l.product_id == product and l.location_id == self.location_id)[:1]
        if not line:
            line = Line.create({'shelving_id': self.id, 'product_id': product.id, 'location_id': self.location_id.id})
        line.counted += total
        wanted = sum(self.line_ids.filtered(lambda l: l.product_id == product).mapped('counted'))
        free = svc.free_to_shelve(self.env, product, self.warehouse_id, self.env['stock.location'])
        how = f'+{total:g} ({times} × {qty:g})' if times > 1 else f'+{total:g}'
        text = f'{how} {product.display_name} → {self.location_id.name}: {line.counted:g}'
        ok = wanted <= free + 1e-6
        if not ok:
            text += f' — da sistemare ce ne sono solo {free:g}'
        self.write({'last_line_id': line.id, 'last_qty': total, 'scan_times': 1, 'message_ok': ok, 'message': text,
                    **self._no_pending()})
        return 'ok' if ok else 'warn'

    def action_count_piece(self):
        self._check_pending(('pack', 'many'))
        self._add(self.pending_product_id, 1.0)

    def action_count_pack(self):
        self._check_pending(('pack',))
        if not self.pending_uom_id:
            raise UserError('Scegli la confezione.')
        self._add(self.pending_product_id, scan.pieces(self.pending_uom_id, self.pending_product_id))

    def action_register(self):
        self._check_pending(('unknown',))
        product, number = self.pending_product_id, self.pending_pieces
        scan.register_ean(self.env, product, self.pending_code, number)
        self._add(product, number)

    def action_skip(self):
        self._check_open()
        self.write({'message': f'{self.pending_code}: non letto.', 'message_ok': False, 'scan_times': 1,
                    **self._no_pending()})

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
        if not line.counted:
            line.unlink()

    # ── Fine ─────────────────────────────────────────────────────────────────

    def action_apply(self):
        """Sposta i pezzi letti. Quelli che non si trovano da sistemare restano da controllare (non si inventano)."""
        self._check_open()
        if self.pending:
            raise UserError(f'Prima rispondi per il codice {self.pending_code}.')
        lines = self.line_ids.filtered(lambda l: l.counted > 0)
        if any(l.counted < 0 for l in self.line_ids):
            raise UserError('I pezzi letti non possono essere negativi.')
        if not lines:
            raise UserError('Non hai ancora letto nessun prodotto.')
        short = []
        with self.env.cr.savepoint():
            for line in lines:
                moved, taken = svc.shelve(self.env, line.product_id, line.location_id, line.counted, self.warehouse_id)
                line.write({'moved': moved, 'taken': ', '.join(f'{loc.name} {qty:g}' for loc, qty in taken) or False})
                if moved < line.counted:
                    short.append(f'{line.product_id.display_name} in {line.location_id.name}: '
                                 f'{line.counted - moved:g} non trovati da sistemare')
        self.write({'state': 'done', 'message': False, 'result': (
            f'Spostati {sum(lines.mapped("moved")):g} pezzi di {len(lines.product_id)} prodotti.' +
            ('\nDa controllare (merce in più rispetto a Odoo, o già su un altro scaffale):\n' + '\n'.join(short)
             if short else ''))})
        return self._open()

    def _open(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'view_mode': 'form',
                'views': [(False, 'form')], 'res_id': self.id, 'target': 'current', 'name': 'Sposta su scaffale'}

    @api.model
    def action_open_scan(self):
        """Menu "Sposta su scaffale": riprende la lettura aperta dell'utente, se no ne comincia una."""
        rec = self.search([('user_id', '=', self.env.uid), ('state', '=', 'draft')], limit=1) or self.create({})
        return rec._open()

    def action_new(self):
        return self.action_open_scan()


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
