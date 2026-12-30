from odoo import Command, _, api, fields, models


class accountLoanExtraCharges(models.TransientModel):
    _name = "account.loan.extra.charges"
    _description = "Account Loan extra charges"

    partner_id = fields.Many2one("res.partner")
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one("res.currency", compute="_compute_currency_id")
    label = fields.Char(required=True, default=lambda self: self.env._("Extra Charges"))
    available_loan_move_ids = fields.Many2many(
        comodel_name="account.move", string="Loans", compute="_compute_available_loan_move_ids"
    )
    loan_move_id = fields.Many2one(
        comodel_name="account.move",
        string="Loan",
        required=False,
        # domain=[('id', 'in', available_loan_move_id)]
    )

    extra_charges = fields.Monetary(required=True)

    @api.depends("company_id", "loan_move_id")
    def _compute_currency_id(self):
        for rec in self:
            rec.currency_id = rec.loan_move_id.currency_id or rec.company_id.currency_id

    @api.depends("partner_id")
    def _compute_available_loan_move_ids(self):
        for rec in self:
            loan_account_id = self.env.company._get_loan_setting("loan_journal_id").default_account_id
            loan_line_ids = self.env["account.move.line"].search(
                [
                    ("company_id", "=", self.env.company.id),
                    ("account_id", "=", loan_account_id.id),
                    ("partner_id", "=", self.partner_id.id),
                    ("parent_state", "=", "posted"),
                    ("amount_residual", ">", 0),
                ]
            )
            rec.available_loan_move_ids = [(6, 0, loan_line_ids.mapped("move_id").ids)]

    def action_add_extra_charges(self):
        loan_account_id = self.company_id._get_loan_setting("loan_journal_id").default_account_id
        extra_charges_account_id = self.company_id._get_loan_setting("account_loan_extra_charges")
        if self.loan_move_id:
            base_loan_move_ids = self.loan_move_id.ids
        else:
            base_loan_move_ids = self.available_loan_move_ids.filtered(lambda x: not x.loan_move_ids).ids
        move_names = ", ".join(self.loan_move_id.mapped("name"))
        extra_charges_move_data = {
            "partner_id": self.partner_id.id,
            "journal_id": self.company_id._get_loan_setting("loan_journal_id").id,
            "company_id": self.company_id.id,
            "currency_id": self.currency_id.id,
            "ref": _("Extra Charges for Loan %s") % move_names if move_names else "",
            "loan_move_ids": [Command.set(base_loan_move_ids)],
            "line_ids": [
                Command.create(
                    self.env["account.move"]._prepare_loan_line_vals(
                        self.company_id,
                        self.currency_id,
                        -self.extra_charges,
                        account_id=extra_charges_account_id.id,
                        name=self.label,
                    )
                ),
                Command.create(
                    self.env["account.move"]._prepare_loan_line_vals(
                        self.company_id,
                        self.currency_id,
                        self.extra_charges,
                        account_id=loan_account_id.id,
                        name=self.label,
                    )
                ),
            ],
        }
        extra_charges_move = self.env["account.move"].create(extra_charges_move_data)
        extra_charges_move.action_post()
