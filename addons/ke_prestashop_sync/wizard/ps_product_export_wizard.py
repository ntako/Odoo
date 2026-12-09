from datetime import datetime

from odoo import api, fields, models


class PsProductExportWizard(models.TransientModel):
    _name = 'ke.ps.product.export'
    _description = 'Wizard Export Prodotti verso PrestaShop'

    export_mode = fields.Selection([
        ('new_only', 'Solo prodotti non ancora su PS (+ configurabili)'),
        ('full_resync', 'Ri-sincronizza tutto il catalogo'),
        ('selected', 'Prodotti selezionati'),
    ], string='Modalità', default='new_only', required=True)

    product_ids = fields.Many2many(
        'product.template',
        string='Prodotti',
        help='Seleziona i prodotti da esportare su PrestaShop.',
    )

    only_in_stock = fields.Boolean(
        string='Solo prodotti con disponibilità libera > 0',
        default=True,
        help='Esclude dall\'export i prodotti senza disponibilità libera '
             '(giacenza meno quantità riservata) nel magazzino indicato.',
    )
    warehouse_id = fields.Many2one(
        'stock.warehouse',
        string='Magazzino di riferimento',
        default=lambda self: self._default_warehouse_id(),
        help='Le giacenze considerate per l\'opzione qui sopra sono quelle di '
             'questo magazzino.',
    )

    family_mode = fields.Selection([
        ('combinations', 'Un prodotto per famiglia, con le combinazioni'),
        ('separate', 'Un prodotto separato per ogni variante'),
    ], string='Famiglie di varianti', required=True,
        default=lambda self: self.env['ir.config_parameter'].sudo().get_param(
            'ke_prestashop_sync.family_mode') or 'combinations',
        help='Per questo export. Predefinita: quella delle Impostazioni. Cambiarla su un negozio che ha '
             'già prodotti pubblicati nell\'altra modalità crea doppioni: va fatto su un negozio vuoto '
             '(o dopo "Azzera collegamenti").')
    family_mode_changed = fields.Boolean(compute='_compute_family_mode_changed')
    preview_count = fields.Integer(
        string='Prodotti da esportare', compute='_compute_preview')
    preview_info = fields.Char(compute='_compute_preview')
    zero_price_tmpl_ids = fields.Many2many(
        'product.template', string='Non esportati: prezzo zero', compute='_compute_preview')

    @api.model
    def _default_warehouse_id(self):
        from ..services.sync_engine import SyncEngine
        return SyncEngine(self.env, None)._warehouse()

    @api.depends('family_mode')
    def _compute_family_mode_changed(self):
        current = self.env['ir.config_parameter'].sudo().get_param('ke_prestashop_sync.family_mode') or 'combinations'
        for wiz in self:
            wiz.family_mode_changed = wiz.family_mode != current

    @api.depends('export_mode', 'product_ids', 'only_in_stock', 'warehouse_id')
    def _compute_preview(self):
        from ..services.sync_engine import SyncEngine
        engine = SyncEngine(self.env, None)
        for wiz in self:
            try:
                pids = wiz.product_ids.ids if wiz.export_mode == 'selected' else None
                products, zero_price = engine.split_zero_price(engine.export_candidates(
                    product_ids=pids,
                    full_resync=wiz.export_mode == 'full_resync',
                    only_in_stock=wiz.only_in_stock,
                    warehouse_id=wiz.warehouse_id.id or None,
                ))
            except Exception:  # noqa: BLE001 - l'anteprima non deve bloccare il wizard
                wiz.preview_count = -1
                wiz.zero_price_tmpl_ids = False
                wiz.preview_info = 'Impossibile calcolare l\'anteprima (vedi log).'
                continue
            count = len(products)
            wiz.preview_count = count
            wiz.zero_price_tmpl_ids = zero_price
            scope = (
                f'disponibilità libera > 0 in "{wiz.warehouse_id.display_name}"'
                if wiz.only_in_stock and wiz.warehouse_id
                else 'tutti i magazzini'
            )
            wiz.preview_info = f'{count} prodotti verranno esportati   ·   {scope}'

    def action_run_export(self):
        product_ids = self.product_ids.ids if self.export_mode == 'selected' else None
        full_resync = self.export_mode == 'full_resync'

        label = f'Export prodotti → PS — {datetime.now().strftime("%d/%m/%Y %H:%M")}'
        log_id = self.env['ke.prestashop.sync.log'].enqueue(
            'export_products', 'export_products_to_ps', label=label, validate=True,
            product_ids=product_ids, full_resync=full_resync,
            only_in_stock=self.only_in_stock,
            warehouse_id=self.warehouse_id.id or None,
            family_mode=self.family_mode,
        )
        return {
            'type': 'ir.actions.act_window',
            'name': 'Log Export PrestaShop',
            'res_model': 'ke.prestashop.sync.log',
            'res_id': log_id,
            'view_mode': 'form',
            'target': 'current',
        }
