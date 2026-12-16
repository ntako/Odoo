from odoo import api, fields, models
from odoo.exceptions import UserError


class StockMove(models.Model):
    _inherit = 'stock.move'

    # Relazione inversa esplicita verso ke.amazon.fba.label.log (che ha già
    # move_id) — SENZA questa, @api.depends sotto non avrebbe nessun modo di
    # sapere che il compute va invalidato quando si crea una nuova etichetta:
    # Odoo traccia le dipendenze solo lungo relazioni dichiarate, mai tra
    # modelli collegati solo da una ricerca manuale. Trovato dal vivo il
    # 2026-10-29: senza questo campo (prima versione, solo un
    # search_count() nel compute), il valore restava in cache al primo
    # valore letto (0) e non si aggiornava mai dopo la prima etichetta
    # stampata, anche con righe reali nello storico.
    x_amazon_label_log_ids = fields.One2many('ke.amazon.fba.label.log', 'move_id')
    x_amazon_labeled_qty = fields.Float(
        'Quantità etichettata FNSKU', compute='_compute_x_amazon_labeled_qty',
        help="Conteggio REALE dallo storico ke.amazon.fba.label.log, non move.quantity: "
             "su questa versione di Odoo action_assign() precompila move.quantity con "
             "l'intera quantità prevista non appena la riga è riservata (picked=False), "
             "prima di qualunque etichettatura reale — mostrarla come 'Etichettata' nel "
             "wizard di preparazione FBA fa sembrare una spedizione già completa quando "
             "non è stata ancora scansionata nemmeno un'unità. Segnalato dal vivo il "
             "2026-10-29. Stessa fonte già usata dalla logica di blocco (vedi "
             "ke.amazon.fba.prep.wizard._labeled_count, che ora delega qui).",
    )
    x_amazon_ship_qty = fields.Float(
        'Quantità da spedire ad Amazon', compute='_compute_x_amazon_ship_qty',
        help="La più alta tra prevista e quantità: chi aggiunge pezzi scrive in una "
             "qualunque delle due colonne. Per spedirne meno si abbassa la prevista.",
    )
    x_amazon_needs_label = fields.Boolean(
        'Serve etichetta FNSKU', compute='_compute_x_amazon_label_status',
        help="No per i prodotti con FNSKU uguale all'ASIN (B0…): basta il codice del produttore.",
    )
    x_amazon_label_status = fields.Char('Etichette', compute='_compute_x_amazon_label_status')

    @api.depends('x_amazon_label_log_ids', 'x_amazon_label_log_ids.is_reprint')
    def _compute_x_amazon_labeled_qty(self):
        for move in self:
            move.x_amazon_labeled_qty = len(
                move.x_amazon_label_log_ids.filtered(lambda log: not log.is_reprint)
            )

    @api.depends('product_uom_qty', 'quantity')
    def _compute_x_amazon_ship_qty(self):
        for move in self:
            move.x_amazon_ship_qty = max(move.product_uom_qty, move.quantity)

    @api.depends('product_id', 'x_amazon_labeled_qty', 'x_amazon_ship_qty')
    def _compute_x_amazon_label_status(self):
        for move in self:
            product = move.product_id
            fnsku = product._get_amazon_fnsku() if product else ''
            move.x_amazon_needs_label = bool(fnsku) and product._amazon_fnsku_needs_label()
            if not fnsku:
                move.x_amazon_label_status = 'FNSKU mancante'
            elif not move.x_amazon_needs_label:
                move.x_amazon_label_status = 'Non serve'
            elif move.x_amazon_labeled_qty >= move.x_amazon_ship_qty:
                move.x_amazon_label_status = 'Complete'
            else:
                missing = move.x_amazon_ship_qty - move.x_amazon_labeled_qty
                move.x_amazon_label_status = f'Da stampare: {missing:g}'

    @api.depends('picking_id.location_dest_id')
    def _compute_is_initial_demand_editable(self):
        """
        Prevista modificabile sulle spedizioni FBA non ancora chiuse, senza
        passare da "Sblocca" (2026-12-14): righe e quantità si decidono
        mentre si prepara la merce.
        """
        super()._compute_is_initial_demand_editable()
        for move in self:
            if move.picking_id.x_amazon_is_fba_shipment and move.state not in ('done', 'cancel'):
                move.is_initial_demand_editable = True

    def write(self, vals):
        """
        Prevista abbassata su una spedizione FBA: Odoo toglie tutta la
        riserva e lascia la quantità a 0 — qui si riserva di nuovo subito.
        """
        res = super().write(vals)
        if 'product_uom_qty' in vals:
            moves = self.filtered(
                lambda m: m.picking_id.x_amazon_is_fba_shipment
                and m.state in ('confirmed', 'partially_available') and m.product_uom_qty > m.quantity
            )
            if moves:
                moves._action_assign()
        return res

    def _print_fnsku_labels(self, quantity=1, force_reprint=False):
        """
        Logica condivisa di stampa/accodamento di N etichette FNSKU per
        'self' (una riga del trasferimento, tutte identiche — stesso SKU) —
        unica fonte usata sia dalla scansione EAN (ke.amazon.fba.prep.wizard.
        action_scan, dopo aver risolto la riga dal codice a barre) sia dal
        bottone di stampa diretta sulla riga (action_print_fnsku_label
        sotto), per non dover mantenere la stessa logica di completamento/
        registrazione in due posti che potrebbero disallinearsi.
        'quantity' > 1 serve per le unità identiche già in mano (stesso SKU,
        più pezzi): un'unica scansione copre tutte, un solo documento con
        una pagina per etichetta — niente scansioni ripetute per ogni pezzo
        dello stesso prodotto. Richiesto dall'utente il 2026-10-29.
        force_reprint=True tratta l'INTERA quantità come ristampa (non
        aumenta la quantità etichettata/non segna le unità come prelevate) —
        niente quantità "miste" reali+ristampa in una sola chiamata, per
        restare inequivocabile.
        Se il prodotto è marchio proprio (FNSKU con prefisso 'B0', in realtà
        l'ASIN — vedi product.product._amazon_fnsku_needs_label) non stampa
        né accoda nulla: la riga viene comunque segnata come completata (lo
        storico esiste solo per il conteggio, 'skipped_print' lo segnala al
        chiamante) perché il codice del produttore già sull'unità è
        sufficiente, non serve nessuna etichetta aggiuntiva. Richiesto
        dall'utente il 2026-10-29.
        Ritorna un dict {'queued', 'station', 'report_action', 'product',
        'labeled', 'is_reprint', 'skipped_print'} — il chiamante costruisce
        il proprio messaggio/azione da questi dati (il wizard ha un
        messaggio testuale proprio, il bottone sulla riga no).
        """
        self.ensure_one()
        if quantity <= 0:
            raise UserError('Indica una quantità maggiore di zero.')
        product = self.product_id
        fnsku = product._get_amazon_fnsku()
        if not fnsku:
            raise UserError(f'{product.display_name}: FNSKU non ancora importato. Esegui prima "Import FNSKU".')

        # Quantità alzata a mano sopra la prevista: la prevista la segue, prima
        # che sotto 'quantity' torni al conteggio delle etichette.
        if self.quantity > self.product_uom_qty:
            self.product_uom_qty = self.quantity
        labeled = self.x_amazon_labeled_qty
        remaining = self.product_uom_qty - labeled
        if not force_reprint and quantity > remaining:
            if remaining <= 0:
                raise UserError(
                    f'{product.display_name}: quantità già completata '
                    f'({labeled:g}/{self.product_uom_qty:g}). '
                    f'Spunta "Forza ristampa" per stampare comunque altre copie.'
                )
            raise UserError(
                f'{product.display_name}: richieste {quantity} etichette ma ne restano {remaining:g} '
                f'da completare ({labeled:g}/{self.product_uom_qty:g}) — riduci la quantità o spunta '
                f'"Forza ristampa".'
            )

        is_reprint = force_reprint
        if not is_reprint:
            labeled += quantity
            # Allinea move.quantity al conteggio REALE etichettato finora
            # (non al valore precompilato da action_assign, vedi
            # x_amazon_labeled_qty) — è quello che _action_done() userà per
            # chiudere il trasferimento.
            self.quantity = labeled
            self.picked = True

        if product._amazon_fnsku_needs_label():
            result = self.env['ke.amazon.fba.label.log']._create_and_dispatch(
                product, fnsku, quantity, is_reprint=is_reprint, move=self, picking=self.picking_id,
            )
            skipped_print = False
        else:
            self.env['ke.amazon.fba.label.log'].create([{
                'picking_id': self.picking_id.id, 'move_id': self.id,
                'product_id': product.id, 'fnsku': fnsku, 'is_reprint': is_reprint,
                'is_own_brand_no_label': True,
            } for _ in range(quantity)])
            result = {'queued': False, 'station': None, 'report_action': None}
            skipped_print = True

        return {**result, 'product': product.display_name, 'labeled': labeled,
                'is_reprint': is_reprint, 'skipped_print': skipped_print}

    def action_print_fnsku_label(self):
        """
        Stampa diretta sulla riga, dal bottone nella lista del wizard di
        preparazione FBA — alternativa alla scansione EAN per chi non ha
        subito a portata lo scanner. Nessuna conferma prima della stampa:
        tolta su richiesta dell'utente il 2026-12-14.
        Stampa in un colpo solo TUTTA la quantità ancora da completare per
        questa riga (Prevista - Etichettata), un unico documento con una
        pagina per etichetta — non una copia alla volta. Richiesto
        dall'utente il 2026-10-29.
        Con "Forza ristampa" spuntata nel wizard (passata dal bottone nel
        context, insieme a "Quantità", vedi la vista) ristampa invece
        'Quantità' copie come ristampa, anche su una riga già completata —
        stessa regola della scansione. Richiesto dall'utente il 2026-10-30.
        Quando non c'è nessun PDF da scaricare (marchio proprio, o lavoro
        accodato alla stampa di rete) mostra una notifica: prima tornava
        True e basta, e il click sembrava non aver fatto niente (segnalato
        dal vivo il 2026-10-30 su un prodotto marchio proprio).
        """
        self.ensure_one()
        force_reprint = bool(self.env.context.get('fnsku_force_reprint'))
        if force_reprint:
            quantity = self.env.context.get('fnsku_quantity') or 1
        else:
            remaining = self.x_amazon_ship_qty - self.x_amazon_labeled_qty
            if remaining <= 0:
                raise UserError(
                    f'{self.product_id.display_name}: quantità già completata '
                    f'({self.x_amazon_labeled_qty:g}/{self.product_uom_qty:g}). '
                    f'Spunta "Forza ristampa" per stampare comunque altre copie.'
                )
            quantity = int(round(remaining))
        result = self._print_fnsku_labels(quantity=quantity, force_reprint=force_reprint)
        if result['report_action']:
            return result['report_action']
        status = 'Ristampa' if force_reprint else 'Completata'
        if result['skipped_print']:
            message = (f'{status} {result["product"]} ({quantity} unità): marchio proprio, '
                       f'nessuna etichetta da stampare.')
        else:
            message = (f'{status} {result["product"]}: {quantity} etichette '
                       f'in coda di stampa su "{result["station"]}".')
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {'message': message, 'type': 'info'},
        }
