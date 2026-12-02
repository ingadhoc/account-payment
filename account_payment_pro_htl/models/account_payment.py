from odoo import api, fields, models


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

    # last rate seen by the form, to keep the debt currency amount when the rate changes
    htl_prev_rate = fields.Float(digits=0, copy=False)
    htl_prev_currency_id = fields.Many2one("res.currency", copy=False)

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

    @api.onchange("counterpart_rate")
    def _onchange_counterpart_rate_hold_debt_amount(self):
        """With a debt currency other than the payment one, a new rate
        (date or rate edited) keeps the amount in debt currency and moves the payment amount."""
        for rec in self:
            prev_rate = rec.htl_prev_rate
            same_currency = rec.counterpart_currency_id == rec.htl_prev_currency_id
            if (
                rec.state == "draft"
                and rec.currency_id
                and rec.counterpart_currency_id != rec.currency_id
                and same_currency
                and prev_rate
                and rec.counterpart_rate
                and rec.amount_exact
                and rec.counterpart_rate != prev_rate
            ):
                amount = rec.amount_exact * prev_rate / rec.counterpart_rate
                rec.amount_exact = amount
                rec.amount = amount
            rec.htl_prev_rate = rec.counterpart_rate
            rec.htl_prev_currency_id = rec.counterpart_currency_id
