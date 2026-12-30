from dateutil.relativedelta import relativedelta
from odoo import Command, fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.exceptions import RedirectWarning, UserError
from odoo.tests import new_test_user, tagged


@tagged("post_install", "-at_install")
class TestLoanRegister(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.company.loan_terms = "<p>Company terms</p>"
        cls.card = cls.env["account.card"].create(
            {
                "name": "Loan card",
                "is_loan": True,
                "company_id": cls.company.id,
                "installment_ids": [(0, 0, {"name": "3", "divisor": 3, "surcharge_coefficient": 1.2})],
            }
        )
        cls.invoice = cls.init_invoice("out_invoice", amounts=[1000.0], post=True)
        cls.billing_user = new_test_user(
            cls.env,
            login="loan_billing_user",
            groups="account.group_account_invoice",
            company_id=cls.company.id,
            company_ids=[cls.company.id],
        )

    def _new_wizard(self, vals=None):
        receivable = self.invoice.line_ids.filtered(lambda line: line.account_id.account_type == "asset_receivable")
        return (
            self.env["account.loan.register"]
            .with_user(self.billing_user)
            .with_context(active_ids=receivable.ids)
            .create({"card_id": self.card.id, **(vals or {})})
        )

    def test_terms_default_to_company_terms(self):
        wizard = self._new_wizard()
        self.assertEqual(wizard.loan_terms, "<p>Company terms</p>")

    def test_billing_user_edits_terms_only_for_the_loan(self):
        wizard = self._new_wizard({"loan_terms": "<p>Only this loan</p>"})

        self.assertEqual(self.company.loan_terms, "<p>Company terms</p>")
        self.assertIn("Only this loan", wizard._prepare_loan_move_data()["loan_description"])

    def _loan_installments(self, loan):
        return loan.line_ids.filtered("date_maturity").sorted("date_maturity")

    def _pay(self, line):
        """Reconcile one loan installment against a manual counterpart entry."""
        counterpart = self.env["account.move"].create(
            {
                "move_type": "entry",
                "journal_id": self.company_data["default_journal_misc"].id,
                "line_ids": [
                    Command.create(
                        {
                            "account_id": line.account_id.id,
                            "partner_id": line.partner_id.id,
                            "credit": line.debit,
                        }
                    ),
                    Command.create(
                        {
                            "account_id": self.company_data["default_account_revenue"].id,
                            "debit": line.debit,
                        }
                    ),
                ],
            }
        )
        counterpart.action_post()
        (line + counterpart.line_ids.filtered(lambda x: x.account_id == line.account_id)).reconcile()

    def test_refinance_leaves_out_the_paid_installments(self):
        """Refinancing a loan with an installment already paid takes only what is still owed."""
        wizard = self._new_wizard({"installment_id": self.card.installment_ids.id})
        wizard.action_register_loan()
        loan = self.env["account.move"].search(
            [("journal_id", "=", self.company._get_loan_setting("loan_journal_id").id)], order="id desc", limit=1
        )
        installments = self._loan_installments(loan)
        self._pay(installments[0])
        self.assertTrue(installments[0].reconciled)

        debt_report = self.env["account.loan.debt.report"].create({"partner_id": self.invoice.partner_id.id})
        refinance = (
            self.env["account.loan.register"]
            .with_context(**debt_report.action_refinancial_loan()["context"])
            .create({"card_id": self.card.id, "installment_id": self.card.installment_ids.id})
        )
        self.assertEqual(refinance.move_line_ids, installments[1:])
        self.assertEqual(refinance.amount, sum(installments[1:].mapped("amount_residual")))

    def test_plan_without_divisor_blocks_the_loan_and_points_to_the_card(self):
        plan = self.env["account.card.installment"].create({"card_id": self.card.id, "name": "Zero", "divisor": 0})
        wizard = self._new_wizard({"installment_id": plan.id})
        moves_before = self.env["account.move"].search_count([])

        with self.assertRaises(RedirectWarning) as error:
            wizard.action_register_loan()

        message, action = error.exception.args[:2]
        self.assertIn("Zero", message)
        self.assertEqual((action["res_model"], action["res_id"]), ("account.card", self.card.id))
        self.assertEqual(self.env["account.move"].search_count([]), moves_before)

    def test_only_loan_cards_are_suggested(self):
        self.card.active = False
        self.env["account.card"].create({"name": "Credit card", "company_id": self.company.id})
        loan_card = self.card.copy({"active": True})
        wizard = self.env["account.loan.register"].with_context(
            active_ids=self.invoice.line_ids.filtered(
                lambda line: line.account_id.account_type == "asset_receivable"
            ).ids
        )
        self.assertEqual(wizard.new({}).card_id, loan_card)

    def test_card_without_due_day_blocks_the_loan_and_points_to_the_card(self):
        self.card.loan_due_method = "next_day_number"
        with self.assertRaises(RedirectWarning) as error:
            self._new_wizard({"installment_id": self.card.installment_ids.id}).action_register_loan()
        message, action = error.exception.args[:2]
        self.assertIn(self.card.name, message)
        self.assertEqual((action["res_model"], action["res_id"]), ("account.card", self.card.id))

        self.card.due_day = 31
        installments = self._new_wizard({"installment_id": self.card.installment_ids.id})._get_loan_installemnts()
        self.assertEqual(len(installments), 3)

    def test_refinance_registers_the_pending_interest(self):
        """The refinanced interest is registered as a debt, so the customer does not get a credit for it."""
        self.company.late_payment_interest = 0.1
        amount = self.invoice.amount_total * 1.2
        self._new_wizard({"installment_id": self.card.installment_ids.id}).action_register_loan()
        loan_journal = self.company._get_loan_setting("loan_journal_id")
        loan = self.env["account.move"].search([("journal_id", "=", loan_journal.id)], order="id desc", limit=1)
        # first installment 15 days late: 5%
        self._loan_installments(loan)[0].date_maturity = fields.Date.today() - relativedelta(days=15)
        interest = self.company.currency_id.round(amount / 3 * 0.05)

        refinance = (
            self.env["account.loan.register"]
            .with_context(refinancial_loan_move_ids=loan.ids)
            .create({"card_id": self.card.id, "installment_id": self.card.installment_ids.id})
        )
        self.assertAlmostEqual(refinance.amount, amount + interest, places=2)
        refinance.action_refinancial_loan()

        interest_move = self.env["account.move"].search([("loan_move_ids", "in", loan.ids)])
        self.assertAlmostEqual(interest_move.amount_total, interest, places=2)
        new_loan = self.env["account.move"].search([("journal_id", "=", loan_journal.id)], order="id desc", limit=2)
        new_loan -= interest_move
        credit = new_loan.line_ids.filtered(lambda line: line.name == "credit")
        self.assertTrue(credit.reconciled)
        self.assertTrue(all(loan.line_ids.filtered("date_maturity").mapped("reconciled")))
        self.assertAlmostEqual(loan._get_total_debit(), 0.0, places=2)

    def _foreign_currency_loan(self, **vals):
        """Loan of an invoice of 100.0 issued at 2 units per company currency unit, registered at 4."""
        today = fields.Date.today()
        currency = self.setup_other_currency(
            "EUR", rates=[(today - relativedelta(days=90), 2.0), (today - relativedelta(days=5), 4.0)]
        )
        self.invoice = self.init_invoice(
            "out_invoice",
            invoice_date=today - relativedelta(days=30),
            amounts=[100.0],
            currency=currency,
            taxes=[],
            post=True,
        )
        self._new_wizard({"installment_id": self.card.installment_ids.id, **vals}).action_register_loan()
        loan = self.env["account.move"].search(
            [("journal_id", "=", self.company._get_loan_setting("loan_journal_id").id)], order="id desc", limit=1
        )
        return currency, loan

    def test_foreign_currency_loan_stays_in_the_currency_of_the_invoice(self):
        currency, loan = self._foreign_currency_loan()
        self.assertTrue(currency.is_zero(self.invoice.amount_residual))
        self.assertEqual(loan.currency_id, currency)
        installments = self._loan_installments(loan)
        self.assertEqual(installments.currency_id, currency)
        self.assertEqual(installments.mapped("amount_currency"), [40.0, 40.0, 40.0])
        self.assertEqual(installments.mapped("balance"), [10.0, 10.0, 10.0])

    def test_foreign_currency_invoiceable_loan(self):
        self.company.product_surcharge_id = self.env["product.product"].create(
            {"name": "Surcharge", "type": "service", "taxes_id": [Command.clear()]}
        )
        currency, loan = self._foreign_currency_loan(is_invoiceable=True)
        debit_note = self.invoice.debit_note_ids
        self.assertEqual(debit_note.currency_id, currency)
        self.assertAlmostEqual(debit_note.amount_total, 20.0)
        self.assertTrue(currency.is_zero(self.invoice.amount_residual))
        self.assertTrue(currency.is_zero(debit_note.amount_residual))
        self.assertEqual(sum(self._loan_installments(loan).mapped("amount_currency")), 120.0)

    def test_foreign_currency_interest_and_refinancing(self):
        self.company.late_payment_interest = 0.1
        currency, loan = self._foreign_currency_loan()
        installments = self._loan_installments(loan)
        # 15 days late: 40.0 * 10% / 2
        interest = loan.create_financial_surchage_move(installments[0].date_maturity + relativedelta(days=15))
        interest_line = interest.line_ids.filtered(lambda line: line.account_id == installments.account_id)
        self.assertEqual(interest_line.currency_id, currency)
        self.assertAlmostEqual(interest_line.amount_currency, 2.0)

        self.env["account.loan.extra.charges"].create(
            {"partner_id": self.invoice.partner_id.id, "loan_move_id": loan.id, "extra_charges": 6.0}
        ).action_add_extra_charges()
        loans = loan | self.env["account.move"].search([("loan_move_ids", "in", loan.ids)])
        refinance = (
            self.env["account.loan.register"]
            .with_context(refinancial_loan_move_ids=loans.ids)
            .create({"card_id": self.card.id, "installment_id": self.card.installment_ids.id})
        )
        self.assertEqual(refinance.currency_id, currency)
        self.assertAlmostEqual(refinance.amount, 128.0)
        old_lines = refinance.move_line_ids
        refinance.action_refinancial_loan()
        self.assertTrue(all(old_lines.mapped("reconciled")))

    def test_foreign_currency_loan_is_balanced_with_cents(self):
        """Converting each line on its own can leave a difference in company currency."""
        currency, loan = self._foreign_currency_loan(amount=33.35)
        self.assertEqual(loan.state, "posted")
        self.assertTrue(currency.is_zero(sum(loan.line_ids.mapped("amount_currency"))))

    def test_loans_in_different_currencies_are_not_mixed(self):
        self._new_wizard({"installment_id": self.card.installment_ids.id}).action_register_loan()
        _currency, loan = self._foreign_currency_loan()
        loans = self.env["account.move"].search([("journal_id", "=", loan.journal_id.id)])
        with self.assertRaises(UserError):
            self.env["account.loan.register"].with_context(refinancial_loan_move_ids=loans.ids).create({})
