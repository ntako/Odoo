"""
IVA mancante (2026-12-23, deciso con l'utente): 2.914 prodotti in vendita creati l'08/03/2026 senza
"Imposte clienti". Le righe Amazon hanno il prezzo al netto dell'IVA di Amazon, che Odoo rimette sopra
con l'imposta del prodotto: senza, il totale dell'ordine era più basso di quello pagato (es. 16,39
invece di 19,99). Qui:
1. ai beni in vendita senza imposte di vendita si mette l'imposta predefinita della società (22%, non
   compresa nel prezzo: i prezzi mandati ad Amazon e al sito non cambiano, senza imposta valeva già il
   22% escluso);
2. le righe degli ordini Amazon senza IVA e non fatturate prendono l'imposta del prodotto, passata per
   la posizione fiscale dell'ordine (estero UE: l'aliquota del paese; extra UE: 0%), come fa Odoo.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def _add_default_taxes(env):
    total = 0
    for company in env['res.company'].search([]):
        tax = company.account_sale_tax_id
        if not tax:
            continue
        env.cr.execute("""
            INSERT INTO product_taxes_rel (prod_id, tax_id)
            SELECT t.id, %s FROM product_template t
             WHERE t.sale_ok AND t.type = 'consu'
               AND (t.company_id IS NULL OR t.company_id = %s)
               AND NOT EXISTS (
                   SELECT 1 FROM product_taxes_rel r
                     JOIN account_tax x ON x.id = r.tax_id
                    WHERE r.prod_id = t.id AND x.type_tax_use = 'sale')
        """, [tax.id, company.id])
        total += env.cr.rowcount
    env['product.template'].invalidate_model(['taxes_id'])
    return total


def _fix_amazon_lines(env):
    lines = env['sale.order.line'].search([
        ('order_id.x_amazon_order_id', '!=', False), ('display_type', '=', False),
        ('product_id', '!=', False), ('tax_ids', '=', False), ('invoice_lines', '=', False),
        ('state', '!=', 'cancel'),
    ])
    locked = lines.order_id.filtered('locked')
    locked.locked = False
    fixed = 0
    for line in lines:
        company = line.order_id.company_id
        taxes = line.product_id.taxes_id._filter_taxes_by_company(company)
        if not taxes:
            continue
        mapped = line.order_id.fiscal_position_id.map_tax(taxes)
        if mapped:
            line.tax_ids = mapped
            fixed += 1
    locked.locked = True
    return fixed, len(lines)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    products = _add_default_taxes(env)
    fixed, found = _fix_amazon_lines(env)
    _logger.info('IVA mancante: imposta predefinita su %s prodotti; righe Amazon con IVA ricalcolata: %s su %s',
                 products, fixed, found)
