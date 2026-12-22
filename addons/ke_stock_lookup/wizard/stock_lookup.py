"""
"Cerca merce" (2026-12-16): schermata per il telefono. Codice a barre con la fotocamera (campo prodotto con
can_scan_barcode) → dove sta, quanta ce n'è, prezzo; si possono correggere quantità, ubicazione e prezzo.
"""
from odoo import api, fields, models
from odoo.exceptions import UserError

from ..services import stock_lookup as svc


class StockLookupLine(models.TransientModel):
    _name = 'ke.stock.lookup.line'
    _description = 'Cerca merce: ubicazione'
    _order = 'id'

    wizard_id = fields.Many2one('ke.stock.lookup', required=True, ondelete='cascade')
    location_id = fields.Many2one('stock.location', 'Ubicazione', required=True,
                                  domain="[('usage', '=', 'internal')]")
    quantity = fields.Float('Qtà', digits='Product Unit', readonly=True)
    reserved = fields.Float('Riservata', digits='Product Unit', readonly=True,
                            help='Pezzi già riservati per ordini da spedire.')
    new_quantity = fields.Float('Qtà contata', digits='Product Unit',
                                help='Cambiala se hai contato un numero diverso: diventa una rettifica di inventario.')
    move_qty = fields.Float('Sposta pezzi', digits='Product Unit')
    move_to_id = fields.Many2one('stock.location', 'In ubicazione', domain="[('usage', '=', 'internal')]")


class StockLookup(models.TransientModel):
    _name = 'ke.stock.lookup'
    _description = 'Cerca merce'

    search_by = fields.Selection([('all', 'Tutto'), ('ean', 'EAN'), ('sku', 'SKU / codice')], 'Cerca per',
                                 default='all', required=True)
    product_id = fields.Many2one('product.product', 'Prodotto')
    image = fields.Image(related='product_id.image_512', string='Immagine')
    default_code = fields.Char(related='product_id.default_code', string='Codice')
    barcode = fields.Char(related='product_id.barcode', string='EAN')
    packagings = fields.Char('Imballi', compute='_compute_packagings')
    warehouse_id = fields.Many2one('stock.warehouse', 'Magazzino', readonly=True,
                                   default=lambda self: svc.physical_warehouse(self.env))
    total_qty = fields.Float('Qtà nel magazzino', digits='Product Unit', compute='_compute_info')
    other_stock = fields.Char('Altri magazzini', compute='_compute_info')
    price = fields.Float('Prezzo di vendita', digits='Product Price')
    line_ids = fields.One2many('ke.stock.lookup.line', 'wizard_id', string='Ubicazioni')
    message = fields.Char(readonly=True)
    scan_code = fields.Char('Leggi codice', store=False, readonly=False, compute='_compute_scan_code')

    def _compute_scan_code(self):
        self.scan_code = False

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        if vals.get('product_id'):
            vals.update(self._product_vals(self.env['product.product'].browse(vals['product_id']),
                                           svc.physical_warehouse(self.env)))
        return vals

    @api.model
    def _product_vals(self, product, warehouse):
        if not product:
            return {'line_ids': [(5, 0, 0)], 'price': 0.0}
        return {
            'price': product.lst_price,
            'line_ids': [(5, 0, 0)] + [(0, 0, {'location_id': loc.id, 'quantity': qty, 'reserved': reserved,
                                               'new_quantity': qty})
                                       for loc, qty, reserved in svc.location_stock(self.env, product, warehouse)],
        }

    @api.onchange('product_id')
    def _onchange_product_id(self):
        self.update(self._product_vals(self.product_id, self.warehouse_id))
        # Dopo "Salva" la schermata si riapre sullo stesso prodotto e questo onchange parte anche lì:
        # il messaggio ("Salvato: ...") si toglie solo quando si cerca un altro prodotto (2026-12-18).
        if self.product_id.id != self.env.context.get('default_product_id'):
            self.message = False

    @api.depends('product_id')
    def _compute_packagings(self):
        for wiz in self:
            wiz.packagings = ' · '.join(f'{p.uom_id.name} (EAN {p.barcode})'
                                        for p in wiz.product_id.product_uom_ids) or False

    @api.depends('product_id', 'warehouse_id')
    def _compute_info(self):
        for wiz in self:
            product, wh = wiz.product_id, wiz.warehouse_id
            rows = svc.location_stock(self.env, product, wh) if product and wh else []
            wiz.total_qty = sum(r[1] for r in rows)
            wiz.other_stock = svc.other_stock(self.env, product, wh) if product and wh else False

    def action_save(self):
        self.ensure_one()
        product = self.product_id
        if not product:
            raise UserError('Prima cerca un prodotto.')
        done = []
        rounding = product.uom_id.rounding
        changes = self.line_ids.filtered(lambda l: abs(l.new_quantity - l.quantity) > rounding / 2)
        moves = self.line_ids.filtered(lambda l: l.move_qty > 0)
        if changes or moves:
            if not self.env.user.has_group('stock.group_stock_manager'):
                raise UserError('Quantità e ubicazioni le possono cambiare solo i responsabili di magazzino.')
        if any(l.new_quantity < 0 for l in self.line_ids):
            raise UserError('La quantità contata non può essere negativa.')
        for line in moves:
            if not line.move_to_id or line.move_to_id == line.location_id:
                raise UserError(f'{line.location_id.complete_name}: scegli l\'ubicazione dove spostare i pezzi.')
        with self.env.cr.savepoint():
            for line in changes:
                svc.set_quantity(self.env, product, line.location_id, line.new_quantity)
                done.append(f'{line.location_id.name}: {line.quantity:g} → {line.new_quantity:g}')
            for line in moves:
                svc.move_quantity(self.env, product, line.location_id, line.move_to_id, line.move_qty)
                done.append(f'spostati {line.move_qty:g} da {line.location_id.name} a {line.move_to_id.name}')
            if abs(self.price - product.lst_price) > 0.005:
                if self.price <= 0:
                    raise UserError('Il prezzo di vendita deve essere maggiore di zero.')
                old = product.lst_price
                product.lst_price = self.price
                done.append(f'prezzo {old:.2f} → {self.price:.2f}')
        return self._reopen(product, ('Salvato: ' + '; '.join(done)) if done else 'Nessuna modifica.')

    def _has_changes(self):
        rounding = self.product_id.uom_id.rounding / 2 if self.product_id else 0.0
        return self.product_id and (
            any(abs(l.new_quantity - l.quantity) > rounding or l.move_qty > 0 for l in self.line_ids)
            or abs(self.price - self.product_id.lst_price) > 0.005)

    def action_scan(self, code):
        """
        Campo "Codice" (2026-12-22, come nelle schermate di lettura: fotocamera, lettore, suono e vibrazione).
        Esito: 'ok' trovato · 'ask' più prodotti o modifiche da salvare · 'warn' nessun prodotto.
        """
        self.ensure_one()
        code = (code or '').strip()
        if not code:
            return 'ok'
        if self._has_changes():
            self.message = f'{code}: prima premi "Salva" (o "Nuova ricerca" per lasciar perdere le modifiche).'
            return 'ask'
        products = svc.find_products(self.env, code, self.search_by)
        if len(products) == 1:
            self.write({'product_id': products.id, 'message': False,
                        **self._product_vals(products, self.warehouse_id)})
            return 'ok'
        if products:
            self.message = (f'{len(products)} prodotti con il codice {code}: scrivilo nel campo Prodotto e scegli '
                            f'quello giusto ({", ".join(products[:5].mapped(lambda p: p.default_code or p.name))}'
                            f'{"…" if len(products) > 5 else ""}).')
            return 'ask'
        self.message = f'Nessun prodotto con il codice {code}.'
        return 'warn'

    def action_open_product(self):
        """Scheda completa del prodotto trovato (2026-12-17, richiesta dell'utente): quella della variante se il prodotto
        ne ha più d'una (2026-12-18), altrimenti quella del prodotto. Quantità e prezzo cambiati qui e non ancora
        salvati con "Salva" non si applicano."""
        self.ensure_one()
        if not self.product_id:
            raise UserError('Prima cerca un prodotto.')
        record = self.product_id
        if len(record.product_tmpl_id.product_variant_ids) <= 1:
            record = record.product_tmpl_id
        return {
            'type': 'ir.actions.act_window', 'res_model': record._name, 'view_mode': 'form',
            'views': [(False, 'form')], 'res_id': record.id, 'target': 'current', 'name': record.display_name,
        }

    def action_new_search(self):
        return self._reopen(self.env['product.product'], False)

    def _reopen(self, product, message):
        return {
            'type': 'ir.actions.act_window', 'res_model': self._name, 'view_mode': 'form',
            'target': 'main', 'name': 'Cerca merce',
            'context': {'default_product_id': product.id or False, 'default_message': message,
                        'default_search_by': self.search_by},
        }
