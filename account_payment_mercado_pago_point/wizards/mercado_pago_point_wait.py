from odoo import _, fields, models
from odoo.exceptions import UserError

from ..models.account_payment import ACTIVE_STATUSES

KO_STATUSES = ("canceled", "expired", "failed")


class MercadoPagoPointWait(models.TransientModel):
    """Window shown while the customer pays on the terminal. Everything it needs lives on the payment."""

    _name = "mercado_pago.point.wait"
    _description = "Waiting for Mercado Pago Point"

    payment_id = fields.Many2one("account.payment", required=True, readonly=True, ondelete="cascade")
    terminal_id = fields.Many2one(related="payment_id.mp_terminal_id")
    amount = fields.Monetary(related="payment_id.amount")
    currency_id = fields.Many2one(related="payment_id.currency_id")
    mp_order = fields.Char(related="payment_id.mp_order")
    mp_order_status = fields.Char(string="Status", readonly=True)

    def _action_open(self):
        return self._get_records_action(name=_("Charge on the terminal"), target="new", context={})

    def action_check(self):
        self.ensure_one()
        if self.payment_id.state != "draft":
            return self.payment_id._get_records_action(context={})
        if not self.mp_order:
            return self._action_open()
        order = self.payment_id._mp_point_get_order()
        self.mp_order_status = order.get("status")
        if self.mp_order_status == "processed":
            self.payment_id._mp_point_confirm(order)
        elif self.mp_order_status in KO_STATUSES:
            self.payment_id._mp_point_end_order(self.mp_order_status)
        if self.payment_id.state != "draft":
            return self.payment_id._get_records_action(context={})
        return self._action_open()

    def action_cancel_order(self):
        self.ensure_one()
        if self.mp_order_status not in ACTIVE_STATUSES:
            raise UserError(_("The order cannot be canceled in status %s.", self.mp_order_status))
        headers = {"x-allow-cancelable-status": "at_terminal"} if self.mp_order_status == "at_terminal" else None
        resp = self.terminal_id._mp_point_client().call(
            "post", f"/v1/orders/{self.mp_order}/cancel", {}, idempotent=True, headers=headers
        )
        # From at_terminal the cancellation is async: "Check" or the webhook brings the final status.
        self.mp_order_status = resp.get("status") or self.mp_order_status
        if self.mp_order_status in KO_STATUSES:
            self.payment_id._mp_point_end_order(self.mp_order_status)
        return self._action_open()

    def action_retry(self):
        self.ensure_one()
        if self.mp_order_status not in KO_STATUSES:
            raise UserError(_("Only a canceled, expired or failed order can be retried."))
        self.mp_order_status = self.payment_id._mp_point_send_order()
        return self._action_open()
