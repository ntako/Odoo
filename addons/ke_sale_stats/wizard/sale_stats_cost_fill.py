from odoo import api, fields, models

from ..services import costs


class KeSaleStatsCostFill(models.TransientModel):
    """Riprende il costo attuale del prodotto sulle righe d'ordine rimaste a costo 0 (services/costs.py)."""
    _name = 'ke.sale.stats.cost.fill'
    _description = 'Riprendi costi mancanti sulle righe d\'ordine'

    lines_to_fill = fields.Integer('Righe che prendono il costo', readonly=True)
    lines_still_missing = fields.Integer('Righe che restano senza costo', readonly=True,
                                         help="Il prodotto non ha ancora un costo: mettilo sul prodotto e rilancia.")
    products_missing = fields.Integer('Prodotti ancora senza costo', readonly=True)
    done = fields.Integer('Righe aggiornate', readonly=True)
    state = fields.Selection([('check', 'Controllo'), ('done', 'Fatto')], default='check')

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        fill, rest, products = costs.cost_summary(self.env)
        res.update(lines_to_fill=fill, lines_still_missing=rest, products_missing=products)
        return res

    def action_apply(self):
        self.ensure_one()
        done = costs.fill_missing_costs(self.env)
        fill, rest, products = costs.cost_summary(self.env)
        self.write({'done': done, 'state': 'done', 'lines_to_fill': fill,
                    'lines_still_missing': rest, 'products_missing': products})
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'view_mode': 'form', 'target': 'new'}

    def action_open_products(self):
        """Prodotti delle righe ancora senza costo, per metterlo."""
        products = costs.missing_cost_lines(self.env).product_id.filtered(
            lambda p: p.standard_price <= 0)
        return {'type': 'ir.actions.act_window', 'name': 'Prodotti venduti senza costo',
                'res_model': 'product.product', 'view_mode': 'list,form',
                'domain': [('id', 'in', products.ids)]}
