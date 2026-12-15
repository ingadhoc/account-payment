from odoo import Command
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.exceptions import RedirectWarning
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
<<<<<<< 43579ccb189693b972e5c36c439fbae53f1e3193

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
||||||| c0a78004b1207ef3615ab53a715f3d20cff81f2c
=======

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
>>>>>>> ece7c12909e8779ac1f103c8ede4f3334922f220
