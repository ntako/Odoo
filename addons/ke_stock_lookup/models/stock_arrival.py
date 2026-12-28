"""
"Arrivo merce" (2026-12-21): conta della merce in arrivo leggendo i codici (fotocamera o lettore). Un modello vero e
non un wizard: la conta resta se il telefono si spegne, e si può riprendere.
"""
from odoo import api, fields, models
from odoo.exceptions import UserError

from ..services import stock_arrival as svc


class StockArrival(models.Model):
    _name = 'ke.stock.arrival'
    _description = 'Arrivo merce'
    _rec_name = 'picking_id'
    _order = 'id desc'

    picking_id = fields.Many2one(
        'stock.picking', 'Ricevimento', required=True, ondelete='cascade', index=True,
        domain="[('picking_type_code', '=', 'incoming'), ('state', 'in', ('confirmed', 'waiting', 'assigned'))]")
    partner_id = fields.Many2one(related='picking_id.partner_id', string='Fornitore')
    origin = fields.Char(related='picking_id.origin', string='Ordine')
    state = fields.Selection([('draft', 'In conta'), ('done', 'Riportato')], 'Stato', default='draft', readonly=True)
    scan_code = fields.Char('Codice', store=False, readonly=False, compute='_compute_scan_code')
    message = fields.Char('Ultima lettura', readonly=True)
    message_ok = fields.Boolean(readonly=True)
    line_ids = fields.One2many('ke.stock.arrival.line', 'arrival_id', string='Merce')
    last_line_id = fields.Many2one('ke.stock.arrival.line', readonly=True, ondelete='set null')
    last_qty = fields.Float(readonly=True)
    last_times = fields.Integer(readonly=True, default=1)
    last_pack = fields.Boolean(readonly=True, help='L\'ultima lettura è un EAN del pezzo contato come confezione.')
    scan_times = fields.Integer('Moltiplicatore', default=1, readonly=True,
                                help='"5x" o il pulsante ×5: ogni lettura conta 5 volte (5 pezzi o 5 confezioni), '
                                     'finché non lo si toglie.')
    times_once = fields.Integer(readonly=True, help='"5x" insieme al codice: solo per quella lettura (e la sua '
                                                    'risposta), poi torna il moltiplicatore fisso.')
    read_as = fields.Selection(svc.READ_AS, 'Leggo', default='ask', required=True,
                               help='Per l\'EAN del pezzo che è anche quello della confezione: Chiedi ogni volta, '
                                    'oppure conta sempre Pezzi o sempre Confezioni.')

    # Lettura in sospeso: serve una risposta prima di contarla.
    pending = fields.Selection([('pack', 'Pezzo o confezione?'), ('many', 'Più prodotti con questo codice'),
                                ('unknown', 'Codice sconosciuto')], readonly=True)
    pending_code = fields.Char('Codice letto', readonly=True)
    pending_product_id = fields.Many2one('product.product', 'Prodotto')
    pending_product_ids = fields.Many2many('product.product', compute='_compute_pending_ids')
    pending_uom_id = fields.Many2one('uom.uom', 'Confezione')
    pending_uom_ids = fields.Many2many('uom.uom', compute='_compute_pending_ids')
    pending_pieces = fields.Integer('Pezzi contenuti', default=1)

    _picking_uniq = models.UniqueIndex("(picking_id) WHERE state = 'draft'",
                                       'Questo ricevimento ha già una conta aperta.')

    def _compute_scan_code(self):
        self.scan_code = False

    @api.depends('pending', 'pending_code', 'pending_product_id', 'line_ids.product_id')
    def _compute_pending_ids(self):
        for rec in self:
            products = rec.line_ids.product_id
            if rec.pending == 'many':
                products = svc.resolve(self.env, rec.pending_code, products)[1]
            rec.pending_product_ids = products
            rec.pending_uom_ids = svc.packs_without_ean(rec.pending_product_id)

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for rec in records:
            if not rec.line_ids:
                rec.line_ids = [(0, 0, {'product_id': p.id, 'expected': qty, 'counted': counted})
                                for p, qty, counted in svc.expected_by_product(rec.picking_id)]
        return records

    def _check_open(self):
        self.ensure_one()
        if self.state != 'draft':
            raise UserError('Questa conta è già stata riportata nel ricevimento.')

    def _check_pending(self, kind):
        self._check_open()
        if self.pending not in kind:
            raise UserError('Non c\'è nessuna lettura in sospeso.')
        if not self.pending_product_id:
            raise UserError('Scegli il prodotto.')

    # ── Letture ──────────────────────────────────────────────────────────────

    def action_scan(self, code):
        """
        Una lettura (chiamata dal campo "Codice"). Esito, per il suono del telefono:
          'ok' contata · 'warn' contata, ma in più o non ordinata · 'ask' serve una risposta (o non contata) ·
          'times' solo il moltiplicatore ("5x"), vale per la lettura successiva.
        """
        self._check_open()
        code = (code or '').strip()
        if not code:
            return 'ok'
        if self.pending:
            self.write({'message_ok': False,
                        'message': f'{code} non contato: prima rispondi per il codice {self.pending_code}.'})
            return 'ask'
        times, code = svc.split_times(code)
        if times is not None:
            if not 1 <= times <= svc.MAX_TIMES:
                self.write({'message_ok': False, 'scan_times': 1,
                            'message': f'Moltiplicatore da 1 a {svc.MAX_TIMES}: scrivi per esempio "5x".'})
                return 'ask'
            if code:
                self.times_once = times
            else:
                # Da solo (o il pulsante ×N): resta per tutte le letture (2026-12-28). Con × N lo dice il riquadro.
                self.scan_times = times
                self.write({'message_ok': True, 'message': False if times > 1 else 'Moltiplicatore tolto.'})
                return 'times'
        kind, products, qty = svc.resolve(self.env, code, self.line_ids.product_id)
        if kind == 'ok':
            return self._count(products, qty, no_pack=self.read_as == 'pack' and qty == 1)
        line = self._line(products) if kind == 'pack' else self.line_ids.browse()
        left = max(line.expected - line.counted, 0.0) or line.expected
        remembered = line.pack_uom_id if line.pack_uom_id in svc.packs_without_ean(products) else None
        if kind == 'pack' and self.read_as == 'piece':
            return self._count(products, 1.0)
        if kind == 'pack' and self.read_as == 'pack':
            # "Leggo: Confezioni" (2026-12-28): la confezione già detta per il prodotto, se no quella proposta.
            uom = remembered or svc.guess_pack(products, left)
            return self._count(products, svc.pieces(uom, products), pack=uom, remember=False)
        if remembered:
            # Già detto "confezione" per questo prodotto in questa conta (2026-12-28): non si richiede.
            return self._count(products, svc.pieces(remembered, products), pack=remembered)
        product = products if kind == 'pack' else products.browse()
        self.write({'pending': kind, 'pending_code': code, 'pending_product_id': product.id, 'pending_pieces': 1,
                    'pending_uom_id': svc.guess_pack(product, left).id, 'message': False})
        return 'ask'

    def _line(self, product):
        return self.line_ids.filtered(lambda l: l.product_id == product)[:1]

    def _count(self, product, qty, pack=None, remember=True, no_pack=False):
        """
        Conta 'qty' pezzi per il moltiplicatore, che resta per le letture seguenti (2026-12-28). Restituisce 'ok' o
        'warn'. 'pack': l'EAN del pezzo contato come quella confezione, che la riga ricorda per le letture
        successive (se 'remember': non con "Leggo: Confezioni", che vale già per tutte). 'no_pack': con "Leggo:
        Confezioni" un prodotto senza confezioni, contato come pezzo e segnalato.
        """
        times = max(self.times_once or self.scan_times, 1)
        total = qty * times
        line = self._line(product)
        if not line:
            line = self.env['ke.stock.arrival.line'].create({'arrival_id': self.id, 'product_id': product.id})
        line.counted += total
        if pack and remember:
            line.pack_uom_id = pack
        how = f'+{total:g} ({times} × {qty:g})' if times > 1 else f'+{total:g}'
        if pack:
            how += f' come {pack.name.lower()}'
        message = svc.count_message(how, product, line.counted, line.expected)
        if no_pack:
            message = {'message_ok': False, 'message': message['message'] + svc.NO_PACK_NOTE}
        self.write({'last_line_id': line.id, 'last_qty': total, 'last_times': times, 'last_pack': bool(pack),
                    **self._no_pending(), **message})
        return 'ok' if self.message_ok else 'warn'

    @api.model
    def _no_pending(self):
        return {'pending': False, 'pending_code': False, 'pending_product_id': False, 'pending_uom_id': False,
                'pending_pieces': 1, 'times_once': 0}

    def action_count_piece(self):
        self._check_pending(('pack', 'many'))
        self._count(self.pending_product_id, 1.0)

    def action_count_pack(self):
        self._check_pending(('pack',))
        if not self.pending_uom_id:
            raise UserError('Scegli la confezione.')
        self._count(self.pending_product_id, svc.pieces(self.pending_uom_id, self.pending_product_id),
                    pack=self.pending_uom_id)

    def action_was_piece(self):
        """
        "Era un pezzo" (2026-12-28): l'ultima lettura contata come confezione diventa un pezzo (per il moltiplicatore)
        e il prodotto torna a chiedere "Pezzo o confezione?".
        """
        self._check_open()
        line = self.last_line_id
        if not line or not self.last_pack:
            raise UserError('L\'ultima lettura non è stata contata come confezione.')
        pieces = float(max(self.last_times, 1))
        line.write({'counted': max(0.0, line.counted - self.last_qty) + pieces, 'pack_uom_id': False})
        how = f'Corretta: {pieces:g} pezz{"o" if pieces == 1 else "i"} invece di {self.last_qty:g}.'
        self.write({'last_qty': pieces, 'last_pack': False,
                    **svc.count_message(how, line.product_id, line.counted, line.expected)})

    def action_register(self):
        self._check_pending(('unknown',))
        product, number = self.pending_product_id, self.pending_pieces
        svc.register_ean(self.env, product, self.pending_code, number)
        self._count(product, number)

    def action_skip(self):
        self._check_open()
        self.write({'message': f'{self.pending_code}: non contato.', 'message_ok': False, **self._no_pending()})

    def action_reset_times(self):
        self._check_open()
        self.write({'scan_times': 1, 'message': 'Moltiplicatore tolto.', 'message_ok': True})

    @api.model
    def action_open_scan(self):
        """Menu "Arrivo merce": un solo ricevimento aperto → subito la conta; altrimenti si sceglie il ricevimento."""
        pickings = self.env['stock.picking'].search(svc.OPEN_RECEIPTS, order='scheduled_date, id')
        if len(pickings) == 1:
            return pickings.action_ke_arrival()
        return {
            'type': 'ir.actions.act_window', 'name': 'Arrivo merce: scegli il ricevimento', 'res_model': 'stock.picking',
            'view_mode': 'list', 'target': 'current', 'domain': svc.OPEN_RECEIPTS,
            'views': [(self.env.ref('ke_stock_lookup.view_picking_ke_arrival_choose').id, 'list')],
            'context': {'create': False},
            'help': '<p class="o_view_nocontent_smiling_face">Nessun ricevimento da contare</p><p>La merce si conta '
                    'su un ricevimento: conferma prima l\'ordine d\'acquisto al fornitore.</p>'}

    def action_undo(self):
        self._check_open()
        line = self.last_line_id
        if not line:
            raise UserError('Nessuna lettura da annullare.')
        line.counted = max(0.0, line.counted - self.last_qty)
        self.write({'message': f'Annullata: {line.product_id.display_name}, ora {line.counted:g}.',
                    'message_ok': True, 'last_line_id': False, 'last_qty': 0.0, 'last_pack': False})
        if not line.expected and not line.counted:
            line.unlink()

    # ── Fine ─────────────────────────────────────────────────────────────────

    def action_apply(self):
        """Quantità contate nel ricevimento, che poi si controlla e si conferma con "Convalida" di Odoo."""
        self._check_open()
        if self.pending:
            raise UserError(f'Prima rispondi per il codice {self.pending_code}.')
        if any(l.counted < 0 for l in self.line_ids):
            raise UserError('Le quantità contate non possono essere negative.')
        if not any(l.counted for l in self.line_ids):
            raise UserError('Non hai ancora contato nulla.')
        extra = svc.apply_counts(self.picking_id, {l.product_id: l.counted for l in self.line_ids})
        if extra:
            rows = ', '.join(f'{l.product_id.display_name}: {l.counted:g}' for l in self.line_ids
                             if l.product_id in extra)
            self.picking_id.message_post(body=f'Arrivo merce: contati ma non in questo ricevimento (da aggiungere a '
                                              f'mano, se vanno caricati): {rows}')
        self.state = 'done'
        return self._open_picking()

    def _open_picking(self):
        return {'type': 'ir.actions.act_window', 'res_model': 'stock.picking', 'view_mode': 'form',
                'views': [(False, 'form')], 'res_id': self.picking_id.id, 'target': 'current'}


class StockArrivalLine(models.Model):
    _name = 'ke.stock.arrival.line'
    _description = 'Arrivo merce: prodotto'
    _order = 'id'

    arrival_id = fields.Many2one('ke.stock.arrival', required=True, ondelete='cascade', index=True)
    product_id = fields.Many2one('product.product', 'Prodotto', required=True, readonly=True)
    default_code = fields.Char(related='product_id.default_code', string='Codice')
    barcode = fields.Char(related='product_id.barcode', string='EAN')
    expected = fields.Float('Attesi', digits='Product Unit', readonly=True)
    counted = fields.Float('Contati', digits='Product Unit', help='In pezzi. Si può correggere a mano.')
    pack_uom_id = fields.Many2one(
        'uom.uom', 'Si legge come', readonly=True, ondelete='set null',
        help='Detto "confezione" per l\'EAN del pezzo: le letture seguenti di questo prodotto contano questa '
             'confezione, senza chiedere. "Era un pezzo" lo toglie.')
    status = fields.Selection([('missing', 'Mancano'), ('ok', 'Completo'), ('over', 'In più'),
                               ('extra', 'Non ordinato')], 'Esito', compute='_compute_status')

    @api.depends('expected', 'counted')
    def _compute_status(self):
        for line in self:
            if not line.expected:
                line.status = 'extra'
            elif line.counted > line.expected:
                line.status = 'over'
            else:
                line.status = 'ok' if line.counted == line.expected else 'missing'


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    ke_arrival_open = fields.Boolean('In conta', compute='_compute_ke_arrival_open',
                                     help='C\'è una conta di "Arrivo merce" da finire.')

    def _compute_ke_arrival_open(self):
        drafts = self.env['ke.stock.arrival'].search([('picking_id', 'in', self.ids), ('state', '=', 'draft')])
        for picking in self:
            picking.ke_arrival_open = picking in drafts.picking_id

    def action_ke_arrival(self):
        """"Leggi codici" sul ricevimento: riprende la conta aperta o ne comincia una."""
        self.ensure_one()
        Arrival = self.env['ke.stock.arrival']
        arrival = Arrival.search([('picking_id', '=', self.id), ('state', '=', 'draft')], limit=1) \
            or Arrival.create({'picking_id': self.id})
        return {'type': 'ir.actions.act_window', 'res_model': 'ke.stock.arrival', 'view_mode': 'form',
                'views': [(False, 'form')], 'res_id': arrival.id, 'target': 'current', 'name': 'Arrivo merce'}
