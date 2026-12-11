# © 2026 ADHOC SA
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo import Command
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install")
class TestBundleCheckEditWizard(TransactionCase):
    def test_a_linked_payment_has_the_withholdings_of_its_main_payment(self):
        """The edit checks wizard asks the linked payment (the one with the checks) for withholdings."""
        company = self.env.company
        company.use_payment_pro = True
        if not company.withholding_tax_base_account_id:
            company.withholding_tax_base_account_id = self.env["account.account"].create(
                {"name": "Withholding base", "code": "WTHBASE", "account_type": "asset_current"}
            )
        journal = self.env["account.journal"].browse(company._get_bundle_journal("outbound"))
        method_line = self.env["account.payment.method.line"].search(
            [("journal_id", "=", journal.id), ("payment_method_id.code", "=", "payment_bundle")], limit=1
        )
        tax = self.env["account.tax"].create(
            {
                "name": "Test Withholding",
                "amount_type": "percent",
                "amount": -5.0,
                "type_tax_use": "purchase",
                "is_withholding_tax": True,
                "withholding_sequence_id": self.env["ir.sequence"].create({"name": "Test WH", "padding": 4}).id,
            }
        )
        vals = {
            "payment_type": "outbound",
            "partner_type": "supplier",
            "partner_id": self.env["res.partner"].create({"name": "Test Vendor"}).id,
            "journal_id": journal.id,
            "payment_method_line_id": method_line.id,
        }
        main = self.env["account.payment"].create(
            {
                **vals,
                "withhold": "withhold_pay",
                "withholding_line_ids": [Command.create({"tax_id": tax.id, "base_amount": 100.0, "amount": 5.0})],
            }
        )
        linked = self.env["account.payment"].create({**vals, "main_payment_id": main.id})

        self.assertFalse(linked.withholding_line_ids)
        self.assertTrue(linked._has_withholdings())

    def test_a_receipt_with_withholdings_does_not_lock_the_checks(self):
        """Withholdings suffered by a customer do not lock the amount of its checks, as those of a payment order do."""
        company = self.env.company
        company.use_payment_pro = True
        if not company.withholding_tax_base_account_id:
            company.withholding_tax_base_account_id = self.env["account.account"].create(
                {"name": "Withholding base", "code": "WTHBASE", "account_type": "asset_current"}
            )
        journal = self.env["account.journal"].browse(company._get_bundle_journal("inbound"))
        method_line = self.env["account.payment.method.line"].search(
            [("journal_id", "=", journal.id), ("payment_method_id.code", "=", "payment_bundle")], limit=1
        )
        tax = self.env["account.tax"].create(
            {
                "name": "Test Suffered Withholding",
                "amount_type": "percent",
                "amount": -5.0,
                "type_tax_use": "sale",
                "is_withholding_tax": True,
                "withholding_sequence_id": self.env["ir.sequence"].create({"name": "Test WH sale", "padding": 4}).id,
            }
        )
        main = self.env["account.payment"].create(
            {
                "payment_type": "inbound",
                "partner_type": "customer",
                "partner_id": self.env["res.partner"].create({"name": "Test Customer"}).id,
                "journal_id": journal.id,
                "payment_method_line_id": method_line.id,
                "withhold": "withhold_pay",
                "withholding_line_ids": [Command.create({"tax_id": tax.id, "base_amount": 100.0, "amount": 5.0})],
            }
        )
        linked = self.env["account.payment"].create(
            {
                "payment_type": "inbound",
                "partner_type": "customer",
                "partner_id": main.partner_id.id,
                "journal_id": journal.id,
                "payment_method_line_id": method_line.id,
                "main_payment_id": main.id,
            }
        )

        self.assertTrue(main.withholding_line_ids)
        self.assertFalse(linked._has_withholdings())
