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
- **Analisi vendite** (`ke.sale.stats.line`, vista SQL): una riga per riga d'ordine confermata, merci soltanto;
  pivot e grafico per settimana, canale, prodotto.
- **Giacenze giornaliere** (`ke.sale.stats.stock`): cron "Statistiche: giacenze del giorno" alle 21:30 UTC.

## Regole (decise il 2026-12-29)
- Le vendite non si copiano: si leggono dalle righe d'ordine (stato "Ordine di vendita"), così una correzione
  vale subito. Giorno = data dell'ordine a Roma.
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
