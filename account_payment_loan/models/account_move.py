from odoo import Command, _, api, fields, models


class AccountMove(models.Model):
    _inherit = "account.move"

    is_loan = fields.Boolean(compute="_compute_is_loan")
    loan_move_ids = fields.Many2many("account.move", "account_move_loan_rel", "move_id", "loan_move_id")
    loan_description = fields.Html()
    last_interest_date_calculation = fields.Date(
        help="The date when the last interest calculation was performed for this move."
    )

    def _compute_is_loan(self):
        for rec in self:
            rec.is_loan = bool(
                rec.journal_id == rec.company_id._get_loan_setting("loan_journal_id") and not rec.loan_move_ids
            )

    def action_register_loan(self):
        return self.line_ids.action_register_loan()

    @api.model
    def _prepare_loan_line_vals(self, company, currency, amount, **vals):
        """Values of a loan journal item. A positive amount is a debit, in the given currency."""
        amount = currency.round(amount)
        return {
            "currency_id": currency.id,
            "amount_currency": amount,
            "balance": currency._convert(amount, company.currency_id, company, fields.Date.today()),
            **vals,
        }

    def _get_total_debit(self, date=False, currency=None):
        """Late payment interest at the given date, in company currency unless the currency of the loans is given."""
        date = date if date else fields.Date.today()
        loan_surcharge = 0.0
        for rec in self.filtered(lambda x: not x.loan_move_ids):
            late_payment_interest = rec.company_id._get_loan_setting("late_payment_interest")
            daily_interest = late_payment_interest / 30
            loan_account_id = rec.company_id._get_loan_setting("loan_journal_id").default_account_id

            for line_id in rec.line_ids.filtered(
                lambda x: x.account_id == loan_account_id
                and x.date_maturity
                and x.date_maturity < date
                and x.amount_residual
            ):
                last_interest_date_calculation = (
                    max(line_id.date_maturity, line_id.move_id.last_interest_date_calculation)
                    if line_id.move_id.last_interest_date_calculation
                    else line_id.date_maturity
                )
                diff_days = (
                    (date - last_interest_date_calculation).days
                    if (date - last_interest_date_calculation).days > 0
                    else 0
                )
                residual = (
                    line_id.amount_residual_currency if line_id.currency_id == currency else line_id.amount_residual
                )
                loan_surcharge += daily_interest * diff_days * residual

        return loan_surcharge

    def create_financial_surchage_move(self, date=False):
        date = date if date else fields.Date.today()
        interest_move = self.env["account.move"]
        for rec in self:
            loan_surcharge = rec._get_total_debit(date, currency=rec.currency_id)
            # intereses ganado  y perdidos
            loan_account_id = rec.company_id._get_loan_setting("loan_journal_id").default_account_id
            late_payment_interest_account_id = rec.company_id._get_loan_setting("account_late_payment_interest")
            move_names = ", ".join(rec.filtered(lambda x: not x.loan_move_ids).mapped("name"))
            interest_move_data = {
                "partner_id": rec.partner_id.id,
                "journal_id": rec.company_id._get_loan_setting("loan_journal_id").id,
                "company_id": rec.company_id.id,
                "currency_id": rec.currency_id.id,
                "ref": _("Interest for %s") % move_names,
                "loan_move_ids": [Command.set(rec.ids)],
                "line_ids": [
                    Command.create(
                        self._prepare_loan_line_vals(
                            rec.company_id,
                            rec.currency_id,
                            -loan_surcharge,
                            account_id=late_payment_interest_account_id.id,
                            name=_("Late payment interest"),
                        )
                    ),
                    Command.create(
                        self._prepare_loan_line_vals(
                            rec.company_id,
                            rec.currency_id,
                            loan_surcharge,
                            account_id=loan_account_id.id,
                            name=_("Late payment interest"),
                        )
                    ),
                ],
            }
            interest_move |= self.env["account.move"].create(interest_move_data)
            rec.last_interest_date_calculation = date
        interest_move.action_post()
        return interest_move
