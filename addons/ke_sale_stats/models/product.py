from odoo import models


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    def write(self, vals):
        if self.ids and {'categ_id', 'type'} & set(vals):
            # Categoria o tipo cambiati: le righe dei suoi ordini cambiano categoria (o escono/entrano).
            self.env['ke.sale.stats.queue']._ke_mark_sql(
                'SELECT sol.order_id FROM sale_order_line sol JOIN product_product pp ON pp.id = sol.product_id '
                'WHERE pp.product_tmpl_id = ANY(%s)', [self.ids])
        return super().write(vals)
