"""
Ordini Amazon fatturati da Amazon (2026-12-11): gli ordini già importati diventano "Nulla da fatturare".
Il nuovo campo x_amazon_invoiced_by_amazon si calcola all'aggiornamento; qui si ricalcolano quantità da
fatturare e stato fattura delle righe e degli ordini interessati.
"""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Order, Line = env['sale.order'], env['sale.order.line']
    orders = Order.search([('x_amazon_order_id', '!=', False)])
    env.add_to_compute(Order._fields['x_amazon_invoiced_by_amazon'], orders)
    env.flush_all()
    lines = orders.order_line
    env.add_to_compute(Line._fields['qty_to_invoice'], lines)
    env.add_to_compute(Line._fields['invoice_status'], lines)
    env.add_to_compute(Order._fields['invoice_status'], orders)
    env.flush_all()
