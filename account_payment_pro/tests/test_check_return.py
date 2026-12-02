##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################
"""Returning third party checks to the customer with payment pro (task 80427)."""

from odoo import Command
from odoo.tests import Form, tagged

from odoo.addons.l10n_latam_check_ux.tests.common import LatamCheckCommon


@tagged("post_install", "-at_install")
class TestCheckReturn(LatamCheckCommon):
    def test_return_payment_is_for_the_checks_not_for_the_customer_debt(self):
        """Payment pro loads the open debt of the partner on a new payment: returning checks is for their amount."""
        self.company.use_payment_pro = True
        self.rejected_journal.l10n_latam_rejected_checks = True
        invoice = self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": self.partner.id,
                "invoice_line_ids": [Command.create({"name": "Debt", "price_unit": 5000.0, "tax_ids": []})],
            }
        )
        invoice.action_post()
        receipt = self._receive_third_party_checks([100.0, 200.0], numbers=["00080101", "00080102"])
        receipt.action_post()
        checks = receipt.l10n_latam_new_check_ids
        # the reject wizard returns the checks to the customer itself: they reach the rejected journal by a transfer
        transfer = checks.action_check_transfer()
        self.env[transfer["res_model"]].with_context(**transfer["context"]).create(
            {"to_journal_id": self.rejected_journal.id}
        )._create_payments()
        checks.invalidate_recordset()
        self.assertEqual(set(checks.mapped("check_state")), {"rejected"})

        form = Form(self.env["account.payment"].with_context(**checks.action_check_return()["context"]))
        # the default has to reach the onchanges, or they load the debt and move the amount before saving
        self.assertTrue(form.skip_to_pay_autofill)
        self.assertEqual(form.amount, 300.0)
        payment = form.save()
        self.assertFalse(payment.to_pay_move_line_ids, "The open invoice of the customer is not loaded")
        self.assertEqual(payment.amount, 300.0)
