# KE Statistiche di vendita ↔ Amazon (ke_sale_stats_amazon)

Modulo ponte, si installa da solo con `ke_sale_stats` e `ke_amazon_sync` (2026-12-29).

- **Commissione stimata** di una riga d'ordine Amazon (`ke.sale.stats.line._ke_fee_sql`): `fee_total`
  dell'annuncio con lo stesso SKU sul marketplace dell'ordine, altrimenti di un altro annuncio della stessa
  variante sullo stesso marketplace (attivo prima, stima più recente), × pezzi, ÷ tasso dell'ordine. Valida
  come nell'Analisi prezzi: `fee_date` presente, nessun `fee_error`. Senza stima la riga è "senza
  commissione" e il margine non è calcolabile: si aggiorna con "Aggiorna commissioni Amazon".
- **Resi** della riga (`_ke_returned_sql`): somma di `ke.amazon.return.quantity` sulla riga d'ordine.
- **Canale**: i team dei marketplace (`ke.amazon.marketplace.team_id`) senza canale vanno in Amazon; il canale
  Amazon senza magazzini prende i magazzini FBA dei marketplace attivi e il magazzino FBM dell'azienda;
  l'ubicazione `ke_amazon_sync.transit_location_id` ("In transito verso Amazon") diventa "Merce in viaggio".
- **Giacenze serali**: i magazzini FBA hanno provenienza "Sincronizzata dal canale".
