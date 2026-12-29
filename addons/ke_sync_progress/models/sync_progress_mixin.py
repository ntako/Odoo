"""
Avanzamento dei log di sincronizzazione (2026-12-29, deciso con l'utente).

Un log che eredita questo mixin ha "Elaborati / Da elaborare", una fase
("Germania 2/4", "turno 12") e, mentre gira, la percentuale e la fine stimata.
La schermata "Attività in corso" (sync_activity.py) mostra insieme le attività
di tutti i modelli che lo ereditano, senza sapere quali sono.

Il modello che eredita deve avere i campi state, start_date ed end_date (come i
log Amazon e PrestaShop). I campi si scrivono con la transazione del processo
che lavora, insieme alle righe del log, e il commit lo fa lui: un cursore a
parte resterebbe bloccato sulla riga del log, che quel processo tiene occupata
fino al suo commit.
"""
from datetime import timedelta

from odoo import api, fields, models


class KeSyncProgressMixin(models.AbstractModel):
    _name = 'ke.sync.progress.mixin'
    _description = 'Avanzamento sincronizzazione'

    # Da ridefinire nel modello che eredita.
    _progress_app = ''                      # nome dell'app nella schermata, es. 'Amazon'
    _progress_active_states = ('running',)  # stati "in corso" (o in coda)
    # Senza nessuna scrittura sul log da così tanto, mentre è in corso, lo si segnala.
    _progress_stale_minutes = 10

    progress_done = fields.Integer('Elaborati', copy=False)
    progress_total = fields.Integer('Da elaborare', copy=False)
    progress_phase = fields.Char('Fase', copy=False)
    progress_percent = fields.Float('Avanzamento', compute='_compute_progress', digits=(5, 1))
    progress_eta = fields.Datetime('Fine stimata', compute='_compute_progress')
    progress_text = fields.Char('Elaborati / totale', compute='_compute_progress')

    # ------------------------------------------------------------------
    # Punti da ridefinire
    # ------------------------------------------------------------------

    def _progress_counts(self):
        """(elaborati, totale) di questo log. Totale 0 = non si conosce."""
        self.ensure_one()
        return self.progress_done or 0, self.progress_total or 0

    def _progress_started_at(self):
        """Da quando conta il tempo per la stima della fine."""
        self.ensure_one()
        return self.start_date

    def _progress_is_active(self):
        self.ensure_one()
        return self.state in self._progress_active_states

    # ------------------------------------------------------------------
    # Calcoli
    # ------------------------------------------------------------------

    @api.model
    def _progress_estimate(self, done, total, started, now=None):
        """(percentuale, fine stimata o False) dai numeri dati."""
        if not total:
            return 0.0, False
        percent = min(100.0, 100.0 * done / total)
        if not started or done <= 0 or done >= total:
            return percent, False
        now = now or fields.Datetime.now()
        elapsed = (now - started).total_seconds()
        if elapsed <= 0:
            return percent, False
        return percent, now + timedelta(seconds=elapsed * (total - done) / done)

    @staticmethod
    def _progress_format(done, total):
        def num(n):
            return f'{n:,}'.replace(',', '.')
        if total:
            return f'{num(done)} / {num(total)}'
        return num(done) if done else ''

    @api.depends('progress_done', 'progress_total', 'state', 'start_date')
    def _compute_progress(self):
        now = fields.Datetime.now()
        for rec in self:
            done, total = rec._progress_counts()
            percent, eta = rec._progress_estimate(
                done, total, rec._progress_started_at(), now) if total else (0.0, False)
            rec.progress_percent = percent
            rec.progress_eta = eta if rec._progress_is_active() else False
            rec.progress_text = rec._progress_format(done, total)

    def _progress_set(self, done=None, total=None, phase=None):
        """Scrive l'avanzamento (solo i valori dati). Il commit lo fa chi chiama."""
        vals = {}
        if done is not None:
            vals['progress_done'] = done
        if total is not None:
            vals['progress_total'] = total
        if phase is not None:
            vals['progress_phase'] = phase
        if vals:
            self.write(vals)

    # ------------------------------------------------------------------
    # Righe per "Attività in corso"
    # ------------------------------------------------------------------

    @api.model
    def _progress_activity(self, recent_since):
        """
        (attività in corso, attività finite da recent_since): liste di dict per la
        schermata. Il modello che raggruppa più log in un'attività sola (i turni
        PrestaShop) ridefinisce questo metodo.
        """
        active = self.search([('state', 'in', list(self._progress_active_states))],
                             order='id desc', limit=50)
        recent = self.search([('state', 'not in', list(self._progress_active_states)),
                              ('end_date', '>=', recent_since)], order='end_date desc', limit=20)
        return [r._progress_row() for r in active], [r._progress_row() for r in recent]

    def _progress_row(self, done=None, total=None, started=None, phase=None, name=None, summary=None):
        """Una riga della schermata; i valori dati sostituiscono quelli del log."""
        self.ensure_one()
        own_done, own_total = self._progress_counts()
        done = own_done if done is None else done
        total = own_total if total is None else total
        started = started or self._progress_started_at()
        now = fields.Datetime.now()
        active = self._progress_is_active()
        percent, eta = self._progress_estimate(done, total, started, now)
        idle_s = int((now - self.write_date).total_seconds()) if self.write_date else 0
        states = dict(self._fields['state']._description_selection(self.env))
        return {
            'model': self._name,
            'id': self.id,
            'app': self._progress_app,
            'name': name or self.display_name,
            'state': self.state,
            'state_label': states.get(self.state, self.state),
            'active': active,
            'phase': ((phase if phase is not None else self.progress_phase) or '') if active else '',
            'percent': round(percent, 1),
            'has_total': bool(total),
            'text': self._progress_format(done, total),
            'start': self._progress_local(started),
            'end': self._progress_local(self.end_date) if not active else '',
            'end_key': fields.Datetime.to_string(self.end_date) if self.end_date else '',
            'eta': self._progress_local(eta) if active and eta else '',
            'duration': self._progress_duration(started, self.end_date if not active else now),
            'idle': self._progress_duration_s(idle_s) if active else '',
            'stale': active and self.state == 'running'
            and idle_s > self._progress_stale_minutes * 60,
            'summary': self._progress_summary() if summary is None else summary,
        }

    _progress_summary_fields = (('products_created', 'creati'), ('products_updated', 'aggiornati'),
                                ('products_skipped', 'saltati'), ('products_error', 'errori'))

    def _progress_summary(self):
        """Riassunto dei contatori per le attività finite (creati, aggiornati, ...), anche su più log."""
        parts = []
        for field, label in self._progress_summary_fields:
            value = sum(self.mapped(field)) if field in self._fields else 0
            if value:
                parts.append(f'{self._progress_format(value, 0)} {label}')
        return ', '.join(parts)

    def _progress_local(self, dt):
        if not dt:
            return ''
        return fields.Datetime.context_timestamp(self, dt).strftime('%d/%m %H:%M')

    @classmethod
    def _progress_duration(cls, start, end):
        if not start or not end:
            return ''
        return cls._progress_duration_s(int((end - start).total_seconds()))

    @staticmethod
    def _progress_duration_s(seconds):
        seconds = max(0, seconds)
        if seconds < 60:
            return f'{seconds} s'
        minutes = seconds // 60
        if minutes < 60:
            return f'{minutes} min'
        return f'{minutes // 60} h {minutes % 60:02d} min'
