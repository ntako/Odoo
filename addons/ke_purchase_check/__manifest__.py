{
    'name': 'KE Controllo fatture fornitore',
    'version': '19.0.1.0.0',
    'category': 'Inventory/Purchase',
    'summary': 'Confronta la fattura del fornitore con l\'ordine d\'acquisto e la merce arrivata, poi la mette in bozza',
    'description': """
"Controllo fattura fornitore" (2026-12-28): si sceglie l'ordine d'acquisto e si carica il file
della fattura (per ora il CSV di Tubertini; l'XML della fattura elettronica arriverà dopo).
Ogni riga si abbina al prodotto (EAN, poi codice: "24218XX" → TUB-24218, poi codice del
fornitore) e alle righe dell'ordine, con l'esito: ok, fatturati ma non arrivati, arrivati ma
non fatturati, da arrivare, prezzo o sconto diverso, non ordinato, omaggio, prodotto non trovato.

Poi "Crea fattura in bozza": le righe con quantità, prezzi e sconti della fattura, collegate
all'ordine come con "Crea fattura" di Odoo; in fondo la riga "Sconto finanziario" in negativo e
le spese di trasporto, scritte a mano dal piede della fattura (nel CSV non ci sono). Con il
"Totale documento" scritto, il controllo dice se la bozza dà lo stesso totale.
""",
    'author': 'KE',
    'depends': ['purchase_stock'],
    'data': [
        'security/ir.model.access.csv',
        'views/purchase_check_views.xml',
    ],
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}
