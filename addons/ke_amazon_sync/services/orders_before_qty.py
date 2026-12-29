"""
Ordini prima delle quantità (2026-12-18): una vendita abbassa subito la quantità
su Amazon, ma Odoo riserva il pezzo solo all'import dell'ordine. Inviare le
quantità nel mezzo rimetterebbe in vendita un pezzo già venduto. Quindi la sync
prezzi/quantità importa prima gli ordini; se l'import Amazon fallisce, in quel
giro le quantità non partono (i prezzi sì).
Da chiamare solo da un thread: l'import aspetta un report di Amazon, anche minuti.
"""
import logging
import time

_log = logging.getLogger(__name__)

WAIT_INTERVAL_S = 10
WAIT_MAX_MINUTES = 40  # più dell'attesa massima del report (30) dell'import ordini


def refresh(env):
    """Nuova transazione: quello che hanno scritto gli altri cursori diventa visibile."""
    env.cr.commit()
    env.invalidate_all()


def wait_until(env, finished, max_minutes=WAIT_MAX_MINUTES):
    """Aspetta che finished() sia vero, rileggendo il database. False se scade il tempo."""
    deadline = time.monotonic() + max_minutes * 60
    while True:
        refresh(env)
        if finished():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(WAIT_INTERVAL_S)


def has_fbm_quantities(env, product_ids=None):
    """C'è almeno una quantità FBM da inviare (di questi prodotti)? Altrimenti l'import ordini non serve."""
    only = [('id', 'in', product_ids)] if product_ids else []
    only_listings = [('product_id.product_tmpl_id', 'in', product_ids)] if product_ids else []
    return bool(
        env['product.template'].search_count(
            [('x_amazon_sync_qty', '=', True), ('x_amazon_fulfillment', '=', 'fbm')] + only, limit=1)
        or env['ke.amazon.listing'].sudo().search_count(
            [('sync_qty', '=', True), ('fulfillment', '=', 'fbm')] + only_listings, limit=1))


def _param(env, key):
    # Letto dal database: get_param ha una cache che in un thread può essere vecchia.
    env.cr.execute('SELECT value FROM ir_config_parameter WHERE key = %s', [f'ke_amazon_sync.{key}'])
    row = env.cr.fetchone()
    return row and row[0] or ''


def _phase(log_rec, phase):
    """Fase del log che aspetta (avanzamento, ke_sync_progress), salvata subito."""
    if log_rec:
        log_rec._progress_set(phase=phase)
        log_rec.env.cr.commit()


def import_amazon_orders(env, waiting_log=None):
    """
    Import incrementale degli ordini Amazon, fino alla fine. Se ce n'è già uno in
    corso lo aspetta, e se era incrementale vale quello. Ritorna il log, o None
    se quello in corso non finisce in tempo. waiting_log: il log che aspetta (la
    sua fase dice cosa sta facendo, nella schermata "Attività in corso").
    """
    SyncLog = env['ke.amazon.sync.log']
    refresh(env)
    if _param(env, 'orders_import_state') == 'running':
        running = SyncLog.browse(int(_param(env, 'orders_import_log_id') or 0)).exists()
        _phase(waiting_log, f'In attesa dell\'import ordini in corso (al massimo {WAIT_MAX_MINUTES} min)')
        if not wait_until(env, lambda: _param(env, 'orders_import_state') != 'running'):
            return None
        if running and running.state == 'done' and _param(env, 'orders_import_incremental'):
            return running
    _phase(waiting_log, 'Import ordini Amazon prima delle quantità')
    log_rec = SyncLog._prepare_import_orders('Import Ordini Amazon (prima delle quantità)', incremental=True)
    SyncLog._thread_import_orders(env.cr.dbname, env.uid, dict(env.context), log_rec.id)
    refresh(env)
    return log_rec


def import_orders_first(env, log_rec, product_ids=None):
    """Import degli ordini di tutti i canali. Ritorna True se le quantità FBM si possono inviare."""
    if not has_fbm_quantities(env, product_ids):
        return True
    SyncLog = env['ke.amazon.sync.log']
    SyncLog._append_log_line(log_rec, 'Prima delle quantità: import degli ordini...')
    try:
        orders_log = import_amazon_orders(env, waiting_log=log_rec)
        problem = 'un altro import ordini non è finito in tempo' if not orders_log else (
            orders_log.state != 'done' and (orders_log.error_summary or 'import ordini non riuscito'))
    except Exception as exc:
        env.cr.rollback()
        _log.error('Import ordini prima delle quantità fallito: %s', exc, exc_info=True)
        orders_log, problem = None, str(exc)
    _phase(log_rec, '')
    if problem:
        SyncLog._append_log_line(
            log_rec, f'ATTENZIONE: quantità FBM non inviate in questo giro, ordini Amazon non importati ({problem}).')
        return False
    message = f'Ordini Amazon importati (log "{orders_log.name}").'
    if orders_log.products_error:
        message += f' ATTENZIONE: {orders_log.products_error} ordini in errore, la loro merce non è riservata.'
    SyncLog._append_log_line(log_rec, message)
    # Gli altri canali non cambiano la quantità su Amazon: se falliscono si avvisa e si invia lo stesso.
    try:
        SyncLog._import_other_channel_orders(log_rec)
    except Exception as exc:
        env.cr.rollback()
        _log.error('Import ordini degli altri canali fallito: %s', exc, exc_info=True)
        SyncLog._append_log_line(log_rec, f'ATTENZIONE: ordini degli altri canali non importati ({exc}).')
    refresh(env)
    return True
