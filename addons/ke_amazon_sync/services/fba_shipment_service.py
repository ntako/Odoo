"""
Trasferimenti verso Amazon FBA: giacenza mancante e chiusura.

Nato il 2026-12-14 dal trasferimento CAV/INT/00012: la merce era sullo
scaffale ma non ancora inventariata in Odoo, "Conferma spedizione" si bloccava
anche per i prodotti senza etichetta, e il "Valida" di Odoo aveva annullato le
5 righe non elaborate. Da qui un solo modo di chiudere questi trasferimenti
(wizard, "Valida", piano dallo scaffale), che non lascia mai indietro righe.
"""
from markupsafe import Markup

from odoo.exceptions import UserError


class FbaShipmentService:
    def __init__(self, env):
        self.env = env

    # ------------------------------------------------------------------
    # Giacenza mancante
    # ------------------------------------------------------------------

    def free_qty(self, product, location):
        """
        Giacenza libera (non riservata) in 'location' e nelle sue ubicazioni.
        Può essere negativa: pezzi usciti o promessi senza copertura.
        """
        return self.env['stock.quant']._get_available_quantity(product, location, allow_negative=True)

    def add_missing_stock(self, needed, location):
        """
        Aggiunge in 'location' quanto manca per coprire 'needed'
        ({prodotto: quantità ancora da coprire}), con una rettifica
        d'inventario per prodotto (resta nello storico dei movimenti).
        La giacenza riservata ad altri ordini non si tocca. Il movimento si
        crea direttamente, non da action_apply_inventory: quella riassegna
        subito la merce agli altri ordini in attesa.
        Prodotti a lotti/seriali esclusi: il numero lo sa solo l'operatore.
        Ritorna {prodotto: quantità aggiunta}.
        """
        added = {}
        for product, qty in needed.items():
            if not product.is_storable or product.tracking != 'none':
                continue
            missing = qty - self.free_qty(product, location)
            if product.uom_id.compare(missing, 0) > 0:
                added[product] = missing
        if added:
            moves = self.env['stock.move'].sudo().create([
                self._inventory_move_vals(product, qty, location) for product, qty in added.items()
            ])
            moves._action_done()
        return added

    def _inventory_move_vals(self, product, qty, location):
        company = location.company_id or self.env.company
        quant = self.env['stock.quant'].sudo().new({
            'product_id': product.id, 'location_id': location.id, 'company_id': company.id,
        })
        loss_location = product.with_company(company).property_stock_inventory
        return quant.with_context(
            inventory_name='Merce pronta per Amazon FBA non ancora inventariata',
        )._get_inventory_move_values(qty, loss_location, location)

    def note_added_stock(self, picking, added):
        """Scrive sul trasferimento quanto è stato aggiunto: la giacenza cambia, deve restare visibile."""
        if not added:
            return
        rows = Markup().join(
            Markup('<li>%s: +%s</li>') % (product.display_name, f'{qty:g}') for product, qty in added.items()
        )
        picking.message_post(body=Markup('Giacenza aggiunta in %s (merce non ancora inventariata):<ul>%s</ul>') % (
            picking.location_id.display_name, rows,
        ))

    # ------------------------------------------------------------------
    # Chiusura
    # ------------------------------------------------------------------

    def close(self, picking, check_lowered=False):
        """
        Chiude il trasferimento con TUTTE le righe: per ognuna la quantità da
        spedire (stock.move.x_amazon_ship_qty), aggiungendo la giacenza che
        manca. 'check_lowered' (pulsante "Valida", dove la colonna Quantità è
        in vista): se è stata abbassata sotto la prevista si chiede di
        decidere, invece di spedire più pezzi di quelli scritti.
        """
        picking.ensure_one()
        if picking.state == 'draft':
            picking.action_confirm()
        moves = picking.move_ids.filtered(lambda m: m.state not in ('done', 'cancel') and m.x_amazon_ship_qty > 0)
        if not moves:
            raise UserError(f'{picking.name}: nessuna riga da spedire.')
        if not picking._amazon_is_from_shelf():
            self._check_labels(moves)
        if check_lowered:
            self._check_lowered(moves)

        needed = {}
        for move in moves:
            needed[move.product_id] = needed.get(move.product_id, 0) + move.x_amazon_ship_qty - move.quantity
        self.note_added_stock(picking, self.add_missing_stock(needed, picking.location_id))

        for move in moves:
            qty = move.x_amazon_ship_qty
            if move.product_uom_qty != qty:
                move.product_uom_qty = qty
            move.quantity = qty
            move.picked = True
        picking.with_context(skip_immediate=True, skip_backorder=True)._action_done()

    def _check_labels(self, moves):
        unknown = moves.filtered(lambda m: not m.product_id._get_amazon_fnsku())
        if unknown:
            raise UserError(
                'FNSKU non ancora importato, esegui prima "Import FNSKU": '
                + ', '.join(unknown.mapped('product_id.display_name'))
            )
        missing = [
            f'- {move.product_id.display_name}: {move.x_amazon_ship_qty - move.x_amazon_labeled_qty:g} '
            f'su {move.x_amazon_ship_qty:g}'
            for move in moves
            if move.x_amazon_needs_label and move.x_amazon_labeled_qty < move.x_amazon_ship_qty
        ]
        if missing:
            raise UserError(
                'Etichettatura incompleta, mancano le etichette FNSKU di:\n' + '\n'.join(missing)
                + '\n\nStampale da "Etichetta FBA (FNSKU)", oppure abbassa la quantità prevista della riga.'
            )

    def _check_lowered(self, moves):
        """
        Quantità sotto la prevista con merce libera in magazzino = abbassata
        a mano. Senza merce libera è solo giacenza non inventariata, e si
        aggiunge da sola.
        """
        lowered = moves.filtered(
            lambda m: m.quantity < m.product_uom_qty and self.free_qty(m.product_id, m.location_id) > 0
        )
        if lowered:
            raise UserError(
                'La quantità è più bassa della prevista. Scrivi lo stesso numero nelle due colonne:\n'
                + '\n'.join(
                    f'- {m.product_id.display_name}: prevista {m.product_uom_qty:g}, quantità {m.quantity:g}'
                    for m in lowered
                )
            )
