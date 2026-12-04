# © 2026 ADHOC SA
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo import Command
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install")
class TestMassTransferDestinationDomain(TransactionCase):
    """The destination domain keeps the whole company tree reachable and hides the bundle journals."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.root = cls.env.company
        cls.branch = cls.env["res.company"].create({"name": "Branch", "parent_id": cls.root.id})
        cls.sub_branch = cls.env["res.company"].create({"name": "Sub branch", "parent_id": cls.branch.id})

        cls.root_bank_journal = cls.env["account.journal"].create(
            {
                "name": "Root Bank",
                "type": "bank",
                "code": "RBNK",
                "company_id": cls.root.id,
            }
        )

        # branches share the root company's chart of accounts, so the account is looked up there
        check_account = cls.env["account.account"].search(
            [("company_ids", "in", cls.root.id), ("account_type", "=", "asset_current")], limit=1
        )
        cls.sub_branch_check_journal = cls.env["account.journal"].create(
            {
                "name": "Sub Branch Checks",
                "type": "cash",
                "code": "SBCHK",
                "company_id": cls.sub_branch.id,
                "default_account_id": check_account.id,
            }
        )
        methods = cls.env["account.payment.method"].search(
            [("code", "in", ("new_third_party_checks", "in_third_party_checks", "out_third_party_checks"))]
        )
        for method in methods:
            field = (
                "inbound_payment_method_line_ids"
                if method.payment_type == "inbound"
                else "outbound_payment_method_line_ids"
            )
            cls.sub_branch_check_journal.write(
                {field: [Command.create({"payment_method_id": method.id, "payment_account_id": check_account.id})]}
            )

        cls.partner = cls.env["res.partner"].create({"name": "Sub Branch Customer"})
        cls.partner.with_company(cls.sub_branch).write(
            {
                "property_account_receivable_id": check_account.id,
            }
        )
        new_check_method_line = cls.sub_branch_check_journal.inbound_payment_method_line_ids.filtered(
            lambda line: line.code == "new_third_party_checks"
        )
        payment = (
            cls.env["account.payment"]
            .with_company(cls.sub_branch)
            .create(
                {
                    "payment_type": "inbound",
                    "partner_type": "customer",
                    "partner_id": cls.partner.id,
                    "journal_id": cls.sub_branch_check_journal.id,
                    "payment_method_line_id": new_check_method_line.id,
                    "amount": 1000.0,
                    "l10n_latam_new_check_ids": [
                        Command.create({"name": "00000001", "payment_date": "2099-01-01", "amount": 1000.0})
                    ],
                }
            )
        )
        payment.action_post()
        cls.check = payment.l10n_latam_new_check_ids

    def _wizard(self, companies=None):
        companies = companies or (self.sub_branch | self.branch | self.root)
        return (
            self.env["l10n_latam.payment.mass.transfer"]
            .with_context(
                allowed_company_ids=companies.ids,
                active_model="l10n_latam.check",
                active_ids=self.check.ids,
            )
            .create({"to_journal_id": self.root_bank_journal.id})
        )

    def test_to_journal_domain_reaches_the_root_company(self):
        wizard = self._wizard()
        reachable = self.env["account.journal"].search(wizard.to_journal_domain)
        self.assertIn(
            self.root_bank_journal,
            reachable,
            "the root company's bank journal should be a valid destination",
        )

    def test_to_journal_domain_excludes_bundle_journals(self):
        (self.root | self.branch | self.sub_branch).use_payment_pro = True
        wizard = self._wizard()
        reachable = self.env["account.journal"].search(wizard.to_journal_domain)
        bundle_ids = {
            journal_id
            for company in self.root | self.branch | self.sub_branch
            for payment_type in ("inbound", "outbound")
            if (journal_id := company._get_bundle_journal(payment_type))
        }
        self.assertTrue(bundle_ids)
        self.assertFalse(reachable & self.env["account.journal"].browse(bundle_ids))

    def test_to_journal_domain_excludes_root_bundle_journals_from_a_branch(self):
        """The root bundle journals are visible from a branch, so they are hidden with only the branch active."""
        self.root.use_payment_pro = True
        bundle_journals = self.env["account.journal"].browse(
            [self.root._get_bundle_journal(payment_type) for payment_type in ("inbound", "outbound")]
        )
        self.assertTrue(all(bundle_journals.ids))
        reachable = self.env["account.journal"].search(self._wizard(self.sub_branch).to_journal_domain)
        self.assertIn(self.root_bank_journal, reachable)
        self.assertFalse(reachable & bundle_journals)

    def test_to_journal_domain_matches_the_effective_currency(self):
        """A journal without currency and one with the company currency set are the same currency."""
        company_currency = self.root.currency_id
        other_currency = (
            self.env["res.currency"]
            .with_context(active_test=False)
            .search([("id", "!=", company_currency.id), ("name", "in", ("USD", "EUR"))], limit=1)
        )
        other_currency.active = True
        same_currency_journal = self.env["account.journal"].create(
            {
                "name": "Root Bank Company Currency",
                "type": "bank",
                "code": "RBCC",
                "company_id": self.root.id,
                "currency_id": company_currency.id,
            }
        )
        other_currency_journal = self.env["account.journal"].create(
            {
                "name": "Root Bank Other Currency",
                "type": "bank",
                "code": "RBOC",
                "company_id": self.root.id,
                "currency_id": other_currency.id,
            }
        )
        reachable = self.env["account.journal"].search(self._wizard().to_journal_domain)
        self.assertIn(self.root_bank_journal, reachable)
        self.assertIn(same_currency_journal, reachable)
        self.assertNotIn(other_currency_journal, reachable)
