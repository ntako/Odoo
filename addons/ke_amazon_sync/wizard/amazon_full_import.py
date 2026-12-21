from odoo import api, fields, models
from odoo.exceptions import UserError

MAX_SKUS = 100


class AmazonFullImport(models.TransientModel):
    """
    Full Import a mano (2026-12-19): su quali marketplace, e se lasciare com'è quello che c'è già.
    Dal 2026-12-21 anche solo i prodotti mancanti, o solo gli SKU indicati (pulsante sul prodotto).
    """
    _name = 'ke.amazon.full.import'
    _description = 'Full Import da Amazon'

    mode = fields.Selection([
        ('all', 'Tutto lo store'),
        ('missing', 'Solo i prodotti che mancano in Odoo'),
        ('skus', 'Solo questi SKU'),
    ], string='Cosa importare', required=True, default='all')
    skus = fields.Text('SKU Amazon', help='Lo SKU venditore, scritto come su Amazon (anche il "+" finale). Uno per riga.')
    marketplace_ids = fields.Many2many(
        'ke.amazon.marketplace', string='Marketplace', domain=[('active', '=', True)],
        default=lambda self: self.env['ke.amazon.marketplace'].search([('active', '=', True)]))
    keep_structure = fields.Boolean(
        'Non modificare i prodotti già presenti', default=True,
        help='Le schede già in Odoo restano com\'erano, anche nei campi vuoti: si aggiornano solo le inserzioni '
             'e i dati Amazon, e si aggiungono prodotti e varianti nuovi.')

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        model, record_id = self.env.context.get('active_model'), self.env.context.get('active_id')
        if vals.get('mode') == 'skus' and record_id and model in ('product.template', 'product.product'):
            record = self.env[model].browse(record_id)
            variants = record.product_variant_ids if model == 'product.template' else record
            vals['skus'] = '\n'.join(self._product_skus(variants))
        return vals

    @api.model
    def _product_skus(self, variants):
        """SKU Amazon delle varianti: tutte le inserzioni, o lo SKU principale se non ne hanno."""
        skus = []
        for variant in variants:
            listed = [l.sku for l in variant.x_amazon_listing_ids
                      if l.sku and not l.sku.startswith('amzn.gr.')]
            skus += listed or [variant._amazon_main_sku()]
        return list(dict.fromkeys(filter(None, skus)))

    def action_start(self):
        self.ensure_one()
        if not self.marketplace_ids:
            raise UserError('Scegli almeno un marketplace.')
        skus = []
        if self.mode == 'skus':
            skus = list(dict.fromkeys(line.strip() for line in (self.skus or '').splitlines() if line.strip()))
            if not skus:
                raise UserError('Scrivi almeno uno SKU.')
            if len(skus) > MAX_SKUS:
                raise UserError(f'Al massimo {MAX_SKUS} SKU per volta: per di più usa "Tutto lo store".')
        return self.env['ke.amazon.sync.log'].action_start_full_import(
            marketplaces=self.marketplace_ids, keep_structure=self.keep_structure,
            only_missing=self.mode == 'missing', skus=skus)
