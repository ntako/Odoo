"""
Annunci Amazon sulla variante sbagliata (2026-12-10). Lo SKU dell'annuncio, senza "+", è il codice di
un'altra variante della stessa famiglia (TRA-034-82-650+, la 6500, sulla variante 1500): l'annuncio va
spostato su quella, insieme alle righe degli ordini Amazon già importate. La regola è
ke.amazon.listing._right_variant_for_sku, la stessa che da ora usano gli import: i casi dubbi (doppioni,
annunci incrociati) restano dove sono e si elencano per guardarli a mano.
"""
import re

from markupsafe import Markup, escape

from odoo import api, fields, models


def _clean(sku):
    return re.sub(r'\++$', '', (sku or '').strip())


class AmazonListingVariantFixLine(models.TransientModel):
    _name = 'ke.amazon.listing.variant.fix.line'
    _description = 'Annuncio Amazon da spostare di variante'

    wizard_id = fields.Many2one('ke.amazon.listing.variant.fix', required=True, ondelete='cascade')
    listing_id = fields.Many2one('ke.amazon.listing', string='Annuncio', required=True)
    marketplace_id = fields.Many2one(related='listing_id.marketplace_id')
    sku = fields.Char(related='listing_id.sku')
    status = fields.Selection(related='listing_id.status')
    current_id = fields.Many2one('product.product', string='Variante attuale')
    target_id = fields.Many2one('product.product', string='Variante giusta')
    order_line_count = fields.Integer('Righe ordine')
    doubtful = fields.Boolean('Da guardare a mano')


class AmazonListingVariantFix(models.TransientModel):
    _name = 'ke.amazon.listing.variant.fix'
    _description = 'Annunci Amazon sulla variante sbagliata'

    line_ids = fields.One2many('ke.amazon.listing.variant.fix.line', 'wizard_id', string='Da correggere',
                               domain=[('doubtful', '=', False)])
    doubtful_ids = fields.One2many('ke.amazon.listing.variant.fix.line', 'wizard_id', string='Da guardare a mano',
                                   domain=[('doubtful', '=', True)])
    result = fields.Html('Esito', readonly=True)
    done = fields.Boolean()

    @api.model
    def _candidates(self):
        """Annunci il cui SKU senza "+" è il codice di un'altra variante (attiva) della stessa famiglia."""
        self.env.flush_all()
        self.env.cr.execute(r"""
            SELECT l.id, o.id
              FROM ke_amazon_listing l
              JOIN product_product p ON p.id = l.product_id
              JOIN product_product o ON o.product_tmpl_id = p.product_tmpl_id AND o.id <> p.id AND o.active
                                    AND o.default_code = regexp_replace(trim(l.sku), '\++$', '')
             WHERE l.sku IS NOT NULL
               AND coalesce(p.default_code, '') <> regexp_replace(trim(l.sku), '\++$', '')
        """)
        return self.env.cr.fetchall()

    def _order_lines(self, listing, variant):
        return self.env['sale.order.line'].search([
            ('x_amazon_sku', '=', listing.sku), ('product_id', '=', variant.id),
            ('order_id.x_amazon_marketplace_id', '=', listing.marketplace_id.id),
        ])

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        Listing = self.env['ke.amazon.listing'].sudo()
        lines, doubtful = [], []
        for listing_id, target_id in self._candidates():
            listing = Listing.browse(listing_id)
            right = Listing._right_variant_for_sku(listing.product_id, listing.sku)
            # Abbinato a mano: è una scelta di qualcuno, non si sposta in automatico.
            is_doubtful = right.id != target_id or listing.manual_product
            (doubtful if is_doubtful else lines).append((0, 0, {
                'listing_id': listing.id,
                'current_id': listing.product_id.id,
                'target_id': target_id,
                'order_line_count': len(self._order_lines(listing, listing.product_id)),
                'doubtful': is_doubtful,
            }))
        res['line_ids'] = lines
        res['doubtful_ids'] = doubtful
        return res

    def action_apply(self):
        self.ensure_one()
        moved, order_lines, blocked = 0, 0, []
        for line in self.line_ids.filtered(lambda l: l.listing_id.product_id == l.current_id):
            listing, old, new = line.listing_id, line.current_id, line.target_id
            listing.with_context(ke_import_listing=True).write({'product_id': new.id})
            moved += 1
            # Lo SKU principale segue l'annuncio se era quello finito sulla variante sbagliata.
            if old.x_amazon_sku and _clean(old.x_amazon_sku) == _clean(listing.sku):
                if not new.x_amazon_sku:
                    new.x_amazon_sku = old.x_amazon_sku
                old.x_amazon_sku = False
            for sol in self._order_lines(listing, old):
                if not sol.product_updatable:
                    blocked.append(sol)
                    continue
                # Prezzo e descrizione sono quelli di Amazon: scritti insieme al prodotto non si ricalcolano.
                sol.write({'product_id': new.id, 'price_unit': sol.price_unit, 'name': sol.name})
                sol.order_id.message_post(body=Markup('Riga {}: variante corretta da <b>{}</b> a <b>{}</b> '
                                                      '(annuncio {} su variante sbagliata).').format(
                    sol.x_amazon_sku, old.display_name, new.display_name, listing.sku))
                order_lines += 1
        parts = [Markup('<p>Annunci spostati: <b>{}</b>. Righe ordine corrette: <b>{}</b>.</p>').format(
            moved, order_lines)]
        if blocked:
            items = Markup('').join(Markup('<li>{} — {} ({})</li>').format(
                s.order_id.name, s.x_amazon_sku, s.product_id.display_name) for s in blocked)
            parts.append(Markup('<p>Righe da correggere a mano (consegna già fatta, fatturate o ordine '
                                'bloccato):</p><ul>{}</ul>').format(items))
        self.write({'result': Markup('').join(parts), 'done': True})
        return {
            'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
            'view_mode': 'form', 'target': 'new',
        }
