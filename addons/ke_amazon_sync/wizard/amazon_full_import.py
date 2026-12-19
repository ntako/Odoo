from odoo import api, fields, models
from odoo.exceptions import UserError


class AmazonFullImport(models.TransientModel):
    """Full Import a mano (2026-12-19): su quali marketplace, e se lasciare com'è quello che c'è già."""
    _name = 'ke.amazon.full.import'
    _description = 'Full Import da Amazon'

    marketplace_ids = fields.Many2many(
        'ke.amazon.marketplace', string='Marketplace', domain=[('active', '=', True)],
        default=lambda self: self.env['ke.amazon.marketplace'].search([('active', '=', True)]))
    keep_structure = fields.Boolean(
        'Non modificare i prodotti già presenti', compute='_compute_keep_structure', store=True, readonly=False,
        help='Prodotti e famiglie già in Odoo restano com\'erano: si aggiungono solo gli annunci, i testi nella '
             'lingua del marketplace, i dati che mancano e i prodotti nuovi.')

    @api.depends('marketplace_ids')
    def _compute_keep_structure(self):
        """Proposto quando si sceglie solo una parte dei marketplace attivi."""
        active = self.env['ke.amazon.marketplace'].search([('active', '=', True)])
        for wiz in self:
            wiz.keep_structure = bool(active - wiz.marketplace_ids._origin)

    def action_start(self):
        self.ensure_one()
        if not self.marketplace_ids:
            raise UserError('Scegli almeno un marketplace.')
        return self.env['ke.amazon.sync.log'].action_start_full_import(
            marketplaces=self.marketplace_ids, keep_structure=self.keep_structure)
