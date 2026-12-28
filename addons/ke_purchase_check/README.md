# KE Controllo fatture fornitore

Confronta la fattura del fornitore con l'ordine d'acquisto e con la merce arrivata, poi ne fa la fattura
fornitore in bozza (2026-12-28).

## Uso

Acquisti → Ordini → **Controllo fatture fornitore** (o "Controlla fattura" sull'ordine confermato):

1. Ordine d'acquisto e file della fattura (per ora il CSV di Tubertini, `FT_1_<numero>.csv`: il numero
   della fattura si prende dal nome).
2. **Controlla**: una riga per articolo della fattura, poi le righe dell'ordine che la fattura non nomina.
3. Dal piede del PDF: sconto finanziario (Tubertini 5%, già proposto), spese di trasporto, imponibile e
   totale documento.
4. **Crea fattura in bozza**, da controllare e registrare in Contabilità come sempre.

## Abbinamento

EAN → codice (prefisso + codice senza suffisso: `24218XX` → `TUB-24218`) → codice del fornitore nella
scheda Acquisti; prima tra i prodotti dell'ordine, poi tra tutti. "Arrivati" = ricevuti meno quelli già
su altre fatture (la bozza di questo controllo non conta: il controllo si può rifare).

## Esiti

Prodotto non trovato · Fatturati, non arrivati · Arrivati, non fatturati · Non ordinato · Prezzo o sconto
diverso · Omaggio ("SC.MERCE") · Da arrivare · Ok. In cima quelli da guardare.

## Fattura in bozza

- Righe con quantità, prezzo e sconto della fattura (sconti a cascata: 46+10 = 51,4%), collegate alle
  righe dell'ordine con il metodo di Odoo: le quantità fatturate sull'ordine si aggiornano.
- Non ordinati: riga con il prodotto, IVA del prodotto. Omaggi: a 0, senza IVA (in fattura "S15").
- **Sconto finanziario** come riga in negativo con l'IVA delle righe (deciso con l'utente: non aggiunto
  allo sconto di ogni riga). Spese di trasporto come riga.
- Con l'**imponibile del documento**: fino a 1 € di differenza (arrotondamenti del fornitore; Odoo, con
  "arrotondamento globale", somma le righe prima di arrotondarle) si corregge la riga dello sconto
  finanziario, scritto nello storico. Fattura Tubertini 8317: righe 2.894,87, non arrotondate 2.894,80,
  "Netto merce" del fornitore 2.750,07 → sconto 144,73 invece di 144,74, totale 3.370,95 come il PDF.
- Una fattura già registrata non si rifà da qui; numero fattura già usato per il fornitore: rifiutato.

## Da fare

- XML della fattura elettronica (FatturaPA): un altro formato in `services/invoice_file.py`
  (in produzione c'è già `l10n_it_edi`).
