# ke_amazon_sync

Addon Odoo 19.0 per la sincronizzazione bidirezionale tra il database prodotti e Amazon Seller Central (SP-API).

## Funzionalità

### 1. Import Completo (manuale)
Scarica l'intero catalogo dallo store Amazon e crea o aggiorna i prodotti in Odoo.

- Recupera **tutti** i listing attivi tramite **Reports API** (nessun limite di prodotti)
- Gestisce cataloghi di qualsiasi dimensione (testato con ~6.000 prodotti)
- Legge le quantità FBA tramite Inventory API
- Crea `product.template` in Odoo con tutti i campi Amazon valorizzati
- Se il prodotto esiste già (per SKU, ASIN o barcode EAN), lo aggiorna opzionalmente
- Assegna la marca di catalogo (`ke_product_catalog`) dalla marca Amazon, riconosciuta anche dai nomi alternativi; le marche sconosciute vengono create "Da verificare"; una marca confermata non viene mai cambiata. La marca Amazon esatta resta su prodotto e annuncio, ed è quella inviata ad Amazon (per i prodotti nuovi: il "Nome su Amazon" della marca)
- Per ogni annuncio salva anche il titolo e la famiglia (parent ASIN) di quel marketplace; a fine import il nome delle famiglie viene ricalcolato in ogni lingua come parte comune ai titoli delle varianti (anche dal pulsante "Ricalcola nomi famiglie"; i nomi scelti a mano restano)
- Salva l'indirizzo dell'immagine principale (scaricata poi da "Scarica immagini mancanti", avviato a mano) e gli indirizzi di **tutte** le immagini Amazon della variante nella galleria di `ke_product_catalog` (scheda "Galleria" del prodotto; una per ruolo MAIN/PTxx/SWCH, la più grande; il marketplace principale aggiorna, i secondari solo se manca), senza scaricarle. Durante l'import le immagini sono solo annotate sulla variante; la galleria la scrive "Scarica immagini mancanti" (avvio manuale), senza altre chiamate ad Amazon
- Avviabile da **Impostazioni → Amazon → Full Import**: si scelgono i marketplace e cosa importare (tutto lo store, solo i prodotti che mancano, solo alcuni SKU)
- **"Non modificare i prodotti già presenti"** (sempre spuntato all'apertura dalla 19.0.1.25.0): le schede create prima dell'avvio restano com'erano **anche nei campi vuoti** — nome, testi in ogni lingua, marca, categoria, codice, EAN, misure, immagini, specifiche, giacenza, prezzo e costo (`SyncEngine._is_protected`). Si aggiornano solo i dati Amazon (`x_amazon_*`, inserzioni) e si aggiungono prodotti, famiglie e varianti nuovi, anche dentro le famiglie già presenti; i possibili doppioni sono nel log con "DA VERIFICARE", mai uniti. I testi in una lingua nuova per i prodotti vecchi si prendono da "Recupera testi da Amazon"
- **Solo i prodotti che mancano (19.0.1.25.0):** scarica il report e importa solo gli SKU senza un'inserzione in Odoo su quel marketplace, sempre senza toccare le schede già presenti. Automatico con la spunta "Import automatico dei prodotti mancanti" (Automazioni, spenta di default)
- **Solo alcuni SKU (19.0.1.25.0):** pulsante "Importa un prodotto" o, sulla scheda Amazon del prodotto, "Aggiorna da Amazon". Legge i singoli annunci (Listings Items API) senza report; l'FNSKU arriva con l'annuncio. Senza la casella aggiorna anche la scheda, con le regole del Full Import normale
- **Varianti del catalogo fornitore (19.0.1.24.0):** un prodotto nuovo per Amazon che in Odoo è già variante di una famiglia del catalogo (stesso EAN, o codice uguale allo SKU senza "+") non crea un doppione: l'inserzione va su quella variante ("COLLEGATO alla variante di catalogo" nel log), che tiene nome, codice, EAN, prezzo e famiglia. I doppioni già creati si uniscono da **Amazon → Catalogo e prezzi → Doppioni di catalogo** (elenco da controllare; il doppione si archivia)
- **Annuncio sulla variante sbagliata (19.0.1.16.0, esteso in 19.0.1.31.0):** se lo SKU senza "+" è esattamente il codice di un'altra variante, annuncio e righe degli ordini vanno su quella (`ke.amazon.listing._right_variant_for_sku`, usata da `_upsert_listing` e `_find_amazon_product_variant`). Prima si cerca nella famiglia; se lì non c'è, in tutto il catalogo, purché ci sia una sola variante attiva con quel codice e quella attuale non abbia annunci col proprio codice (due SKU sulla stessa pagina Amazon: stesso articolo o no lo decide una persona). Mai per codici quasi uguali, annunci incrociati o annunci "Abbinato a mano": un annuncio abbinato a mano decide anche le righe degli ordini. I dati già importati si correggono da **Amazon → Catalogo e prezzi → Annunci sulla variante sbagliata** (da correggere / da guardare a mano / "SKU di un altro codice", cioè SKU che non è il codice di nessun prodotto, solo da controllare)

> **Nota tecnica:** la Listings Items API ha un limite fisso di 1.000 prodotti per sessione di paginazione. Per superarlo, l'import usa la **Reports API** (`GET_MERCHANT_LISTINGS_ALL_DATA`), che non ha questo limite.

#### Come funziona l'import per cataloghi grandi (> 1.000 prodotti)

L'import gira in un thread di background continuo (`_thread_full_import`), non più su un cron a tick: crea il report, aspetta che sia pronto con un poll stretto (ogni 20s, non più il tick da 2 minuti), lo scarica ed elabora tutte le righe in batch da 2000, senza attese artificiali tra un batch e l'altro. Un marketplace alla volta, in coda; un watchdog orario (`cron_sync_log_watchdog`) chiude come errore un import rimasto bloccato per un riavvio del server (un thread non sopravvive a un riavvio, a differenza di un vecchio cron a stati). I vecchi cron a turni (`cron_*_chunk`) rimasti nei database già aggiornati li cancella la migrazione 19.0.1.27.0, solo se ci sono ancora: prima lo faceva un `<delete>` nei dati, che a ogni aggiornamento scriveva un avviso con traceback.

Per cataloghi con limite ≤ 1.000 prodotti (campo *Limite prodotti* > 0 e ≤ 1.000) viene usata la paginazione diretta della Listings API (avvio più rapido).

### 2. Aggiornamento da Catalog API (manuale)
Arricchisce i prodotti già importati con dati non disponibili nel report TSV.

- **Tipo prodotto Amazon** (`x_amazon_product_type`): necessario per pubblicare e aggiornare listing
- **Categoria Amazon** e **Browse Node ID**: per la categorizzazione corretta su Amazon
- **Dimensioni** (lunghezza, larghezza, altezza in cm) e peso: lette dal Catalog API v2022, scritte **solo se il prodotto non le ha** (vedi "Chi scrive cosa")
- Elaborazione a chunk via cron, avviabile da **Amazon → Aggiorna da Catalog API**

### 3. Controllo Nuovi Prodotti (automatico o manuale)
Schedulata ogni N ore (configurabile). Controlla se i prodotti aggiunti manualmente in Odoo sono già presenti su Amazon da parte del produttore/brand.

- Filtra i prodotti senza ASIN ma con barcode EAN, creati nelle ultime N ore
- Cerca su Amazon Catalog per EAN
- Se trovato: collega l'ASIN e imposta il flag *Presente su Amazon (produttore)*
- Se non trovato: imposta lo stato *Non listato*
- Attivabile manualmente da **Impostazioni → Amazon Seller Central → Esegui ora**

### 4. Sincronizzazione Prezzi e Quantità (automatica o manuale)
Schedulata ogni N minuti (configurabile, disabilitata di default). Aggiorna su Amazon i prodotti per cui la sync è abilitata.

- **Prezzo**: aggiorna via Listings PATCH API per tutti i prodotti con *Sync prezzo* attivo
- **Quantità FBM**: giacenza del **magazzino FBM** (se non configurato, il totale), meno i pezzi riservati agli ordini da spedire, meno il **margine di sicurezza** (Impostazioni → Amazon, predefinito 1 pezzo). Calcolo unico in `services/fbm_quantity.py`
- **Prima delle quantità** importa gli ordini Amazon nuovi o cambiati (e quelli PrestaShop, se sito e FBM usano lo stesso magazzino): così i pezzi appena venduti sono già riservati. Se l'import Amazon fallisce, in quel giro partono solo i prezzi. Gira in background, anche quando la avvia l'azione pianificata
- I prodotti **FBA** saltano automaticamente la sync quantità (gestita da Amazon)
- Log dettagliato di ogni operazione
- Attivabile manualmente da **Impostazioni → Amazon Seller Central → Esegui ora**

### 5. Sync Giacenze FBA (manuale o automatica)
Legge le giacenze reali da Amazon (Inventory API) e aggiorna lo stock Odoo nel magazzino FBA configurato.

- Chiama `FBA Inventory API` e ottiene la mappa `{sku: fulfillableQuantity}`
- Per ogni SKU trovato in Odoo aggiorna il `stock.quant` nella location del magazzino FBA
- Aggiorna anche il campo informativo `x_amazon_qty` sul prodotto
- Avviabile da **Amazon → Sync Giacenze FBA**
- Il cron può essere schedulato ogni N ore dalle impostazioni
- **Marketplace Pan-EU pooled** (IT/DE/ES/FR): tutti condividono lo stesso magazzino FBA Odoo, stesso stock fisico. Un marketplace con **magazzino FBA dedicato** impostato (`ke.amazon.marketplace.fba_warehouse_id` — pensato per UK/US, inventario non pooled) usa invece quel magazzino e traccia la quantità su `ke.amazon.listing.qty` invece che su `x_amazon_qty` (che resta il valore del pool EU). `ke.amazon.listing` è scoped per **variante** (`product.product`), non per template: ogni variante di una famiglia ha la propria riga SKU/ASIN/FNSKU/prezzo/quantità per marketplace (refactor 2026-10-23, vedi TASK.md) — per un prodotto semplice non cambia nulla in pratica. **Dal 2026-11-05 un annuncio è marketplace + SKU** (`unique(marketplace_id, sku)`, migrazione 19.0.1.3.0): una variante può avere più annunci sullo stesso marketplace (Amazon ammette più SKU sullo stesso ASIN, es. "TUB-20104" e "TUB-20104-in comune", vecchio SKU e nuovo con "+"). Il prodotto è l'oggetto fisico e tiene il suo **SKU principale** (`x_amazon_sku`/`default_code`, `_amazon_main_sku`), che cambia solo sul marketplace principale e solo per la versione "+" o se lo SKU attuale non è più nel report (o è inattivo e il nuovo è attivo) — `SyncEngine._switch_main_sku`; gli altri SKU sono solo annunci in più. Quando serve UN annuncio (giacenza FBA, condizione senza SKU) si usa `ke.amazon.listing._main_for` (attivo, poi SKU principale, poi il più recente). L'FNSKU è dell'annuncio: l'Import FNSKU lo scrive sempre sull'annuncio con quello SKU, e sul campo condiviso della variante/template (etichette, spedizioni) solo per lo SKU principale.
- **Quantità FBA a video (2026-11-26, 19.0.1.7).** La giacenza vera è quella del magazzino FBA (quant), scritta solo
  dalla Sync Giacenze FBA con la quantità **vendibile** (`fulfillableQuantity`: esclude riservate e in transito).
  Il Full Import non scrive più la quantità dei listing FBA né `x_amazon_qty` (il report la lascia vuota: prima li
  azzerava). Il pool si legge una volta (dal primo marketplace) e la quantità va sui listing di **tutti** i
  marketplace del pool (prima ES/FR restavano a 0). L'ASIN si cerca prima sulle **varianti**, poi sul template
  solo se ha una variante (prima la giacenza di una taglia poteva finire sulla prima variante della famiglia).
  `x_amazon_qty` del template è la somma delle varianti; sulla scheda di una variante "Quantità dichiarata su
  Amazon" (`x_amazon_variant_qty`) e "Giacenza per magazzino" sono quelle della variante, con l'FBA usato
  (Grade & Resell) a parte.

### 6. Pubblicazione su Amazon (dal form prodotto)
Crea o aggiorna un listing su Amazon direttamente dal form del prodotto Odoo.

**Scenario A – ASIN già noto** (prodotto già presente su Amazon da un altro venditore):
- Usa `requirements='LISTING_OFFER_ONLY'`
- Invia condizione, prezzo e disponibilità
- Applicabile a prodotti di rivendita già catalogati su Amazon

**Scenario B – Nuovo prodotto** (nessun ASIN):
- Usa `requirements='LISTING'`
- Invia nome, brand, condizione, prezzo, immagine principale, descrizione, EAN e disponibilità
- Dopo la pubblicazione, usa **Verifica ASIN** per recuperare l'ASIN assegnato da Amazon

Pulsanti disponibili nel tab Amazon del form prodotto:
- **Cerca tipo prodotto...** — wizard per cercare il `productType` Amazon corretto
- **Cerca categoria...** — wizard per cercare browse node e categoria Amazon
- **Pubblica su Amazon** — avvia la pubblicazione (Scenario A o B)
- **Verifica ASIN** — recupera l'ASIN assegnato dopo Scenario B
- **Aggiorna da Amazon** (19.0.1.26.0) — finestra di import già compilata con gli SKU del prodotto; con "Non modificare i prodotti già presenti" aggiorna solo inserzioni e dati Amazon, senza la spunta anche la scheda (regole in "Chi scrive cosa")
- **Aggiorna su Amazon** (19.0.1.26.0) — sync prezzi/quantità FBM del solo prodotto, tutte le varianti e tutti i marketplace attivi. Rispetta "Sync prezzo" / "Sync quantità"; se manda quantità importa prima gli ordini. In background, con log. Nascosto in modalità sicura

### 7. Riconciliazione Store (automatica o manuale)
Confronta i listing attivi su Amazon con i prodotti in Odoo, senza modificare nulla su Amazon.

- Usa Reports API per scaricare il listing completo (nessun limite di prodotti)
- Aggiorna `x_amazon_status` e `x_amazon_price` per i prodotti già collegati
- Gestisce SKU riassegnati (es. `PFS-1234` → `PFS-1234+`) aggiornando `x_amazon_sku` — lo SKU sostituito resta visibile in `x_amazon_sku_previous` (tab Amazon del prodotto), solo indicazione informativa
- Segnala nel log i prodotti presenti su Amazon ma non ancora importati in Odoo
- Schedulabile ogni N ore

### 8. Import Ordini Amazon (manuale)
Importa gli ordini Amazon in `sale.order` di Odoo.

- Scarica gli ordini degli ultimi N giorni (configurabile) tramite Orders API
- Crea o aggiorna `sale.order` con tutti i campi Amazon
- **Assegna automaticamente il magazzino** corretto: FBA (AFN) o FBM (MFN)
- Crea le righe ordine (`sale.order.line`) abbinando i prodotti per SKU poi ASIN
- I prodotti non trovati vengono registrati come nota testuale con tutti i dettagli
- **Prezzi corretti**: usa `ItemTax` restituito da Amazon per calcolare il netto esatto (nessuna IVA doppia); l'IVA la rimette l'imposta del prodotto. Prodotto senza "Imposte clienti" (19.0.1.29.0): sulla riga l'imposta con l'aliquota di Amazon (IVA / netto), prima quella predefinita della società dopo la posizione fiscale, con una riga nel log; prima il totale restava al netto. Un centesimo di differenza col pagato è normale (Amazon arrotonda l'IVA)
- Crea automaticamente il partner se non esiste (deduplicazione per email poi nome+città)
- Righe ordine (SKU/quantità/prezzo) lette da un report bulk (`GET_FLAT_FILE_ALL_ORDERS_DATA_BY_ORDER_DATE_GENERAL`, un'unica richiesta per tutti i marketplace attivi) invece di una chiamata `getOrderItems` per ordine — elimina il pavimento di 2s/ordine imposto da quell'endpoint. Header ordine/buyer/indirizzo restano da Orders API (`getOrders`, per-marketplace, mai stato il collo di bottiglia)
- Gira su thread di background continuo, avviabile da **Amazon → Import Ordini Amazon**
- **Ordini creati in un periodo, solo su alcuni marketplace** (19.0.1.35.0): nel wizard il campo "Marketplace" (vuoto = tutti gli attivi) mette in coda solo quelli scelti; anche il report articoli-ordine si chiede solo per loro (Amazon però lo restituisce con gli ordini di tutti i marketplace: l'import lavora solo quelli scelti, e dalla 19.0.1.35.1 anche il totale dell'avanzamento conta solo loro, dalla colonna sales-channel, senza gli ordini "Pending" che l'Orders API non passa all'import (19.0.1.35.2); marketplace senza sales-channel noto → totale non mostrato). Serve a recuperare lo storico di un marketplace appena attivato (es. NL, BE, IE) senza rileggere gli altri. "Nuovi e aggiornati" legge sempre tutti gli attivi, perché sposta il cursore dell'import automatico. Meglio un mese per volta: con un periodo più lungo il report torna vuoto e l'import va molto più piano
- Gli ordini importati sono visibili in **Amazon → Operazioni → Ordini Amazon**
- A fine import, `_after_orders_imported(log_rec)` (punto di aggancio, 19.0.1.28.0): con `ke_amazon_prestashop` e scorta unica, se l'import ha creato ordini si accoda subito la sync quantità del sito (dopo l'import ordini PrestaShop), così l'ultimo pezzo venduto su Amazon sparisce dal sito senza aspettare il cron. Non se una sync quantità completa è già in coda

### 9. Stampa etichette FNSKU

Due flussi distinti, entrambi basati sullo stesso report (`ir.actions.report` `action_report_amazon_fba_label`, un'etichetta per `ke.amazon.fba.label.log`):

- **Legata a una spedizione** (`ke.amazon.fba.prep.wizard`, bottone "Etichetta FBA (FNSKU)" sul trasferimento): scansione EAN riga per riga, conta quanto è stato etichettato contro la quantità prevista del movimento, chiude la spedizione solo a etichettatura completa. I prodotti con FNSKU uguale all'ASIN (`B0…`) non chiedono nessun clic. "Conferma spedizione" e il pulsante standard "Valida" usano la stessa chiusura (`services/fba_shipment_service.py`): nessuna riga viene scartata e la giacenza che manca si aggiunge con una rettifica.
- **Nuova inserzione** (`ke.amazon.listing.new.wizard`, pulsante "Nuova inserzione" su prodotto/variante e menu **Amazon → Operazioni → Nuova inserzione**): offerta su un ASIN esistente, per variante, marketplace e SKU a scelta. "Verifica con Amazon" (`VALIDATION_PREVIEW`, nessuna modifica) poi "Pubblica", solo dopo una verifica superata sugli stessi dati; crea l'annuncio in Odoo "In elaborazione". Blocca uno SKU già usato su quel marketplace, in Odoo o su Amazon.
- **Sincronizza ora** (`ke.amazon.sync.now`, menu **Amazon → Sincronizza ora**, per chi è "Magazzino: Amministratore" senza essere amministratore di sistema): avvia in background l'import ordini, la sync FBA o l'invio delle sole quantità FBM; i prezzi non vengono toccati.
- **Autonoma per variante** (`ke.amazon.fba.standalone.label.wizard`, **Amazon → Operazioni → Stampa etichetta FNSKU**): nessuna spedizione/trasferimento coinvolto, nessuna giacenza toccata. Identifica il prodotto da EAN scansionato o da selezione diretta, mostra SKU/FNSKU per controllo visivo, poi stampa N copie a scelta. Pensata per ristampe, scorte di sicurezza o etichettatura preventiva fuori da un ciclo di spedizione FBA.

In entrambi i casi l'FNSKU stampato è quello della variante se presente, altrimenti quello del template solo se il template ha un'unica variante (`product.product._get_amazon_fnsku()`) — mai l'FNSKU del template su una famiglia con più varianti, per non etichettare un'unità fisica con un codice che non la identifica univocamente. Se manca, va prima eseguito l'Import FNSKU.

Il PDF (50x25mm, un'etichetta per pagina) è autosufficiente: barcode come data URI generata in Python (nessuna richiesta di rete), nessun asset esterno. **Se il testo dell'etichetta esce con caratteri corrotti** (es. "®" → "Â®") nonostante questo, è un bug noto di wkhtmltopdf quando una richiesta di rete interna fallisce durante la resa (qui: la generazione di header/footer di Odoo, sempre presente anche a contenuto vuoto) — controllare/impostare il parametro di sistema `report.url` (Impostazioni → Tecnico → Parametri di Sistema) a un indirizzo del server raggiungibile da se stesso (es. `http://localhost:8069`), vedi TASK.md.

**Agente di stampa Windows (ZPL)**: lato Odoo esiste già la coda (`ke.amazon.print.station`/`ke.amazon.print.job`, **Amazon → Configurazione → Postazioni agente di stampa** / **Lavori di stampa ZPL**) e l'API HTTP per un agente esterno (`/ke_amazon_sync/print_agent/poll` e `/ack`, autenticata con una chiave API dedicata alla postazione, non una password Odoo) — vedi `progetto-odoo-amazon-fba-etichettatura.md` §6/§8. L'agente Windows vero (il programma che gira sul PC del magazzino e parla con la stampante) non è ancora stato scritto.

Un interruttore in **Impostazioni → Amazon Seller Central → Etichette FNSKU** ("Usa stampa di rete (ZPL)", **disattivo di default**) decide quale canale usano entrambi i wizard di stampa sopra: disattivo (default) → PDF dal browser come sempre; attivo + una postazione scelta → accoda un lavoro ZPL su quella postazione invece del PDF. Se attivo senza una postazione valida, i wizard segnalano l'errore invece di stampare in silenzio il PDF.

### 10. Spedizioni inbound FBA (`ke.amazon.inbound.plan`)

Rifornimento verso Amazon tramite la Fulfillment Inbound API v2024-03-20 — **Amazon → Operazioni → Piani inbound FBA**, o dal bottone "Piano inbound FBA" su un trasferimento "In transito verso Amazon" già validato e già etichettato FNSKU (quel trasferimento resta l'unica fonte di SKU/quantità del piano, il piano non ne definisce di nuovi), **oppure direttamente dallo scaffale** (campo Trasferimento vuoto): articoli e quantità sono quelli dei colli, si scansiona tutto il catalogo con FNSKU, le etichette si stampano dal collo, Odoo crea il trasferimento quando Amazon accetta il piano e lo chiude alla conferma del trasporto (lo annulla se si annulla il piano). Workflow a stati che segue 1:1 la sequenza ufficiale Amazon:

```
draft → plan_created → packing_confirmed → placement_options_ready
     → placement_confirmed (IRREVERSIBILE) → delivery_window_options_ready
     → delivery_window_confirmed → transport_options_ready → transport_confirmed
     → labels_ready → shipped
```

- **Colli** (`ke.amazon.inbound.plan.box`/`.box.line`, scheda "Colli" del piano): si scansionano gli articoli nel collo (wizard EAN-scan, stesso idioma degli altri wizard di stampa FNSKU), si chiude impostando dimensioni/peso. Tutta la quantità del trasferimento deve essere imballata prima di proseguire.
- **`placement_confirmed`** è l'unico stato raggiunto chiamando `confirmPlacementOption` — dichiarato **irreversibile** dalla documentazione ufficiale Amazon ("This option cannot be reversed after it is selected."). Il bottone corrispondente ha una conferma esplicita nella UI; nessun altro percorso nel codice chiama quel metodo.
- Solo **corrieri partner Amazon** in questa prima versione (preventivo/costo mostrato prima di confermare) — il percorso self-ship (corriere proprio) non è ancora implementato.
- **Annullamento** (`cancelInboundPlan`) disponibile solo prima di `transport_confirmed`: dopo quel punto la documentazione garantisce una finestra a costo zero limitata (24h pacco singolo / 1h LTL-FTL), quindi il bottone si disabilita.
- **Limite noto**: la shape esatta della risposta `getLabels` per questa versione dell'API non è stata verificata contro una chiamata reale (la pagina di riferimento trovata documenta solo la v0) — il payload viene salvato grezzo (`ke.amazon.inbound.plan.shipment.labels_raw_response`) finché non si verifica il formato reale, prima di collegarlo a stampa/download automatico.
- Logica di orchestrazione in `services/fba_inbound_service.py` (separato da `sync_engine.py`: dominio di creazione/push multi-step con un punto di non ritorno, non di import/reconcile); wrapper SP-API dedicati in `services/sp_api_client.py` (`DELAY_INBOUND_S`, tutti con retry fail-fast).

---

## Installazione

### Prerequisiti

```bash
pip install python-amazon-sp-api requests
```

### Deploy
Copia le cartelle `ke_amazon_sync`, `ke_product_dimensions` e `ke_product_catalog` nella directory addons di Odoo, poi installa il modulo dall'interfaccia (**Impostazioni → Applicazioni**).

Il modulo dipende da: `stock`, `product`, `base_setup`, `sale`, `sale_management`, `ke_product_dimensions`, `ke_product_catalog`, `ke_sync_progress` (dalla 1.33.0: `-i ke_sync_progress -u ke_amazon_sync`). Su un DB dove `ke_amazon_sync` è già installato, una dipendenza nuova va installata esplicitamente: `-i ke_product_catalog -u ke_amazon_sync` (con il solo `-u` Odoo rifiuta l'aggiornamento).

---

## Configurazione

Vai in **Impostazioni → Amazon Seller Central** e compila:

### Credenziali SP-API

| Campo | Dove trovarlo |
|---|---|
| Seller ID (Merchant Token) | Seller Central → Impostazioni → Informazioni account |
| Marketplace ID | `APJ6JRA9NG5V4` per Italia (default) |
| LWA App ID | Seller Central → Apps & Services → Develop Apps |
| LWA Client Secret | Seller Central → Apps & Services → Develop Apps |
| Refresh Token | Ottenuto con il tool `Amazon/SyncFromAmazon/get_token.py` |

### Impostazioni import

| Campo | Descrizione |
|---|---|
| Lingua catalogo | Lingua per descrizioni e bullet points (default: `it_IT`) |
| Tipo prodotto Odoo | Tipo assegnato ai nuovi prodotti creati (Consumabile / Stoccabile) |
| Limite prodotti per import | Numero massimo di prodotti da scaricare. **0 = nessun limite**. Utile per test (es. 50). |
| Aggiorna prodotti esistenti | Se attivo, aggiorna anche i prodotti già presenti in Odoo durante l'import completo. |

### Import Ordini

| Campo | Descrizione |
|---|---|
| Giorni da importare | Numero di giorni nel passato da cui recuperare gli ordini ad ogni import manuale (default: 30). |
| Aliquota IVA predefinita (%) | Aliquota usata per convertire i prezzi lordi Amazon in prezzi netti per il listino prodotti (IT: 22, DE: 19, FR: 20, ES: 21). Per le righe ordine viene usato il dato esatto restituito da Amazon (`ItemTax`). |

### Magazzini FBA / FBM

> **Setup necessario prima di usare queste funzionalità:** creare i due magazzini in **Inventario → Configurazione → Magazzini**, poi assegnarli qui.

| Campo | Descrizione |
|---|---|
| Magazzino FBA | Magazzino Odoo per lo stock Amazon FBA **pooled Pan-EU** (IT/DE/ES/FR). Le giacenze vengono aggiornate dalla "Sync Giacenze FBA". Gli ordini AFN vengono assegnati a questo magazzino, a meno che il marketplace dell'ordine non abbia un magazzino FBA dedicato (vedi sotto). |
| Magazzino FBA dedicato (per marketplace) | Campo su **Amazon → Configurazione → Marketplace**, non in Impostazioni: opzionale, da impostare solo per un marketplace con inventario FBA realmente separato dal pool EU (es. UK/US). Se impostato, quel marketplace usa questo magazzino invece del Magazzino FBA condiviso, sia per la sync giacenze sia per gli ordini AFN sia per i wizard di rifornimento/rientro (selezionabile lì). |
| Magazzino FBM (Locale) | Magazzino Odoo locale per gli ordini FBM. Le quantità di questo magazzino, al netto di riservati e margine, vengono spinte su Amazon durante la sync prezzi/qty. Può essere lo stesso Magazzino Generale (scorta unica con il sito): in quel caso il Full Import non vi scrive le quantità FBM dichiarate su Amazon. Gli ordini MFN vengono assegnati a questo magazzino. |

### Sincronizzazioni automatiche

Ogni riga ha un toggle per abilitare/disabilitare la schedulazione, il campo intervallo e un pulsante **Esegui ora** per il trigger manuale immediato.

| Operazione | Default |
|---|---|
| Controllo nuovi prodotti | Ogni 24 ore — **disabilitato** |
| Import dei prodotti mancanti | Ogni 24 ore — **disabilitato** |
| Sync prezzi/quantità | Ogni 60 minuti — **disabilitato** |
| Invio quantità FBM (senza prezzi) | Ogni 60 minuti — **disabilitato** |
| Riconciliazione store | Ogni 24 ore — **disabilitato** |
| Giacenze FBA | Ogni 6 ore — **disabilitato** (spunta dalla 19.0.1.8; prima solo da Azioni pianificate) |

L'intervallo scritto accanto alla spunta viene applicato all'azione pianificata al salvataggio (dalla 19.0.1.8; prima veniva salvato ma il cron restava all'intervallo del file XML).

**Spunte che si escludono (19.0.1.8).** Riconciliazione store e Sync prezzi/quantità non possono essere attive insieme: la prima legge prezzi e quantità da Amazon, la seconda li scrive su Amazon. Mettere una spunta toglie l'altra (con un avviso), e salvarle tutte e due attive dà errore. Giacenze FBA si affianca a entrambe: legge un dato che nessuna delle due tocca. Anche **Invio quantità FBM** (19.0.1.22) può stare acceso con la riconciliazione: manda solo le quantità, mai i prezzi; con la sync prezzi/quantità accesa è superfluo.

**Una sync alla volta (19.0.1.8).** Full Import (con l'Import FNSKU incatenato), Riconciliazione store, Giacenze FBA e Import FNSKU non partono mentre ne gira un'altra (`EXCLUSIVE_SYNCS` in `amazon_sync_log.py`): l'avvio a mano dà un messaggio con il nome di quella in corso, il cron salta il giro senza errori e riprova al successivo. Motivo: errori "could not serialize access due to concurrent update" del 26/11 con due sync in parallelo.

> **Nota:** i pulsanti *Esegui ora* avviano l'operazione in background e reindirizzano al log. Salva le impostazioni prima di usarli se hai modificato le credenziali.

### Marketplace ID di riferimento

| Paese | ID |
|---|---|
| Italia | `APJ6JRA9NG5V4` |
| Germania | `A1PA6795UKMFR9` |
| Spagna | `A1RKKUPIHCS9HS` |
| Francia | `A13V1IB3VIYZZH` |
| UK | `A1F83G8C2ARO7P` |
| USA | `ATVPDKIKX0DER` |

---

## Struttura

```
ke_amazon_sync/
├── models/
│   ├── product_template.py      # Campi Amazon su product.template, azioni pubblica/cerca
│   ├── sale_order.py            # Campi Amazon su sale.order e sale.order.line
│   ├── amazon_sync_log.py       # Modello log + orchestrazione cron (state machine)
│   └── res_config_settings.py   # Credenziali, toggle cron, trigger manuali, magazzini
├── services/
│   ├── sp_api_client.py         # Wrapper SP-API: Listings, Catalog, Inventory, Reports, Orders API
│   └── sync_engine.py           # Logica sync: import, check, price/qty, FBA, ordini
├── wizard/
│   └── amazon_product_type_wizard.py  # Wizard ricerca tipo prodotto e browse node
├── data/
│   └── ir_cron.xml              # Azioni schedulate (7 cron, tutti inattivi di default)
├── security/
│   └── ir.model.access.csv
└── views/
    ├── product_template_views.xml          # Tab Amazon nel form prodotto
    ├── amazon_sync_log_views.xml           # Vista log
    ├── res_config_settings_views.xml       # Sezione impostazioni
    ├── amazon_product_type_wizard_views.xml # Vista wizard tipo/categoria
    └── menu.xml
```

### Metodi chiave in `sp_api_client.py`

| Metodo | API usata | Note |
|--------|-----------|------|
| `iter_seller_skus()` | Listings Items | Paginazione classica, max 1.000 prodotti |
| `request_listings_report()` | Reports | Crea il report asincrono |
| `check_report_ready(report_id)` | Reports | Ritorna `documentId` se DONE, `None` se in corso |
| `download_report_rows(document_id)` | Reports | Scarica e parsa il TSV (gestisce BOM UTF-8) |
| `get_catalog_item(asin)` | Catalog v2022 | Brand, EAN, immagini, dimensioni, varianti |
| `get_inventory_map()` | FBA Inventory | Mappa `{sku: fulfillableQuantity}` per prodotti FBA |
| `patch_price(sku, product_type, price)` | Listings PATCH | Aggiorna prezzo su Amazon |
| `patch_quantity(sku, product_type, qty)` | Listings PATCH | Aggiorna qty FBM su Amazon |
| `put_listing(sku, product_type, attributes)` | Listings PUT | Crea/sostituisce un listing completo |
| `get_listing_item(sku)` | Listings GET | Legge il listing esistente (recupero ASIN) |
| `search_product_types(keywords)` | Product Type Definitions | Ricerca tipi prodotto Amazon |
| `search_browse_nodes(keyword)` | Catalog Items | Ricerca browse node/categoria Amazon |
| `get_orders(created_after, ...)` | Orders v0 | Pagina di ordini con filtro stato e data |
| `get_order_items(order_id)` | Orders v0 | Righe di un singolo ordine |

### Metodi chiave in `sync_engine.py`

| Metodo | Descrizione |
|--------|-------------|
| `full_import()` | Import completo con catalog API (senza limite) |
| `full_import_chunk()` | Processa una pagina di listing (paginazione classica) |
| `full_import_report_rows()` | Processa un chunk di righe TSV del report |
| `apply_category_mapping_chunk()` | Arricchisce prodotti con dati Catalog API (tipo, categoria, dimensioni) |
| `check_new_products()` | Cerca prodotti Odoo su Amazon per EAN |
| `sync_prices_and_quantities()` | PATCH prezzi e qty FBM su Amazon |
| `sync_fba_quantities()` | Legge giacenze FBA da Amazon, aggiorna stock.quant nel magazzino FBA |
| `reconcile_from_report_rows()` | Riconcilia listing Amazon con prodotti Odoo |
| `fetch_orders_page()` | Scarica una pagina di ordini Amazon (fino a 100) |
| `import_orders_chunk()` | Crea/aggiorna sale.order per un blocco di _ORDERS_CHUNK_SIZE ordini della pagina |
| `_net_price(gross)` | Converte prezzo lordo Amazon in netto Odoo usando l'aliquota IVA configurata |
| `_get_warehouse_location(param_key)` | Recupera la stock.location interna del magazzino configurato |
| `_set_product_stock(variant, location, qty)` | Imposta giacenza assoluta via stock.quant |

---

## Campi aggiunti a `product.template`

Lunghezza/larghezza/altezza e il volume NON sono più campi Amazon-specifici:
sono forniti dal modulo condiviso `ke_product_dimensions` (dipendenza di
questo modulo) come `product_length`/`product_width`/`product_height`, così
da poter essere riusati da altre integrazioni (es. ecommerce) senza doversi
accoppiare a `ke_amazon_sync`. Questo modulo si limita a scriverli durante
l'import/sync dal Catalog Amazon.

| Campo | Descrizione |
|---|---|
| `x_amazon_asin` | ASIN collegato |
| `x_amazon_sku` | SKU interno Amazon |
| `x_amazon_status` | Stato: Attivo / Inattivo / Non listato / Trovato (produttore) / Errore |
| `x_amazon_fulfillment` | FBA (`AFN`) o FBM (`MFN`) |
| `x_amazon_product_type` | Tipo prodotto Amazon (es. `LUGGAGE`, `SHOES`) — necessario per sync e pubblicazione |
| `x_amazon_category` | Categoria Amazon (displayName del browse node) |
| `x_amazon_browse_node_id` | ID browse node Amazon |
| `x_amazon_brand` | Brand da inviare ad Amazon in fase di pubblicazione |
| `x_amazon_condition` | Condizione (Nuovo, Usato — Come nuovo, ecc.) |
| `x_amazon_publish_state` | Stato pubblicazione: Non pubblicato / In elaborazione / Pubblicato / Errore |
| `x_amazon_publish_error` | Testo dell'errore di pubblicazione (se presente) |
| `x_amazon_found_by_manufacturer` | Prodotto già presente su Amazon da altro venditore |
| `x_amazon_sync_price` | Abilita sync prezzo automatica |
| `x_amazon_sync_qty` | Abilita sync quantità automatica (solo FBM) |
| `x_amazon_price` | Prezzo letto da Amazon (sola lettura) |
| `x_amazon_qty` | Quantità FBA letta da Amazon (sola lettura) |
| `x_amazon_last_sync` | Data/ora ultima sincronizzazione |
| `x_amazon_sync_error` | Ultimo errore di sincronizzazione |

## Campi aggiunti a `sale.order`

| Campo | Descrizione |
|---|---|
| `x_amazon_order_id` | ID ordine Amazon (es. `302-1234567-8901234`) |
| `x_amazon_order_status` | Stato: In attesa / Da spedire / Parzialmente spedito / Spedito / Annullato |
| `x_amazon_fulfillment_channel` | AFN (FBA) o MFN (FBM) |
| `x_amazon_purchase_date` | Data acquisto originale su Amazon |
| `x_amazon_sales_channel` | Canale di vendita Amazon (es. `Amazon.it`) |

## Campi aggiunti a `sale.order.line`

| Campo | Descrizione |
|---|---|
| `x_amazon_sku` | SKU Amazon della riga |
| `x_amazon_asin` | ASIN Amazon della riga |
| `x_amazon_order_item_id` | ID riga ordine Amazon |

---

## Gestione IVA sui prezzi Amazon

I prezzi restituiti dall'API Amazon per i mercati europei sono **IVA inclusa**.

- **Righe ordine**: il modulo sottrae il campo `ItemTax` (restituito da Amazon per ogni riga) per ottenere il prezzo netto esatto. Odoo applica poi le imposte configurate sul prodotto, ottenendo il totale corretto senza doppia tassazione.
- **Listino prodotti** (`list_price`): durante l'import, il prezzo lordo Amazon viene diviso per `(1 + aliquota/100)` usando l'**aliquota IVA predefinita** configurata in impostazioni (default 22% per l'Italia). Il valore risultante è il netto da inserire in Odoo.
- **Prezzo inviato ad Amazon** (sync prezzo, Nuova inserzione, Pubblica): calcolato per marketplace dal prezzo di vendita del prodotto. Se il marketplace ha un **Listino** (scheda marketplace → "Prezzi inviati ad Amazon") si usa il motore listini di Odoo, con il listino nella valuta del marketplace (es. GBP per UK); senza listino, il listino "Amazon" (+15% di partenza) convertito nella valuta del marketplace. L'IVA del prodotto viene scorporata e ricaricata con l'**IVA del paese** del marketplace (0 = IVA del prodotto). Se la valuta non ha un tasso di cambio il calcolo si ferma con un errore: mai conversione 1:1.

---

## Analisi prezzi e commissioni

- **Commissioni Amazon** (Impostazioni → Amazon → "Aggiorna commissioni Amazon"): stima di Amazon (Product Fees API) per il prezzo attuale di ogni annuncio attivo — commissione di vendita reale per categoria e, per FBA, tariffa di logistica — salvata sull'annuncio. In background, solo letture; un secondo giro stima solo gli annunci nuovi o con prezzo cambiato.
- **Prezzi base da Amazon** (Impostazioni → Amazon → "Ricalcola prezzi base da Amazon"): ricava il prezzo base (prezzo di vendita) dal prezzo attuale su Amazon, togliendo l'IVA del paese e il ricarico del listino del marketplace (prima il marketplace principale, poi gli altri); nelle famiglie il prezzo più frequente va sulla famiglia e le varianti diverse ricevono il proprio prezzo. Di default solo i prodotti con prezzo vuoto o 1,00. Anteprima prima di scrivere, nessuna chiamata ad Amazon.
- **Categorie** (Amazon → Catalogo e prezzi → Corrispondenze categorie; Impostazioni → Amazon → "Importa corrispondenze categorie" / "Assegna categorie"): ogni categoria Amazon, in qualunque lingua, punta a una categoria Odoo. Il Full Import non crea categorie: i prodotti nuovi prendono la categoria della corrispondenza, o la categoria predefinita (es. "Altro / Da classificare") se manca; i nomi nuovi compaiono fra le corrispondenze "Da mappare". Le corrispondenze **Generiche** (dal 2026-12-07: "Canne e accessori", "Aromi attrattivi", "Anelli per ami"…, elenco in `GENERIC_NAMES`) valgono come vuote: i prodotti nuovi vanno nella predefinita e la categoria la propongono le regole sul nome; quelli già classificati non si spostano. L'assegnazione gira anche a fine Full Import e non sposta mai un prodotto da una categoria scelta come destinazione. Le categorie dell'albero di classificazione (destinazioni delle regole di `ke_product_catalog` e i loro rami, dal 2026-11-26) non sono mai trattate come residui del vecchio import anche se si chiamano come una categoria Amazon (es. "Pesca / Abbigliamento / Guanti"): i loro prodotti non vengono spostati per nome e non vengono cancellate da vuote.
- **Analisi prezzi** (Amazon → Catalogo e prezzi → Analisi prezzi): una riga per annuncio attivo con prezzo netto in euro (senza l'IVA del paese, convertito col tasso della valuta), costo, prezzo base, commissioni, margine (netto − commissioni − costo) e ricarico sul costo e sul prezzo base; lista, pivot e grafico per marketplace, marca, categoria, FBA/FBM. Non comprende spedizione FBM, resi, pubblicità e stoccaggio.
- **Resi Amazon (19.0.1.32.0)** (Amazon → Operazioni → Resi Amazon): "Import Resi Amazon" (Configurazione → Sincronizzazioni manuali; giorni indietro nel parametro `ke_amazon_sync.returns_days_back`, default 30) registra ogni riga del report resi FBA in `ke.amazon.return` (quantità, riga d'ordine trovata per SKU o ASIN, prodotto, condizione, motivo, LPN), con la nota e il flag "Ha resi Amazon" sull'ordine. Chiave ordine + SKU + LPN + data: rilanciare il report, o lo stesso reso che arriva dal report di più marketplace del pool, non crea doppioni né altre note. Un reso di un ordine non in Odoo si registra lo stesso (prodotto dallo SKU). Nessuna nota di credito: i resi servono alle statistiche di vendita (ke_sale_stats_amazon). **Import giornaliero (19.0.1.34.0):** il cron "Amazon Sync: Import Resi" (acceso, ogni giorno alle 02:40 UTC) rilancia lo stesso import sugli ultimi `returns_days_back` giorni, se non ce n'è già uno in corso; il log si chiama "Import Resi Amazon (automatico)". Un reso registrato senza ordine non viene ricollegato se l'ordine arriva dopo

---

## Log e monitoraggio

Tutti gli eventi sono tracciati in **Amazon → Registri → Log Sincronizzazioni** con:
- Tipo operazione, stato, date inizio/fine e durata
- Contatori: totale, creati, aggiornati, saltati, errori
- Log riga per riga di ogni prodotto/ordine elaborato
- Avanzamento mentre gira (modulo `ke_sync_progress`, 2026-12-29): elaborati = creati + aggiornati + saltati +
  errori (i contatori che le sync salvano già); barra e fine stimata solo se il totale è noto (import ordini per
  data di creazione: gli ordini del report; l'incrementale no). Fase: "Attesa del report di Amazon", marketplace
  ("Germania (2/4)"), per la sync quantità FBM "In attesa dell'import ordini in corso".
- **Amazon → Registri → Attività in corso**: sincronizzazioni in corso di Amazon e del sito insieme (vedi
  `ke_sync_progress/README.md`).

---

## Chi scrive cosa: Amazon, catalogo fornitore, valori manuali

Regole decise con l'utente (2026-11-17). Valgono anche con la sync verso Amazon abilitata.

### Da Odoo verso Amazon (solo con la modalità sicura spenta)

| Cosa | Quando | Testi e specifiche |
|---|---|---|
| Prezzi, quantità FBM | sync periodica | no |
| "Pubblica su Amazon" su un ASIN esistente | a mano | no: solo condizione, prezzo, spedizione |
| "Pubblica su Amazon" senza ASIN (prodotto nuovo) | a mano | nome e descrizione di vendita, marca, immagine, EAN; **mai** i testi del fornitore né le specifiche tecniche |

Sugli ASIN esistenti la scheda la governa il titolare del marchio: un rivenditore non la sovrascrive.

### Da Amazon verso Odoo (import, aggiornamenti, Catalog API)

| Dato | Regola |
|---|---|
| Nome e descrizione di vendita | solo nella lingua del marketplace e **solo se quella lingua non ha un testo proprio** (vuoto o copia di un'altra lingua) |
| Testi del catalogo fornitore (`ke_supplier_copy`, `ke_supplier_bullets`) | mai toccati |
| Specifiche tecniche (`ke.product.spec`) | priorità **manuale > fornitore > Amazon**: Amazon aggiorna solo i valori suoi. A fine Full Import (dopo l'Import FNSKU) parte da solo il giro "solo prodotti nuovi" (varianti senza specifiche Amazon); il giro completo è il pulsante "Importa specifiche da Amazon". Il Full Import non crea più righe di attributi "no_variant" come specifiche (quelle già create restano) |
| **Peso e dimensioni** | **solo se il prodotto non li ha** (prima venivano riscritti a ogni aggiornamento) |
| Marca Amazon | solo se manca |
| Categoria Odoo | spostata solo dalla categoria predefinita o verso una sottocategoria della stessa ("Corrispondenze categorie") |

Il catalogo fornitore (`ke_inventory_import`, modalità "Solo arricchimento") scrive testi e specifiche con fonte "Fornitore"; peso e dimensioni anche lui solo se mancano. **Costo** (2026-11-24): Amazon non lo scrive; il file del magazzino ("Giacenze e costi dal magazzino") e il costo scritto a mano valgono **manuale** e i listini dei fornitori non li cambiano (scrivono il costo solo dove manca o era del listino: `ke_cost_source`). Sul sito (`ke_prestashop_sync`) i testi del fornitore hanno la precedenza sulla descrizione di vendita, nelle lingue dove ci sono.

### Codice prodotto e SKU Amazon (2026-11-20)
Il codice prodotto (`default_code`) è prefisso + codice **senza "+"** (es. `PFS-1636736`) e non segue più
lo SKU principale: gli SKU Amazon (anche "X+", i pezzi rietichettati) stanno sulle inserzioni
(`ke.amazon.listing`) e lo SKU principale in `x_amazon_sku` (FBA, etichette, sync prezzi/quantità). Il
"." finale **resta**: indica un altro ASIN, cioè un altro articolo. La sync scrive il codice solo alla
creazione (`_clean_code`; se il codice pulito è già di un altro prodotto tiene lo SKU intero,
`_free_code`) e lo confronta con lo SKU senza "+" solo se l'ASIN è compatibile (`_MatchMaps.code_match`:
"X" e "X+" su ASIN diversi sono articoli diversi). Pulizia dei codici esistenti: Impostazioni → Amazon →
"Codici prodotto senza +" (Verifica / Pulisci codici); i codici che collidono restano e sono elencati
nel log come doppioni da unire.

### Famiglie riorganizzate in Odoo dal catalogo fornitore (2026-11-20)
Le proposte di famiglia (ke_product_catalog) spostano varianti tra prodotti senza toccare Amazon.
Perché la sync continui a riconoscere tutto (`models/product_family_amazon.py`):
- SKU/ASIN/FNSKU di un prodotto semplice che diventa variante passano alla variante (dove la sync
  cerca le varianti di famiglia); quelli del prodotto restano dove sono.
- Una famiglia senza parent ASIN prende quello di una famiglia Amazon svuotata o uno interno
  `ODOO-FAM-<id>`: senza, il Full Import la tratterebbe da prodotto semplice (e `_update_product` su
  un prodotto con più varianti lo corrompe). Il parent ASIN non viene mai mandato ad Amazon.
- `x_amazon_parent_asin_alias` ("Altri parent ASIN"): parent ASIN delle famiglie Amazon svuotate e
  archiviate. `_MatchMaps` li mappa sulla famiglia Odoo (mai sopra un prodotto che ha davvero quel
  parent ASIN): le nuove varianti di quella famiglia Amazon arrivano lì.
- Righe di famiglie Amazon diverse dalla famiglia Odoo: "COLLEGATO (famiglia diversa)", come già per
  i marketplace che raggruppano in modo diverso; struttura non modificata.

### Esauriti e fuori produzione (2026-11-19)

- **Esaurito ma ancora ordinabile**: il prodotto resta **attivo** con giacenza 0; l'inserzione Amazon resta inattiva da sola.
- **Fuori produzione**: si archivia solo con giacenza zero ovunque (anche FBA, niente in arrivo), nessuna vendita da 30 giorni (resi) e dopo aver **chiuso le inserzioni in Seller Central**. Un ordine Amazon su un prodotto archiviato diventa una nota "[NON TROVATO]", senza riga né scarico.
- Filtro **"Candidati all'archiviazione"** nella ricerca prodotti (`ke_archive_candidate`, calcolato al momento): inserzioni tutte inattive, nessuna giacenza né merce in arrivo, nessuna vendita negli ultimi 30 giorni.
- **Impostazioni → Amazon → Riattiva prodotti**: riattiva i prodotti e le varianti archiviati con inserzioni (anche inattive), esclusi gli SKU Grade & Resell; salta quelli con lo stesso EAN di un prodotto attivo (possibili doppioni). Log "Riattivazione prodotti con inserzioni". Nessuna chiamata Amazon.
- Il Full Import salta i prodotti archiviati trovati da un'inserzione ("SALTATO (prodotto archiviato in Odoo)"): non li aggiorna né li riattiva.

## Relazione con gli altri moduli

```
Amazon/SyncFromAmazon     →  export CSV manuale (flusso legacy, ancora utilizzabile)
ke_amazon_sync            →  sync diretta SP-API ↔ Odoo (questo modulo)
Odoo-Import-Products      →  import CSV generico da fornitore (invariato)
```
