from odoo import api, fields, models, _
from odoo.exceptions import UserError

from ..services import kit_bom


def _short_name(name, limit=35):
    """Inizio del nome del componente, tagliato a fine parola: i nomi
    Amazon sono lunghi e allungano troppo le righe dell'anteprima."""
    name = ' '.join((name or '').split())
    if len(name) <= limit:
        return name
    cut = name[:limit].rsplit(' ', 1)[0].rstrip(' -–,|(')
    return (cut or name[:limit]) + '…'


class KeKitBomWizardLine(models.TransientModel):
    _name = 'ke.kit.bom.wizard.line'
    _description = 'Kit da controllare'
    _order = 'state, product_code'

    wizard_id = fields.Many2one('ke.kit.bom.wizard', required=True, ondelete='cascade')
    product_id = fields.Many2one('product.product', string='Kit', required=True, readonly=True)
    product_code = fields.Char(string='Codice', related='product_id.default_code')
    found = fields.Text(string='Componenti trovati', readonly=True)
    missing = fields.Char(string='Componenti mancanti', readonly=True)
    state = fields.Selection([
        ('ok', 'Pronto'),
        ('missing', 'Mancano componenti'),
        ('has_bom', 'Ha già una distinta'),
        ('not_kit', 'Codice non da kit'),
    ], string='Stato', readonly=True)
    create_bom = fields.Boolean(string='Crea')


class KeKitBomWizardComponent(models.TransientModel):
    _name = 'ke.kit.bom.wizard.component'
    _description = 'Componente mancante da creare'
    _order = 'code'

    wizard_id = fields.Many2one('ke.kit.bom.wizard', required=True, ondelete='cascade')
    code = fields.Char(string='Codice', required=True)
    name = fields.Char(string='Nome', required=True)
    kit_id = fields.Many2one('product.product', string='Dal kit', required=True)


class KeKitBomWizard(models.TransientModel):
    _name = 'ke.kit.bom.wizard'
    _description = 'Crea distinte kit dai codici'

    line_ids = fields.One2many('ke.kit.bom.wizard.line', 'wizard_id', string='Kit')
    component_ids = fields.One2many('ke.kit.bom.wizard.component', 'wizard_id', string='Componenti da creare')
    summary = fields.Char(compute='_compute_summary')

    @api.depends('line_ids.state')
    def _compute_summary(self):
        for wiz in self:
            states = wiz.line_ids.mapped('state')
            wiz.summary = _(
                '%(ok)s pronti, %(missing)s con componenti mancanti, %(bom)s con distinta già fatta',
                ok=states.count('ok'), missing=states.count('missing'), bom=states.count('has_bom'),
            )

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        ctx = self.env.context
        if ctx.get('active_model') == 'product.template' and ctx.get('active_ids'):
            products = self.env['product.template'].browse(ctx['active_ids']).product_variant_ids
        elif ctx.get('active_model') == 'product.product' and ctx.get('active_ids'):
            products = self.env['product.product'].browse(ctx['active_ids'])
        else:
            products = kit_bom.kit_candidates(self.env)
        codes_map = kit_bom.code_map(self.env) if len(products) > 20 else None
        res['line_ids'] = [(0, 0, self._line_vals(p, codes_map)) for p in products]
        return res

    def _line_vals(self, product, codes_map=None):
        codes = kit_bom.split_kit_code(product.default_code)
        if not codes:
            return {'product_id': product.id, 'state': 'not_kit'}
        found = kit_bom.find_components(self.env, codes, codes_map)
        missing = [c for c in dict.fromkeys(codes) if c not in found]
        found_text = '\n'.join(
            '%s %s' % (code, _short_name(found[code].name)) for code in dict.fromkeys(codes) if code in found
        )
        if kit_bom.has_bom(self.env, product):
            state = 'has_bom'
        else:
            state = 'missing' if missing else 'ok'
        return {
            'product_id': product.id,
            'found': found_text,
            'missing': ', '.join(missing),
            'state': state,
            'create_bom': state == 'ok',
        }

    def _reopen(self):
        return {
            'type': 'ir.actions.act_window',
            'name': _('Crea distinte kit dai codici'),
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
        }

    def action_prepare_components(self):
        """Elenco dei componenti mancanti dei kit spuntati, con un nome
        proposto da correggere prima di crearli."""
        self.ensure_one()
        lines = self.line_ids.filtered(lambda l: l.create_bom and l.state == 'missing')
        if not lines:
            raise UserError(_('Spunta almeno un kit con componenti mancanti.'))
        vals, problems, seen = [], [], set(self.component_ids.mapped('code'))
        for line in lines:
            # Ricalcolati dal codice: le colonne in sola lettura della lista
            # possono non essere salvate dalla schermata.
            missing = self._line_vals(line.product_id).get('missing') or ''
            for code in [c for c in missing.split(', ') if c]:
                if code in seen:
                    continue
                seen.add(code)
                problem = kit_bom.component_code_problem(code)
                if problem:
                    problems.append('%s (%s): %s' % (code, line.product_code, problem))
                    continue
                vals.append((0, 0, {
                    'code': code,
                    'name': kit_bom.propose_component_name(line.product_id, code),
                    'kit_id': line.product_id.id,
                }))
        if problems:
            raise UserError(_('Togli la spunta a questi kit:\n%s', '\n'.join(problems)))
        self.component_ids = vals
        return self._reopen()

    def action_create_components(self):
        """Crea i componenti dell'elenco e aggiorna l'anteprima: i kit con
        tutti i componenti passano a "Pronto"."""
        self.ensure_one()
        if not self.component_ids:
            raise UserError(_('Nessun componente da creare.'))
        Product = self.env['product.product'].with_context(active_test=False)
        for comp in self.component_ids:
            existing = Product.search([('default_code', '=ilike', comp.code)], limit=1)
            if existing:
                raise UserError(_(
                    'Esiste già un prodotto con codice %(code)s%(arch)s: toglilo dall\'elenco.',
                    code=comp.code, arch=_(' (archiviato)') if not existing.active else '',
                ))
            kit_bom.create_component(self.env, comp.code, comp.name.strip(), comp.kit_id)
        self.component_ids = [(5, 0, 0)]
        for line in self.line_ids.filtered(lambda l: l.state == 'missing'):
            line.write(self._line_vals(line.product_id))
        return self._reopen()

    def action_create(self):
        self.ensure_one()
        lines = self.line_ids.filtered(lambda l: l.create_bom and l.state == 'ok')
        if not lines:
            raise UserError(_('Nessun kit pronto selezionato.'))
        boms = self.env['mrp.bom']
        for line in lines:
            # Ricontrolla: nel frattempo può essere cambiato qualcosa.
            vals = self._line_vals(line.product_id)
            if vals['state'] != 'ok':
                raise UserError(_(
                    'Non si può creare la distinta di %(code)s: %(why)s',
                    code=line.product_id.default_code,
                    why=dict(line._fields['state'].selection)[vals['state']],
                ))
            codes = kit_bom.split_kit_code(line.product_id.default_code)
            found = kit_bom.find_components(self.env, codes)
            boms |= kit_bom.create_kit_bom(self.env, line.product_id, [found[c] for c in codes])
        return {
            'type': 'ir.actions.act_window',
            'name': _('Distinte kit create'),
            'res_model': 'mrp.bom',
            'view_mode': 'list,form',
            'domain': [('id', 'in', boms.ids)],
        }
