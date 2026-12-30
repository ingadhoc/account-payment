from odoo import api, fields, models


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    breakdown_debt_line_id = fields.Many2one(
        "account.move.line",
        string="Breakdown Debt",
        copy=False,
        index="btree_not_null",
        help="On a counterpart line of a broken down payment, the debt this part is reconciled with.",
    )
    breakdown_currency_id = fields.Many2one(
        "res.currency",
        compute="_compute_breakdown_currency_id",
        help="The debt currency of the payment, which may not be the one of this line.",
    )
    breakdown_amount = fields.Monetary(
        string="Amount to Allocate",
        currency_field="breakdown_currency_id",
        compute="_compute_breakdown_amount",
        readonly=False,
        help="How much of the payment goes to this debt. If no debt has an amount, the payment is matched with the "
        "oldest debts first.",
    )

    @api.depends("currency_id")
    @api.depends_context("breakdown_payment_id")
    def _compute_breakdown_currency_id(self):
        payment = self.env["account.payment"].browse(self.env.context.get("breakdown_payment_id"))
        for line in self:
            line.breakdown_currency_id = payment.counterpart_currency_id or line.currency_id

    @api.depends_context("breakdown_payment_id")
    def _compute_breakdown_amount(self):
        """Not stored: the payment saves it in its breakdown (see account.payment.write)."""
        amounts = {}
        if payment_id := self.env.context.get("breakdown_payment_id"):
            payment = self.env["account.payment"].browse(payment_id)
            amounts = {line.move_line_id.id: line.amount for line in payment.breakdown_ids}
        for line in self:
            line.breakdown_amount = amounts.get(line._origin.id, 0.0)
