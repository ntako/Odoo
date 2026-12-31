# KE Statistiche di vendita (ke_sale_stats)

App **Statistiche** (fase 1, 2026-12-29). Non dipende da Amazon né da PrestaShop: i dati di un canale
(commissioni, resi, magazzini) arrivano dal suo modulo ponte (`ke_sale_stats_amazon`).

## Canali
- `ke.sale.channel` (Statistiche → Configurazione → Canali di vendita): Amazon (con commissioni), Sito.
- Ogni team di vendita ha il suo canale (`crm.team.ke_channel_id`, campo nel form del team). Un team senza
  canale lo prende dalle parole di "Riconosci i team dal nome" (all'installazione e ogni sera); i moduli
  ponte assegnano i loro team (marketplace Amazon → Amazon). Canale nuovo = team nuovo + canale, senza codice.
- "Magazzini di vendita" del canale: la loro giacenza è la "Giacenza del canale" (Amazon: FBA e FBM; Sito: il
  primo magazzino, Cavallino). Le ubicazioni con "Merce in viaggio" (`stock.location.ke_stats_transit`,
  es. "FBA/In transito verso Amazon") sono sempre "In viaggio", mai giacenza vendibile.

## Schermate
- **Andamento vendite** (`ke.sale.stats.report`, transiente): l'app lo apre per tutti i canali, per variante,
  periodo 30 giorni; dalla voce di menu si scelgono canali, team, variante/modello, periodo e data. Per riga:
  ordini e pezzi a 7/30/90 giorni (oggi compreso), pezzi al giorno (30 giorni ÷ 30), ricavo, costo,
  commissioni stimate, margine operativo stimato e resi del periodo, giacenza del canale / altri magazzini /
  in viaggio di oggi, livello dei dati (ordini a 90 giorni: <5 insufficienti, 5–9 indicativi, ≥10 analizzabili),
  "Senza costo", "Senza commissione", "Margine calcolabile". Si raggruppa per fornitore, categoria, prodotto.
- **Analisi vendite** (`ke.sale.stats.line`, tabella salvata dal 19.0.1.2.0): una riga per riga d'ordine
  confermata, merci soltanto; pivot e grafico per settimana, canale, prodotto. La voce di menu ricalcola prima gli
  ordini in coda.
- **Giacenze giornaliere** (`ke.sale.stats.stock`): cron "Statistiche: giacenze del giorno" alle 21:30 UTC.

## Regole (decise il 2026-12-29)
- Righe delle vendite salvate in tabella (2026-12-31; prima una vista ricalcolata a ogni lettura, lenta con tutto
  il 2026 importato). La formula è una sola (`ke.sale.stats.line._query`) e si applica per ordine:
  - le modifiche che contano (stato, data, team e valuta dell'ordine; prodotto, quantità, prezzo, costo della riga;
    canale del team, commissioni del canale, categoria/tipo del prodotto; nel ponte marketplace, SKU, resi e stime
    commissioni degli annunci) mettono l'ordine in coda (`ke.sale.stats.queue`, solo SQL);
  - la coda si svuota aprendo Andamento o Analisi vendite e ogni 5 minuti (cron "Statistiche: aggiorna vendite");
  - ogni sera, prima delle giacenze, si ricalcolano tutte le righe (raccoglie ciò che la coda non vede);
  - aggiornando il modulo si ricalcolano tutte solo se la formula è cambiata (`ke_sale_stats.line_query_hash`).
  Giorno = data dell'ordine a Roma.
- Righe di Andamento vendite scritte con un solo INSERT (con 3.000 prodotti la create() dell'ORM era quasi tutto
  il tempo). Misure locali con 60.000 righe e 3.000 prodotti: Calcola da 6,8 a 1,1 s a caldo (7,5 → 3,2 la prima
  volta); lettura vendite 0,38 → 0,04 s; ricostruzione completa 10–17 s; ricalcolo di 2.000 ordini 0,8 s.
- Importi nella valuta dell'azienda (÷ tasso dell'ordine). Ricavo = imponibile della riga.
- Costo = `purchase_price` di sale_margin, salvato sulla riga al momento della vendita; le righe di prima
  dell'installazione hanno il costo di quel giorno. Costo zero = "senza costo".
- **Riprendi costi mancanti** (Configurazione, `services/costs.py`): le righe confermate ancora a costo 0
  prendono il costo attuale del prodotto (stesso calcolo di sale_margin: unità della riga, valuta dell'ordine);
  le righe con un costo non si toccano, i prodotti ancora senza costo si aprono dal pulsante per metterlo.
- Commissione: zero per i canali senza commissioni; per gli altri la stima del modulo ponte, vuota se manca.
- Margine operativo stimato = ricavo − costo − commissioni. Se una riga del periodo non ha costo o commissione
  il margine del prodotto è "non calcolabile" (0 con "Margine calcolabile" spento), mai una somma parziale.
  Non comprende stoccaggio, pubblicità, spedizione, resi.
- Giacenze serali: per magazzino, giacenza e merce in viaggio; righe per ogni variante con qualcosa, a zero
  per le varianti vendute negli ultimi 90 giorni nei magazzini di vendita, e a zero per ciò che il giorno
  prima aveva giacenza. Rilanciato lo stesso giorno sostituisce. Provenienza: "Movimenti di Odoo" o
  "Sincronizzata dal canale" (FBA). Lo storico parte dall'installazione: non si ricostruisce.
- Tutte le formule in `services/stats.py`.

## Fasi successive
2. Velocità sui giorni disponibili, affidabilità della stima, classi (stabile, in crescita, in accelerazione,
   in calo, domanda superiore alla giacenza). 3. Copertura, data di esaurimento, rischio rispetto al tempo di
   rifornimento, decisioni di riordino ("da non riordinare" compreso). 4. Commissioni vere, pubblicità, resi
   nel margine.
