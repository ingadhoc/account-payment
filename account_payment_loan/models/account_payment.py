from odoo import Command, _, api, fields, models


class AccountPayment(models.Model):
    _inherit = "account.payment"

    loan_surcharge = fields.Monetary(
        compute="_compute_loan_surcharge",
        store=True,
        readonly=False,
        tracking=True,
    )
    is_loan_payment = fields.Boolean(compute="_compute_is_loan_payment", store=True)

    @api.depends("to_pay_move_line_ids")
    def _compute_is_loan_payment(self):
        for rec in self:
            loan_account_id = rec.company_id._get_loan_setting("loan_journal_id").default_account_id
            rec.is_loan_payment = rec.to_pay_move_line_ids.filtered(
                lambda x: x.account_id == loan_account_id and not x.move_id.loan_move_ids
            ).exists()

    @api.depends("date", "to_pay_move_line_ids", "state", "currency_id")
    def _compute_loan_surcharge(self):
        for rec in self:
            if rec.state != "draft":
                rec.loan_surcharge = 0.0
                continue

            loan_surcharge = 0.0
            daily_interest = rec.company_id._get_loan_setting("late_payment_interest") / 30
            loan_account_id = rec.company_id._get_loan_setting("loan_journal_id").default_account_id

            lines = rec.to_pay_move_line_ids.filtered(
                lambda l: l.account_id == loan_account_id
                and l.date_maturity
                and l.date_maturity < rec.date
                and l.amount_residual
            )

            for line in lines:
                last_calc = line.move_id.last_interest_date_calculation
                base_date = max(line.date_maturity, last_calc) if last_calc else line.date_maturity
                diff_days = max((rec.date - base_date).days, 0)
                residual = line.currency_id._convert(
                    line.amount_residual_currency, rec.currency_id, rec.company_id, rec.date
                )
                loan_surcharge += daily_interest * diff_days * residual

            rec.loan_surcharge = loan_surcharge

    def action_post(self):
        for rec in self.filtered(lambda p: p.is_loan_payment):
            if rec.loan_surcharge:
                # intereses ganado  y perdidos
                loan_account_id = rec.company_id._get_loan_setting("loan_journal_id").default_account_id
                late_payment_interest_account_id = rec.company_id._get_loan_setting("account_late_payment_interest")
                loan_move_ids = rec.to_pay_move_line_ids.filtered(lambda x: x.account_id == loan_account_id).mapped(
                    "move_id"
                )
                move_names = ", ".join(loan_move_ids.mapped("name"))
                loan_base_move_ids = (
                    rec.to_pay_move_line_ids.filtered(lambda x: x.account_id == loan_account_id)
                    .mapped("move_id")
                    .filtered(lambda x: not x.loan_move_ids)
                )
                # the interest has to be in the currency of the loan to be paid along with it
                loan_currency = rec.to_pay_move_line_ids.filtered(
                    lambda x: x.account_id == loan_account_id
                ).currency_id[:1]
                loan_surcharge = rec.currency_id._convert(rec.loan_surcharge, loan_currency, rec.company_id, rec.date)
                interest_move_data = {
                    "currency_id": loan_currency.id,
                    "partner_id": rec.partner_id.id,
                    "loan_move_ids": [Command.set(loan_base_move_ids.ids)],
                    "journal_id": rec.company_id._get_loan_setting("loan_journal_id").id,
                    "company_id": rec.company_id.id,
                    "ref": _("Interest for %s") % move_names,
                    "line_ids": [
                        Command.create(
                            self.env["account.move"]._prepare_loan_line_vals(
                                rec.company_id,
                                loan_currency,
                                -loan_surcharge,
                                account_id=late_payment_interest_account_id.id,
                                name=_("Late payment interest"),
                            )
                        ),
                        Command.create(
                            self.env["account.move"]._prepare_loan_line_vals(
                                rec.company_id,
                                loan_currency,
                                loan_surcharge,
                                account_id=loan_account_id.id,
                                name=_("Late payment interest"),
                            )
                        ),
                    ],
                }
                interest_move = self.env["account.move"].create(interest_move_data)
                interest_move.action_post()
                # TODO unificar ??
                # interest_moves = self.env["account.move"].create_financial_surchage_move(rec.loan_surcharge)

                loan_move_ids.last_interest_date_calculation = rec.date
                loan_surcharge_line = interest_move.line_ids.filtered(lambda x: x.account_id == loan_account_id)
                rec.to_pay_move_line_ids = [Command.link(loan_surcharge_line.id)]

        return super().action_post()

    def _reconcile_after_post(self):
        for rec in self.filtered(lambda x: x.company_id.use_payment_pro and not x.is_internal_transfer):
            counterpart_aml = rec.mapped("move_id.line_ids").filtered(
                lambda r: not r.reconciled and r.account_id.account_type in self._get_valid_payment_account_types()
            )
            debt_aml = rec.to_pay_move_line_ids.filtered(lambda x: x.move_id.loan_move_ids)
            if counterpart_aml and debt_aml:
                (counterpart_aml + (debt_aml)).reconcile()
        super()._reconcile_after_post()
