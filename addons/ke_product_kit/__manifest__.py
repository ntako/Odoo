{
    'name': 'KE Kit (distinte dai codici)',
    'version': '19.0.1.1.1',
    'category': 'Manufacturing/Manufacturing',
    'summary': 'Distinte base di assemblaggio per i kit, lette dal codice (es. SUDP-538126-538122-538125)',
    'description': """
Kit come prodotti con giacenza propria (2026-12-16).

I kit (set di totanare, artificiali, ombrelloni…) hanno un codice fatto dai
codici dei componenti: SUDP-538126-538122-538125 = SUDP-538126 + SUDP-538122 +
SUDP-538125. Questo modulo crea per loro una distinta base NORMALE
(assemblaggio), non una distinta "Kit":

- il kit resta un prodotto con la sua giacenza: Amazon FBA tiene i kit già
  confezionati e Cavallino ne ha di pronti, cosa che una distinta "Kit"
  (giacenza calcolata dai componenti) non permette;
- si assemblano con un ordine di produzione (scala i componenti, carica i kit);
- si separano con lo Smontaggio (scala i kit, carica i componenti).

Azione "Crea distinte kit dai codici" (menu Produzione e lista prodotti):
anteprima di ogni kit con i componenti trovati e quelli che mancano; crea la
distinta solo se ci sono tutti e il kit non ne ha già una.

Componenti mancanti (2026-12-16): spuntato il kit, "Prepara componenti
mancanti" propone codice e nome (nome del kit senza le parole da kit + codice),
si correggono i nomi e "Crea componenti" li crea copiando dal kit categoria,
marca, imposte e unità di misura. EAN, prezzo e costo restano da completare.
Codici troppo corti (MGP-T10704-2 → MGP-2) vengono rifiutati: non sono kit.
""",
    'author': 'KE',
    'depends': ['mrp', 'ke_product_catalog'],
    'data': [
        'security/ir.model.access.csv',
        'views/kit_bom_wizard_views.xml',
    ],
    'installable': True,
    'license': 'LGPL-3',
}
