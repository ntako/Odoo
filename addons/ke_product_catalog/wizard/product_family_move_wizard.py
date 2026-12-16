"""
"Sposta nella famiglia…" (2026-12-11): porta a mano uno o più prodotti, con tutte le loro varianti, dentro
un'altra famiglia. Es. SUDP-20665-O, prodotto a sé, nella famiglia DTD Ballistic con gli altri colori.

Stesso spostamento delle proposte di famiglia (ke_family_move, models/product_family_move.py): la variante
non si ricrea, restano attaccati giacenze, ordini, inserzioni Amazon, EAN, codici e costi; il prodotto
rimasto vuoto si archivia. Qui in più si sceglie l'etichetta della variante nella famiglia (es. "O"):
per un prodotto semplice sarebbe il codice.

Dal 2026-12-14 si può spostare anche solo una parte delle varianti (es. la combo BM1322 finita tra le teste
Fiiish): quelle tolte dall'elenco restano nel loro prodotto, che non si archivia.

Scegliendo come destinazione la famiglia stessa (2026-12-14) non si sposta niente: cambiano solo le etichette
corrette nell'elenco (ke_family_relabel).
"""
from odoo import api, fields, models
from odoo.exceptions import UserError


class ProductFamilyMoveLine(models.TransientModel):
    _name = 'ke.product.family.move.line'
    _description = 'Variante da spostare nella famiglia'

    wizard_id = fields.Many2one('ke.product.family.move', required=True, ondelete='cascade')
    product_id = fields.Many2one('product.product', 'Variante', required=True, readonly=True)
    default_code = fields.Char(related='product_id.default_code', string='Codice')
    source_tmpl_id = fields.Many2one(related='product_id.product_tmpl_id', string='Prodotto di adesso')
    label = fields.Char('Etichetta nella famiglia', required=True,
                        help='Valore dell\'attributo della famiglia per questa variante (es. il colore "O").')


class ProductFamilyMove(models.TransientModel):
    _name = 'ke.product.family.move'
    _description = 'Sposta nella famiglia'

    source_tmpl_ids = fields.Many2many('product.template', string='Prodotti da spostare', readonly=True)
    target_tmpl_id = fields.Many2one(
        'product.template', 'Famiglia di destinazione', required=True,
        help='La famiglia stessa per cambiare solo le etichette delle sue varianti.')
    line_ids = fields.One2many('ke.product.family.move.line', 'wizard_id', string='Varianti')
    preview = fields.Text('Cosa succede', compute='_compute_preview')
    blocked = fields.Boolean(compute='_compute_preview')
    relabel_only = fields.Boolean(compute='_compute_preview')

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        if self.env.context.get('active_model') != 'product.template':
            return vals
        Tmpl = self.env['product.template']
        sources = Tmpl.browse(self.env.context.get('active_ids') or []).exists()
        vals['source_tmpl_ids'] = [(6, 0, sources.ids)]
        vals['line_ids'] = [(0, 0, {'product_id': v.id, 'label': Tmpl._ke_variant_label(v)})
                            for v in sources.product_variant_ids]
        return vals

    @api.depends('target_tmpl_id', 'line_ids.label', 'source_tmpl_ids')
    def _compute_preview(self):
        Tmpl = self.env['product.template']
        for wiz in self:
            # _origin: a schermo (onchange) i record collegati sono copie "nuove", non uguali ai veri.
            target = wiz.target_tmpl_id._origin
            variants = wiz.line_ids.product_id._origin
            wiz.relabel_only = wiz._is_relabel()
            if not target:
                wiz.preview, wiz.blocked = 'Scegli la famiglia di destinazione.', True
                continue
            problems = wiz._problems()
            out = []
            existing = [Tmpl._ke_variant_label(v) for v in target.product_variant_ids]
            out.append(f'Famiglia "{target.name}": {len(existing)} varianti ora'
                       + (f' ({", ".join(existing[:12])}{"…" if len(existing) > 12 else ""})' if existing else '')
                       + '.')
            if wiz.relabel_only:
                out.append('Nessuno spostamento: cambiano solo le etichette.')
                out += [f'  {line.default_code or line.product_id.display_name}: '
                        f'"{Tmpl._ke_variant_label(line.product_id._origin)}" → "{line.label or "?"}"'
                        for line in wiz._changed_lines()]
                if problems:
                    out += ['', 'NON SI PUÒ CAMBIARE:'] + [f'  - {p}' for p in problems]
                wiz.preview = '\n'.join(out)
                wiz.blocked = bool(problems)
                continue
            for line in wiz.line_ids:
                out.append(f'  + {line.default_code or line.product_id.display_name}: '
                           f'"{line.label or "?"}" (da "{line.source_tmpl_id.name}")')
            gone = wiz.source_tmpl_ids._origin.filtered(lambda t: not (t.product_variant_ids - variants))
            if gone:
                out.append('Restano vuoti e vengono archiviati: ' + ', '.join(f'"{t.name}"' for t in gone))
                if 'ps_product_id' in gone._fields and gone.filtered('ps_product_id'):
                    out.append('  Già su PrestaShop: il prossimo export li disattiva e crea la variante '
                               'nella famiglia.')
            staying = wiz.source_tmpl_ids._origin.product_variant_ids - variants
            if staying:
                out.append('Restano dove sono: ' + ', '.join(
                    f'{v.default_code or v.display_name} (in "{v.product_tmpl_id.name}")' for v in staying))
            if problems:
                out += ['', 'NON SI PUÒ SPOSTARE:'] + [f'  - {p}' for p in problems]
            wiz.preview = '\n'.join(out)
            wiz.blocked = bool(problems)

    def _is_relabel(self):
        """Destinazione = l'unico prodotto di partenza: si cambiano solo le etichette."""
        self.ensure_one()
        target = self.target_tmpl_id._origin
        return bool(target) and self.source_tmpl_ids._origin == target

    def _changed_lines(self):
        return self.line_ids.filtered(lambda l: (l.label or '').strip() != self.env[
            'product.template']._ke_variant_label(l.product_id._origin))

    def _problems(self):
        self.ensure_one()
        Tmpl = self.env['product.template']
        target, variants = self.target_tmpl_id._origin, self.line_ids.product_id._origin
        out = []
        if not variants:
            out.append('nessuna variante da spostare')
        if self._is_relabel():
            if not Tmpl._ke_variant_lines(target):
                out.append('il prodotto non ha varianti con un\'etichetta')
            elif not self._changed_lines():
                out.append('nessuna etichetta cambiata')
        elif target in self.source_tmpl_ids._origin:
            out.append('la famiglia di destinazione è tra i prodotti da spostare')
        out += Tmpl._ke_family_blockers(target, variants)
        # Etichette: uniche tra loro e rispetto a quelle già nella famiglia.
        taken = {Tmpl._ke_variant_label(v).casefold() for v in target.product_variant_ids - variants}
        seen = set()
        for line in self.line_ids:
            key = (line.label or '').strip().casefold()
            if not key:
                out.append(f'{line.default_code or line.product_id.display_name}: manca l\'etichetta')
            elif key in taken or key in seen:
                out.append(f'etichetta "{line.label}" già usata nella famiglia')
            seen.add(key)
        return out

    def action_move(self):
        self.ensure_one()
        problems = self._problems()
        if problems:
            raise UserError(('Non si può cambiare: ' if self._is_relabel() else 'Non si può spostare: ')
                            + '; '.join(problems))
        from ..models.product_family_move import QUIET
        Tmpl = self.env['product.template'].with_context(**QUIET)
        labels = {line.product_id.id: line.label.strip() for line in self.line_ids}
        with self.env.cr.savepoint():
            if self._is_relabel():
                target = Tmpl.browse(self.target_tmpl_id.id)
                target.ke_family_relabel(labels)
            else:
                target = Tmpl.ke_family_move(self.line_ids.product_id, self.target_tmpl_id, chosen_labels=labels)
        return {'type': 'ir.actions.act_window', 'res_model': 'product.template', 'res_id': target.id,
                'view_mode': 'form', 'target': 'current'}
