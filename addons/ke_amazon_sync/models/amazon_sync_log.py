import json
import logging
from datetime import timedelta

from odoo import api, fields, models
from odoo.tools.misc import clean_context
from odoo.addons.ke_amazon_sync.services.sp_api_client import SpApiClient
from odoo.addons.ke_amazon_sync.services.sync_engine import SyncEngine

_log = logging.getLogger('ke.amazon.sync.cron')


class AmazonSyncLog(models.Model):
    _name = 'ke.amazon.sync.log'
    _inherit = ['ke.sync.progress.mixin']
    _description = 'Amazon Sync Log'
    # Avanzamento (ke_sync_progress, 2026-12-29).
    _progress_app = 'Amazon'
    _order = 'create_date desc'
    _rec_name = 'name'

    name = fields.Char('Operazione', required=True)
    sync_type = fields.Selection([
        ('full_import', 'Import Completo'),
        ('check_new', 'Controllo Nuovi Prodotti'),
        ('price_qty', 'Sincronizzazione Prezzi/Quantità'),
        ('download_images', 'Download Immagini'),
        ('reconcile', 'Riconciliazione Store'),
        ('apply_cat_mapping', 'Aggiornamento da Catalog API'),
        ('import_orders', 'Import Ordini Amazon'),
        ('sync_fba', 'Sync Giacenze FBA'),
        ('returns', 'Import Resi Amazon'),
        ('seed_fbm_stock', 'Recupero Giacenza FBM da Amazon'),
        ('move_to_general', 'Spostamento Giacenza verso Magazzino Generale'),
        ('import_fnsku', 'Import FNSKU'),
        ('detect_marketplaces', 'Rileva Marketplace Attivi'),
        ('recover_renamed_families', 'Ripara Famiglie Rinominate su Amazon'),
        ('listing_fees', 'Commissioni Amazon'),
        ('recover_texts', 'Recupero Testi da Amazon'),
        ('import_specs', 'Specifiche Tecniche da Amazon'),
        ('reactivate_products', 'Riattivazione prodotti con inserzioni'),
        ('clean_codes', 'Pulizia codici prodotto'),
    ], string='Tipo', required=True)
    state = fields.Selection([
        ('running', 'In corso'),
        ('done', 'Completato'),
        ('error', 'Errore'),
    ], string='Stato', default='running')

    products_total = fields.Integer('Prodotti totali')
    products_created = fields.Integer('Creati')
    products_updated = fields.Integer('Aggiornati')
    products_skipped = fields.Integer('Saltati')
    products_error = fields.Integer('Errori')

    parent_log_id = fields.Many2one(
        'ke.amazon.sync.log', string='Log principale', ondelete='set null', readonly=True,
        help="Per un'operazione avviata in automatico alla fine di un'altra (es. Import "
             "FNSKU dopo l'import completo): il log di quell'operazione, che resta "
             "'In corso' finché anche questa non è terminata.",
    )

    start_date = fields.Datetime('Inizio', default=fields.Datetime.now)
    end_date = fields.Datetime('Fine')
    duration = fields.Float('Durata (s)', compute='_compute_duration', store=True)

    log_lines = fields.Text('Log dettagliato')
    error_summary = fields.Text('Sommario errori')

    @api.depends('start_date', 'end_date')
    def _compute_duration(self):
        for rec in self:
            if rec.start_date and rec.end_date:
                rec.duration = (rec.end_date - rec.start_date).total_seconds()
            else:
                rec.duration = 0.0

    def _progress_counts(self):
        """
        Elaborati = i contatori che le sync salvano già man mano (creati, aggiornati, saltati,
        errori): niente scritture in più. Totale solo se la sync lo conosce (progress_total, es.
        ordini nel report per un import di un periodo); products_total no, molte sync lo fanno
        crescere insieme agli elaborati.
        """
        self.ensure_one()
        done = self.progress_done or (self.products_created + self.products_updated
                                      + self.products_skipped + self.products_error)
        return done, self.progress_total or 0

    def action_open(self):
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_refresh(self):
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_mark_done(self, state='done', error_summary=None):
        """
        Segna il log come terminato e ripulisce lo stato/i parametri del
        processo associato (coda marketplace, cron, ecc.) — stessa pulizia
        sia per una chiusura normale (pulsante "Segna come completato",
        state='done') sia per una rilevata da _cron_watchdog_stale_syncs
        (state='error', log rimasto 'running' troppo a lungo senza
        aggiornamenti: probabile thread interrotto da un riavvio o un cron
        bloccato — vedi quel metodo).
        """
        self.ensure_one()
        params = self.env['ir.config_parameter'].sudo()
        if self.sync_type == 'import_orders':
            # Come full_import/reconcile/resi/import_fnsku: thread di
            # background, qui liberiamo solo lo stato per permettere un nuovo
            # avvio, non fermiamo un thread già in esecuzione (vedi
            # _thread_import_orders). Niente più ir.attachment da ripulire:
            # il report bulk articoli-ordine (vedi progetto-sync-ordini-report.md)
            # vive solo in memoria dentro il thread, non viene mai persistito.
            params.set_param('ke_amazon_sync.orders_import_state', 'idle')
            params.set_param('ke_amazon_sync.orders_import_marketplace_queue', '')
            params.set_param('ke_amazon_sync.orders_import_current_marketplace_id', '')
        elif self.sync_type == 'sync_fba':
            # La sync gira in un thread di background (non un cron a pagine):
            # qui possiamo solo liberare lo stato per permettere un nuovo avvio,
            # non fermare un thread già in esecuzione (terminerà da solo).
            params.set_param('ke_amazon_sync.fba_sync_state', 'idle')
            params.set_param('ke_amazon_sync.fba_sync_log_id', '')
        elif self.sync_type == 'returns':
            # Come full_import/reconcile: thread di background, qui liberiamo
            # solo lo stato per permettere un nuovo avvio, non fermiamo un
            # thread già in esecuzione (vedi _thread_returns).
            params.set_param('ke_amazon_sync.returns_state', 'idle')
            params.set_param('ke_amazon_sync.returns_log_id', '')
            params.set_param('ke_amazon_sync.returns_marketplace_queue', '')
            params.set_param('ke_amazon_sync.returns_current_marketplace_id', '')
        elif self.sync_type == 'full_import':
            # Come sync_fba/download_images: thread di background, qui
            # liberiamo solo lo stato per permettere un nuovo avvio, non
            # fermiamo un thread già in esecuzione (vedi action_stop_import).
            params.set_param('ke_amazon_sync.import_state', 'idle')
            params.set_param('ke_amazon_sync.import_marketplace_queue', '')
            params.set_param('ke_amazon_sync.import_current_marketplace_id', '')
        elif self.sync_type == 'listing_fees':
            params.set_param('ke_amazon_sync.listing_fees_state', 'idle')
        elif self.sync_type == 'download_images':
            # Come sync_fba: thread di background, qui liberiamo solo lo
            # stato per permettere un nuovo avvio, non fermiamo un thread
            # già in esecuzione (terminerà da solo, sovrascrivendo poi
            # questo stesso stato a 'idle' di nuovo alla sua fine).
            params.set_param('ke_amazon_sync.download_images_state', 'idle')
        elif self.sync_type == 'reconcile':
            # Come full_import: thread di background, qui liberiamo solo lo
            # stato per permettere un nuovo avvio, non fermiamo un thread già
            # in esecuzione (vedi _thread_reconcile).
            params.set_param('ke_amazon_sync.reconcile_state', 'idle')
            params.set_param('ke_amazon_sync.reconcile_log_id', '')
            params.set_param('ke_amazon_sync.reconcile_marketplace_queue', '')
            params.set_param('ke_amazon_sync.reconcile_current_marketplace_id', '')
        elif self.sync_type == 'import_fnsku':
            # Come full_import/reconcile/resi: thread di background, qui
            # liberiamo solo lo stato per permettere un nuovo avvio, non
            # fermiamo un thread già in esecuzione (vedi _thread_fnsku_import).
            params.set_param('ke_amazon_sync.fnsku_import_state', 'idle')
            params.set_param('ke_amazon_sync.fnsku_import_log_id', '')
            params.set_param('ke_amazon_sync.fnsku_import_marketplace_queue', '')
            params.set_param('ke_amazon_sync.fnsku_import_current_marketplace_id', '')
            # Chiude anche l'import completo che l'ha avviato, altrimenti
            # resterebbe 'In corso' per sempre (vedi _close_parent_log).
            self._close_parent_log(
                self, error=error_summary if state == 'error' else None,
                note='Import FNSKU chiuso manualmente o dal controllo di igiene.',
            )
        elif self.sync_type in ('import_specs', 'recover_texts', 'reactivate_products', 'clean_codes'):
            # Giri "un marketplace alla volta" (_thread_per_marketplace,
            # 2026-11-17): mancavano qui (2026-11-19, produzione) — il log si
            # chiudeva ma <tipo>_state restava 'running' e il giro dopo veniva
            # rifiutato ("un giro è già in corso"), anche col thread morto per
            # un riavvio. Si chiudono anche gli altri log dello stesso giro
            # (principale e dettagli per marketplace) ancora "in corso".
            if self.sync_type not in ('reactivate_products', 'clean_codes'):
                params.set_param(f'ke_amazon_sync.{self.sync_type}_state', 'idle')
            main = self.parent_log_id or self
            others = self.search([('state', '=', 'running'), ('id', '!=', self.id), '|',
                                  ('id', '=', main.id), ('parent_log_id', '=', main.id)])
            others.write({'state': state, 'end_date': fields.Datetime.now(),
                          'error_summary': error_summary or 'Chiuso insieme al giro.'})
        elif self.sync_type == 'apply_cat_mapping':
            # Cron a chunk (non un thread): qui bisogna anche disattivare il
            # cron esplicitamente, non solo liberare lo stato — a differenza
            # dei thread di background sopra, che si fermano da soli, il cron
            # continuerebbe a girare al prossimo tick e a rimettere
            # cat_map_state='running' via _cron_apply_category_mapping se
            # non lo disattiviamo qui. Branch mancante fino ad oggi: un click
            # su "Ferma e segna terminato" su questo tipo di log segnava il
            # record 'done' ma lasciava cat_map_state incastrato su 'running'
            # — stesso sintomo del bug del giro prematuramente 'done' più sopra.
            params.set_param('ke_amazon_sync.cat_map_state', 'idle')
            params.set_param('ke_amazon_sync.cat_map_offset', '')
            params.set_param('ke_amazon_sync.cat_map_max_id', '')
            params.set_param('ke_amazon_sync.cat_map_log_id', '')
            self._disable_cat_map_cron()
        vals = {'state': state, 'end_date': fields.Datetime.now()}
        if error_summary:
            vals['error_summary'] = error_summary
        self.write(vals)

    # Soglia oltre la quale un log 'running' senza nessun aggiornamento è
    # quasi certamente interrotto (thread ucciso da un riavvio, cron rimasto
    # bloccato, ecc.) e non una sync semplicemente lenta — scelta prudente,
    # non un limite stretto: anche il full import più lento visto finora
    # (report-based, più marketplace in sequenza) resta ben sotto le 3 ore.
    _STALE_RUNNING_HOURS = 3

    @api.model
    def _cron_watchdog_stale_syncs(self):
        """
        Cron di igiene (indipendente da tutte le altre sync, non chiama mai
        Amazon): cerca log rimasti 'running' senza nessun aggiornamento da
        più di _STALE_RUNNING_HOURS ore e li chiude in errore, ripulendo
        anche lo stato/i parametri associati (stessa logica di
        action_mark_done, per non lasciare un cron disattivato o una coda
        marketplace a metà che blocca il prossimo avvio).
        Trovato il problema reale in una sessione di sviluppo: un log
        rimasto 'running' per una settimana intera senza che nulla lo
        segnalasse, scoperto solo controllando a mano.
        """
        threshold = fields.Datetime.now() - timedelta(hours=self._STALE_RUNNING_HOURS)
        stale_logs = self.search([
            ('state', '=', 'running'),
            ('write_date', '<', threshold),
        ])
        for log in stale_logs:
            age = fields.Datetime.now() - log.write_date
            msg = (
                f'Nessun aggiornamento da {age.total_seconds() / 3600:.1f} ore — '
                f'probabile interruzione (riavvio server, thread bloccato, o simile). '
                f'Segnato come errore automaticamente dal controllo di igiene.'
            )
            _log.warning('Watchdog: log #%d (%s, %s) rimasto "running" da troppo tempo: %s',
                          log.id, log.name, log.sync_type, msg)
            log.action_mark_done(state='error', error_summary=msg)
            self.env.cr.commit()

    def action_export_csv(self):
        self.ensure_one()
        if self.sync_type == 'full_import':
            return self._export_csv_full_import()
        return self._export_csv_reconcile()

    def _export_csv_reconcile(self):
        import base64
        import csv
        import io
        import re

        self.ensure_one()

        # Pattern delle righe del log di riconciliazione
        pat_ok          = re.compile(r'^\[OK\]\s+(.+?)\s+SKU=(\S+)\s+stato=(\S+)\s+prezzo=([\d.]+)€')
        pat_solo_odoo   = re.compile(r'^\[SOLO ODOO\]\s+(.+?)\s+SKU=(\S+)(?:\s+ASIN=(\S+))?')
        pat_solo_amazon = re.compile(r'^\[SOLO AMAZON\]\s+SKU=(\S+)\s+ASIN=(\S+)\s+"(.*)"$')
        pat_sku_upd_asin = re.compile(r'^\[SKU AGGIORNATO\]\s+(.+?)\s+ASIN=(\S+)\s+(\S+)\s+→\s+(\S+)')
        pat_sku_upd_plus = re.compile(
            r'^\[SKU AGGIORNATO\]\s+(.+?)\s+SKU=(\S+)\s+→\s+(\S+)'
            r'(?:\s+stato=(\S+))?(?:\s+prezzo=([\d.]+)€)?$'
        )
        pat_errore      = re.compile(r'^\[ERRORE\]\s+(?:variante\s+)?SKU=(\S+):\s+(.+)$')

        rows = []
        for line in (self.log_lines or '').splitlines():
            line = line.strip()
            if not line or line.startswith('Store Amazon:') or line.startswith('Download') or line.startswith('Riepilogo'):
                continue

            if line.startswith('[OK]'):
                m = pat_ok.match(line)
                if m:
                    rows.append({
                        'tipo': 'OK',
                        'nome': m.group(1),
                        'sku': m.group(2),
                        'asin': '',
                        'stato_amazon': m.group(3),
                        'prezzo_amazon': m.group(4),
                        'note': '',
                    })
            elif line.startswith('[SOLO ODOO]'):
                m = pat_solo_odoo.match(line)
                if m:
                    rows.append({
                        'tipo': 'SOLO_ODOO',
                        'nome': m.group(1),
                        'sku': m.group(2),
                        'asin': m.group(3) or '',
                        'stato_amazon': '',
                        'prezzo_amazon': '',
                        'note': 'Presente in Odoo ma non trovato su Amazon',
                    })
            elif line.startswith('[SOLO AMAZON]'):
                m = pat_solo_amazon.match(line)
                if m:
                    rows.append({
                        'tipo': 'SOLO_AMAZON',
                        'nome': m.group(3),
                        'sku': m.group(1),
                        'asin': m.group(2),
                        'stato_amazon': '',
                        'prezzo_amazon': '',
                        'note': 'Presente su Amazon ma non importato in Odoo',
                    })
            elif line.startswith('[SKU AGGIORNATO]'):
                if 'ASIN=' in line:
                    m = pat_sku_upd_asin.match(line)
                    if m:
                        rows.append({
                            'tipo': 'SKU_AGGIORNATO',
                            'nome': m.group(1),
                            'sku': m.group(4),
                            'asin': m.group(2),
                            'stato_amazon': '',
                            'prezzo_amazon': '',
                            'note': f'SKU aggiornato da {m.group(3)} (rifornimento)',
                        })
                else:
                    m = pat_sku_upd_plus.match(line)
                    if m:
                        rows.append({
                            'tipo': 'SKU_AGGIORNATO',
                            'nome': m.group(1),
                            'sku': m.group(3),
                            'asin': '',
                            'stato_amazon': m.group(4) or '',
                            'prezzo_amazon': m.group(5) or '',
                            'note': f'SKU aggiornato da {m.group(2)} (rifornimento)',
                        })
            elif line.startswith('[ERRORE]'):
                m = pat_errore.match(line)
                if m:
                    rows.append({
                        'tipo': 'ERRORE',
                        'nome': '',
                        'sku': m.group(1),
                        'asin': '',
                        'stato_amazon': '',
                        'prezzo_amazon': '',
                        'note': m.group(2),
                    })

        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=['tipo', 'nome', 'sku', 'asin', 'stato_amazon', 'prezzo_amazon', 'note'],
                                delimiter=';')
        writer.writeheader()
        writer.writerows(rows)

        filename = f'riconciliazione_amazon_{self.id}.csv'
        attachment = self.env['ir.attachment'].create({
            'name': filename,
            'type': 'binary',
            'datas': base64.b64encode(('﻿' + buf.getvalue()).encode('utf-8')).decode(),
            'res_model': self._name,
            'res_id': self.id,
        })
        return {
            'type': 'ir.actions.act_url',
            'url': f'/web/content/{attachment.id}/{filename}?download=true',
            'target': 'self',
        }

    def _export_csv_full_import(self):
        import base64
        import csv
        import io
        import re

        self.ensure_one()

        # Pattern delle righe del log di import (full_import / full_import_chunk / full_import_report_rows)
        pat_creato           = re.compile(r'^CREATO:\s+(\S+)\s+/\s+(\S+)\s+—\s+(.*)$')
        pat_creato_variante  = re.compile(r'^CREATO variante:\s+(\S+)\s+/\s+(\S+)\s+\[(.*?)\]\s+→\s+(.*)$')
        pat_aggiornato       = re.compile(r'^AGGIORNATO:\s+(\S+)\s+/\s+(\S+)\s+—\s+(.*)$')
        pat_aggiornato_var   = re.compile(r'^AGGIORNATO variante:\s+(\S+)\s+/\s+(\S+)\s+→\s+(.*)$')
        pat_saltato_sost     = re.compile(r'^SALTATO \(sostituito da (\S+)\):\s+(\S+)$')
        pat_saltato_esiste   = re.compile(r'^SALTATO \((?:già esiste|variante già esiste)\):\s+(\S+)$')
        pat_saltato_parent   = re.compile(r'^SALTATO \(parent listing\):\s+(\S+)\s+/\s+(\S+)$')
        pat_saltato_dim      = re.compile(r'^SALTATO\s+(\S+)\s+/\s+(\S+):\s+(.*)$')
        pat_errore_var_crea  = re.compile(r'^ERRORE creazione variante:\s+(\S+)\s+/\s+(\S+)$')
        pat_errore_variante  = re.compile(r'^ERRORE variante\s+(\S+):\s+(.*)$')
        pat_errore           = re.compile(r'^ERRORE\s+(\S+):\s+(.*)$')

        rows = []
        unmatched = 0
        for raw_line in (self.log_lines or '').splitlines():
            line = raw_line.strip()
            if not line or line.startswith('Report ') or line.startswith('Store Amazon'):
                continue

            m = pat_creato_variante.match(line)
            if m:
                rows.append({'tipo': 'CREATO_VARIANTE', 'sku': m.group(1), 'asin': m.group(2),
                             'nome': m.group(4), 'note': m.group(3)})
                continue
            m = pat_creato.match(line)
            if m:
                rows.append({'tipo': 'CREATO', 'sku': m.group(1), 'asin': m.group(2),
                             'nome': m.group(3), 'note': ''})
                continue
            m = pat_aggiornato_var.match(line)
            if m:
                rows.append({'tipo': 'AGGIORNATO_VARIANTE', 'sku': m.group(1), 'asin': m.group(2),
                             'nome': m.group(3), 'note': ''})
                continue
            m = pat_aggiornato.match(line)
            if m:
                rows.append({'tipo': 'AGGIORNATO', 'sku': m.group(1), 'asin': m.group(2),
                             'nome': m.group(3), 'note': ''})
                continue
            m = pat_saltato_sost.match(line)
            if m:
                rows.append({'tipo': 'SALTATO', 'sku': m.group(2), 'asin': '', 'nome': '',
                             'note': f'sostituito da {m.group(1)}'})
                continue
            m = pat_saltato_esiste.match(line)
            if m:
                rows.append({'tipo': 'SALTATO', 'sku': m.group(1), 'asin': '', 'nome': '',
                             'note': 'già esistente in Odoo'})
                continue
            m = pat_saltato_parent.match(line)
            if m:
                rows.append({'tipo': 'SALTATO', 'sku': m.group(1), 'asin': m.group(2), 'nome': '',
                             'note': 'parent listing'})
                continue
            m = pat_saltato_dim.match(line)
            if m:
                rows.append({'tipo': 'SALTATO', 'sku': m.group(1), 'asin': m.group(2), 'nome': '',
                             'note': m.group(3)})
                continue
            m = pat_errore_var_crea.match(line)
            if m:
                rows.append({'tipo': 'ERRORE', 'sku': m.group(1), 'asin': m.group(2), 'nome': '',
                             'note': 'errore creazione variante'})
                continue
            m = pat_errore_variante.match(line)
            if m:
                rows.append({'tipo': 'ERRORE', 'sku': m.group(1), 'asin': '', 'nome': '',
                             'note': m.group(2)})
                continue
            m = pat_errore.match(line)
            if m:
                rows.append({'tipo': 'ERRORE', 'sku': m.group(1), 'asin': '', 'nome': '',
                             'note': m.group(2)})
                continue

            # Riga non riconosciuta dal parser: esportata comunque per non perdere informazioni
            unmatched += 1
            rows.append({'tipo': 'ALTRO', 'sku': '', 'asin': '', 'nome': '', 'note': line})

        if unmatched:
            _log.info('Export CSV import log %d: %d righe non riconosciute dal parser (tipo=ALTRO)',
                       self.id, unmatched)

        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=['tipo', 'sku', 'asin', 'nome', 'note'], delimiter=';')
        writer.writeheader()
        writer.writerows(rows)

        filename = f'import_amazon_{self.id}.csv'
        attachment = self.env['ir.attachment'].create({
            'name': filename,
            'type': 'binary',
            'datas': base64.b64encode(('﻿' + buf.getvalue()).encode('utf-8')).decode(),
            'res_model': self._name,
            'res_id': self.id,
        })
        return {
            'type': 'ir.actions.act_url',
            'url': f'/web/content/{attachment.id}/{filename}?download=true',
            'target': 'self',
        }

    def action_stop_import(self):
        """
        Come sync_fba/download_images: l'import gira in un thread di
        background, qui possiamo solo liberare lo stato per permettere un
        nuovo avvio, non fermare un thread già in esecuzione — il thread
        controlla import_state ad ogni cambio di marketplace e si ferma da
        solo appena può (vedi _thread_full_import), ma non a metà di un
        report/chunk già in corso.
        """
        self.ensure_one()
        params = self.env['ir.config_parameter'].sudo()
        params.set_param('ke_amazon_sync.import_state', 'idle')
        self.write({'state': 'done', 'end_date': fields.Datetime.now()})

    # Sync che scrivono sulle stesse inserzioni e giacenze: una alla volta
    # (2026-11-26: Full Import con errori "could not serialize access due to
    # concurrent update" per operazioni in parallelo). L'Import FNSKU incatenato
    # al Full Import parte mentre import_state è ancora 'running': per questo
    # il suo avvio non controlla gli altri, ma gli altri controllano lui.
    EXCLUSIVE_SYNCS = (
        ('import_state', 'Full Import'),
        ('reconcile_state', 'Riconciliazione store'),
        ('fba_sync_state', 'Sync giacenze FBA'),
        ('fnsku_import_state', 'Import FNSKU'),
    )

    def _other_running_sync(self, own_state):
        """Nome della sync esclusiva in corso diversa da own_state, altrimenti None."""
        params = self.env['ir.config_parameter'].sudo()
        for key, label in self.EXCLUSIVE_SYNCS:
            if key != own_state and params.get_param(f'ke_amazon_sync.{key}') == 'running':
                return label
        return None

    def _busy_message(self, what, other):
        return (f'{what}: c\'è già "{other}" in corso. Aspetta che finisca (log sincronizzazioni): '
                f'due sync sulle stesse inserzioni insieme danno errori di aggiornamento concorrente.')

    def action_start_full_import(self, marketplaces=None, keep_structure=False, only_missing=False, skus=None):
        """
        Avvia il Full Import sui marketplace indicati (tutti gli attivi se non indicati).
        keep_structure: i prodotti e le famiglie già in Odoo restano com'erano, si aggiungono annunci
        e prodotti nuovi (vedi SyncEngine._is_protected e _keep_structure_listing).
        only_missing (2026-12-21): solo gli SKU del report senza un annuncio in Odoo, sempre con keep_structure.
        skus (2026-12-21): solo questi SKU, letti uno per uno senza chiedere il report.
        """
        from odoo.exceptions import UserError
        from odoo.addons.ke_amazon_sync.services.sp_api_client import SpApiClient
        from odoo.addons.ke_amazon_sync.services.sync_engine import last_product_ids

        client = SpApiClient(self.env)
        try:
            client.validate_credentials()
        except ValueError as exc:
            raise UserError(str(exc)) from exc

        keep_structure = keep_structure or only_missing
        skus = list(skus or [])
        params = self.env['ir.config_parameter'].sudo()
        if params.get_param('ke_amazon_sync.import_state') == 'running':
            raise UserError('Un import è già in corso. Controlla il log sincronizzazioni.')
        other = self._other_running_sync('import_state')
        if other:
            raise UserError(self._busy_message('Full Import non avviato', other))

        if marketplaces is None:
            marketplaces = self.env['ke.amazon.marketplace'].search([('active', '=', True)])
        marketplaces = marketplaces.filtered('active')
        if not marketplaces:
            raise UserError(
                'Nessun marketplace attivo. Usa "Rileva marketplace attivi" '
                '(Impostazioni → Amazon) per attivarli automaticamente, oppure '
                'attivali a mano da Amazon → Configurazione → Marketplace.'
            )

        # Il limite (per le prove) legge i primi N annunci dello store: non vale per un import parziale.
        partial = only_missing or bool(skus)
        max_products = 0 if partial else int(params.get_param('ke_amazon_sync.max_products', '0') or 0)
        if skus:
            label = f'Import {skus[0]}' if len(skus) == 1 else f'Import {len(skus)} SKU'
        elif only_missing:
            label = 'Import prodotti mancanti'
        else:
            label = 'Import completo' + (f' (limite {max_products})' if max_products else '')
        log_rec = self.create({
            'name': f'{label} — {fields.Datetime.now().strftime("%d/%m/%Y %H:%M")}',
            'sync_type': 'full_import',
            'state': 'running',
            'start_date': fields.Datetime.now(),
            'log_lines': f'Import su {len(marketplaces)} marketplace: {", ".join(marketplaces.mapped("code"))}.'
                         + (' Prodotti e famiglie già presenti non modificati: solo annunci e prodotti nuovi.'
                            if keep_structure else ''),
        })
        update_existing = bool(skus) or params.get_param(
            'ke_amazon_sync.import_update_existing_default', 'True') != 'False'
        protect_template_id, protect_variant_id = last_product_ids(self.env)

        params.set_param('ke_amazon_sync.import_state', 'running')
        params.set_param('ke_amazon_sync.import_log_id', str(log_rec.id))
        params.set_param('ke_amazon_sync.import_update_existing', str(update_existing))
        params.set_param('ke_amazon_sync.import_max_products', str(max_products))
        params.set_param('ke_amazon_sync.import_keep_structure', str(bool(keep_structure)))
        params.set_param('ke_amazon_sync.import_only_missing', str(bool(only_missing)))
        params.set_param('ke_amazon_sync.import_skus', json.dumps(skus))
        params.set_param('ke_amazon_sync.import_protect_template_id', str(protect_template_id))
        params.set_param('ke_amazon_sync.import_protect_variant_id', str(protect_variant_id))
        params.set_param('ke_amazon_sync.import_marketplace_queue',
                          ','.join(str(i) for i in marketplaces.ids))
        params.set_param('ke_amazon_sync.import_current_marketplace_id', '')
        self.env.cr.commit()

        self._start_thread('_thread_full_import', log_rec.id)

        return {
            'type': 'ir.actions.act_window',
            'name': 'Log Import Amazon',
            'res_model': 'ke.amazon.sync.log',
            'res_id': log_rec.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def _start_thread(self, method_name, log_id):
        """
        Avvia 'method_name' (uno dei metodi _thread_* di questo modello) in un
        thread daemon separato, stesso pattern già usato altrove nel modulo
        (vedi res_config_settings.py). NB: un thread daemon viene interrotto
        di colpo se il processo Odoo termina (riavvio/crash) — non esegue il
        proprio blocco finally, quindi il log resta 'running' finché il
        watchdog (_cron_watchdog_stale_syncs) non lo intercetta.
        """
        import threading
        db = self.env.cr.dbname
        uid = self.env.uid
        ctx = dict(self.env.context)
        t = threading.Thread(
            target=getattr(self, method_name),
            args=(db, uid, ctx, log_id),
            daemon=True,
        )
        t.start()

    def _append_log_line(self, log_rec, msg):
        """
        Aggiunge una riga a log_lines e fa commit, ritentando se Postgres
        segnala un conflitto di scrittura concorrente sulla stessa riga —
        successo davvero durante lo sviluppo: il form del log si auto-
        ricarica ogni 10s mentre lo stato è 'running' (vedi
        amazon_sync_log_form.js), e un thread che scrive molto più spesso
        del vecchio tick di cron da 2 minuti allarga la finestra di
        collisione con quella lettura concorrente. Ricalcola log_lines da
        capo ad ogni tentativo, non solo il commit: dopo un rollback il
        valore va rinfrescato dal DB (flush=False: non ritentare a scrivere
        il valore fallito, solo scartare la cache locale).
        """
        import time
        from psycopg2 import errors as pg_errors
        env = log_rec.env
        for attempt in range(3):
            try:
                log_rec.write({'log_lines': (log_rec.log_lines or '') + '\n' + msg})
                env.cr.commit()
                _log.info(msg)
                return
            except pg_errors.SerializationFailure:
                env.cr.rollback()
                log_rec.invalidate_recordset(['log_lines'], flush=False)
                if attempt == 2:
                    raise
                time.sleep(0.3 * (attempt + 1))

    # Tempo tra un poll e l'altro dello stato di un report Amazon durante
    # l'attesa: get_report permette 2 richieste/secondo (burst 15) —
    # verificato prima di scegliere questo numero, non indovinato — quindi
    # molto più stretto dei 2 minuti del vecchio tick di cron, senza alcun
    # rischio di throttling anche con più sync di questo tipo attive insieme.
    _REPORT_POLL_INTERVAL_S = 20
    # Tetto di sicurezza: oltre questa attesa un report non ancora pronto è
    # anomalo — meglio segnalarlo come errore (il watchdog lo intercetterebbe
    # comunque, ma prima è meglio) che restare in poll indefinitamente.
    _REPORT_POLL_MAX_MINUTES = 30
    # Righe elaborate tra un commit e l'altro durante l'elaborazione del
    # report: non serve a rispettare un rate limit (full_import_report_rows
    # non chiama mai Amazon, verificato nel codice), solo a non perdere tutto
    # il lavoro fatto se il thread venisse interrotto a metà (vedi
    # _start_thread). Era 2000: per tutto il blocco (~45 minuti al ritmo
    # misurato il 2026-11-03) il lavoro restava in una transazione non
    # salvata — invisibile da fuori, e perso per intero quando l'import è
    # caduto per un deadlock. 500: avanzamento visibile ogni pochi minuti, e
    # il costo fisso per blocco (mappe di abbinamento, ~4 s) resta piccolo.
    _ROW_COMMIT_BATCH = 500

    @api.model
    def _thread_full_import(self, db, uid, ctx, log_id):
        """
        Sostituisce la vecchia state machine a cron-a-tick (_cron_full_import_chunk,
        rimossa): un unico thread continuo che scorre tutti i marketplace in
        coda, per ciascuno crea il report, aspetta che sia pronto con poll
        stretti (non più il tick da 2 minuti), lo scarica e elabora tutte le
        righe senza aspettare nulla tra un chunk e l'altro — vedi
        progetto-sync-thread-invece-di-cron.md per il ragionamento completo.
        Controlla ad ogni marketplace se il log è stato fermato dall'esterno
        (action_stop_import/action_mark_done impostano import_state≠'running')
        prima di proseguire — non può interrompere un report/chunk già in
        corso, ma può fermarsi tra un marketplace e il successivo.
        """
        from odoo import api as odoo_api
        from odoo.modules.registry import Registry as odoo_registry
        from odoo.addons.ke_amazon_sync.services.sp_api_client import SpApiClient
        from odoo.addons.ke_amazon_sync.services.sync_engine import SyncEngine
        import time

        with odoo_registry(db).cursor() as cr:
            env = odoo_api.Environment(cr, uid, ctx)
            SyncLog = env['ke.amazon.sync.log']
            log_rec = SyncLog.browse(log_id)
            params = env['ir.config_parameter'].sudo()
            try:
                update_existing = params.get_param('ke_amazon_sync.import_update_existing', 'True') == 'True'
                max_products = int(params.get_param('ke_amazon_sync.import_max_products', '0') or 0)
                keep_structure = params.get_param('ke_amazon_sync.import_keep_structure', 'False') == 'True'
                scope = SyncLog._import_scope()
                only_missing, skus = scope['only_missing'], scope['skus']

                while True:
                    if params.get_param('ke_amazon_sync.import_state') != 'running':
                        _log.info('Thread full_import: fermato dall\'esterno, esco senza completare.')
                        return

                    marketplace = SyncLog._full_import_pop_marketplace(params)
                    if not marketplace:
                        break
                    env.cr.commit()

                    client = SpApiClient(env, marketplace_id=marketplace.marketplace_id)
                    engine = SyncEngine(env, client)
                    engine.keep_structure = keep_structure
                    # Limite dell'avvio, uguale per ogni marketplace: le famiglie create dal primo si completano.
                    engine.protect_template_id = scope['template_id']
                    engine.protect_variant_id = scope['variant_id']

                    if skus:
                        SyncLog._import_single_skus(log_rec, engine, marketplace, skus)
                    elif max_products and max_products <= 1000:
                        # Fase 0: catalogo piccolo (solo per test), paginazione
                        # classica — nessuna attesa artificiale tra una pagina
                        # e l'altra, a differenza del vecchio tick di cron.
                        page_token = None
                        while not (max_products and log_rec.products_total >= max_products):
                            next_token = engine.full_import_chunk(
                                log_rec, page_token=page_token, update_existing=update_existing,
                            )
                            env.cr.commit()
                            if not next_token:
                                break
                            page_token = next_token
                    else:
                        # Fasi 1-3: import completo via Reports API (nessun limite).
                        # Vista "Report Amazon" (ke.amazon.report, vedi TASK.md):
                        # se l'utente ha selezionato esplicitamente un report
                        # già scaricato per questo marketplace, lo si riusa
                        # invece di richiederne uno nuovo ad Amazon — utile sia
                        # per velocità (nessuna attesa di poll) sia per
                        # rielaborare deliberatamente un report vecchio (es.
                        # per verificare un'anomalia già nota). Il flag si
                        # disattiva da solo una volta usato, per non rischiare
                        # di riprocessare per sbaglio lo stesso report in un
                        # giro futuro senza che l'utente l'abbia scelto di nuovo.
                        AmazonReport = env['ke.amazon.report']
                        # L'import dei soli mancanti parte da solo: sempre un report fresco.
                        selected_report = AmazonReport if only_missing else AmazonReport.search([
                            ('marketplace_id', '=', marketplace.id),
                            ('selected_for_import', '=', True),
                            ('state', '=', 'downloaded'),
                        ], limit=1, order='request_date desc')

                        if selected_report:
                            rows = selected_report.get_rows()
                            msg = (
                                f'[{marketplace.code}] Uso il report già scaricato del '
                                f'{selected_report.request_date} ({len(rows)} righe) invece di '
                                f'richiederne uno nuovo.'
                            )
                            SyncLog._append_log_line(log_rec, msg)
                            selected_report.write({'selected_for_import': False})
                            env.cr.commit()
                        else:
                            report_id = client.request_listings_report()
                            msg = f'[{marketplace.code}] Report Amazon richiesto (ID: {report_id}). In attesa...'
                            SyncLog._append_log_line(log_rec, msg)

                            document_id = None
                            deadline = time.monotonic() + SyncLog._REPORT_POLL_MAX_MINUTES * 60
                            while time.monotonic() < deadline:
                                time.sleep(SyncLog._REPORT_POLL_INTERVAL_S)
                                document_id = client.check_report_ready(report_id)
                                if document_id:
                                    break
                            if not document_id:
                                raise RuntimeError(
                                    f'Report {report_id} ({marketplace.code}) non pronto dopo '
                                    f'{SyncLog._REPORT_POLL_MAX_MINUTES} minuti di attesa.'
                                )

                            content = client.download_report_raw(document_id)
                            rows = client.parse_report_text(content)
                            msg = f'[{marketplace.code}] Report scaricato: {len(rows)} prodotti totali. Elaborazione...'
                            SyncLog._append_log_line(log_rec, msg)

                            # L'import dei soli mancanti gira ogni giorno: niente allegati da conservare.
                            if not only_missing:
                                SyncLog._track_report(log_rec, marketplace, report_id, document_id, content, len(rows))

                        report_rows = rows
                        if only_missing:
                            rows = engine.missing_report_rows(report_rows)
                            SyncLog._append_log_line(
                                log_rec, f'[{marketplace.code}] SKU senza inserzione in Odoo: {len(rows)}.')

                        row_offset = 0
                        while row_offset is not None:
                            row_offset = engine.full_import_report_rows(
                                log_rec, rows, row_offset, SyncLog._ROW_COMMIT_BATCH, update_existing,
                                report_rows=report_rows,
                            )
                            env.cr.commit()
                            # Cache dell'ambiente svuotata a ogni blocco: con
                            # migliaia di prodotti creati nello stesso thread
                            # continuava a crescere.
                            env.invalidate_all()

                    # Conteggi delle righe di routine dei blocchi: una riga sola
                    # per marketplace (vedi sync_engine._thin_import_lines).
                    from odoo.addons.ke_amazon_sync.services.sync_engine import collapse_routine_lines
                    log_rec.write({'log_lines': collapse_routine_lines(log_rec.log_lines, marketplace.code)})
                    msg = f'Import completato per {marketplace.name} ({marketplace.code}).'
                    SyncLog._append_log_line(log_rec, msg)
                    params.set_param('ke_amazon_sync.import_current_marketplace_id', '')
                    env.cr.commit()

                if skus:
                    # Pochi prodotti: niente giri su tutto il catalogo, solo il nome delle famiglie nuove.
                    SyncEngine(env, None).recompute_family_names(SyncLog._new_families(scope['template_id']))
                    SyncLog._finish_full_import(log_rec)
                    return

                # Rilevamento (non risoluzione) SKU duplicati su tutto il
                # catalogo, a coda marketplace esaurita — vedi
                # SyncEngine.detect_duplicate_skus. Sola lettura, non deve
                # mai far fallire la chiusura dell'import se qualcosa va
                # storto nella query stessa.
                try:
                    dup_engine = SyncEngine(env, None)
                    n_dup = dup_engine.detect_duplicate_skus(log_rec)
                    if n_dup:
                        _log.warning('Full import: %d SKU duplicati rilevati, vedi log sincronizzazione.', n_dup)
                    dup_engine.report_similar_skus_on_different_products(log_rec)
                except Exception as exc:
                    _log.warning('Rilevamento SKU duplicati fallito (non bloccante): %s', exc)

                # Prodotti già presenti da non modificare: marche e categorie solo ai prodotti nuovi.
                created_after = log_rec.start_date if keep_structure else None

                # Nomi delle famiglie in ogni lingua dai titoli delle varianti
                # appena importati (vedi SyncEngine.recompute_family_names).
                # Non bloccante, come il controllo duplicati sopra.
                try:
                    with env.cr.savepoint():
                        # Prodotti già presenti da non modificare: solo le famiglie create da questo import.
                        n_names = SyncEngine(env, None).recompute_family_names(
                            SyncLog._new_families(scope['template_id']) if keep_structure else None)
                    SyncLog._append_log_line(log_rec, f'Nomi famiglie ricalcolati: {n_names} (famiglia × lingua).')
                    env.cr.commit()
                except Exception as exc:
                    _log.warning('Ricalcolo nomi famiglie fallito (non bloccante): %s', exc)

                try:
                    with env.cr.savepoint():
                        n_brands = SyncEngine(env, None).assign_brands_from_amazon(created_after=created_after)
                    SyncLog._append_log_line(log_rec, f'Marche di catalogo assegnate/aggiornate: {n_brands} prodotti.')
                    env.cr.commit()
                except Exception as exc:
                    _log.warning('Assegnazione marche fallita (non bloccante): %s', exc)

                try:
                    from ..services.category_map import CategoryMapper
                    with env.cr.savepoint():
                        n_categ = CategoryMapper(env).assign(created_after=created_after)
                    SyncLog._append_log_line(log_rec, f'Categorie assegnate dalle corrispondenze: {n_categ} prodotti.')
                    env.cr.commit()
                except Exception as exc:
                    _log.warning('Assegnazione categorie fallita (non bloccante): %s', exc)

                SyncLog._finish_full_import(log_rec)
            except Exception as exc:
                _log.error('Thread full_import fallito: %s', exc, exc_info=True)
                # Senza rollback, se l'errore ha lasciato la transazione in
                # stato "aborted" anche questa scrittura fallisce e il log
                # resta "running" per ore (import del 2026-11-03).
                env.cr.rollback()
                log_rec.write({'state': 'error', 'error_summary': str(exc), 'end_date': fields.Datetime.now()})
                params.set_param('ke_amazon_sync.import_state', 'idle')
                env.cr.commit()

    def _track_report(self, log_rec, marketplace, report_id, document_id, content, row_count):
        """Report chiesto "al volo" anche nella vista "Report Amazon" (vedi ke.amazon.report.action_request_new)."""
        import base64
        try:
            attachment = self.env['ir.attachment'].create({
                'name': f'amazon_report_{marketplace.code}_{log_rec.id}.tsv',
                'type': 'binary',
                'datas': base64.b64encode(content.encode('utf-8')),
            })
            self.env['ke.amazon.report'].create({
                'marketplace_id': marketplace.id,
                'state': 'downloaded',
                'amazon_report_id': report_id,
                'amazon_document_id': document_id,
                'download_date': fields.Datetime.now(),
                'row_count': row_count,
                'attachment_id': attachment.id,
            })
            self.env.cr.commit()
        except Exception as exc:
            _log.warning('Tracciamento report "al volo" fallito (non bloccante): %s', exc)

    @api.model
    def _import_scope(self):
        """
        Cosa importa il giro in corso (parametri scritti da action_start_full_import).
        'after_variant_id': specifiche solo alle varianti create dopo, 0 = nessun limite.
        """
        params = self.env['ir.config_parameter'].sudo()
        get = lambda key, default: params.get_param(f'ke_amazon_sync.import_{key}', default) or default
        scope = {
            'only_missing': get('only_missing', 'False') == 'True',
            'skus': json.loads(get('skus', '[]')),
            'template_id': int(get('protect_template_id', '0')),
            'variant_id': int(get('protect_variant_id', '0')),
        }
        limited = scope['only_missing'] or scope['skus'] or get('keep_structure', 'False') == 'True'
        scope['after_variant_id'] = scope['variant_id'] if limited else 0
        return scope

    def _new_families(self, after_template_id):
        return self.env['product.template'].with_context(active_test=False).search([
            ('id', '>', after_template_id), ('x_amazon_parent_asin', '!=', False)])

    def _import_single_skus(self, log_rec, engine, marketplace, skus):
        """
        Import di singoli SKU su un marketplace (2026-12-21): ogni annuncio si legge da solo e segue lo stesso
        percorso di una riga del report. L'FNSKU arriva già con l'annuncio, senza Import FNSKU a fine giro.
        """
        rows = []
        for sku in skus:
            try:
                row = engine.client.get_listing_report_row(sku)
            except Exception as exc:
                log_rec.products_error += 1
                self._append_log_line(log_rec, f'[{marketplace.code}] ERRORE {sku}: annuncio non letto ({exc})')
                continue
            if row:
                rows.append(row)
            else:
                self._append_log_line(log_rec, f'[{marketplace.code}] {sku}: nessun annuncio su questo marketplace.')
        if not rows:
            return
        engine.full_import_report_rows(log_rec, rows, 0, len(rows), True)
        with_fnsku = [{'sku': row['seller-sku'], 'fnsku': row['fnsku']} for row in rows if row.get('fnsku')]
        if with_fnsku:
            # Gli FNSKU non sono prodotti importati: i conteggi del log restano quelli dell'import.
            counters = {f: log_rec[f] for f in (
                'products_total', 'products_updated', 'products_skipped', 'products_error')}
            engine.process_fnsku_report_rows(log_rec, with_fnsku)
            log_rec.write(counters)

    @api.model
    def _cron_import_missing(self):
        """
        Prodotti e inserzioni presenti su Amazon ma non in Odoo (2026-12-21), senza modificare le schede già
        presenti. Spento finché l'utente non lo attiva. Se c'è già una sync in corso salta il giro.
        """
        from odoo.exceptions import UserError
        # L'azione pianificata non ha lingua: nomi di attributi e valori si confrontano in quella del catalogo.
        primary = self.env['ke.amazon.marketplace'].search([
            ('marketplace_id', '=', self.env['ir.config_parameter'].sudo().get_param('ke_amazon_sync.marketplace_id')),
            ('lang_id.active', '=', True)], limit=1)
        lang = primary.lang_id.code or self.env.user.lang
        try:
            self.with_context(lang=lang).action_start_full_import(only_missing=True)
        except UserError as exc:
            _log.warning('Import prodotti mancanti saltato: %s', exc)

    def _full_import_pop_marketplace(self, params):
        """
        Estrae il prossimo marketplace dalla coda (import_marketplace_queue)
        e lo imposta come corrente. Ritorna il record ke.amazon.marketplace,
        o un recordset vuoto se la coda è esaurita (import completo su tutti
        i marketplace attivi).
        """
        queue_s = params.get_param('ke_amazon_sync.import_marketplace_queue', '')
        queue_ids = [int(i) for i in queue_s.split(',') if i]
        if not queue_ids:
            return self.env['ke.amazon.marketplace']
        next_id, rest = queue_ids[0], queue_ids[1:]
        params.set_param('ke_amazon_sync.import_marketplace_queue',
                          ','.join(str(i) for i in rest))
        params.set_param('ke_amazon_sync.import_current_marketplace_id', str(next_id))
        return self.env['ke.amazon.marketplace'].browse(next_id)

    def _finish_full_import(self, log_rec):
        """
        Chiude l'import completo e avvia automaticamente l'Import FNSKU subito
        dopo. I due restano report Amazon separati (non si possono unire in
        un'unica chiamata, vedi discussione precedente), ma ha senso
        incatenarli: i prodotti appena creati/aggiornati hanno SKU freschi,
        l'FNSKU va ri-abbinato di conseguenza — niente da ricordarsi di
        lanciare a parte.

        Il log dell'import completo resta 'In corso' (e import_state
        'running') finché non termina anche l'Import FNSKU incatenato — prima
        passava a 'Completato' subito, mentre in background girava ancora
        l'FNSKU, dando l'impressione che fosse tutto finito. Lo chiude poi
        _close_parent_log, chiamata alla fine/errore dell'FNSKU. Se l'FNSKU
        non parte (un altro già in corso, o un errore all'avvio), l'import
        completo si chiude subito 'done' come prima: l'FNSKU si può sempre
        lanciare a mano.
        """
        SyncLog = self.env['ke.amazon.sync.log']
        scope = SyncLog._import_scope()
        if scope['skus'] or (scope['only_missing'] and not (log_rec.products_created or log_rec.products_updated)):
            # Singoli SKU: l'FNSKU c'è già. Nessun mancante: niente a cui abbinarlo.
            self._close_full_import(
                log_rec, 'Import terminato.' if scope['skus'] else 'Nessun prodotto mancante da importare.')
            return
        SyncLog._append_log_line(log_rec, 'Import prodotti terminato. Avvio Import FNSKU...')
        try:
            self.action_start_fnsku_import(
                name_prefix='Import FNSKU (dopo import completo)', parent_log=log_rec,
            )
            fnsku_log = SyncLog.search([('parent_log_id', '=', log_rec.id)], limit=1)
            if fnsku_log:
                SyncLog._append_log_line(
                    log_rec, f'Import FNSKU in corso (log #{fnsku_log.id}) — questo log si '
                             f'chiude quando termina anche quello.',
                )
                return
            note = 'Import FNSKU non avviato: un altro è già in corso.'
        except Exception as exc:
            _log.warning('Import FNSKU automatico non avviato dopo il full import: %s', exc)
            note = f'Import FNSKU non avviato: {exc}'

        self._close_full_import(log_rec, note)

    def _close_full_import(self, log_rec, note):
        self._append_log_line(log_rec, note)
        # Un import di singoli SKU con un annuncio non letto non è "Completato".
        failed = log_rec.products_error and self._import_scope()['skus']
        log_rec.write({'state': 'error' if failed else 'done', 'end_date': fields.Datetime.now(),
                       **({'error_summary': 'Alcuni SKU non sono stati importati: vedi il log.'} if failed else {})})
        self.env['ir.config_parameter'].sudo().set_param('ke_amazon_sync.import_state', 'idle')
        self.env.cr.commit()
        self._start_specs_after_full_import(log_rec)

    def _start_specs_after_full_import(self, parent):
        """
        Specifiche tecniche dei prodotti nuovi a fine Full Import (2026-11-19):
        lo stesso giro di "Importa specifiche → Solo prodotti nuovi" (varianti
        senza specifiche Amazon, tutti i marketplace con lingua), in un suo log.
        Parte dopo l'Import FNSKU incatenato, mai in parallelo al Full Import
        (deadlock del 2026-11-03). Non bloccante: se non parte (giro già in
        corso, nessun marketplace con lingua…) lo dice nel log e si lancia a mano.
        Import che non modifica i prodotti già presenti, o parziale: solo le varianti create da lui.
        """
        after_variant_id = self._import_scope()['after_variant_id']
        if after_variant_id and not parent.products_created:
            return
        try:
            self.env['res.config.settings'].with_context(
                ke_specs_only_new=True, ke_specs_after_variant_id=after_variant_id)._start_per_marketplace('specs')
            note = 'Specifiche tecniche dei prodotti nuovi: avviate (log "Specifiche tecniche da Amazon").'
        except Exception as exc:
            # Nessun rollback: _start_per_marketplace fallisce solo prima di scrivere (credenziali,
            # marketplace, giro già in corso), e il log principale è già salvato.
            _log.warning('Specifiche dopo il full import non avviate: %s', exc)
            note = (f'Specifiche tecniche dei prodotti nuovi non avviate: {exc}. '
                    f'Lanciare a mano "Importa specifiche → Solo prodotti nuovi".')
        self._append_log_line(parent, note)
        self.env.cr.commit()

    def _close_parent_log(self, child_log, error=None, note=None):
        """
        Chiude il log principale (parent_log_id) di un'operazione incatenata
        — oggi solo l'import completo che ha avviato l'Import FNSKU (vedi
        _finish_full_import). 'error' se l'operazione incatenata è fallita:
        i prodotti sono stati importati, ma a colpo d'occhio il log deve dire
        che non è andato tutto a buon fine. Nessun effetto se il log
        principale non c'è o non è più 'running' (es. già chiuso a mano).
        """
        parent = child_log.parent_log_id
        if not parent or parent.state != 'running':
            return
        if note:
            self._append_log_line(parent, note)
        if error:
            self._append_log_line(parent, f'Import FNSKU (log #{child_log.id}) fallito: {error}')
            vals = {'state': 'error',
                    'error_summary': f'Prodotti importati correttamente, ma l\'Import FNSKU '
                                     f'(log #{child_log.id}) è fallito: {error}'}
        else:
            self._append_log_line(parent, f'Import FNSKU (log #{child_log.id}) completato.')
            vals = {'state': 'done'}
        vals['end_date'] = fields.Datetime.now()
        parent.write(vals)
        if parent.sync_type == 'full_import':
            self.env['ir.config_parameter'].sudo().set_param('ke_amazon_sync.import_state', 'idle')
        self.env.cr.commit()
        # Le immagini (download dell'immagine principale e galleria annotata
        # dal Full Import) NON partono da sole a fine catena: le avvia
        # l'utente con "Scarica immagini mancanti" (deciso il 2026-11-04),
        # o il cron se attivato. Mai in parallelo al Full Import: due thread
        # sugli stessi prodotti sono la situazione del deadlock del 2026-11-03.
        if parent.sync_type == 'full_import':
            self._append_log_line(
                parent, 'Immagini: da avviare a mano con "Scarica immagini mancanti" '
                        '(Impostazioni → Amazon).',
            )
            self.env.cr.commit()
            self._start_specs_after_full_import(parent)

    def _cron_check_new_products(self):
        client = SpApiClient(self.env)
        try:
            client.validate_credentials()
        except ValueError:
            _log.warning('Cron check_new_products saltato: credenziali SP-API non configurate.')
            return
        hours = int(self.env['ir.config_parameter'].sudo().get_param(
            'ke_amazon_sync.check_interval_hours', '24'))
        log_rec = self.create({
            'name': f'Controllo nuovi prodotti — {fields.Datetime.now().strftime("%d/%m/%Y %H:%M")}',
            'sync_type': 'check_new',
            'state': 'running',
            'start_date': fields.Datetime.now(),
        })
        try:
            client = SpApiClient(self.env)
            engine = SyncEngine(self.env, client)
            found, not_found, errors = engine.check_new_products(log_rec, hours_back=hours)
            _log.info('Controllo nuovi prodotti: %d trovati, %d non trovati, %d errori',
                      found, not_found, errors)
        except Exception as e:
            _log.error('Cron check_new_products fallito: %s', e, exc_info=True)
            log_rec.write({'state': 'error', 'error_summary': str(e), 'end_date': fields.Datetime.now()})

    def action_start_reconcile(self, name_prefix='Riconciliazione store'):
        """
        Avvia una nuova riconciliazione via Reports API (nessun limite di prodotti),
        una per ogni marketplace attivo — stesso pattern di action_start_full_import
        (coda marketplace nei parametri, un thread di background continuo invece
        del vecchio cron a tick, vedi _thread_reconcile).
        Usata sia dal cron automatico (avvio periodico) sia dal trigger manuale
        (impostazioni). Ritorna il log creato, o None se non è stato possibile avviarla.
        """
        client = SpApiClient(self.env)
        try:
            client.validate_credentials()
        except ValueError:
            _log.warning('Avvio riconciliazione saltato: credenziali SP-API non configurate.')
            return None
        params = self.env['ir.config_parameter'].sudo()
        if params.get_param('ke_amazon_sync.reconcile_state') == 'running':
            _log.info('Riconciliazione già in corso, salto avvio.')
            return None
        other = self._other_running_sync('reconcile_state')
        if other:
            _log.info('Riconciliazione non avviata: "%s" in corso.', other)
            return None

        marketplaces = self.env['ke.amazon.marketplace'].search([('active', '=', True)])
        if not marketplaces:
            _log.warning(
                'Avvio riconciliazione saltato: nessun marketplace attivo. '
                'Usa "Rileva marketplace attivi" (Impostazioni → Amazon) o attivane uno a mano.'
            )
            return None

        log_rec = self.create({
            'name': f'{name_prefix} — {fields.Datetime.now().strftime("%d/%m/%Y %H:%M")}',
            'sync_type': 'reconcile',
            'state': 'running',
            'start_date': fields.Datetime.now(),
            'log_lines': f'Riconciliazione su {len(marketplaces)} marketplace: '
                         f'{", ".join(marketplaces.mapped("code"))}.',
        })
        params.set_param('ke_amazon_sync.reconcile_state', 'running')
        params.set_param('ke_amazon_sync.reconcile_log_id', str(log_rec.id))
        params.set_param('ke_amazon_sync.reconcile_marketplace_queue',
                          ','.join(str(i) for i in marketplaces.ids))
        params.set_param('ke_amazon_sync.reconcile_current_marketplace_id', '')
        self.env.cr.commit()

        self._start_thread('_thread_reconcile', log_rec.id)
        return log_rec

    @api.model
    def _thread_reconcile(self, db, uid, ctx, log_id):
        """
        Sostituisce il vecchio cron a tick (_cron_reconcile_chunk, rimosso):
        un unico thread continuo che scorre tutti i marketplace in coda,
        stesso schema di _thread_full_import (crea report → poll stretto →
        scarica → elabora, senza attendere nulla tra un marketplace e
        l'altro). A differenza del vecchio schema, le righe scaricate restano
        in memoria tra la fase di download e quella di riconciliazione
        (nello stesso thread, senza attese) — non serve più salvarle in un
        allegato temporaneo per sopravvivere a un tick di cron successivo.
        """
        from odoo import api as odoo_api
        from odoo.modules.registry import Registry as odoo_registry
        from odoo.addons.ke_amazon_sync.services.sp_api_client import SpApiClient
        from odoo.addons.ke_amazon_sync.services.sync_engine import SyncEngine
        import time

        with odoo_registry(db).cursor() as cr:
            env = odoo_api.Environment(cr, uid, ctx)
            SyncLog = env['ke.amazon.sync.log']
            log_rec = SyncLog.browse(log_id)
            params = env['ir.config_parameter'].sudo()
            try:
                while True:
                    if params.get_param('ke_amazon_sync.reconcile_state') != 'running':
                        _log.info('Thread reconcile: fermato dall\'esterno, esco senza completare.')
                        return

                    marketplace = SyncLog._reconcile_pop_marketplace(params)
                    if not marketplace:
                        break
                    env.cr.commit()

                    client = SpApiClient(env, marketplace_id=marketplace.marketplace_id)
                    engine = SyncEngine(env, client)

                    report_id = client.request_listings_report()
                    msg = f'[{marketplace.code}] Report Amazon richiesto (ID: {report_id}). In attesa...'
                    SyncLog._append_log_line(log_rec, msg)

                    document_id = None
                    deadline = time.monotonic() + SyncLog._REPORT_POLL_MAX_MINUTES * 60
                    while time.monotonic() < deadline:
                        time.sleep(SyncLog._REPORT_POLL_INTERVAL_S)
                        document_id = client.check_report_ready(report_id)
                        if document_id:
                            break
                    if not document_id:
                        raise RuntimeError(
                            f'Report {report_id} ({marketplace.code}) non pronto dopo '
                            f'{SyncLog._REPORT_POLL_MAX_MINUTES} minuti di attesa.'
                        )

                    rows = client.download_report_rows(document_id)
                    msg = f'[{marketplace.code}] Report scaricato: {len(rows)} listing totali. Riconciliazione...'
                    SyncLog._append_log_line(log_rec, msg)

                    matched, only_odoo, only_amazon, errors = engine.reconcile_from_report_rows(log_rec, rows)
                    _log.info('[%s] Riconciliazione: %d trovati, %d solo Odoo, %d solo Amazon, %d errori',
                              marketplace.code, matched, only_odoo, only_amazon, errors)

                    msg = f'Riconciliazione completata per {marketplace.name} ({marketplace.code}).'
                    SyncLog._append_log_line(log_rec, msg)
                    params.set_param('ke_amazon_sync.reconcile_current_marketplace_id', '')
                    env.cr.commit()

                SyncLog._finish_reconcile(log_rec)
            except Exception as exc:
                _log.error('Thread reconcile fallito: %s', exc, exc_info=True)
                log_rec.write({'state': 'error', 'error_summary': str(exc), 'end_date': fields.Datetime.now()})
                params.set_param('ke_amazon_sync.reconcile_state', 'idle')
                env.cr.commit()

    def _reconcile_pop_marketplace(self, params):
        """
        Estrae il prossimo marketplace dalla coda (reconcile_marketplace_queue)
        e lo imposta come corrente. Ritorna il record ke.amazon.marketplace,
        o un recordset vuoto se la coda è esaurita (riconciliazione completa
        su tutti i marketplace attivi).
        """
        queue_s = params.get_param('ke_amazon_sync.reconcile_marketplace_queue', '')
        queue_ids = [int(i) for i in queue_s.split(',') if i]
        if not queue_ids:
            return self.env['ke.amazon.marketplace']
        next_id, rest = queue_ids[0], queue_ids[1:]
        params.set_param('ke_amazon_sync.reconcile_marketplace_queue',
                          ','.join(str(i) for i in rest))
        params.set_param('ke_amazon_sync.reconcile_current_marketplace_id', str(next_id))
        return self.env['ke.amazon.marketplace'].browse(next_id)

    def _finish_reconcile(self, log_rec):
        """Chiude la riconciliazione: coda marketplace esaurita."""
        log_rec.write({'state': 'done', 'end_date': fields.Datetime.now()})
        params = self.env['ir.config_parameter'].sudo()
        params.set_param('ke_amazon_sync.reconcile_state', 'idle')
        params.set_param('ke_amazon_sync.reconcile_log_id', '')
        self.env.cr.commit()

    # Con apply_category_mapping che ora chiama searchCatalogItems a gruppi
    # da 20 ASIN (SyncEngine._CAT_MAP_BATCH_SIZE) invece di getCatalogItem
    # uno alla volta, 50 prodotti/tick avrebbero richiesto solo 3 chiamate
    # (~1.8s) su un tick da 2 minuti — il vero limite non era mai stato il
    # rate limit di Amazon ma questo chunk fisso. Alzato a 500: 25 chiamate
    # batch (~15s) per tick, ancora ampio margine sotto i 2 minuti anche
    # contando retry su throttling e l'overhead di scrittura Odoo (write()
    # per prodotto, un solo commit a fine chunk). Se in produzione emergono
    # timeout del cron (--limit-time-real-cron) o lock su tabelle collegate,
    # va abbassato di nuovo — non è un valore derivato da un test reale sul
    # carico di scrittura Odoo, solo dal budget delle chiamate Amazon.
    _CAT_MAP_CHUNK_SIZE = 500

    def action_start_apply_category_mapping(self):
        from odoo.exceptions import UserError

        client = SpApiClient(self.env)
        try:
            client.validate_credentials()
        except ValueError as exc:
            raise UserError(str(exc)) from exc

        params = self.env['ir.config_parameter'].sudo()
        if params.get_param('ke_amazon_sync.cat_map_state') == 'running':
            # Non fidarsi ciecamente del parametro: osservato più volte in
            # produzione che resta incastrato su 'running' anche quando il
            # log a cui punta è già concluso (done/error) — tipicamente un
            # riavvio del server a cavallo dell'ultimo tick del cron, che
            # interrompe la sequenza di write() prima che arrivi a ripulire
            # lo stato. Il log stesso (state) è la fonte di verità più
            # affidabile: se non è più 'running' lì, il parametro è solo
            # incoerente, non un giro davvero in corso — lo ripuliamo invece
            # di bloccare per sempre un nuovo avvio.
            stale_log_id = int(params.get_param('ke_amazon_sync.cat_map_log_id', '0') or 0)
            stale_log = self.browse(stale_log_id) if stale_log_id else self.browse()
            if stale_log.exists() and stale_log.state == 'running':
                raise UserError('Mapping categorie già in corso. Controlla il log sincronizzazioni.')
            _log.warning(
                'cat_map_state incoerente (running) ma il log collegato (id=%s) non lo è più '
                '(stato=%s) — ripulisco il parametro e procedo con un nuovo avvio.',
                stale_log_id, stale_log.state if stale_log.exists() else 'non trovato',
            )
            params.set_param('ke_amazon_sync.cat_map_state', 'idle')

        log_rec = self.create({
            'name': f'Aggiornamento da Catalog API — {fields.Datetime.now().strftime("%d/%m/%Y %H:%M")}',
            'sync_type': 'apply_cat_mapping',
            'state': 'running',
            'start_date': fields.Datetime.now(),
        })
        params.set_param('ke_amazon_sync.cat_map_state', 'running')
        params.set_param('ke_amazon_sync.cat_map_log_id', str(log_rec.id))
        params.set_param('ke_amazon_sync.cat_map_offset', '0')
        # Congela il perimetro (id massimo) al momento dell'avvio: apply_category_mapping
        # ricalcola 'total' ad ogni tick con una search live, quindi un import completo/
        # riconciliazione in corso in parallelo che crea nuovi prodotti con ASIN farebbe
        # crescere 'total' durante la corsa — o, sintomo osservato in produzione, se il
        # mapping parte mentre un import è ancora a metà, 'total' visto dai primi tick è
        # molto più basso del reale e il ciclo si segna 'done' non appena il suo offset lo
        # raggiunge, anche se mancano ancora migliaia di prodotti creati poco dopo. Fissare
        # l'id massimo qui congela il perimetro del giro indipendentemente da cosa arriva dopo.
        max_id_rec = self.env['product.template'].search([], order='id desc', limit=1)
        params.set_param('ke_amazon_sync.cat_map_max_id', str(max_id_rec.id if max_id_rec else 0))
        self.env.cr.commit()

        cron = self.env.ref('ke_amazon_sync.cron_apply_category_mapping', raise_if_not_found=False)
        if cron:
            cron.sudo().active = True

        return {
            'type': 'ir.actions.act_window',
            'name': 'Log Mapping Categorie',
            'res_model': 'ke.amazon.sync.log',
            'res_id': log_rec.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def _cron_apply_category_mapping(self):
        params = self.env['ir.config_parameter'].sudo()
        if params.get_param('ke_amazon_sync.cat_map_state') != 'running':
            self._disable_cat_map_cron()
            return

        client = SpApiClient(self.env)
        try:
            client.validate_credentials()
        except ValueError:
            _log.warning('Cron apply_category_mapping saltato: credenziali SP-API non configurate.')
            return

        log_id = int(params.get_param('ke_amazon_sync.cat_map_log_id', '0') or 0)
        if not log_id:
            params.set_param('ke_amazon_sync.cat_map_state', 'idle')
            self.env.cr.commit()
            self._disable_cat_map_cron()
            return

        log_rec = self.browse(log_id)
        if not log_rec.exists():
            params.set_param('ke_amazon_sync.cat_map_state', 'idle')
            self.env.cr.commit()
            self._disable_cat_map_cron()
            return

        offset = int(params.get_param('ke_amazon_sync.cat_map_offset', '0') or 0)
        max_id = int(params.get_param('ke_amazon_sync.cat_map_max_id', '0') or 0) or None
        try:
            engine = SyncEngine(self.env, client)
            next_offset, total = engine.apply_category_mapping(log_rec, offset, self._CAT_MAP_CHUNK_SIZE, max_id=max_id)
        except Exception as e:
            _log.error('Cron apply_category_mapping fallito: %s', e, exc_info=True)
            log_rec.write({'state': 'error', 'error_summary': str(e), 'end_date': fields.Datetime.now()})
            params.set_param('ke_amazon_sync.cat_map_state', 'idle')
            self.env.cr.commit()
            self._disable_cat_map_cron()
            return

        if next_offset is None:
            log_rec.write({'state': 'done', 'end_date': fields.Datetime.now()})
            params.set_param('ke_amazon_sync.cat_map_state', 'idle')
            params.set_param('ke_amazon_sync.cat_map_offset', '')
            params.set_param('ke_amazon_sync.cat_map_max_id', '')
            self.env.cr.commit()
            self._disable_cat_map_cron()
            _log.info('apply_category_mapping completato: %d prodotti totali.', total)
        else:
            params.set_param('ke_amazon_sync.cat_map_offset', str(next_offset))
            _log.info('apply_category_mapping: %d/%d prodotti elaborati.', next_offset, total)

    def _disable_cat_map_cron(self):
        cron = self.env.ref('ke_amazon_sync.cron_apply_category_mapping', raise_if_not_found=False)
        if cron:
            try:
                cron.sudo().active = False
            except Exception:
                _log.warning('_disable_cat_map_cron: impossibile disabilitare da dentro il cron, '
                             'sarà idle al prossimo ciclo.')

    def _cron_sync_fbm_quantities(self):
        """Solo le quantità FBM: i prezzi non si toccano, quindi convive con la riconciliazione."""
        from odoo.addons.ke_amazon_sync.services.orders_before_qty import has_fbm_quantities
        if not has_fbm_quantities(self.env):
            _log.info('Cron quantità FBM saltato: nessun prodotto FBM con la sync quantità attiva.')
            return
        self._cron_sync_prices_quantities(only_qty=True)

    def _cron_sync_prices_quantities(self, only_qty=False):
        from odoo.addons.ke_amazon_sync.services.sp_api_client import amazon_writes_enabled
        if not amazon_writes_enabled(self.env):
            _log.info('Cron sync_prices_quantities saltato: modalità sicura attiva (nessuna scrittura su Amazon).')
            return
        client = SpApiClient(self.env)
        try:
            client.validate_credentials()
        except ValueError:
            _log.warning('Cron sync_prices_quantities saltato: credenziali SP-API non configurate.')
            return
        marketplaces = self.env['ke.amazon.marketplace'].search([('active', '=', True)])
        if not marketplaces:
            _log.warning('Cron sync_prices_quantities saltato: nessun marketplace attivo.')
            return
        if self._price_qty_running():
            _log.info('Cron sync_prices_quantities saltato: ce n\'è già una in corso.')
            return
        log_rec = self.create({
            'name': f'{"Quantità FBM" if only_qty else "Sync prezzi/quantità"} — {fields.Datetime.now().strftime("%d/%m/%Y %H:%M")}',
            'sync_type': 'price_qty',
            'state': 'running',
            'start_date': fields.Datetime.now(),
        })
        self.env.cr.commit()
        # In background come il pulsante: prima delle quantità importa gli ordini e aspetta
        # un report di Amazon, troppo per un'azione pianificata (vedi orders_before_qty.py).
        self.env['res.config.settings'].with_context(ke_only_qty=only_qty)._start_thread(
            '_thread_sync_price_qty', log_rec.id)

    def action_start_price_qty(self, name_prefix, only_qty=False, product_ids=None):
        """
        Avvio a mano della sync prezzi/quantità (Impostazioni e "Sincronizza ora"), in
        background. only_qty: solo le quantità FBM, i prezzi su Amazon non si toccano.
        product_ids: solo questi prodotti (product.template), dal pulsante sulla scheda.
        """
        from odoo.exceptions import UserError
        from odoo.addons.ke_amazon_sync.services.sp_api_client import amazon_writes_enabled
        if not amazon_writes_enabled(self.env):
            raise UserError('Modalità sicura attiva: questa sync scrive su Amazon. Un amministratore la '
                            'disattiva in Impostazioni → Amazon.')
        if not self.env['ke.amazon.marketplace'].search([('active', '=', True)]):
            raise UserError(
                'Nessun marketplace attivo. Usa "Rileva marketplace attivi" '
                '(Impostazioni → Amazon) o attivane uno a mano.')
        if self._price_qty_running():
            raise UserError('Una sync prezzi e quantità è già in corso. Controlla il log sincronizzazioni.')
        log_rec = self.create({
            'name': f'{name_prefix} — {fields.Datetime.now().strftime("%d/%m/%Y %H:%M")}',
            'sync_type': 'price_qty',
            'state': 'running',
            'start_date': fields.Datetime.now(),
        })
        self.env.cr.commit()
        # Contesto pulito: i "default_…" della scheda prodotto non devono arrivare all'import ordini.
        self.env['res.config.settings'].with_context(
            clean_context(self.env.context), ke_only_qty=only_qty, ke_product_ids=product_ids)._start_thread(
            '_thread_sync_price_qty', log_rec.id)
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': log_rec.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def _price_qty_running(self):
        """Una sync prezzi/quantità alla volta (un log bloccato lo chiude il watchdog)."""
        return bool(self.search_count([('sync_type', '=', 'price_qty'), ('state', '=', 'running')], limit=1))

    def _import_other_channel_orders(self, log_rec):
        """
        Punto di aggancio: ordini degli altri canali che vendono la stessa merce, prima
        di inviare le quantità FBM. Qui nessuno; PrestaShop in ke_amazon_prestashop.
        """

    # ------------------------------------------------------------------
    # Import Ordini Amazon
    # ------------------------------------------------------------------

    def _cron_import_orders_store(self):
        """
        Avvia automaticamente un nuovo import ordini, se non ce n'è già uno in
        corso. Schedulato periodicamente per tenere sincronizzati gli ordini senza
        bisogno di avviarlo manualmente ogni volta (stesso pattern di
        action_start_reconcile per i prodotti).
        """
        params = self.env['ir.config_parameter'].sudo()
        if params.get_param('ke_amazon_sync.orders_import_state') == 'running':
            _log.info('Import ordini già in corso, salto avvio automatico.')
            return
        client = SpApiClient(self.env)
        try:
            client.validate_credentials()
        except ValueError:
            _log.warning('Cron import_orders_store saltato: credenziali SP-API non configurate.')
            return
        self.action_start_import_orders(name_prefix='Import Ordini Amazon (automatico)', incremental=True)

    _ORDERS_CURSOR = 'ke_amazon_sync.orders_last_updated_after'

    @api.model
    def _orders_window(self, date_from=None, date_to=None, incremental=False):
        """
        Finestra dell'import ordini (2026-12-09), date ISO UTC per l'Orders API:
        - date_from/date_to ('YYYY-MM-DD', giorni italiani compresi): ordini creati in quei giorni (storico);
        - incremental: ordini creati o cambiati dall'ultimo import riuscito (cron), con 15 minuti di margine;
          la prima volta, creati negli ultimi N giorni delle Impostazioni;
        - altrimenti: creati negli ultimi N giorni.
        Ritorna (dict per fetch_orders_page, testo per il log).
        """
        from datetime import datetime, time as dtime, timedelta, timezone
        from zoneinfo import ZoneInfo
        params = self.env['ir.config_parameter'].sudo()
        iso = '%Y-%m-%dT%H:%M:%SZ'
        now = datetime.now(timezone.utc)
        if date_from or date_to:
            rome = ZoneInfo('Europe/Rome')
            start = datetime.combine(fields.Date.to_date(date_from or '2015-01-01'), dtime.min, rome)
            end = datetime.combine(fields.Date.to_date(date_to) if date_to else now.date(), dtime.max, rome)
            # Amazon: CreatedBefore almeno 2 minuti prima di adesso.
            end = min(end.astimezone(timezone.utc), now - timedelta(minutes=3))
            start = start.astimezone(timezone.utc)
            return ({'created_after': start.strftime(iso), 'created_before': end.strftime(iso)},
                    f'ordini creati dal {start.astimezone(rome):%d/%m/%Y} al {end.astimezone(rome):%d/%m/%Y}')
        cursor = params.get_param(self._ORDERS_CURSOR) if incremental else None
        if cursor:
            since = datetime.strptime(cursor, iso).replace(tzinfo=timezone.utc) - timedelta(minutes=15)
            return ({'last_updated_after': since.strftime(iso)},
                    f'ordini creati o cambiati dal {since:%d/%m/%Y %H:%M} UTC')
        days_back = int(params.get_param('ke_amazon_sync.orders_days_back', '30'))
        start = now - timedelta(days=days_back)
        return ({'created_after': start.strftime(iso)}, f'ordini degli ultimi {days_back} giorni (da {start:%d/%m/%Y})')

    def action_start_import_orders(self, name_prefix='Import Ordini Amazon', date_from=None, date_to=None,
                                   incremental=False, marketplace_ids=None):
        """
        Avvia l'import degli ordini Amazon su tutti i marketplace attivi (Amazon →
        Marketplace), un marketplace alla volta, in coda (vedi _thread_import_orders). Finestra: vedi
        _orders_window. Un solo import alla volta; gli ordini già in Odoo si aggiornano (mai doppioni,
        indice univoco su x_amazon_order_id).
        """
        log_rec = self._prepare_import_orders(name_prefix, date_from, date_to, incremental, marketplace_ids)
        self._start_thread('_thread_import_orders', log_rec.id)

        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': log_rec.id,
            'view_mode': 'form',
            'target': 'current',
        }

    @api.model
    def _prepare_import_orders(self, name_prefix, date_from=None, date_to=None, incremental=False,
                               marketplace_ids=None):
        """
        Log e stato di un nuovo import ordini, pronto per _thread_import_orders. Ritorna il log.
        marketplace_ids (2026-12-31): solo questi marketplace attivi, per un periodo; l'incrementale legge sempre
        tutti, perché sposta il cursore dell'import automatico.
        """
        import json
        from odoo.exceptions import UserError
        params = self.env['ir.config_parameter'].sudo()
        if params.get_param('ke_amazon_sync.orders_import_state') == 'running':
            raise UserError('Un import ordini Amazon è già in corso: aspetta che finisca.')
        window, description = self._orders_window(date_from, date_to, incremental)

        marketplaces = self.env['ke.amazon.marketplace'].search([('active', '=', True)])
        if marketplace_ids:
            if incremental:
                raise UserError('L\'import di nuovi e aggiornati legge sempre tutti i marketplace attivi.')
            marketplaces = marketplaces.filtered(lambda m: m.id in marketplace_ids)
        if not marketplaces:
            raise UserError(
                'Nessun marketplace attivo. Usa "Rileva marketplace attivi" '
                '(Impostazioni → Amazon) per attivarli automaticamente, oppure '
                'attivali a mano da Amazon → Configurazione → Marketplace.'
            )

        log_rec = self.create({
            'name': f'{name_prefix} — {fields.Datetime.now().strftime("%d/%m/%Y %H:%M")}',
            'sync_type': 'import_orders',
            'state': 'running',
            'start_date': fields.Datetime.now(),
            'log_lines': (
                f'Importazione {description} '
                f'su {len(marketplaces)} marketplace: {", ".join(marketplaces.mapped("code"))}.'
            ),
        })
        params.set_param('ke_amazon_sync.orders_import_state', 'running')
        params.set_param('ke_amazon_sync.orders_import_log_id', str(log_rec.id))
        params.set_param('ke_amazon_sync.orders_import_window', json.dumps(window))
        params.set_param('ke_amazon_sync.orders_import_incremental', '1' if incremental else '')
        params.set_param('ke_amazon_sync.orders_import_started_at',
                         fields.Datetime.now().strftime('%Y-%m-%dT%H:%M:%SZ'))
        params.set_param('ke_amazon_sync.orders_import_marketplace_queue',
                          ','.join(str(i) for i in marketplaces.ids))
        params.set_param('ke_amazon_sync.orders_import_current_marketplace_id', '')
        self.env.cr.commit()
        return log_rec

    @api.model
    def _thread_import_orders(self, db, uid, ctx, log_id):
        """
        Sostituisce il vecchio cron a tick (_cron_import_orders_chunk, rimosso).
        A differenza delle altre quattro sync a thread, qui non tutto passa da
        un report: getOrders (header/buyer/indirizzo) resta per-marketplace,
        invariato, non è mai stato il collo di bottiglia. Il vero collo di
        bottiglia era getOrderItems (2s/ordine, un ordine alla volta) — questo
        thread lo elimina scaricando UNA volta sola, prima del loop
        marketplace, il report bulk articoli-ordine (GET_FLAT_FILE_ALL_ORDERS
        _DATA_BY_ORDER_DATE_GENERAL, marketplaceIds = tutti gli attivi in
        un'unica richiesta — non uno a testa, vedi progetto-sync-ordini-report.md
        §3) e lo tiene in memoria (items_by_order_id) per tutta la durata del
        thread: mai persistito, non serve sopravvivere a un tick successivo
        perché non c'è più un tick.
        """
        from odoo import api as odoo_api
        from odoo.modules.registry import Registry as odoo_registry
        from odoo.addons.ke_amazon_sync.services.sp_api_client import SpApiClient
        from odoo.addons.ke_amazon_sync.services.sync_engine import SyncEngine
        from datetime import timezone
        import time

        with odoo_registry(db).cursor() as cr:
            env = odoo_api.Environment(cr, uid, ctx)
            SyncLog = env['ke.amazon.sync.log']
            log_rec = SyncLog.browse(log_id)
            params = env['ir.config_parameter'].sudo()
            try:
                import json
                from datetime import datetime, timedelta
                window = json.loads(params.get_param('ke_amazon_sync.orders_import_window') or '{}')
                # I marketplace di questo import sono quelli in coda (scelti nel wizard, o tutti gli attivi):
                # anche il report articoli-ordine si chiede solo per loro.
                queued = [int(i) for i in (params.get_param(
                    'ke_amazon_sync.orders_import_marketplace_queue') or '').split(',') if i]
                all_marketplaces = env['ke.amazon.marketplace'].browse(queued).exists() if queued else \
                    env['ke.amazon.marketplace'].search([('active', '=', True)])
                iso = '%Y-%m-%dT%H:%M:%SZ'
                data_end_time = window.get('created_before') or \
                    fields.Datetime.now().replace(tzinfo=timezone.utc).strftime(iso)
                # Report per data d'ordine: con l'import incrementale si parte 3 giorni prima (un ordine nuovo
                # creato prima, se manca nel report, prende le righe con getOrderItems).
                report_start = window.get('created_after') or (
                    datetime.strptime(window['last_updated_after'], iso) - timedelta(days=3)).strftime(iso)

                report_client = SpApiClient(env, marketplace_id=all_marketplaces[0].marketplace_id)
                report_id = report_client.request_orders_report(
                    report_start, data_end_time,
                    marketplace_ids=all_marketplaces.mapped('marketplace_id'),
                )
                msg = f'Report articoli-ordine richiesto (ID: {report_id}). In attesa...'
                log_rec._progress_set(phase='Attesa del report di Amazon')
                SyncLog._append_log_line(log_rec, msg)

                document_id = None
                deadline = time.monotonic() + SyncLog._REPORT_POLL_MAX_MINUTES * 60
                while time.monotonic() < deadline:
                    time.sleep(SyncLog._REPORT_POLL_INTERVAL_S)
                    document_id = report_client.check_report_ready(report_id)
                    if document_id:
                        break
                if not document_id:
                    raise RuntimeError(
                        f'Report articoli-ordine {report_id} non pronto dopo '
                        f'{SyncLog._REPORT_POLL_MAX_MINUTES} minuti di attesa.'
                    )

                rows = report_client.download_report_rows(document_id)
                items_by_order_id = {}
                for row in rows:
                    order_id = row.get('amazon-order-id', '')
                    if order_id:
                        items_by_order_id.setdefault(order_id, []).append(row)
                msg = (f'Report scaricato: {len(rows)} righe articolo per '
                       f'{len(items_by_order_id)} ordini distinti.')
                # Avanzamento: il report ha gli ordini creati nella finestra, quindi è il totale
                # solo per un import per data di creazione (periodo, ultimi N giorni). L'incrementale
                # ("cambiati da") legge il report da 3 giorni prima: lì il totale non si conosce.
                log_rec._progress_set(
                    total=SyncLog._orders_report_total(items_by_order_id, all_marketplaces)
                    if window.get('created_after') else 0, phase='')
                SyncLog._append_log_line(log_rec, msg)
                marketplaces_count = len(all_marketplaces)

                while True:
                    if params.get_param('ke_amazon_sync.orders_import_state') != 'running':
                        _log.info('Thread import_orders: fermato dall\'esterno, esco senza completare.')
                        return

                    marketplace = SyncLog._orders_import_pop_marketplace(params)
                    if not marketplace:
                        break
                    left = len([i for i in (params.get_param(
                        'ke_amazon_sync.orders_import_marketplace_queue') or '').split(',') if i])
                    log_rec._progress_set(phase=f'{marketplace.name} '
                                                f'({max(1, marketplaces_count - left)}/{marketplaces_count})')
                    env.cr.commit()

                    client = SpApiClient(env, marketplace_id=marketplace.marketplace_id)
                    engine = SyncEngine(env, client)

                    next_token = None
                    while True:
                        orders, next_token = engine.fetch_orders_page(next_token=next_token, **window)
                        offset = 0
                        while offset is not None and orders:
                            offset = engine.import_orders_chunk(
                                log_rec, orders, offset, items_by_order_id=items_by_order_id,
                            )
                            env.cr.commit()
                        if not next_token:
                            break

                    msg = f'Import completato per {marketplace.name} ({marketplace.code}).'
                    SyncLog._append_log_line(log_rec, msg)
                    params.set_param('ke_amazon_sync.orders_import_current_marketplace_id', '')
                    env.cr.commit()

                SyncLog._finish_import_orders(log_rec)
            except Exception as exc:
                _log.error('Thread import_orders fallito: %s', exc, exc_info=True)
                log_rec.write({'state': 'error', 'error_summary': str(exc), 'end_date': fields.Datetime.now()})
                params.set_param('ke_amazon_sync.orders_import_state', 'idle')
                env.cr.commit()

    @api.model
    def _orders_report_total(self, items_by_order_id, marketplaces):
        """
        Ordini del report da elaborare in questo import (2026-12-31): il report porta gli ordini di tutti i
        marketplace dell'account, si contano solo quelli dei marketplace in coda (colonna sales-channel).
        0 (totale non noto) se un marketplace non ha un sales-channel noto o il report non ha la colonna.
        Senza gli ordini "Pending" (colonna order-status, 2026-12-31): l'Orders API non li passa all'import
        (vedi SyncEngine._ORDER_STATUSES), quindi non diventerebbero mai elaborati.
        """
        channels = {m._sales_channel() for m in marketplaces}
        if not channels or None in channels:
            return 0
        rows = [r for items in items_by_order_id.values() for r in items[:1]]
        if not rows or not any('sales-channel' in r for r in rows):
            return 0
        return sum(1 for r in rows if (r.get('sales-channel') or '').strip().lower() in channels
                   and (r.get('order-status') or '').strip().lower() != 'pending')

    def _orders_import_pop_marketplace(self, params):
        """
        Estrae il prossimo marketplace dalla coda (orders_import_marketplace_queue)
        e lo imposta come corrente. Ritorna il record ke.amazon.marketplace, o
        un recordset vuoto se la coda è esaurita (import completo su tutti i
        marketplace attivi).
        """
        queue_s = params.get_param('ke_amazon_sync.orders_import_marketplace_queue', '')
        queue_ids = [int(i) for i in queue_s.split(',') if i]
        if not queue_ids:
            return self.env['ke.amazon.marketplace']
        next_id, rest = queue_ids[0], queue_ids[1:]
        params.set_param('ke_amazon_sync.orders_import_marketplace_queue',
                          ','.join(str(i) for i in rest))
        params.set_param('ke_amazon_sync.orders_import_current_marketplace_id', str(next_id))
        return self.env['ke.amazon.marketplace'].browse(next_id)

    def _finish_import_orders(self, log_rec):
        """
        Chiude l'import ordini: coda marketplace esaurita. Import incrementale senza errori: il prossimo
        riparte dall'inizio di questo (con errori si rilegge la stessa finestra, senza doppioni).
        """
        log_rec.write({'state': 'done', 'end_date': fields.Datetime.now()})
        params = self.env['ir.config_parameter'].sudo()
        if params.get_param('ke_amazon_sync.orders_import_incremental') and not log_rec.products_error:
            params.set_param(self._ORDERS_CURSOR, params.get_param('ke_amazon_sync.orders_import_started_at'))
        params.set_param('ke_amazon_sync.orders_import_state', 'idle')
        self.env.cr.commit()
        try:
            self._after_orders_imported(log_rec)
        except Exception as exc:
            self.env.cr.rollback()
            _log.error('Dopo l\'import ordini Amazon: %s', exc, exc_info=True)

    def _after_orders_imported(self, log_rec):
        """
        Punto di aggancio (2026-12-23): import ordini Amazon finito. Qui niente; in
        ke_amazon_prestashop la sync quantità del sito, se ha creato ordini.
        """

    # ------------------------------------------------------------------
    # Sync Giacenze FBA
    # ------------------------------------------------------------------

    def _describe_fba_sync_warehouses(self, marketplaces):
        """
        Riga di log iniziale della sync giacenze FBA — raggruppa i marketplace
        per magazzino FBA EFFETTIVO (marketplace.get_fba_warehouse(), con
        fallback al Magazzino FBA aziendale), invece di affermare sempre "Pan-EU
        pooled, stesso magazzino per tutti" a prescindere dalla configurazione
        reale. Trovato dal vivo il 2026-10-29: il messaggio era statico e
        mentiva su un giro con UK ancora privo di un magazzino FBA dedicato
        (fallback sullo stesso magazzino di IT/ES/FR) — fuorviante proprio nel
        caso che più conta segnalare. Nessun magazzino configurato per un
        marketplace (né proprio né aziendale) è un gruppo a sé, visibile come
        tale invece di sparire silenziosamente nel fallback.
        """
        by_warehouse = {}
        order = []
        for marketplace in marketplaces:
            warehouse = marketplace.get_fba_warehouse()
            key = warehouse.id if warehouse else False
            if key not in by_warehouse:
                by_warehouse[key] = (warehouse, self.env['ke.amazon.marketplace'])
                order.append(key)
            warehouse, group = by_warehouse[key]
            by_warehouse[key] = (warehouse, group | marketplace)

        parts = []
        for key in order:
            warehouse, group = by_warehouse[key]
            wh_label = warehouse.name if warehouse else 'NESSUNO (non configurato)'
            parts.append(f'{", ".join(group.mapped("code"))} → {wh_label}')

        return (
            f'Avvio sync giacenze FBA su {len(marketplaces)} marketplace: '
            f'{", ".join(marketplaces.mapped("code"))}. Magazzino FBA per gruppo: '
            + '; '.join(parts) + '.'
        )

    def action_start_sync_fba_quantities(self, name_prefix='Sync Giacenze FBA'):
        """
        Avvia la sincronizzazione delle giacenze FBA da Amazon verso Odoo in un
        thread di background (stesso pattern di _thread_seed_fbm_stock ecc. in
        res_config_settings.py), non tramite cron a pagine: il nextToken
        restituito dall'Inventory API scade in pochi minuti, quindi se le
        pagine venissero richieste a distanza di tick di cron (ogni 2 min) il
        token risulterebbe già scaduto ("Next token is invalid or expired").
        Un thread continua a scorrere le pagine senza pause tra una chiamata e
        l'altra (a parte il rate-limit di ~0.5s), e non è soggetto al limite
        di tempo reale del cron perché non è un thread cron.
        """
        from odoo.exceptions import UserError

        params = self.env['ir.config_parameter'].sudo()
        if params.get_param('ke_amazon_sync.fba_sync_state') == 'running':
            log_id = int(params.get_param('ke_amazon_sync.fba_sync_log_id', '0') or 0)
            if log_id and self.browse(log_id).exists():
                return {
                    'type': 'ir.actions.act_window',
                    'res_model': self._name,
                    'res_id': log_id,
                    'view_mode': 'form',
                    'target': 'current',
                }

        other = self._other_running_sync('fba_sync_state')
        if other:
            raise UserError(self._busy_message('Sync giacenze FBA non avviata', other))

        marketplaces = self.env['ke.amazon.marketplace'].search([('active', '=', True)])
        if not marketplaces:
            raise UserError(
                'Nessun marketplace attivo. Usa "Rileva marketplace attivi" '
                '(Impostazioni → Amazon) o attivane uno a mano.'
            )

        log_rec = self.create({
            'name': f'{name_prefix} — {fields.Datetime.now().strftime("%d/%m/%Y %H:%M")}',
            'sync_type': 'sync_fba',
            'state': 'running',
            'start_date': fields.Datetime.now(),
            'log_lines': self._describe_fba_sync_warehouses(marketplaces),
        })
        params.set_param('ke_amazon_sync.fba_sync_state', 'running')
        params.set_param('ke_amazon_sync.fba_sync_log_id', str(log_rec.id))
        self.env.cr.commit()

        self._start_fba_sync_thread(log_rec.id)

        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': log_rec.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def _start_fba_sync_thread(self, log_id):
        import threading
        db = self.env.cr.dbname
        uid = self.env.uid
        ctx = dict(self.env.context)
        t = threading.Thread(
            target=self._thread_sync_fba_quantities,
            args=(db, uid, ctx, log_id),
            daemon=True,
        )
        t.start()

    # Se il nextToken risulta scaduto/non valido nonostante l'elaborazione
    # continua (es. una pagina particolarmente lenta), ripartiamo da capo
    # invece di fallire l'intera sync: l'aggiornamento quantità è idempotente,
    # quindi rielaborare pagine già fatte è solo tempo perso, non un errore.
    # Limitato a poche ripartenze per non girare all'infinito se la causa
    # fosse in realtà un altro problema permanente.
    _FBA_SYNC_MAX_TOKEN_RESTARTS = 5

    def _thread_sync_fba_quantities(self, db, uid, ctx, log_id):
        from odoo import api as odoo_api
        from odoo.modules.registry import Registry as odoo_registry

        with odoo_registry(db).cursor() as cr:
            env = odoo_api.Environment(cr, uid, ctx)
            log_rec = env['ke.amazon.sync.log'].browse(log_id)
            params = env['ir.config_parameter'].sudo()
            marketplaces = env['ke.amazon.marketplace'].search([('active', '=', True)])
            try:
                # Fase 3 multi-marketplace (inventario FBA Pan-EU pooled, confermato
                # dall'utente): un giro completo di pagine per ogni marketplace attivo,
                # tutti riconciliati sullo stesso, unico magazzino FBA — vedi il
                # commento in sync_fba_quantities_page. page_token/token_restarts
                # sono resettati ad ogni marketplace (ognuno ha la propria paginazione
                # SP-API indipendente).
                # Un solo giro per magazzino FBA (2026-11-11): Amazon restituisce lo
                # stesso inventario a tutti i marketplace dello stesso pool — anche a
                # UK, verificato su odoo_prod (6.740 ASIN e 894 offerte usato identici
                # a IT/ES/FR) — quindi rileggerlo per ogni marketplace era solo tempo
                # perso, e con un magazzino dedicato a torto (UK → FBAUK) contava la
                # stessa merce due volte.
                warehouses_done = set()
                for marketplace in marketplaces:
                    warehouse = marketplace.get_fba_warehouse()
                    if warehouse and warehouse.id in warehouses_done:
                        env['ke.amazon.sync.log']._append_log_line(
                            log_rec, f'[{marketplace.code}] Stesso magazzino FBA ({warehouse.name}) già aggiornato: '
                                     f'inventario non riletto.')
                        continue
                    warehouses_done.add(warehouse.id if warehouse else None)
                    client = SpApiClient(env, marketplace_id=marketplace.marketplace_id)
                    engine = SyncEngine(env, client)
                    page_token = None
                    token_restarts = 0
                    # Accumulatore {asin: qty totale} per l'intero marketplace —
                    # sync_fba_quantities_page lo muta in place e riconcilia solo
                    # sull'ultima pagina (vedi il suo commento per il motivo:
                    # aggregare per ASIN, non per SKU). Va azzerato insieme a
                    # page_token quando si riparte da capo per un token scaduto,
                    # altrimenti le pagine già viste prima del riavvio verrebbero
                    # sommate due volte.
                    asin_totals = {}
                    while True:
                        try:
                            new_page_token = engine.sync_fba_quantities_page(log_rec, page_token, asin_totals)
                        except Exception as exc:
                            msg = str(exc).lower()
                            is_token_error = 'token' in msg and ('expired' in msg or 'invalid' in msg)
                            if is_token_error and token_restarts < self._FBA_SYNC_MAX_TOKEN_RESTARTS:
                                token_restarts += 1
                                _log.warning(
                                    'sync_fba [%s]: nextToken scaduto/non valido, riparto dalla '
                                    'prima pagina (tentativo %d/%d): %s',
                                    marketplace.code, token_restarts,
                                    self._FBA_SYNC_MAX_TOKEN_RESTARTS, exc,
                                )
                                page_token = None
                                asin_totals = {}
                                continue
                            raise
                        if not new_page_token:
                            break
                        page_token = new_page_token
                log_rec.write({'state': 'done', 'end_date': fields.Datetime.now()})
            except Exception as exc:
                _log.error('Thread sync_fba_quantities fallito: %s', exc, exc_info=True)
                log_rec.write({'state': 'error', 'error_summary': str(exc),
                               'end_date': fields.Datetime.now()})
            finally:
                params.set_param('ke_amazon_sync.fba_sync_state', 'idle')
                params.set_param('ke_amazon_sync.fba_sync_log_id', '')
                cr.commit()

    def _cron_sync_fba_quantities_store(self):
        """
        Avvia automaticamente una nuova sync giacenze FBA, se non ce n'è già una
        in corso. Schedulata periodicamente (ogni N ore) — stesso pattern di
        action_start_reconcile/_cron_import_orders_store, ma qui la sync vera e
        propria gira in un thread di background (vedi action_start_sync_fba_quantities),
        non in ulteriori cron a pagine.
        """
        params = self.env['ir.config_parameter'].sudo()
        if params.get_param('ke_amazon_sync.fba_sync_state') == 'running':
            _log.info('Sync giacenze FBA già in corso, salto avvio automatico.')
            return
        other = self._other_running_sync('fba_sync_state')
        if other:
            # Riprova al prossimo giro del cron, senza errori.
            _log.info('Sync giacenze FBA automatica rimandata: "%s" in corso.', other)
            return
        client = SpApiClient(self.env)
        try:
            client.validate_credentials()
        except ValueError:
            _log.warning('Cron sync_fba_store saltato: credenziali SP-API non configurate.')
            return
        if not self.env['ke.amazon.marketplace'].search([('active', '=', True)]):
            _log.warning('Cron sync_fba_store saltato: nessun marketplace attivo.')
            return
        self.action_start_sync_fba_quantities(name_prefix='Sync Giacenze FBA (automatico)')

    # ------------------------------------------------------------------
    # Download immagini mancanti
    # ------------------------------------------------------------------

    def _start_image_download(self, name_prefix):
        """
        Avvia "Scarica immagini mancanti" in background, se non ce n'è già uno
        in corso e le credenziali ci sono. Ritorna il log creato, o None.
        Usato dal cron "Download Immagini Mancanti" (se attivato).
        """
        params = self.env['ir.config_parameter'].sudo()
        if params.get_param('ke_amazon_sync.download_images_state') == 'running':
            _log.info('Download immagini già in corso, salto avvio automatico.')
            return None
        try:
            SpApiClient(self.env).validate_credentials()
        except ValueError:
            _log.warning('Download immagini non avviato: credenziali SP-API non configurate.')
            return None
        log_rec = self.create({
            'name': f'{name_prefix} — {fields.Datetime.now().strftime("%d/%m/%Y %H:%M")}',
            'sync_type': 'download_images',
            'state': 'running',
            'start_date': fields.Datetime.now(),
        })
        params.set_param('ke_amazon_sync.download_images_state', 'running')
        self.env.cr.commit()
        self.env['res.config.settings']._start_thread('_thread_download_images', log_rec.id)
        return log_rec

    def _cron_download_images_store(self):
        """
        Avvia automaticamente il download delle immagini mancanti, se non ce
        n'è già uno in corso. Schedulata periodicamente — stesso pattern di
        _cron_sync_fba_quantities_store, ma qui il lavoro vero e proprio gira
        nel thread già usato dal pulsante manuale "Scarica immagini mancanti"
        (Impostazioni → Amazon Seller Central), riusato tale e quale.
        Scarica solo per i prodotti che ancora non hanno un'immagine — non
        ricontrolla quelle già scaricate (vedi download_missing_images).
        """
        self._start_image_download('Download immagini mancanti (automatico)')

    # ------------------------------------------------------------------
    # Import Resi Amazon
    # ------------------------------------------------------------------

    def _cron_returns_store(self):
        """
        Avvia ogni giorno l'import dei resi degli ultimi N giorni
        (ke_amazon_sync.returns_days_back, 30 se non impostato), se non ce
        n'è già uno in corso. Stesso pattern di _cron_fnsku_import_store.
        Rilanciarlo è innocuo: i resi già registrati si riconoscono dalla
        chiave e si saltano.
        """
        params = self.env['ir.config_parameter'].sudo()
        if params.get_param('ke_amazon_sync.returns_state') == 'running':
            _log.info('Import resi già in corso, salto avvio automatico.')
            return
        client = SpApiClient(self.env)
        try:
            client.validate_credentials()
        except ValueError:
            _log.warning('Cron returns_store saltato: credenziali SP-API non configurate.')
            return
        if not self.env['ke.amazon.marketplace'].search([('active', '=', True)]):
            _log.warning('Cron returns_store saltato: nessun marketplace attivo.')
            return
        self.action_start_returns_report(name_prefix='Import Resi Amazon (automatico)')

    def action_start_returns_report(self, name_prefix='Import Resi Amazon'):
        """Avvia l'import dei resi cliente FBA degli ultimi N giorni, uno per
        ogni marketplace attivo (stessa coda del full import/riconciliazione:
        il report resi è per-marketplace su SP-API)."""
        from datetime import timedelta, timezone
        from odoo.exceptions import UserError

        params = self.env['ir.config_parameter'].sudo()
        if params.get_param('ke_amazon_sync.returns_state') == 'running':
            log_id = int(params.get_param('ke_amazon_sync.returns_log_id', '0') or 0)
            if log_id and self.browse(log_id).exists():
                return {
                    'type': 'ir.actions.act_window',
                    'res_model': self._name,
                    'res_id': log_id,
                    'view_mode': 'form',
                    'target': 'current',
                }

        marketplaces = self.env['ke.amazon.marketplace'].search([('active', '=', True)])
        if not marketplaces:
            raise UserError(
                'Nessun marketplace attivo. Usa "Rileva marketplace attivi" '
                '(Impostazioni → Amazon) o attivane uno a mano.'
            )

        days_back = int(params.get_param('ke_amazon_sync.returns_days_back', '30'))
        data_start_time = (
            fields.Datetime.now().replace(tzinfo=timezone.utc) - timedelta(days=days_back)
        ).strftime('%Y-%m-%dT%H:%M:%SZ')

        log_rec = self.create({
            'name': f'{name_prefix} — {fields.Datetime.now().strftime("%d/%m/%Y %H:%M")}',
            'sync_type': 'returns',
            'state': 'running',
            'start_date': fields.Datetime.now(),
            'log_lines': f'Richiesta report resi degli ultimi {days_back} giorni (da {data_start_time[:10]}) '
                         f'su {len(marketplaces)} marketplace: {", ".join(marketplaces.mapped("code"))}.',
        })
        params.set_param('ke_amazon_sync.returns_state', 'running')
        params.set_param('ke_amazon_sync.returns_log_id', str(log_rec.id))
        params.set_param('ke_amazon_sync.returns_data_start_time', data_start_time)
        params.set_param('ke_amazon_sync.returns_marketplace_queue',
                          ','.join(str(i) for i in marketplaces.ids))
        params.set_param('ke_amazon_sync.returns_current_marketplace_id', '')
        self.env.cr.commit()

        self._start_thread('_thread_returns', log_rec.id)

        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': log_rec.id,
            'view_mode': 'form',
            'target': 'current',
        }

    @api.model
    def _thread_returns(self, db, uid, ctx, log_id):
        """
        Sostituisce il vecchio cron a tick (_cron_returns_chunk, rimosso):
        un unico thread continuo che scorre tutti i marketplace in coda,
        stesso schema di _thread_full_import/_thread_reconcile (crea report
        → poll stretto → scarica → elabora, senza attendere nulla tra un
        marketplace e l'altro). 'data_start_time' è calcolato una volta sola
        da action_start_returns_report (relativo a "adesso", non a un
        marketplace specifico) e riletto qui dal parametro.
        """
        from odoo import api as odoo_api
        from odoo.modules.registry import Registry as odoo_registry
        from odoo.addons.ke_amazon_sync.services.sp_api_client import SpApiClient
        from odoo.addons.ke_amazon_sync.services.sync_engine import SyncEngine
        import time

        with odoo_registry(db).cursor() as cr:
            env = odoo_api.Environment(cr, uid, ctx)
            SyncLog = env['ke.amazon.sync.log']
            log_rec = SyncLog.browse(log_id)
            params = env['ir.config_parameter'].sudo()
            try:
                data_start_time = params.get_param('ke_amazon_sync.returns_data_start_time', '')

                while True:
                    if params.get_param('ke_amazon_sync.returns_state') != 'running':
                        _log.info('Thread returns: fermato dall\'esterno, esco senza completare.')
                        return

                    marketplace = SyncLog._returns_pop_marketplace(params)
                    if not marketplace:
                        break
                    env.cr.commit()

                    client = SpApiClient(env, marketplace_id=marketplace.marketplace_id)
                    engine = SyncEngine(env, client)

                    report_id = client.request_returns_report(data_start_time)
                    msg = f'[{marketplace.code}] Report resi richiesto (ID: {report_id}). In attesa...'
                    SyncLog._append_log_line(log_rec, msg)

                    document_id = None
                    deadline = time.monotonic() + SyncLog._REPORT_POLL_MAX_MINUTES * 60
                    while time.monotonic() < deadline:
                        time.sleep(SyncLog._REPORT_POLL_INTERVAL_S)
                        document_id = client.check_report_ready(report_id)
                        if document_id:
                            break
                    if not document_id:
                        raise RuntimeError(
                            f'Report resi {report_id} ({marketplace.code}) non pronto dopo '
                            f'{SyncLog._REPORT_POLL_MAX_MINUTES} minuti di attesa.'
                        )

                    rows = client.download_report_rows(document_id)
                    msg = f'[{marketplace.code}] Report scaricato: {len(rows)} resi totali. Abbinamento...'
                    SyncLog._append_log_line(log_rec, msg)

                    matched, not_found, errors = engine.process_returns_report_rows(log_rec, rows)
                    _log.info('[%s] Import resi: %d abbinati, %d ordini non trovati, %d errori',
                              marketplace.code, matched, not_found, errors)

                    msg = f'Import resi completato per {marketplace.name} ({marketplace.code}).'
                    SyncLog._append_log_line(log_rec, msg)
                    params.set_param('ke_amazon_sync.returns_current_marketplace_id', '')
                    env.cr.commit()

                SyncLog._finish_returns(log_rec)
            except Exception as exc:
                _log.error('Thread returns fallito: %s', exc, exc_info=True)
                log_rec.write({'state': 'error', 'error_summary': str(exc), 'end_date': fields.Datetime.now()})
                params.set_param('ke_amazon_sync.returns_state', 'idle')
                env.cr.commit()

    def _returns_pop_marketplace(self, params):
        """
        Estrae il prossimo marketplace dalla coda (returns_marketplace_queue)
        e lo imposta come corrente. Ritorna il record ke.amazon.marketplace,
        o un recordset vuoto se la coda è esaurita (import resi completo su
        tutti i marketplace attivi).
        """
        queue_s = params.get_param('ke_amazon_sync.returns_marketplace_queue', '')
        queue_ids = [int(i) for i in queue_s.split(',') if i]
        if not queue_ids:
            return self.env['ke.amazon.marketplace']
        next_id, rest = queue_ids[0], queue_ids[1:]
        params.set_param('ke_amazon_sync.returns_marketplace_queue',
                          ','.join(str(i) for i in rest))
        params.set_param('ke_amazon_sync.returns_current_marketplace_id', str(next_id))
        return self.env['ke.amazon.marketplace'].browse(next_id)

    def _finish_returns(self, log_rec):
        """Chiude l'import resi: coda marketplace esaurita."""
        log_rec.write({'state': 'done', 'end_date': fields.Datetime.now()})
        params = self.env['ir.config_parameter'].sudo()
        params.set_param('ke_amazon_sync.returns_state', 'idle')
        params.set_param('ke_amazon_sync.returns_log_id', '')
        self.env.cr.commit()

    # ------------------------------------------------------------------
    # Import FNSKU
    # ------------------------------------------------------------------

    def action_start_fnsku_import(self, name_prefix='Import FNSKU', parent_log=None):
        """
        Avvia l'import FNSKU (report GET_FBA_MYI_ALL_INVENTORY_DATA), uno per
        ogni marketplace attivo — stessa coda del full import/riconciliazione/
        resi. L'FNSKU non è un dato fisso: Amazon ne genera uno nuovo ogni
        volta che cambia lo SKU venditore collegato — cosa che succede qui ad
        ogni riassegnazione SKU al rifornimento (es. 'PFS-1234' → 'PFS-1234+',
        vedi reconcile_from_report_rows). Per questo esiste anche
        _cron_fnsku_import_store, per tenerlo aggiornato da solo invece di
        doverlo rilanciare a mano dopo ogni riconciliazione.
        Come per la sync giacenze FBA (inventario Pan-EU pooled, confermato
        dall'utente), l'FNSKU è legato alla stessa etichetta fisica pooled:
        nessun gating primario/secondario, ogni marketplace attivo la
        riconferma (vedi process_fnsku_report_rows). Stesso rischio noto per
        UK/US non pooled, vedi TASK.md.
        """
        from odoo.exceptions import UserError

        params = self.env['ir.config_parameter'].sudo()
        if params.get_param('ke_amazon_sync.fnsku_import_state') == 'running':
            log_id = int(params.get_param('ke_amazon_sync.fnsku_import_log_id', '0') or 0)
            if log_id and self.browse(log_id).exists():
                return {
                    'type': 'ir.actions.act_window',
                    'res_model': self._name,
                    'res_id': log_id,
                    'view_mode': 'form',
                    'target': 'current',
                }

        marketplaces = self.env['ke.amazon.marketplace'].search([('active', '=', True)])
        if not marketplaces:
            raise UserError(
                'Nessun marketplace attivo. Usa "Rileva marketplace attivi" '
                '(Impostazioni → Amazon) o attivane uno a mano.'
            )

        log_rec = self.create({
            'name': f'{name_prefix} — {fields.Datetime.now().strftime("%d/%m/%Y %H:%M")}',
            'sync_type': 'import_fnsku',
            'state': 'running',
            'parent_log_id': parent_log.id if parent_log else False,
            'start_date': fields.Datetime.now(),
            'log_lines': f'Richiesta report inventario FBA (GET_FBA_MYI_ALL_INVENTORY_DATA) '
                         f'su {len(marketplaces)} marketplace: {", ".join(marketplaces.mapped("code"))}.',
        })
        params.set_param('ke_amazon_sync.fnsku_import_state', 'running')
        params.set_param('ke_amazon_sync.fnsku_import_log_id', str(log_rec.id))
        params.set_param('ke_amazon_sync.fnsku_import_marketplace_queue',
                          ','.join(str(i) for i in marketplaces.ids))
        params.set_param('ke_amazon_sync.fnsku_import_current_marketplace_id', '')
        self.env.cr.commit()

        self._start_thread('_thread_fnsku_import', log_rec.id)

        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': log_rec.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def _cron_fnsku_import_store(self):
        """
        Avvia automaticamente un nuovo import FNSKU, se non ce n'è già uno in
        corso. Schedulata periodicamente — stesso pattern di
        _cron_sync_fba_quantities_store: qui c'è in più il motivo per cui serve
        essere periodica e non solo manuale, vedi action_start_fnsku_import.
        """
        params = self.env['ir.config_parameter'].sudo()
        if params.get_param('ke_amazon_sync.fnsku_import_state') == 'running':
            _log.info('Import FNSKU già in corso, salto avvio automatico.')
            return
        client = SpApiClient(self.env)
        try:
            client.validate_credentials()
        except ValueError:
            _log.warning('Cron fnsku_import_store saltato: credenziali SP-API non configurate.')
            return
        if not self.env['ke.amazon.marketplace'].search([('active', '=', True)]):
            _log.warning('Cron fnsku_import_store saltato: nessun marketplace attivo.')
            return
        self.action_start_fnsku_import(name_prefix='Import FNSKU (automatico)')

    @api.model
    def _thread_fnsku_import(self, db, uid, ctx, log_id):
        """
        Sostituisce il vecchio cron a tick (_cron_fnsku_import_chunk, rimosso):
        un unico thread continuo che scorre tutti i marketplace in coda,
        stesso schema di _thread_full_import/_thread_reconcile/_thread_returns.
        """
        from odoo import api as odoo_api
        from odoo.modules.registry import Registry as odoo_registry
        from odoo.addons.ke_amazon_sync.services.sp_api_client import SpApiClient
        from odoo.addons.ke_amazon_sync.services.sync_engine import SyncEngine
        import time

        with odoo_registry(db).cursor() as cr:
            env = odoo_api.Environment(cr, uid, ctx)
            SyncLog = env['ke.amazon.sync.log']
            log_rec = SyncLog.browse(log_id)
            params = env['ir.config_parameter'].sudo()
            try:
                while True:
                    if params.get_param('ke_amazon_sync.fnsku_import_state') != 'running':
                        _log.info('Thread fnsku_import: fermato dall\'esterno, esco senza completare.')
                        return

                    marketplace = SyncLog._fnsku_import_pop_marketplace(params)
                    if not marketplace:
                        break
                    env.cr.commit()

                    client = SpApiClient(env, marketplace_id=marketplace.marketplace_id)
                    engine = SyncEngine(env, client)

                    report_id = client.request_fnsku_report()
                    msg = f'[{marketplace.code}] Report FNSKU richiesto (ID: {report_id}). In attesa...'
                    SyncLog._append_log_line(log_rec, msg)

                    document_id = None
                    deadline = time.monotonic() + SyncLog._REPORT_POLL_MAX_MINUTES * 60
                    while time.monotonic() < deadline:
                        time.sleep(SyncLog._REPORT_POLL_INTERVAL_S)
                        document_id = client.check_report_ready(report_id)
                        if document_id:
                            break
                    if not document_id:
                        raise RuntimeError(
                            f'Report FNSKU {report_id} ({marketplace.code}) non pronto dopo '
                            f'{SyncLog._REPORT_POLL_MAX_MINUTES} minuti di attesa.'
                        )

                    rows = client.download_report_rows(document_id)
                    msg = f'[{marketplace.code}] Report scaricato: {len(rows)} righe totali. Abbinamento per SKU...'
                    SyncLog._append_log_line(log_rec, msg)

                    matched, not_found, errors = engine.process_fnsku_report_rows(log_rec, rows)
                    _log.info('[%s] Import FNSKU: %d abbinati, %d SKU non trovati, %d errori',
                              marketplace.code, matched, not_found, errors)

                    msg = f'Import FNSKU completato per {marketplace.name} ({marketplace.code}).'
                    SyncLog._append_log_line(log_rec, msg)
                    if log_rec.parent_log_id:
                        SyncLog._append_log_line(
                            log_rec.parent_log_id,
                            f'[{marketplace.code}] Import FNSKU: {matched} abbinati, '
                            f'{not_found} SKU non trovati, {errors} errori.',
                        )
                    params.set_param('ke_amazon_sync.fnsku_import_current_marketplace_id', '')
                    env.cr.commit()

                SyncLog._finish_fnsku_import(log_rec)
            except Exception as exc:
                _log.error('Thread fnsku_import fallito: %s', exc, exc_info=True)
                log_rec.write({'state': 'error', 'error_summary': str(exc), 'end_date': fields.Datetime.now()})
                params.set_param('ke_amazon_sync.fnsku_import_state', 'idle')
                env.cr.commit()
                SyncLog._close_parent_log(log_rec, error=str(exc))

    def _fnsku_import_pop_marketplace(self, params):
        """
        Estrae il prossimo marketplace dalla coda (fnsku_import_marketplace_queue)
        e lo imposta come corrente. Ritorna il record ke.amazon.marketplace, o
        un recordset vuoto se la coda è esaurita (import FNSKU completo su
        tutti i marketplace attivi).
        """
        queue_s = params.get_param('ke_amazon_sync.fnsku_import_marketplace_queue', '')
        queue_ids = [int(i) for i in queue_s.split(',') if i]
        if not queue_ids:
            return self.env['ke.amazon.marketplace']
        next_id, rest = queue_ids[0], queue_ids[1:]
        params.set_param('ke_amazon_sync.fnsku_import_marketplace_queue',
                          ','.join(str(i) for i in rest))
        params.set_param('ke_amazon_sync.fnsku_import_current_marketplace_id', str(next_id))
        return self.env['ke.amazon.marketplace'].browse(next_id)

    def _finish_fnsku_import(self, log_rec):
        """Chiude l'import FNSKU: coda marketplace esaurita."""
        log_rec.write({'state': 'done', 'end_date': fields.Datetime.now()})
        params = self.env['ir.config_parameter'].sudo()
        params.set_param('ke_amazon_sync.fnsku_import_state', 'idle')
        params.set_param('ke_amazon_sync.fnsku_import_log_id', '')
        self.env.cr.commit()
        self._close_parent_log(log_rec)
