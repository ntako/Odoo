"""
Anteprima di "Proponi testi sito" (2026-12-22, chiesto dall'utente): prima i testi si scrivevano subito, in
tutte le lingue, senza poterli vedere. Ora la finestra mostra per prodotto, lingua e campo il testo di adesso e
quello proposto; si salvano solo le righe spuntate, con le correzioni fatte nella finestra.
"""
from collections import defaultdict

from odoo import api, fields, models

from ..models.product_website import _plain

FIELD_SELECTION = [
    ('ke_web_name', 'Titolo della pagina'),
    ('ke_web_meta_title', 'Titolo su Google'),
    ('ke_web_meta_description', 'Meta description'),
    ('ke_web_slug', 'URL'),
    ('ke_web_short_description', 'Descrizione breve'),
    ('ke_web_description', 'Descrizione'),
]
HTML_FIELDS = ('ke_web_short_description', 'ke_web_description')


class KeWebProposeLine(models.TransientModel):
    _name = 'ke.web.propose.line'
    _description = 'Testo del sito proposto'
    _order = 'sequence, id'

    wizard_id = fields.Many2one('ke.web.propose.wizard', required=True, ondelete='cascade')
    sequence = fields.Integer()
    apply = fields.Boolean('Salva', default=True)
    product_tmpl_id = fields.Many2one('product.template', 'Prodotto', required=True, readonly=True)
    lang = fields.Selection(selection='_lang_selection', string='Lingua', required=True, readonly=True)
    field_name = fields.Selection(FIELD_SELECTION, string='Campo', required=True, readonly=True)
    is_html = fields.Boolean(compute='_compute_is_html')
    current_value = fields.Text('Testo di adesso', readonly=True,
                                help='Quello che si vede oggi in questa lingua: vuoto, o il testo della lingua principale.')
    new_value = fields.Text('Testo proposto')
    new_html = fields.Html('Testo proposto (formattato)', sanitize=True)
    new_preview = fields.Char('Proposto', compute='_compute_new_preview')

    @api.model
    def _lang_selection(self):
        return self.env['res.lang'].get_installed()

    @api.depends('field_name')
    def _compute_is_html(self):
        for line in self:
            line.is_html = line.field_name in HTML_FIELDS

    @api.depends('new_value', 'new_html', 'field_name')
    def _compute_new_preview(self):
        for line in self:
            text = _plain(str(line.new_html or '')) if line.is_html else (line.new_value or '')
            line.new_preview = ' '.join(text.split())

    def _value(self):
        self.ensure_one()
        return str(self.new_html or '') if self.is_html else (self.new_value or '')


class KeWebProposeWizard(models.TransientModel):
    _name = 'ke.web.propose.wizard'
    _description = 'Proponi testi sito'

    product_count = fields.Integer('Prodotti selezionati', readonly=True)
    line_ids = fields.One2many('ke.web.propose.line', 'wizard_id', string='Testi proposti')

    @api.model
    def _line_vals(self, proposals):
        """Righe dell'anteprima da [(prodotto, lingua, {campo: testo})], nell'ordine dei campi della scheda."""
        order = [f for f, _label in FIELD_SELECTION]
        lines, seq = [], 0
        for tmpl, lang, vals in proposals:
            current = tmpl.with_context(lang=lang)
            for field in sorted(vals, key=order.index):
                seq += 1
                value = str(vals[field] or '')
                now = current[field]
                lines.append((0, 0, {
                    'sequence': seq, 'product_tmpl_id': tmpl.id, 'lang': lang, 'field_name': field,
                    'current_value': _plain(str(now or '')) if field in HTML_FIELDS else (now or ''),
                    'new_html' if field in HTML_FIELDS else 'new_value': value,
                }))
        return lines

    def action_select_all(self):
        self.line_ids.apply = True
        return self._reopen()

    def action_select_none(self):
        self.line_ids.apply = False
        return self._reopen()

    def _reopen(self):
        return {'type': 'ir.actions.act_window', 'name': 'Proponi testi sito', 'res_model': self._name,
                'res_id': self.id, 'view_mode': 'form', 'target': 'new'}

    def action_apply(self):
        """Scrive le righe spuntate, una scrittura per prodotto e lingua."""
        self.ensure_one()
        groups = defaultdict(dict)
        for line in self.line_ids.filtered('apply'):
            groups[(line.product_tmpl_id, line.lang)][line.field_name] = line._value()
        for (tmpl, lang), vals in groups.items():
            tmpl.with_context(lang=lang).write(vals)
        products = len({tmpl for tmpl, _lang in groups})
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'title': 'Testi sito', 'type': 'success', 'sticky': False,
                       'message': f'Salvati {sum(map(len, groups.values()))} testi su {products} prodotti.',
                       'next': {'type': 'ir.actions.act_window_close'}},
        }
