from odoo import api, fields, models


class ProductProduct(models.Model):
    _inherit = 'product.product'

    ps_combination_id = fields.Integer(
        string='ID Combinazione PS',
        index=True,
        copy=False,
        default=0,
        help='ID della combinazione (variante) in PrestaShop. 0 = non ancora sincronizzata.',
    )
    ps_variant_product_id = fields.Integer(
        string='ID Prodotto PS della variante',
        index=True,
        copy=False,
        default=0,
        help='Modalità "varianti come prodotti separati": il prodotto semplice PrestaShop di questa '
             'variante. 0 = non collegata.',
    )
    ps_options_dirty = fields.Boolean(
        string='Valori PS da aggiornare', copy=False,
        help='Il nome della variante (valori degli attributi) è cambiato in Odoo: il prossimo export aggiorna '
             'i valori della combinazione già creata su PrestaShop.',
    )
    ps_legacy_product_id = fields.Integer(
        string='Prodotto PS sostituito',
        copy=False,
        default=0,
        help='Prodotto PrestaShop separato che corrispondeva a questa variante prima che la famiglia '
             'fosse pubblicata con le combinazioni: disattivato dall\'export con redirect 301 alla famiglia.',
    )

    # Pulsanti della scheda PrestaShop dalla variante: product.product eredita i campi del template, non i
    # metodi. Sul sito la famiglia è un solo prodotto: agiscono sempre sul prodotto intero (2026-12-21).
    def action_ps_update_from_site(self):
        self.ensure_one()
        return self.product_tmpl_id.action_ps_update_from_site()

    def action_ps_update_on_site(self):
        self.ensure_one()
        return self.product_tmpl_id.action_ps_update_on_site()

    def write(self, vals):
        res = super().write(vals)
        if {'image_1920', 'image_variant_1920'} & set(vals):
            self.product_tmpl_id._ke_ps_images_changed()
        return res


class ProductMedia(models.Model):
    """Galleria cambiata (2026-12-22): il prodotto va riallineato sul sito."""
    _inherit = 'ke.product.media'

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records.product_tmpl_id._ke_ps_images_changed()
        return records

    def write(self, vals):
        before = self.product_tmpl_id
        res = super().write(vals)
        (before | self.product_tmpl_id)._ke_ps_images_changed()
        return res

    def unlink(self):
        templates = self.product_tmpl_id
        res = super().unlink()
        templates.exists()._ke_ps_images_changed()
        return res
