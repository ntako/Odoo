"""
Schermata "Attività in corso" (2026-12-29): le sincronizzazioni in corso o in coda
di tutti i modelli che ereditano ke.sync.progress.mixin, e quelle finite nelle
ultime ore. Non conosce i modelli: li trova nel registro.
"""
import logging
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError

_log = logging.getLogger(__name__)

MIXIN = 'ke.sync.progress.mixin'
RECENT_HOURS = 6


class KeSyncActivity(models.AbstractModel):
    _name = 'ke.sync.activity'
    _description = 'Attività in corso (sincronizzazioni)'

    @api.model
    def _progress_models(self):
        """Modelli (non astratti) che ereditano il mixin, anche indirettamente."""
        names, todo = [], list(self.env.registry[MIXIN]._inherit_children)
        while todo:
            name = todo.pop(0)
            if name in names or name not in self.env:
                continue
            names.append(name)
            todo.extend(self.env.registry[name]._inherit_children)
        return [n for n in names if not self.env[n]._abstract]

    @api.model
    def get_activities(self):
        """Dati per la schermata: in corso, finite di recente, ora dell'aggiornamento."""
        since = fields.Datetime.now() - timedelta(hours=RECENT_HOURS)
        active, recent = [], []
        for name in self._progress_models():
            Model = self.env[name]
            try:
                model_active, model_recent = Model._progress_activity(since)
            except AccessError:
                continue  # utente senza accesso a questi log
            active += model_active
            recent += model_recent
        recent.sort(key=lambda r: r['end_key'], reverse=True)
        now = fields.Datetime.context_timestamp(self, fields.Datetime.now())
        return {
            'active': active,
            'recent': recent[:20],
            'recent_hours': RECENT_HOURS,
            'updated': now.strftime('%H:%M:%S'),
        }
