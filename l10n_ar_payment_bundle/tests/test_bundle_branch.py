from odoo import Command
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged


@tagged("post_install", "-at_install")
class TestBundleBranch(AccountTestInvoicingCommon):
    """A branch uses the bundle journal of its parent only if it is shared to it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.parent = cls.company_data["company"]
        cls.branch = cls.env["res.company"].create(
            {"name": "Branch", "parent_id": cls.parent.id, "country_id": cls.parent.country_id.id}
        )
        cls.cr.precommit.run()  # load the CoA on the branch
        cls.env = cls.env(context=dict(cls.env.context, allowed_company_ids=(cls.branch + cls.parent).ids))
        (cls.parent + cls.branch).use_payment_pro = True
        cls.parent_bundle = cls.env["account.journal"].browse(cls.parent._get_bundle_journal("outbound"))
        if not cls.parent_bundle:
            cls.parent_bundle = cls._create_bundle_journal(cls.parent, "PBUN")
        cls.parent_bundle.shared_to_branches = "all"
        cls.bank, cls.cash, cls.purchase = cls.env["account.journal"].create(
            [
                {"name": name, "type": journal_type, "code": code, "company_id": cls.branch.id}
                for name, journal_type, code in (
                    ("Branch Bank", "bank", "BRBNK"),
                    ("Branch Cash", "cash", "BRCSH"),
                    ("Branch Purchases", "purchase", "BRPUR"),
                )
            ]
        )

    @classmethod
    def _create_bundle_journal(cls, company, code):
        methods = {
            f"{payment_type}_payment_method_line_ids": [
                Command.create(
                    {
                        "payment_method_id": cls.env.ref(
                            f"l10n_ar_payment_bundle.account_payment_{ref}_payment_bundle"
                        ).id
                    }
                )
            ]
            for payment_type, ref in (("inbound", "in"), ("outbound", "out"))
        }
        return cls.env["account.journal"].create(
            {"name": f"Bundle {code}", "type": "cash", "code": code, "company_id": company.id, **methods}
        )

    def _available_bundles(self, **vals):
        payment = self.env["account.payment"].new(
            {
                "payment_type": "outbound",
                "partner_type": "supplier",
                "partner_id": self.partner_a.id,
                "company_id": self.branch.id,
                **vals,
            }
        )
        return payment.available_journal_ids._origin.filtered(
            lambda journal: "payment_bundle" in journal.outbound_payment_method_line_ids.mapped("code")
        )

    def _pay_with_bundle(self, env):
        bill = self.env["account.move"].create(
            {
                "move_type": "in_invoice",
                "partner_id": self.partner_a.id,
                "company_id": self.branch.id,
                "journal_id": self.purchase.id,
                "invoice_date": "2020-01-01",
                "invoice_line_ids": [Command.create({"name": "test", "price_unit": 1000, "tax_ids": []})],
            }
        )
        if "l10n_latam_document_number" in bill._fields and bill.l10n_latam_use_documents:
            bill.l10n_latam_document_number = "0001-00000001"
        bill.action_post()
        debt = bill.line_ids.filtered(lambda line: line.account_id.account_type == "liability_payable")
        vals = {
            "payment_type": "outbound",
            "partner_type": "supplier",
            "partner_id": self.partner_a.id,
            "company_id": self.branch.id,
        }
        main = env["account.payment"].create(
            {
                **vals,
                "journal_id": self.parent_bundle.id,
                "payment_method_line_id": self.parent_bundle.outbound_payment_method_line_ids[:1].id,
                "amount": 0,
                "to_pay_move_line_ids": [Command.set(debt.ids)],
            }
        )
        env["account.payment"].create(
            [
                {**vals, "journal_id": journal.id, "amount": amount, "main_payment_id": main.id}
                for journal, amount in ((self.bank, 700), (self.cash, 300))
            ]
        )
        main.action_post()
        return bill, main

    def test_shared_journal(self):
        self.assertEqual(self.branch._get_bundle_journal("outbound"), self.parent_bundle.id)
        self.assertEqual(self._available_bundles(), self.parent_bundle)
        bill, main = self._pay_with_bundle(self.env)
        self.assertEqual(main.company_id, self.branch)
        self.assertEqual(main.link_payment_ids.company_id, self.branch)
        self.assertTrue(bill.currency_id.is_zero(bill.amount_residual))
        self.assertFalse(self._available_bundles(main_payment_id=main.id), "a linked payment cannot be a bundle")

    def test_journal_not_shared(self):
        self.parent_bundle.shared_to_branches = "none"
        self.assertFalse(self.branch._get_bundle_journal("outbound"))
        self.assertFalse(self._available_bundles())
        with self.assertRaises(UserError):
            self._pay_with_bundle(self.env)

    def test_own_journal_goes_first(self):
        own = self._create_bundle_journal(self.branch, "BBUN")
        self.assertEqual(self.branch._get_bundle_journal("outbound"), own.id)
        self.assertEqual(self._available_bundles(), own)

    def test_user_without_access_to_the_parent(self):
        user = new_test_user(
            self.env,
            login="branch_only",
            groups="account.group_account_invoice",
            company_id=self.branch.id,
            company_ids=[Command.set(self.branch.ids)],
        )
        env = self.env(user=user, context=dict(self.env.context, allowed_company_ids=self.branch.ids))
        bill, main = self._pay_with_bundle(env)
        self.assertIn(main.state, ("paid", "reconciled"))
        self.assertTrue(bill.currency_id.is_zero(bill.amount_residual))
