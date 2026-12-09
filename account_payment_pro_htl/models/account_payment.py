from odoo import api, models


class AccountPayment(models.Model):
    _inherit = "account.payment"

    def action_htl_new_payment(self):
        """Create the draft right away and open it: a saved payment keeps the amount loaded by the user."""
        payment = self.create({})
        return {
            "type": "ir.actions.act_window",
            "res_model": "account.payment",
            "res_id": payment.id,
            "views": [(False, "form")],
            "target": "current",
        }

    def _htl_follows_debt(self):
        """Payments whose amount may still follow the debt: those with an amount proposed by
        the system (zero, or the one sent by register payment)."""
        proposed = self.env.context.get("default_amount")
        return self.filtered(
            lambda rec: not rec.currency_id
            or rec.currency_id.is_zero(rec.amount)
            or (proposed and rec.currency_id.is_zero(rec.amount - proposed))
        )

    @api.onchange("partner_id")
    def _onchange_partner_id_follow_debt(self):
        """A new partner brings a new debt: the amount follows it."""
        for rec in self:
            if (
                rec.state == "draft"
                and rec.use_payment_pro
                and rec.currency_id
                and rec.to_pay_move_line_ids
                and not rec._is_latam_check_payment()
            ):
                rec.action_adjust_amount_for_difference()

    @api.onchange("withholdings_amount")
    def _onchange_withholdings(self):
        return super(AccountPayment, self._htl_follows_debt())._onchange_withholdings()
