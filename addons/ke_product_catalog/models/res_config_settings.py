"""
Impostazioni → Inventario → Schede delle varianti (2026-12-01): scelte che cambiano solo la scheda della variante.
- Specifiche solo della variante (ke_product_catalog.variant_own_specs): la scheda mostra le specifiche della
  variante più quelle comuni, in sola lettura; spenta, l'elenco di tutto il prodotto, modificabile (come prima).
"""
from odoo import fields, models

PARAM_OWN_SPECS = 'ke_product_catalog.variant_own_specs'


def param_on(env, key):
    """Parametro booleano acceso (default acceso: "True" scritto all'installazione; spento = assente o "False")."""
    return (env['ir.config_parameter'].sudo().get_param(key) or 'False') not in ('False', '0', '')


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    ke_variant_own_specs = fields.Boolean('Specifiche solo della variante', config_parameter=PARAM_OWN_SPECS)


class ProductProduct(models.Model):
    _inherit = 'product.product'

    ke_variant_own_specs = fields.Boolean(compute='_compute_ke_variant_settings')

    def _compute_ke_variant_settings(self):
        own = param_on(self.env, PARAM_OWN_SPECS)
        for variant in self:
            variant.ke_variant_own_specs = own
