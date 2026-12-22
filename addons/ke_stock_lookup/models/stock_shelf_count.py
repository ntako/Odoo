"""
"Inventario a scaffale" (2026-12-22): si legge l'etichetta del ripiano, poi tutta la merce che c'è. Alla fine
("Applica") il ripiano ha quello che si è letto: i pezzi in più vengono dalla merce da sistemare (poi, se manca,
rettifica solo per i responsabili); quelli che mancano tornano da sistemare in CAV/Arundo, senza rettifica (scelta
dell'utente: la giacenza resta finché la merce salta fuori altrove). Logica in services/stock_shelving.py.
"""
from odoo import fields, models
from odoo.exceptions import UserError

from ..services import stock_shelving as svc


class StockShelfCount(models.Model):
    _name = 'ke.stock.shelf.count'
    _inherit = 'ke.stock.location.scan'
    _description = 'Inventario a scaffale'
    _title = 'Inventario a scaffale'

    state = fields.Selection([('draft', 'In conta'), ('done', 'Applicato')], 'Stato', default='draft', readonly=True)
    line_ids = fields.One2many('ke.stock.shelf.count.line', 'count_id', string='Merce')
    last_line_id = fields.Many2one('ke.stock.shelf.count.line', readonly=True, ondelete='set null')
    location_ids = fields.Many2many('stock.location', string='Ripiani contati', readonly=True)

    def _location_read(self, location):
        """La prima volta che si legge il ripiano: una riga per ogni prodotto che Odoo dà lì, contati 0."""
        if location in self.location_ids:
            return
        self.location_ids |= location
        for product, (qty, _reserved) in svc.on_location(self.env, location).items():
            self._line(product, location).expected = qty
        n = len(self.line_ids.filtered(lambda l: l.location_id == location))
        found = {0: 'è vuota', 1: 'c\'è 1 prodotto'}.get(n, f'ci sono {n} prodotti')
        self.message = f'Ubicazione {location.name}: per Odoo {found}, ora leggi la merce.'

    def _read_check(self, line):
        """Avvisa (suono 'warn') quando servirebbe una rettifica: più pezzi di Odoo e di quelli da sistemare."""
        extra = line.counted - line.expected
        if extra <= 0:
            return True, f' di {line.expected:g}'
        free = svc.free_to_shelve(self.env, line.product_id, self.warehouse_id, line.location_id)
        if extra > free + 1e-6:
            return False, f' — per Odoo {line.expected:g}, da sistemare {free:g}: {extra - free:g} IN PIÙ'
        return True, f' (per Odoo {line.expected:g}, {extra:g} presi da sistemare)'

    def _drop_on_undo(self, line):
        return not line.expected

    def action_apply(self):
        self._check_apply()
        if not self.location_ids:
            raise UserError('Non hai ancora letto nessuna ubicazione.')
        can_adjust = self.env.user.has_group('stock.group_stock_manager')
        notes, totals = [], {'taken': 0.0, 'adjusted': 0.0, 'back': 0.0}
        with self.env.cr.savepoint():
            # Prima i ripiani dove manca merce: i pezzi tornati da sistemare servono a quelli dove ce n'è in più.
            for line in self.line_ids.sorted(lambda l: l.counted - l.expected):
                out = svc.apply_count(self.env, line.product_id, line.location_id, line.counted, self.warehouse_id,
                                      can_adjust)
                taken = sum(q for _l, q in out['taken'])
                line.write({'taken': svc.taken_text(out['taken']), 'adjusted': out['adjusted'], 'back': out['back'],
                            'short': out['short'] + out['reserved']})
                totals['taken'] += taken
                totals['adjusted'] += out['adjusted']
                totals['back'] += out['back']
                where = f'{line.product_id.display_name} in {line.location_id.name}'
                if out['short']:
                    notes.append(f'{where}: {out["short"]:g} in più non trovati da sistemare (rettifica da fare '
                                 'da un responsabile)')
                if out['reserved']:
                    notes.append(f'{where}: {out["reserved"]:g} non trovati ma riservati per ordini, restano lì')
        self.write({'state': 'done', 'message': False, 'result': (
            f'Ripiani contati: {len(self.location_ids)}. Presi da sistemare {totals["taken"]:g} pezzi, tornati da '
            f'sistemare in {svc.stock_root(self.warehouse_id).complete_name} {totals["back"]:g}, rettifiche '
            f'+{totals["adjusted"]:g}.' + ('\nDa controllare:\n' + '\n'.join(notes) if notes else ''))})
        return self._open()


class StockShelfCountLine(models.Model):
    _name = 'ke.stock.shelf.count.line'
    _description = 'Inventario a scaffale: prodotto'
    _order = 'location_id, id'

    count_id = fields.Many2one('ke.stock.shelf.count', required=True, ondelete='cascade', index=True)
    location_id = fields.Many2one('stock.location', 'Ubicazione', required=True, readonly=True)
    product_id = fields.Many2one('product.product', 'Prodotto', required=True, readonly=True)
    barcode = fields.Char(related='product_id.barcode', string='EAN')
    expected = fields.Float('Per Odoo', digits='Product Unit', readonly=True,
                            help='Pezzi che Odoo dava nell\'ubicazione quando è stata letta l\'etichetta.')
    counted = fields.Float('Contati', digits='Product Unit', help='Pezzi letti. Si può correggere a mano.')
    taken = fields.Char('Presi da', readonly=True)
    adjusted = fields.Float('Rettifica', digits='Product Unit', readonly=True)
    back = fields.Float('Tornati da sistemare', digits='Product Unit', readonly=True)
    short = fields.Float('Da controllare', digits='Product Unit', readonly=True)
    status = fields.Selection([('missing', 'Mancano'), ('ok', 'Uguale'), ('over', 'In più')], 'Esito',
                              compute='_compute_status')
    state = fields.Selection(related='count_id.state')

    def _compute_status(self):
        for line in self:
            diff = line.counted - line.expected
            line.status = 'ok' if abs(diff) < 1e-6 else ('over' if diff > 0 else 'missing')
