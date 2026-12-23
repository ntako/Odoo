"""
Cambia attributo (2026-12-23).

L'import Amazon del 10/11 ha creato attributi suoi accanto a quelli delle specifiche: "Colore" (BLU, PK…),
"Taglia" (150 GR, 175 Gr), "Stile" (diametri, gusti, pesi: il tema "Style" che ogni venditore usa a modo suo).
Sul sito diventano filtri doppi o con un nome sbagliato. Qui l'attributo di partenza di ogni prodotto scelto
diventa quello di una specifica (Colore, Peso, Gusto…): il valore di ogni variante si scrive come specifica
(fonte "Nome della variante": sotto fornitore e manuale) e si rifanno gli attributi della famiglia con
ke_apply_variant_attributes, quindi stesse varianti, giacenze, codici, combinazioni PrestaShop. "150 GR" →
"150 g": il valore passa dalle regole della specifica. Prima "Solo verifica".
"""
from odoo import api, fields, models
from odoo.exceptions import UserError

from ..spec_rules import SPEC_KEYS, parse_spec, render, render_own


class ProductAttributeChangeWizard(models.TransientModel):
    _name = 'ke.product.attribute.change.wizard'
    _description = 'Cambia attributo delle varianti'

    source_id = fields.Many2one('product.attribute', 'Attributo da cambiare', required=True,
                                domain=[('create_variant', '!=', 'no_variant')])
    target_id = fields.Many2one('product.attribute', 'Nuovo attributo', required=True,
                                domain=[('ke_spec_code', '!=', False), ('create_variant', '!=', 'no_variant')],
                                help='Attributo di una specifica (Colore, Peso, Gusto…): i valori passano dalle sue regole.')
    scope = fields.Selection([('selected', 'Prodotti selezionati'), ('all', 'Tutti i prodotti con l\'attributo')],
                             string='Prodotti', default='all', required=True)
    product_tmpl_ids = fields.Many2many('product.template', string='Selezione', readonly=True)
    product_count = fields.Integer('Prodotti selezionati', readonly=True)
    dry_run = fields.Boolean('Solo verifica', default=True)
    result = fields.Text('Resoconto', readonly=True)

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        if self.env.context.get('active_model') == 'product.template' and self.env.context.get('active_ids'):
            ids = self.env.context['active_ids']
            vals.update(scope='selected', product_count=len(ids), product_tmpl_ids=[(6, 0, ids)])
        return vals

    def _templates(self):
        Line = self.env['product.template.attribute.line']
        domain = [('attribute_id', '=', self.source_id.id), ('product_tmpl_id.active', '=', True)]
        if self.scope == 'selected':
            domain.append(('product_tmpl_id', 'in', self.product_tmpl_ids.ids))
        return Line.search(domain).product_tmpl_id

    def action_run(self):
        self.ensure_one()
        code = self.target_id._ke_code()
        if not code:
            raise UserError(f'"{self.target_id.name}" non è l\'attributo di una specifica.')
        if self.source_id == self.target_id:
            raise UserError('Scegli due attributi diversi.')
        Key = self.env['ke.product.spec.key'].sudo()
        key = Key._ensure(code, SPEC_KEYS[code][1], SPEC_KEYS[code][0]) if code in SPEC_KEYS \
            else Key.search([('code', '=', code)], limit=1)
        templates = self._templates()
        done, lines = 0, []
        for tmpl in templates:
            ok, line = self._change(tmpl, code, key)
            done += ok
            lines.append(line)
        head = ('SOLO VERIFICA — nessuna modifica. ' if self.dry_run else '') + \
            f'{done} prodotti {"da cambiare" if self.dry_run else "cambiati"} su {len(templates)} con "{self.source_id.name}".'
        self.result = '\n'.join([head, ''] + lines)
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'view_mode': 'form', 'target': 'new'}

    def _change(self, tmpl, code, key):
        """(1|0, riga del resoconto) per un prodotto."""
        label = f'{tmpl.name} (id {tmpl.id})'
        lines = tmpl._ke_variant_attribute_lines().sorted('sequence')
        source = lines.filtered(lambda l: l.attribute_id == self.source_id)
        if self.target_id in lines.attribute_id:
            return 0, f'– {label}: ha già "{self.target_id.name}", da sistemare a mano'
        codes = []
        for line in lines:
            other = code if line == source else line.attribute_id._ke_code()
            if not other:
                return 0, f'– {label}: ha anche "{line.attribute_id.name}", che non è una specifica'
            codes.append(other)
        langs = sorted(self.env['res.lang'].search([]).mapped('code'), key=lambda l: (l == 'en_US', l))
        plan, shown = {}, []
        for variant in tmpl.product_variant_ids:
            ptav = variant.product_template_attribute_value_ids.filtered(lambda p: p.attribute_line_id == source)
            name = ptav.with_context(lang='it_IT').name or ptav.name or ''
            spec = parse_spec(code, [name, ptav.with_context(lang='en_US').name or ''], 'it_IT')
            if not spec:
                return 0, f'– {label}: "{name}" non è un valore di "{self.target_id.name}"'
            plan[variant] = {lang: render(spec, lang) or render_own(spec) for lang in langs}
            shown.append(f'{name} → {plan[variant].get("it_IT") or plan[variant].get("en_US")}')
        # "BLU" e "blu" (Jatsui): stesso valore, due varianti che resterebbero uguali.
        combos = {((plan[v].get('en_US') or next(iter(plan[v].values()), '')).casefold(),
                   tuple(sorted(v.product_template_attribute_value_ids.filtered(
                       lambda x: x.attribute_line_id != source).product_attribute_value_id.ids)))
                  for v in plan}
        if len(combos) < len(plan):
            return 0, f'– {label}: due varianti resterebbero uguali ({", ".join(dict.fromkeys(shown))})'
        summary = ', '.join(list(dict.fromkeys(shown))[:8])
        if self.dry_run:
            return 1, f'✓ {label}: {summary}'
        try:
            with self.env.cr.savepoint():
                for variant, values in plan.items():
                    for lang in langs:
                        if values.get(lang):
                            tmpl._ke_set_specs({key: values[lang]}, 'name', lang, variant=variant)
                tmpl.ke_apply_variant_attributes(codes)
        except UserError as exc:
            return 0, f'– {label}: {exc}'
        return 1, f'✓ {label}: {summary}'
