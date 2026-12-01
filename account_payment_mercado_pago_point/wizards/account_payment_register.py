from odoo import _, api, fields, models
from odoo.exceptions import UserError


class AccountPaymentRegister(models.TransientModel):
    _inherit = "account.payment.register"

    mp_terminal_id = fields.Many2one(
        "mercado_pago.point.terminal",
        string="Point terminal",
        compute="_compute_mp_terminal_id",
        store=True,
        readonly=False,
        domain="[('journal_id', '=', journal_id), '|', ('user_ids', '=', False), ('user_ids', 'in', [uid])]",
    )

    @api.depends("journal_id", "payment_method_code")
    def _compute_mp_terminal_id(self):
        for wizard in self:
            wizard.mp_terminal_id = wizard.journal_id._mp_point_default_terminal(
                wizard.payment_method_code, wizard.mp_terminal_id
            )

    def _mp_point_payment_vals(self, vals):
        # Without write-off values the payment is created in draft and without journal entry:
        # it gets them when Mercado Pago confirms. The link to the invoices is kept meanwhile.
        if vals.pop("write_off_line_vals", None) or vals.get("force_balance"):
            raise UserError(_("With Mercado Pago Point, the payment difference cannot be written off."))
        vals["mp_terminal_id"] = self.mp_terminal_id.id
        return vals

    def _create_payment_vals_from_wizard(self, batch_result):
        vals = super()._create_payment_vals_from_wizard(batch_result)
        return self._mp_point_payment_vals(vals) if self.payment_method_code == "mp_point" else vals

    def _create_payment_vals_from_batch(self, batch_result):
        vals = super()._create_payment_vals_from_batch(batch_result)
        return self._mp_point_payment_vals(vals) if self.payment_method_code == "mp_point" else vals

    def action_create_payments(self):
        if self.payment_method_code != "mp_point":
            return super().action_create_payments()
        if len(self.batches) > 1:
            raise UserError(_("With Mercado Pago Point, charge one payment at a time."))
        # The standard flow posts the payment: action_post sends the order and keeps it in draft.
        payment = self._create_payments()
        # A successful POST always creates the order in "created": no need to ask Mercado Pago again.
        return payment._mp_point_wait_action("created")
