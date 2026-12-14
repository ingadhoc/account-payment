##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################
"""Returning third party checks to the customer with payment pro (task 80427)."""

from odoo import Command
from odoo.addons.l10n_latam_check_ux.tests.common import LatamCheckCommon
from odoo.tests import tagged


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

        action = checks.action_check_return()
        self.env[action["res_model"]].with_context(**action["context"]).create({}).action_confirm()
        returns = checks.operation_ids.filtered(lambda p: p.l10n_latam_check_operation == "returned")
        self.assertEqual(len(returns), 2, "One return per check")
        for payment in returns:
            self.assertTrue(payment.skip_to_pay_autofill)
            self.assertFalse(payment.to_pay_move_line_ids, "The open invoice of the customer is not loaded")
            self.assertEqual(payment.amount, payment.l10n_latam_move_check_ids.amount)

    def test_reset_of_a_return_that_reopened_an_invoice_pays_it_again(self):
        """Payment pro removes the reconciliation of the return on reset to draft: the receipt must still be found."""
        self.company.use_payment_pro = True
        self.rejected_journal.l10n_latam_rejected_checks = True
        receipt = self._receive_third_party_checks([300.0, 700.0], numbers=["00080103", "00080104"])
        receipt.action_post()
        receivable = receipt.move_id.line_ids.filtered(lambda line: line.account_id.account_type == "asset_receivable")
        invoice = self.env["account.move"].create(
            {
                "move_type": "entry",
                "line_ids": [
                    Command.create(
                        {
                            "name": "Debt",
                            "account_id": receivable.account_id.id,
                            "partner_id": self.partner.id,
                            "debit": 1000.0,
                        }
                    ),
                    Command.create({"name": "Debt cp", "account_id": self.expense_account.id, "credit": 1000.0}),
                ],
            }
        )
        invoice.action_post()
        debt = invoice.line_ids.filtered("debit")
        (receivable | debt).reconcile()
        self.assertFalse(debt.amount_residual)

        check = receipt.l10n_latam_new_check_ids.filtered(lambda c: c.amount == 300.0)
        action = check.action_check_reject()
        self.env[action["res_model"]].with_context(**action["context"]).create(
            {"return_to_customer": True, "return_debt": "invoice"}
        ).action_confirm()
        check.invalidate_recordset()
        customer_return = check._get_last_operation()
        self.assertEqual(debt.amount_residual, 300.0, "The return reopens the debt for the amount of the check")
        self.assertFalse(sum(receivable.mapped("amount_residual")))

        customer_return.action_draft()

        self.assertFalse(debt.amount_residual, "The receipt pays the debt again")
        self.assertFalse(sum(receivable.mapped("amount_residual")), "The receipt keeps no credit")
        self.assertFalse(customer_return.l10n_latam_check_reopened_line_ids)
