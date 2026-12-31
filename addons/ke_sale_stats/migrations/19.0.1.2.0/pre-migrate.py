def migrate(cr, version):
    """
    19.0.1.2.0 (2026-12-31): ke_sale_stats_line da vista SQL a tabella. La vista va tolta prima che Odoo
    crei la tabella con lo stesso nome; le righe le riscrive init() del modello (formula nuova).
    """
    cr.execute("SELECT relkind FROM pg_class WHERE relname = 'ke_sale_stats_line'")
    row = cr.fetchone()
    if row and row[0] == 'v':
        cr.execute('DROP VIEW ke_sale_stats_line')
