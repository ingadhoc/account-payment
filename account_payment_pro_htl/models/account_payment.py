from odoo import api, models


class AccountPayment(models.Model):
    _inherit = "account.payment"

    def action_htl_new_payment(self):
        """Create the draft right away and open it: a saved payment keeps the amount loaded by the user."""
        return self.create({})._get_records_action()

    def _htl_follows_debt(self):
        """Payments whose amount may still follow the debt: all of them outside the form of this
        module, and in it those with an amount proposed by the system (zero, or the one sent by
        register payment)."""
        if not self.env.context.get("htl_hold_amount"):
            return self
        proposed = self.env.context.get("default_amount")
        return self.filtered(
            lambda rec: not rec.currency_id
            or rec.currency_id.is_zero(rec.amount)
            or (proposed and rec.currency_id.is_zero(rec.amount - proposed))
        )

    @api.onchange("partner_id")
    def _onchange_partner_id_follow_debt(self):
        """A new partner brings a new debt: the amount follows it. Unsaved payments are left to the standard."""
        if not self.env.context.get("htl_hold_amount"):
            return
        for rec in self:
            if (
                rec._origin.id
                and rec.state == "draft"
                and rec.use_payment_pro
                and rec.currency_id
                and rec.to_pay_move_line_ids
                and not rec._is_latam_check_payment()
            ):
                rec.action_adjust_amount_for_difference()

    @api.onchange("withholdings_amount")
    def _onchange_withholdings(self):
        return super(AccountPayment, self._htl_follows_debt())._onchange_withholdings()
