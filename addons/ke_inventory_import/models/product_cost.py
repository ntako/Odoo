"""
Chi ha scritto il costo della variante (2026-11-24).

Il costo del magazzino (file "Giacenze e costi", o scritto a mano) è il costo reale, spesso più basso del
listino (es. C4 9,23 € contro 12,92 €): i listini dei fornitori lo scrivono solo dove il costo manca o era
già del listino. Ogni scrittura del costo fuori dall'import dei listini (a mano, magazzino, altro) vale
"Manuale"; l'import dei listini scrive con il contesto ke_cost_source='supplier'.

Costo medio dagli acquisti (2026-11-27): con le categorie a costo medio (o FIFO) è Odoo a ricalcolare il costo
a ogni ricevimento di un ordine d'acquisto e a ogni costo di sbarco; lo scrive sempre con il contesto
disable_auto_revaluation. Quei costi valgono "Acquisti": i listini non li cambiano. E un listino non cambia mai
il costo di un prodotto con giacenza a costo medio: sarebbe una rivalutazione del magazzino al prezzo di
listino, non a quello pagato.
"""
from odoo import api, fields, models

# Fonti separate (2026-11-29): prima "Manuale / magazzino" univa scritto a mano, file del magazzino e costi copiati dal
# Full Import Amazon. Solo "Listino fornitore" si aggiorna con i listini; le altre restano.
COST_SOURCES = [('supplier', 'Listino fornitore'), ('warehouse', 'File del magazzino'), ('manual', 'Scritto a mano'),
                ('amazon', 'Full Import Amazon'), ('purchase', 'Acquisti (costo medio)')]


class ProductProduct(models.Model):
    _inherit = 'product.product'

    ke_cost_source = fields.Selection(
        COST_SOURCES, string='Fonte del costo', copy=False,
        help='Listino fornitore: aggiornato a ogni import del listino. File del magazzino: scritto o confermato dal '
             'file "Giacenze e costi". Scritto a mano: nella scheda prodotto. Full Import Amazon: copiato da un '
             'prodotto doppione unito nella variante. Acquisti: calcolato da Odoo con i ricevimenti e i costi di '
             'sbarco (costo medio). Solo i costi da listino (o mancanti) cambiano con i listini.')

    def write(self, vals):
        if 'standard_price' in vals and 'ke_cost_source' not in vals:
            source = self.env.context.get('ke_cost_source')
            if not source and self.env.context.get('disable_auto_revaluation'):
                # Costo ricalcolato da Odoo (ricevimento, costo di sbarco): "Acquisti" solo dove cambia davvero;
                # una rettifica di inventario lo riscrive uguale e la fonte di prima resta.
                new = vals['standard_price'] or 0.0
                changed = self.filtered(lambda p: abs((p.standard_price or 0.0) - new) > 0.000001)
                if changed:
                    super(ProductProduct, changed).write(dict(vals, ke_cost_source='purchase'))
                rest = self - changed
                return super(ProductProduct, rest).write(vals) if rest else True
            vals = dict(vals, ke_cost_source=source or 'manual')
        return super().write(vals)

    def ke_cost_follows_purchases(self):
        """Costo medio (o FIFO) con giacenza: il costo lo fanno gli acquisti, un listino non lo cambia."""
        self.ensure_one()
        return self._fields.get('cost_method') is not None and self.cost_method in ('average', 'fifo') \
            and self.qty_available > 0

    def ke_supplier_may_write_cost(self):
        """
        Il listino può scrivere il costo: manca, o è già del listino. Un costo di fonte sconosciuta (scritto
        prima del 2026-11-24) resta: non si sa se era reale.
        """
        self.ensure_one()
        return not self.standard_price or self.ke_cost_source == 'supplier'


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    # Nella scheda prodotto accanto al Costo, e come filtro (2026-11-27). Prodotto con una variante: la sua fonte;
    # famiglia: il costo è per variante, si vede nella scheda della variante.
    ke_cost_source = fields.Selection(
        COST_SOURCES, string='Fonte del costo', compute='_compute_ke_cost_source',
        search='_search_ke_cost_source',
        help='Chi ha scritto il costo. Listino fornitore: l\'import di un listino, lo aggiorna il listino successivo. '
             'Manuale / magazzino: scritto a mano nella scheda o dal file del magazzino, i listini non lo cambiano. '
             'Acquisti: calcolato da Odoo con i ricevimenti e i costi di sbarco (costo medio).')

    @api.depends('product_variant_ids.ke_cost_source')
    def _compute_ke_cost_source(self):
        for tmpl in self:
            variants = tmpl.product_variant_ids
            tmpl.ke_cost_source = variants.ke_cost_source if len(variants) == 1 else False

    def _search_ke_cost_source(self, operator, value):
        return [('product_variant_ids.ke_cost_source', operator, value)]
