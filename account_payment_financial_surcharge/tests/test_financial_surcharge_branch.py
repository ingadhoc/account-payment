from odoo import Command
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.exceptions import RedirectWarning
from odoo.tests import new_test_user, tagged


@tagged("post_install", "-at_install")
class TestFinancialSurchargeBranch(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.parent = cls.company_data["company"]
        cls.branch = cls.env["res.company"].create(
            {"name": "Branch", "parent_id": cls.parent.id, "country_id": cls.parent.country_id.id}
        )
        cls.cr.precommit.run()  # load the CoA on the branch
        cls.env = cls.env(context=dict(cls.env.context, allowed_company_ids=(cls.branch + cls.parent).ids))
        cls.branch_sale_journal = cls.env["account.journal"].create(
            {
                "name": "Branch Sales",
                "type": "sale",
                "code": "BRSAL",
                "company_id": cls.branch.id,
                "default_account_id": cls.company_data["default_account_revenue"].id,
            }
        )
        cls.branch_bank_journal = cls.env["account.journal"].create(
            {"name": "Branch Bank", "type": "bank", "code": "BRBNK", "company_id": cls.branch.id}
        )

        # the surcharge product only carries the sales tax of the parent company
        cls.surcharge_product = cls.env["product.product"].create(
            {"name": "Financial Surcharge", "type": "service", "taxes_id": [Command.set(cls.tax_sale_a.ids)]}
        )
        cls.branch.product_surcharge_id = cls.surcharge_product

        cls.card = cls.env["account.card"].create({"name": "Test Card", "company_id": cls.parent.id})
        cls.installment = cls.env["account.card.installment"].create(
            {"card_id": cls.card.id, "name": "3", "divisor": 3, "installment": 3, "surcharge_coefficient": 1.10}
        )
        cls.method_line = cls.branch_bank_journal.inbound_payment_method_line_ids.filtered(
            lambda line: line.code == "manual"
        )
        cls.method_line.available_card_ids = cls.card

    def _create_payment(self, user=None):
        env = self.env(user=user or self.env.user)
        return (
            env["account.payment"]
            .with_company(self.branch)
            .create(
                {
                    "payment_type": "inbound",
                    "partner_type": "customer",
                    "partner_id": self.partner_a.id,
                    "journal_id": self.branch_bank_journal.id,
                    "payment_method_line_id": self.method_line.id,
                    "card_id": self.card.id,
                    "installment_id": self.installment.id,
                    "amount": 110_000,
                }
            )
        )

    def test_branch_surcharge_uses_parent_tax(self):
        """A branch without its own sales tax invoices the surcharge with the tax of its parent company."""
        payment = self._create_payment()
        # reading net_amount first must not leave the surcharge negative
        payment.invalidate_recordset()
        self.assertAlmostEqual(payment.net_amount, 100_000, places=2)
        self.assertAlmostEqual(payment.financing_surcharge, 10_000, places=2)

        payment.action_post()

        debit_note = self.env["account.move"].search(
            [("company_id", "=", self.branch.id), ("invoice_line_ids.product_id", "=", self.surcharge_product.id)]
        )
        self.assertEqual(debit_note.state, "posted")
        self.assertEqual(debit_note.journal_id, self.branch_sale_journal)
        self.assertEqual(debit_note.invoice_line_ids.tax_ids, self.tax_sale_a)
        self.assertAlmostEqual(debit_note.amount_total, 10_000, places=2)

    def test_branch_uses_the_surcharge_product_of_the_parent(self):
        """The branch uses the product of its parent unless it has its own, even for a user without access to the
        parent company."""
        own_product = self.surcharge_product.copy({"name": "Own surcharge"})
        self.parent.product_surcharge_id = self.surcharge_product
        self.branch.product_surcharge_id = own_product
        self.assertEqual(self.branch._get_product_surcharge(), own_product)
        self.branch.product_surcharge_id = False

        user = new_test_user(
            self.env,
            login="branch_only",
            groups="account.group_account_invoice",
            company_id=self.branch.id,
            company_ids=[Command.set(self.branch.ids)],
        )
        self.card.company_id = False
        self.env = self.env(context=dict(self.env.context, allowed_company_ids=self.branch.ids))
        self.env.invalidate_all()
        payment = self._create_payment(user=user)
        self.assertAlmostEqual(payment.financing_surcharge, 10_000, places=2)
        payment.action_post()
        debit_note = self.env["account.move"].search(
            [("company_id", "=", self.branch.id), ("invoice_line_ids.product_id", "=", self.surcharge_product.id)]
        )
        self.assertAlmostEqual(debit_note.amount_total, 10_000, places=2)

    def test_branch_without_sales_journal(self):
        """The debit note of a branch is never numbered in a journal of its parent: the user is asked for one."""
        payment = self._create_payment()
        self.env["account.journal"].search([("company_id", "=", self.branch.id), ("type", "=", "sale")]).active = False
        with self.assertRaises(RedirectWarning) as error:
            payment.action_post()
        self.assertIn(self.branch.name, error.exception.args[0])
        self.assertEqual(payment.state, "draft")
