from dateutil.relativedelta import relativedelta
from odoo import Command, _, api, fields, models
from odoo.exceptions import RedirectWarning, UserError


class AccountLoanRegister(models.TransientModel):
    _name = "account.loan.register"
    _description = "Account Loan Register"

    refinancial_loan_move_ids = fields.Many2many(
        comodel_name="account.move",
        string="Refinancial Loan",
    )
    company_id = fields.Many2one("res.company", store=True, compute="_compute_company_id")
    currency_id = fields.Many2one("res.currency", store=True, compute="_compute_currency_id")
    partner_id = fields.Many2one("res.partner", store=True, compute="_compute_partner_id")
    amount = fields.Monetary()
    move_line_ids = fields.Many2many(
        comodel_name="account.move.line",
        store=True,
        string="Move Lines",
        required=True,
        domain=[("reconciled", "=", False)],
    )

    card_id = fields.Many2one(
        comodel_name="account.card",
        string="Card",
        domain=[("is_loan", "=", True)],
        compute="_compute_card_id",
        store=True,
        required=True,
        readonly=False,
    )

    installment_id = fields.Many2one(
        "account.card.installment",
        string="Installment plan",
        compute="_compute_installment_id",
        store=True,
        readonly=False,
    )
    is_invoiceable = fields.Boolean(
        help="If checked, se creara una ND sino un asiento contable",
    )

    loan_description = fields.Html(compute="_compute_loan_description")

    note = fields.Text(string="Internal Note")

    loan_terms = fields.Html(
        string="Terms & Conditions",
        compute="_compute_loan_terms",
        store=True,
        readonly=False,
    )

    def _check_installment_divisor(self):
        plan = self.installment_id
        if plan and plan.divisor < 1:
            raise RedirectWarning(
                _(
                    'The installment plan "%(plan)s" has the Divisor in 0; for a loan it must be 1 or more. '
                    "Fix it on the card.",
                    plan=plan.name,
                ),
                {
                    "type": "ir.actions.act_window",
                    "res_model": "account.card",
                    "res_id": plan.card_id.id,
                    "view_mode": "form",
                    "views": [(False, "form")],
                },
                _("Go to the card"),
            )

    def _check_due_day(self):
        card = self.card_id
        if card.loan_due_method == "next_day_number" and card.due_day < 1:
            raise RedirectWarning(
                _(
                    'The card "%(card)s" has no Due Day; it is needed because its installments are due every month '
                    "on the same day number. Set it on the card.",
                    card=card.name,
                ),
                {
                    "type": "ir.actions.act_window",
                    "res_model": "account.card",
                    "res_id": card.id,
                    "view_mode": "form",
                    "views": [(False, "form")],
                },
                _("Go to the card"),
            )

    def _get_loan_installemnts(self):
        self._check_installment_divisor()
        self._check_due_day()
        installments = []
        amount_total = self.amount * self.installment_id.surcharge_coefficient
        for divisor in range(1, self.installment_id.divisor + 1):
            date_maturity = fields.Date.today() + relativedelta(months=divisor)
            if self.card_id.loan_due_method == "next_day_number":
                last_day = (date_maturity + relativedelta(day=31)).day
                date_maturity = date_maturity.replace(day=min(self.card_id.due_day, last_day))
            installments.append(
                {
                    "divisor": divisor,
                    "amount": amount_total / self.installment_id.divisor,
                    "date_maturity": date_maturity,
                }
            )
        return installments

    @api.depends("installment_id", "amount")
    def _compute_loan_description(self):
        with_instament = self.filtered("installment_id")
        for record in with_instament:
            record._check_installment_divisor()
            record.loan_description = self.env["ir.ui.view"]._render_template(
                "account_payment_loan.loan_description", {"doc": record}
            )
        (self - with_instament).loan_description = ""

    @api.depends("company_id")
    def _compute_loan_terms(self):
        for record in self:
            record.loan_terms = record.company_id.loan_terms

    @api.depends("move_line_ids")
    def _compute_currency_id(self):
        for record in self:
            record.currency_id = record.move_line_ids[0].currency_id

    @api.depends("move_line_ids")
    def _compute_partner_id(self):
        for record in self:
            record.partner_id = record.move_line_ids[0].partner_id

    @api.depends("move_line_ids")
    def _compute_company_id(self):
        for record in self:
            record.company_id = record.move_line_ids[0].company_id

    @api.depends("company_id")
    def _compute_card_id(self):
        for record in self:
            record.card_id = self.env["account.card"].search(
                [("is_loan", "=", True), ("company_id", "in", [False, *record.company_id.parent_ids.ids])], limit=1
            )

    @api.depends("card_id.installment_ids")
    def _compute_installment_id(self):
        for record in self:
            if len(record.card_id.installment_ids.ids) > 0:
                record.installment_id = record.card_id.installment_ids.ids[0]
            else:
                record.installment_id = False

    @api.model
    def _get_loan_currency(self, lines):
        if len(lines.currency_id) > 1:
            raise UserError(_("All the lines must have the same currency. Select one loan at a time."))
        return lines.currency_id

    @api.model
    def default_get(self, fields):
        res = super().default_get(fields)
        if self.env.context.get("refinancial_loan_move_ids"):
            loan_move_ids = self.env["account.move"].browse(self.env.context.get("refinancial_loan_move_ids")).exists()
            res["refinancial_loan_move_ids"] = [Command.set(loan_move_ids.ids)]
            amls = loan_move_ids.mapped("line_ids").filtered(lambda x: x.debit and not x.reconciled)
            res["move_line_ids"] = [Command.set(amls.ids)]
            currency = self._get_loan_currency(amls)
            res["amount"] = loan_move_ids._get_total_debit(currency=currency) + sum(
                amls.mapped("amount_residual_currency")
            )

        elif self.env.context.get("active_ids"):
            amls = (
                self.env["account.move.line"]
                .browse(self.env.context.get("active_ids", []))
                .filtered(lambda x: x.debit and not x.reconciled and x.account_id.account_type == "asset_receivable")
            )
            res["move_line_ids"] = [Command.set(amls.ids)]
            self._get_loan_currency(amls)
            res["amount"] = sum(amls.mapped("amount_residual_currency"))
        if not res.get("move_line_ids") or res.get("amount", 0) <= 0:
            raise UserError(_("No valid lines or amount found."))
        return res

    def _prepare_loan_move_data(self):
        amount_total = self.amount * self.installment_id.surcharge_coefficient
        loan_account = self.company_id._get_loan_setting("loan_journal_id").default_account_id
        origin_moves = self.move_line_ids.mapped("move_id")
        if self.refinancial_loan_move_ids:
            # interest and extra charges moves are refinanced along with their loan, but they are not its origin
            origin_moves = origin_moves.filtered(lambda x: not x.loan_move_ids) or origin_moves
        move_names = ", ".join(filter(None, origin_moves.mapped("name")))
        if not self.refinancial_loan_move_ids:
            ref = _("Loan of %s") % move_names if move_names else _("Loan")
        else:
            ref = _("Refinancing of %s") % move_names if move_names else _("Refinancing")
        loan_move_data = {
            "partner_id": self.partner_id.id,
            "journal_id": self.company_id._get_loan_setting("loan_journal_id").id,
            "company_id": self.company_id.id,
            "currency_id": self.currency_id.id,
            "ref": ref,
            "loan_description": "%s %s <p>%s</p>" % (self.loan_description, self.loan_terms or "", self.note or ""),
            "line_ids": [],
        }
        receivable_account = self.move_line_ids[0].account_id
        lines = []

        def add_line(account, amount, name, **vals):
            lines.append(
                self.env["account.move"]._prepare_loan_line_vals(
                    self.company_id, self.currency_id, amount, account_id=account.id, name=name, **vals
                )
            )

        if self.is_invoiceable:
            add_line(receivable_account, -amount_total, _("credit"))
        else:
            add_line(receivable_account, -self.amount, _("credit"))
            add_line(
                self.company_id._get_loan_setting("account_late_payment_interest"),
                self.amount - amount_total,
                _("Financial Surcharge"),
            )
        for installment in self._get_loan_installemnts():
            add_line(
                loan_account,
                installment["amount"],
                _("%(origin)s | Installment %(number)s", origin=move_names, number=installment["divisor"])
                if move_names
                else _("Installment %s", installment["divisor"]),
                date_maturity=installment["date_maturity"],
            )
        last_installment = lines[-1]
        difference = self.currency_id.round(sum(line["amount_currency"] for line in lines))
        if difference:
            add_line(loan_account, -difference, _("Rounding"))
        # converting line by line can leave the entry unbalanced by some cents in company currency
        last_installment["balance"] -= self.company_id.currency_id.round(sum(line["balance"] for line in lines))
        loan_move_data["line_ids"] = [Command.create(line) for line in lines]
        return loan_move_data

    def action_register_loan(self):
        amount_total = self.amount * self.installment_id.surcharge_coefficient

        loan_move_data = self._prepare_loan_move_data()
        loan_move = self.env["account.move"].create(loan_move_data)
        loan_move.action_post()
        move_id = self.move_line_ids.mapped("move_id")[0]
        debit_note_id = self.env["account.move"]

        if self.is_invoiceable and not self.refinancial_loan_move_ids:
            product = self.company_id._get_loan_setting("product_surcharge_id")
            taxes = product.taxes_id._filter_taxes_by_company(self.company_id)
            total_excluded = taxes.with_context(force_price_include=True).compute_all(
                price_unit=amount_total - self.amount,
                currency=move_id.currency_id,
                quantity=1,
                product=product.sudo(),
                partner=move_id.partner_id,
            )["total_excluded"]

            if move_id.state != "draft":
                move_debit_note_wiz = (
                    self.env["account.debit.note"]
                    .with_context(active_model="account.move", active_ids=move_id.ids)
                    .create(
                        {
                            "date": fields.Date.context_today(self),
                            "reason": "Financial Surcharge",
                        }
                    )
                )
                debit_note_id = self.env["account.move"].browse(move_debit_note_wiz.create_debit().get("res_id"))

                debit_note_id.line_ids = [
                    Command.create(
                        {
                            "product_id": product.id,
                            "quantity": 1,
                            "price_unit": total_excluded,
                            "tax_ids": [(6, 0, taxes.ids)],
                        }
                    )
                ]
                debit_note_id.action_post()

            else:
                move_id.line_ids = [
                    Command.create(
                        {
                            "product_id": product.id,
                            "quantity": 1,
                            "price_unit": total_excluded,
                            "tax_ids": [(6, 0, taxes.ids)],
                        }
                    )
                ]

        counterpart_line = loan_move.line_ids.filtered(lambda x: x.account_id == self.move_line_ids[0].account_id)
        debit_lines = (
            (debit_note_id + move_id)
            .mapped("line_ids")
            .filtered(lambda x: x.account_id.account_type == "asset_receivable" and not x.reconciled)
        )
        (counterpart_line + debit_lines).reconcile()
        body = _(
            """A new loan %(loan_move)s was created
        %(loan_description)s
        %(note)s
        """,
            loan_move=loan_move._get_html_link(title=loan_move.display_name),
            loan_description=self.loan_description,
            note=self.note,
        )

        move_id.message_post(body=body)

    def action_refinancial_loan(self):
        loan_move_data = self._prepare_loan_move_data()
        loan_move = self.env["account.move"].create(loan_move_data)
        loan_move.action_post()
        loan_account = self.move_line_ids[0].account_id
        counterpart_line = loan_move.line_ids.filtered(lambda x: x.account_id == loan_account and x.credit > 0)
        # the refinanced amount includes the late payment interest that was not registered yet
        overdue_loans = self.refinancial_loan_move_ids.filtered(
            lambda x: not x.currency_id.is_zero(x._get_total_debit(currency=x.currency_id))
        )
        interest_lines = overdue_loans.create_financial_surchage_move().line_ids.filtered(
            lambda x: x.account_id == loan_account
        )
        (counterpart_line + self.move_line_ids + interest_lines).reconcile()
        body = _(
            """This %(loan_move)s is refinancial
        %(loan_description)s
        %(note)s
        """,
            loan_move=loan_move._get_html_link(title=loan_move.display_name),
            loan_description=self.loan_description,
            note=self.note,
        )

        self.refinancial_loan_move_ids._message_log_batch(bodies={x.id: body for x in self.refinancial_loan_move_ids})
