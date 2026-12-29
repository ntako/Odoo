"""
Annunci Amazon sulla variante sbagliata (2026-12-10). Lo SKU dell'annuncio, senza "+", è il codice di
un'altra variante della stessa famiglia (TRA-034-82-650+, la 6500, sulla variante 1500): l'annuncio va
spostato su quella, insieme alle righe degli ordini Amazon già importate. La regola è
ke.amazon.listing._right_variant_for_sku, la stessa che da ora usano gli import: i casi dubbi (doppioni,
annunci incrociati) restano dove sono e si elencano per guardarli a mano.

Dal 2026-12-29 anche con la variante giusta in un'altra famiglia (LNF-NM99990008+ su LNF-2990010), e una
terza scheda, "SKU di un altro codice": annunci il cui SKU non è il codice della variante e non è il codice
di nessun prodotto (PFS-1450396 su PFS-1450398), da controllare a mano, una riga per SKU e variante.
"""
import re

from markupsafe import Markup, escape

from odoo import api, fields, models


def _clean(sku):
    return re.sub(r'\++$', '', (sku or '').strip())


def _near(a, b):
    """Codici quasi uguali: uno inizia con l'altro (PFS-1532034. e PFS-1532034, TUB-24214BIS)."""
    return bool(a and b and (a.startswith(b) or b.startswith(a)))


def _number(code):
    """Codice senza il prefisso del fornitore, solo lettere e cifre: SVS54874 e SAV-54874 → 54874."""
    return re.sub(r'[^A-Z0-9]', '', re.sub(r'^[A-Z]+-?', '', (code or '').upper()))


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
    other_family = fields.Boolean('Altra famiglia', help="La variante giusta è in un'altra famiglia.")
    no_target = fields.Boolean('Nessun prodotto con quel codice')
    difference = fields.Selection([('prefix', 'Solo il prefisso'), ('code', 'Altro codice')], string='Differenza')
    marketplaces = fields.Char('Marketplace')


class AmazonListingVariantFix(models.TransientModel):
    _name = 'ke.amazon.listing.variant.fix'
    _description = 'Annunci Amazon sulla variante sbagliata'

    line_ids = fields.One2many('ke.amazon.listing.variant.fix.line', 'wizard_id', string='Da correggere',
                               domain=[('doubtful', '=', False), ('no_target', '=', False)])
    doubtful_ids = fields.One2many('ke.amazon.listing.variant.fix.line', 'wizard_id', string='Da guardare a mano',
                                   domain=[('doubtful', '=', True), ('no_target', '=', False)])
    check_ids = fields.One2many('ke.amazon.listing.variant.fix.line', 'wizard_id', string='SKU di un altro codice',
                                domain=[('no_target', '=', True)])
    result = fields.Html('Esito', readonly=True)
    done = fields.Boolean()

    @api.model
    def _candidates(self):
        """
        (annuncio, variante attuale, [varianti attive con il codice dello SKU senza "+"]) per gli annunci il
        cui SKU senza "+" non è il codice della loro variante. Esclusi gli SKU usato (amzn.gr.).
        """
        self.env.flush_all()
        self.env.cr.execute(r"""
            SELECT l.id, p.id,
                   ARRAY(SELECT o.id FROM product_product o
                          WHERE o.active AND o.id <> p.id
                            AND o.default_code = regexp_replace(trim(l.sku), '\++$', '') ORDER BY o.id)
              FROM ke_amazon_listing l
              JOIN product_product p ON p.id = l.product_id
             WHERE l.sku IS NOT NULL AND l.sku NOT LIKE 'amzn.gr.%'
               AND coalesce(p.default_code, '') <> regexp_replace(trim(l.sku), '\++$', '')
             ORDER BY l.sku, l.id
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
        Product = self.env['product.product']
        lines, doubtful, checks = [], [], {}
        for listing_id, variant_id, target_ids in self._candidates():
            listing, variant = Listing.browse(listing_id), Product.browse(variant_id)
            code, current = _clean(listing.sku), variant.default_code or ''
            if target_ids:
                targets = Product.browse(target_ids)
                same_family = targets.filtered(lambda t: t.product_tmpl_id == variant.product_tmpl_id)
                chosen = same_family or targets
                right, _other = Listing._right_variant_target(variant, listing.sku)
                # Abbinato a mano: è una scelta di qualcuno, non si sposta in automatico.
                is_doubtful = len(chosen) != 1 or right != chosen or listing.manual_product
                (doubtful if is_doubtful else lines).append((0, 0, {
                    'listing_id': listing.id,
                    'current_id': variant.id,
                    'target_id': chosen.id if len(chosen) == 1 else False,
                    'other_family': not same_family,
                    'order_line_count': len(self._order_lines(listing, variant)),
                    'doubtful': is_doubtful,
                }))
            elif current and not listing.manual_product and not _near(code, current):
                key = (code, variant.id)
                if key not in checks:
                    checks[key] = {
                        'listing_id': listing.id, 'current_id': variant.id, 'no_target': True,
                        'difference': 'prefix' if _number(code) == _number(current) else 'code',
                        'order_line_count': 0, 'mps': [],
                    }
                checks[key]['mps'].append(listing.marketplace_id.code or listing.marketplace_id.name or '')
                checks[key]['order_line_count'] += len(self._order_lines(listing, variant))
        check_lines = []
        for vals in sorted(checks.values(), key=lambda v: (v['difference'] != 'code', v['listing_id'])):
            vals['marketplaces'] = ', '.join(sorted(set(filter(None, vals.pop('mps')))))
            check_lines.append((0, 0, vals))
        # Tre chiavi, non tutto in line_ids: il form mostra i valori di default così come sono, senza il
        # domain dei campi.
        res['line_ids'] = lines
        res['doubtful_ids'] = doubtful
        res['check_ids'] = check_lines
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
