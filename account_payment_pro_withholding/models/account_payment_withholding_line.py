from odoo import api, models


class AccountPaymentWithholdingLine(models.Model):
    _inherit = "account.payment.withholding.line"

    # this override wins the MRO, so its @api.depends is the one the registry reads: it has to carry the ones of
    # l10n_account_withholding_tax too, or the amounts of the lines are recomputed before the payment gives them a
    # currency
    @api.depends("payment_id.withhold", "payment_id.amount", "payment_id.use_payment_pro")
    def _compute_comodel_percentage_paid_factor(self):
        """EXTENDS l10n_account_withholding_tax: the core prorates the lines of a withhold-only payment over its
        ``invoice_ids``, which payment pro fills only once the payment is posted. Here the debt lives in
        ``to_pay_move_line_ids`` and the lines already come from it, so they are taken whole."""
        payment_pro_lines = self.filtered(lambda line: line.payment_id.use_payment_pro)
        super(AccountPaymentWithholdingLine, self - payment_pro_lines)._compute_comodel_percentage_paid_factor()
        payment_pro_lines.comodel_percentage_paid_factor = 1.0

    @api.depends("payment_id")
    def _compute_company_id(self):
        """EXTENDS l10n_account_withholding_tax: a line with no payment still belongs to a company.

        The core takes the company from the payment, and every amount it rounds falls back to that company's
        currency when the payment has none. While an onchange of payment pro replaces the lines, the ones it
        dropped stay in the cache without their payment: with no company either, the core rounds with an empty
        currency and raises "Expected singleton: res.currency()".
        """
        super()._compute_company_id()
        for line in self:
            if not line.company_id:
                line.company_id = line.payment_id.company_id or self.env.company
