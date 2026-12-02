import logging
import uuid

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

ACTIVE_STATUSES = ("created", "at_terminal")
KO_STATUSES = ("canceled", "expired", "failed")
# Editing these while an order waits on the terminal would post something different from what was charged.
MP_LOCKED_FIELDS = {"amount", "currency_id", "journal_id", "payment_method_line_id", "mp_terminal_id", "payment_type"}


class AccountPayment(models.Model):
    _inherit = "account.payment"

    mp_terminal_id = fields.Many2one(
        "mercado_pago.point.terminal",
        string="Point terminal",
        compute="_compute_mp_terminal_id",
        store=True,
        readonly=False,
        copy=False,
        domain="[('journal_id', '=', journal_id), '|', ('user_ids', '=', False), ('user_ids', 'in', [uid])]",
    )
    mp_order = fields.Char(string="Mercado Pago order", copy=False, readonly=True, index="btree_not_null")
    mp_payment = fields.Char(
        string="Mercado Pago payment",
        copy=False,
        readonly=True,
        help="Payment ID in Mercado Pago, the one shown in its account statement.",
    )

    @api.depends("journal_id", "payment_method_code")
    def _compute_mp_terminal_id(self):
        for payment in self:
            payment.mp_terminal_id = payment.journal_id._mp_point_default_terminal(
                payment.payment_method_code, payment.mp_terminal_id
            )

    def write(self, vals):
        if MP_LOCKED_FIELDS & vals.keys() and self.filtered(lambda p: p.state == "draft" and p.mp_order):
            raise UserError(_("This payment has an order on the Mercado Pago terminal: cancel it before changing it."))
        return super().write(vals)

    def action_post(self):
        if self.env.context.get("mp_point_confirmed"):
            return super().action_post()
        to_send = self.filtered(
            lambda p: p.payment_method_code == "mp_point" and p.payment_type == "inbound" and p.state == "draft"
        )
        if not to_send:
            return super().action_post()
        if len(to_send) > 1:
            raise UserError(_("With Mercado Pago Point, charge one payment at a time."))
        rest = self - to_send
        if rest:
            super(AccountPayment, rest).action_post()
        # The payment stays in draft until Mercado Pago confirms the order.
        if to_send.mp_order:
            order = to_send._mp_point_get_order()
            status = order.get("status")
            if status == "processed":
                to_send._mp_point_confirm(order)
                return True
            if status in ACTIVE_STATUSES:
                return to_send._mp_point_wait_action(status)
        return to_send._mp_point_wait_action(to_send._mp_point_send_order())

    def _mp_point_format_amount(self):
        # Mercado Pago rejects decimals for currencies without them (e.g. CLP).
        decimals = min(self.currency_id.decimal_places, 2)
        return f"{self.amount:.{decimals}f}"

    def _mp_point_send_order(self):
        """Send the amount to the terminal and keep the order on the payment. Returns the order status."""
        self.ensure_one()
        if not self.mp_terminal_id:
            raise UserError(_("Choose a Mercado Pago Point terminal."))
        if self.amount <= 0:
            raise UserError(_("The amount must be positive."))
        if not self.mp_terminal_id.mp_terminal:
            raise UserError(_("The terminal has no Mercado Pago terminal ID: check it in Mercado Pago."))
        amount = self._mp_point_format_amount()
        payload = {
            "type": "point",
            "external_reference": f"ODOO-PAY{self.id}-{uuid.uuid4().hex[:8]}",
            "expiration_time": "PT15M",
            "transactions": {"payments": [{"amount": amount}]},
            "config": {"point": {"terminal_id": self.mp_terminal_id.mp_terminal}},
        }
        resp = self.mp_terminal_id._mp_point_client().call("post", "/v1/orders", payload, idempotent=True)
        if "id" not in resp:
            raise UserError(_("Unexpected Mercado Pago response: %s", resp))
        self.write({"mp_order": resp["id"], "mp_payment": False})
        self.message_post(
            body=_(
                "Amount %(amount)s sent to terminal %(terminal)s (order %(order)s).",
                amount=amount,
                terminal=self.mp_terminal_id.name,
                order=resp["id"],
            )
        )
        return resp.get("status")

    def _mp_point_get_order(self):
        self.ensure_one()
        if not self.mp_order:
            raise UserError(_("This payment has no Mercado Pago order."))
        return self.mp_terminal_id._mp_point_client().call("get", f"/v1/orders/{self.mp_order}")

    def _mp_point_confirm(self, order):
        """Post the payment for a processed order and reconcile it with its invoices."""
        self.ensure_one()
        # Two "Check" can arrive together (click and webhook): lock and re-check, so it is posted once.
        self.env.cr.execute("SELECT id FROM account_payment WHERE id = %s FOR UPDATE", [self.id])
        self.invalidate_recordset(["state"])
        if self.state != "draft":
            return
        mp_payments = order.get("transactions", {}).get("payments") or []
        charged = mp_payments[0].get("amount") if mp_payments else None
        if charged is None or self.currency_id.compare_amounts(float(charged), self.amount):
            _logger.warning(
                "Mercado Pago Point: order %s charged %s, payment %s is %s",
                self.mp_order,
                charged,
                self.id,
                self.amount,
            )
            raise UserError(
                _(
                    "Mercado Pago charged %(charged)s on order %(order)s, but the payment is %(amount)s. "
                    "The payment was not posted: check the charge in Mercado Pago.",
                    charged=charged,
                    order=self.mp_order,
                    amount=self._mp_point_format_amount(),
                )
            )
        # reference_id is the payment ID of the account statement; the orders API one (PAY...) is the fallback.
        mp_payment = mp_payments and (mp_payments[0].get("reference_id") or mp_payments[0].get("id"))
        if mp_payment:
            # In the memo it reaches the journal items, so each charge matches its own statement line.
            tag = f"MP {mp_payment}"
            self.write({"mp_payment": mp_payment, "memo": f"{self.memo} - {tag}" if self.memo else tag})
        self.with_context(mp_point_confirmed=True).action_post()
        lines = self.invoice_ids.line_ids.filtered(
            lambda line: line.account_id.account_type in self._get_valid_payment_account_types() and not line.reconciled
        )
        if lines:
            self.env["account.payment.register"]._reconcile_payments([{"payment": self, "to_reconcile": lines}])
        self.message_post(body=_("Mercado Pago confirmed order %s. Payment posted.", self.mp_order))

    def _mp_point_end_order(self, status):
        """The order ended without payment: free the payment so it can be edited or charged again."""
        self.message_post(
            body=_("Mercado Pago order %(order)s ended as %(status)s.", order=self.mp_order, status=status)
        )
        self.mp_order = False

    def _mp_point_wait_action(self, status=None):
        self.ensure_one()
        wait = self.env["mercado_pago.point.wait"].create({"payment_id": self.id, "mp_order_status": status})
        return wait._action_open()

    def _mp_point_sync_order(self):
        """Bring the order status; free the payment if the order ended without being charged."""
        self.ensure_one()
        status = self._mp_point_get_order().get("status")
        if status in KO_STATUSES:
            self._mp_point_end_order(status)
            # An open wait window shows the final status and offers to retry.
            self.env["mercado_pago.point.wait"].search([("payment_id", "=", self.id)]).mp_order_status = status
        return status

    def action_mp_point_open_wait(self):
        self.ensure_one()
        status = self._mp_point_sync_order()
        if not self.mp_order:
            # Freed: the form reloads with the payment editable.
            return True
        return self._mp_point_wait_action(status)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_mp_point_pending_order(self):
        if self.filtered(lambda p: p.state == "draft" and p.mp_order):
            raise UserError(_("This payment has an order on the Mercado Pago terminal: cancel it before deleting it."))
