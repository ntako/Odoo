# ke_sync_progress — Avanzamento delle sincronizzazioni

Modulo base (dipende solo da `base` e `web`, 2026-12-29). Le sincronizzazioni lo usano, non si
conoscono tra loro: `ke_amazon_sync` e `ke_prestashop_sync` dipendono da questo.

## Mixin `ke.sync.progress.mixin`

Per i modelli di log con `state`, `start_date`, `end_date`. Aggiunge:

| Campo | |
|---|---|
| `progress_done` / `progress_total` | Elaborati / Da elaborare (totale 0 = non noto) |
| `progress_phase` | Fase: "Germania (2/4)", "Attesa del report di Amazon", ... |
| `progress_percent`, `progress_eta`, `progress_text` | Calcolati: percentuale, fine stimata (dalla velocità finora), "400 / 1.600" |

- `_progress_set(done=, total=, phase=)` scrive solo i valori dati. **Il commit lo fa chi lavora**, con
  le righe del log: un cursore a parte resterebbe bloccato sulla riga del log, che il processo tiene
  occupata fino al suo commit.
- Da ridefinire: `_progress_app` (nome nella schermata), `_progress_active_states` (default `running`;
  PrestaShop anche `queued`), `_progress_counts()` (Amazon: elaborati dai contatori),
  `_progress_activity()` (PrestaShop: i turni "segue" di un'operazione sono una riga sola).

## Schermata "Attività in corso"

Azione client `ke_sync_progress.action_sync_activity` (menu nelle app Amazon e PrestaShop). Metodo
`ke.sync.activity.get_activities()`: trova nel registro tutti i modelli che ereditano il mixin.

- In corso / in coda: barra, elaborati, fase, inizio, fine stimata, da quanto il log non viene scritto
  (oltre 10 minuti in giallo: "Ferma? Controlla il log").
- Finite nelle ultime 6 ore: stato, fine, durata, contatori.
- Si aggiorna ogni 5 secondi; un errore di rete non apre finestre, riprova al giro dopo.
- Un clic apre il log.

Un modulo nuovo con un log lungo (es. listini fornitori) basta che erediti il mixin e aggiorni
`progress_*` mentre lavora.

## Deploy

Modulo nuovo: `-i ke_sync_progress -u ke_amazon_sync,ke_prestashop_sync` (con il solo `-u` Odoo rifiuta
l'aggiornamento per la dipendenza mancante).
