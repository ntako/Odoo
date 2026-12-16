from odoo import api, fields, models

from ..services.fba_shipment_service import FbaShipmentService


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    x_amazon_is_fba_shipment = fields.Boolean(
        'Spedizione Amazon FBA', compute='_compute_x_amazon_is_fba_shipment',
        help="True se la destinazione di questo trasferimento è la location "
             "'In transito verso Amazon' (creata da ship_to_fba) — usato solo per "
             "mostrare il pulsante di etichettatura FNSKU sul picking giusto.",
    )

    @api.depends('location_dest_id')
    def _compute_x_amazon_is_fba_shipment(self):
        transit_id = int(
            self.env['ir.config_parameter'].sudo().get_param(
                'ke_amazon_sync.transit_location_id', 0
            ) or 0
        )
        for picking in self:
            picking.x_amazon_is_fba_shipment = bool(transit_id) and picking.location_dest_id.id == transit_id

    def _amazon_is_from_shelf(self):
        """Trasferimento creato da un piano inbound partito dallo scaffale: etichette stampate dai colli."""
        self.ensure_one()
        return bool(self.env['ke.amazon.inbound.plan'].sudo().search_count(
            [('picking_id', '=', self.id), ('from_shelf', '=', True)], limit=1,
        ))

    def button_validate(self):
        """
        Spedizioni FBA: stessa chiusura del wizard di etichettatura. La
        validazione standard scartava senza avviso le righe non ancora
        segnate come prelevate (CAV/INT/00012, 2026-12-14: 5 righe annullate).
        """
        fba = self.filtered(lambda p: p.x_amazon_is_fba_shipment and p.state not in ('done', 'cancel'))
        for picking in fba:
            FbaShipmentService(self.env).close(picking, check_lowered=True)
        others = self - fba
        return super(StockPicking, others).button_validate() if others else True

    def action_open_amazon_fba_prep_wizard(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'ke.amazon.fba.prep.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_picking_id': self.id},
        }

    def action_open_amazon_inbound_plan(self):
        """
        Apre il piano inbound già collegato a questo trasferimento, o ne apre
        uno nuovo precompilato se non esiste ancora — visibile solo quando il
        trasferimento è 'In transito verso Amazon' e già validato (vedi
        x_amazon_is_fba_shipment), cioè già etichettato FNSKU.
        """
        self.ensure_one()
        plan = self.env['ke.amazon.inbound.plan'].search(
            [('picking_id', '=', self.id), ('state', 'not in', ('error', 'cancelled'))], limit=1,
        )
        if plan:
            return {
                'type': 'ir.actions.act_window',
                'res_model': 'ke.amazon.inbound.plan',
                'view_mode': 'form',
                'res_id': plan.id,
            }
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'ke.amazon.inbound.plan',
            'view_mode': 'form',
            'context': {'default_picking_id': self.id},
        }

    def _send_confirmation_email(self):
        """Niente email di spedizione per le consegne degli ordini importati (vedi SyncEngine._NO_CUSTOMER_MESSAGES)."""
        if self.env.context.get('ke_no_delivery_mail'):
            return
        return super()._send_confirmation_email()
