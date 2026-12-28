{
    'name': 'KE Cerca merce',
    'version': '19.0.1.11.0',
    'category': 'Inventory/Inventory',
    'summary': 'Dal telefono: codice a barre con la fotocamera, dove sta la merce, giacenza e prezzo',
    'description': """
Schermata "Cerca merce" pensata per il telefono (2026-12-16): si inquadra il
codice a barre con la fotocamera (o si scrive il codice) e compaiono il
prodotto, le ubicazioni del magazzino fisico con la quantità, le giacenze
degli altri magazzini (FBA, FBM: solo lettura) e il prezzo di vendita.

Da qui si può correggere la quantità di un'ubicazione (rettifica di
inventario), spostare pezzi in un'altra ubicazione e cambiare il prezzo.

Il codice si cerca tra EAN (anche con o senza lo zero iniziale), codice
interno, codice fornitore della variante, codici dei listini fornitore e,
se c'è ke_amazon_sync, SKU, FNSKU e ASIN delle inserzioni Amazon.

"Cerca per" limita la ricerca all'EAN o allo SKU/codice (basta una parte); se
più prodotti hanno lo stesso codice compaiono tutti, con codice ed EAN.

"Arrivo merce" (2026-12-21): si sceglie il ricevimento e si leggono i codici, con
la fotocamera o con un lettore. L'EAN del pezzo conta 1, quello di un imballo
("Confezione da 10") conta i suoi pezzi; un EAN sconosciuto si registra lì. Alla
fine le quantità contate passano al ricevimento, che si conferma come sempre.

2026-12-22: "Arrivo merce" apre subito la lettura se c'è un solo ricevimento
aperto, se no l'elenco dei ricevimenti da contare ("Leggi codici"); le conte
fatte sono in "Conte arrivo merce". "5x" prima del codice (o "5x" e poi il
codice) conta 5 volte. Un suono e la vibrazione per ogni lettura: buona, in più
o non ordinata, da rispondere; si spengono con l'altoparlante.

2026-12-22: "Sposta su scaffale": si legge l'etichetta dell'ubicazione (S12-01-3R, BN04…), poi la
merce che ci si mette ("5x" come in Arrivo merce); "Sposta" la porta lì, presa dalla merce da sistemare:
CAV/Arundo (dove arriva la merce ricevuta) e le ubicazioni vecchie senza codice a barre. La merce già su
uno scaffale con codice non si tocca; i pezzi che non si trovano da sistemare restano da controllare.

"Inventario a scaffale": si legge l'etichetta del ripiano, poi tutta la merce che c'è; "Applica" lascia sul
ripiano quello che si è letto. I pezzi in più si prendono dalla merce da sistemare (se mancano anche lì,
rettifica solo per i responsabili); quelli che non ci sono tornano da sistemare in CAV/Arundo, senza
rettifica. Etichette accettate: solo ubicazioni con codice a barre (non CAV/Arundo e non quelle vecchie).

"Metti a posto" sul ricevimento convalidato: si apre "Sposta su scaffale" con l'elenco di quello che è
arrivato, dove sta di solito (ubicazioni nuove dove il prodotto c'è già) e quanto è già a posto; i pezzi si
prendono prima da CAV/Arundo. Si può fare in più volte.

Anche "Cerca merce" ha il campo "Codice" delle schermate di lettura: fotocamera, lettore, suono e vibrazione.

2026-12-28: in "Arrivo merce", quando la scatola ha lo stesso EAN del pezzo (Tubertini), basta rispondere
"Conta la confezione" la prima volta: le letture seguenti di quel prodotto contano la confezione senza
chiedere (colonna "Si legge come"). "Era un pezzo" corregge l'ultima lettura e si torna a chiedere. Con
confezioni diverse sullo stesso modello si propone quella che divide esatti i pezzi che mancano.

Sotto il campo "Codice" di Arrivo merce, Sposta su scaffale e Inventario a scaffale: pulsanti ×2 ×3 ×5 ×10,
come scrivere "5x" da solo; toccato di nuovo, il moltiplicatore si toglie. Dal 2026-12-28 il moltiplicatore
resta per tutte le letture (anche cambiando ubicazione) finché non lo si toglie; "5x" scritto insieme al
codice vale solo per quella lettura. "Leggo: Chiedi / Pezzi / Confezioni" sotto il campo: con Pezzi o
Confezioni l'EAN del pezzo che è anche quello della confezione si conta così, senza chiedere; con
Confezioni un prodotto senza confezioni si conta come pezzo, con l'avviso.

"Etichetta EAN" sulla scheda prodotto (2026-12-28): per rimettere l'etichetta a un pezzo o a una
confezione arrivati con il codice rovinato. 40x30 mm, il rotolo delle etichette FNSKU: nome, variante,
codice del produttore (il codice interno senza il prefisso del fornitore) e codice a barre. Senza EAN, o
con un EAN dalla cifra di controllo sbagliata, non si stampa.

La fotocamera funziona solo sul telefono, con il sito in https.
""",
    'author': 'KE',
    'depends': ['stock', 'ke_product_catalog'],
    'data': [
        'security/ir.model.access.csv',
        'views/stock_lookup_views.xml',
        'views/stock_arrival_views.xml',
        'views/stock_shelving_views.xml',
        'views/stock_shelf_count_views.xml',
        'report/ean_label_report.xml',
        'views/ean_label_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'ke_stock_lookup/static/src/js/stock_lookup_lines.js',
            'ke_stock_lookup/static/src/js/scan_field.js',
            'ke_stock_lookup/static/src/xml/scan_field.xml',
        ],
    },
    'installable': True,
    'application': True,
    'license': 'LGPL-3',
}
