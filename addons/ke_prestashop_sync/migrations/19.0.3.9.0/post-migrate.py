"""
Import ordini (2026-12-09): "Scarica il magazzino dagli ordini dal" = giorno dell'aggiornamento, se non già
impostata. Gli ordini di prima (primo import, storico) entrano senza movimenti di magazzino: la giacenza di
oggi ne tiene già conto.
"""
from datetime import date


def migrate(cr, version):
    cr.execute("SELECT 1 FROM ir_config_parameter WHERE key = %s AND value != ''", ('ke_prestashop_sync.orders_stock_from',))
    if not cr.fetchone():
        cr.execute("""
            INSERT INTO ir_config_parameter (key, value, create_date, write_date, create_uid, write_uid)
            VALUES (%s, %s, now(), now(), 1, 1)
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
        """, ('ke_prestashop_sync.orders_stock_from', str(date.today())))
