from datetime import timedelta

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import LatamCheckCommon


@tagged("post_install", "-at_install")
class TestCheckReturnDebt(LatamCheckCommon):
    """Where the customer owes a rejected check returned to them (task 81428)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rejected_journal.l10n_latam_rejected_checks = True

    def _create_debt(self, amount, account, due_days_ago):
        """Posted customer debt on the receivable of the receipt, due some days ago."""
        move = self.env["account.move"].create(
            {
                "move_type": "entry",
                "date": self.today - timedelta(days=60),
                "company_id": self.company.id,
                "line_ids": [
                    Command.create(
                        {
                            "name": "debt",
                            "account_id": account.id,
                            "partner_id": self.partner.id,
                            "debit": amount,
                            "date_maturity": self.today - timedelta(days=due_days_ago),
                        }
                    ),
                    Command.create({"name": "debt cp", "account_id": self.expense_account.id, "credit": amount}),
                ],
            }
        )
        move.action_post()
        return move.line_ids.filtered(lambda line: line.account_id == account)

    def _receive(self, amounts, numbers, debts_due_days_ago=None):
        """Receipt of new checks that pays debts of the customer, one per (amount, due days ago)."""
        receipt = self._receive_third_party_checks(amounts, numbers=numbers)
        receipt.action_post()
        receivable = receipt.destination_account_id
        debts = self.env["account.move.line"]
        for amount, due_days_ago in debts_due_days_ago or []:
            debts |= self._create_debt(amount, receivable, due_days_ago)
        if debts:
            (receipt.move_id.line_ids.filtered(lambda line: line.account_id == receivable) | debts).reconcile()
        return receipt, debts

    def _reject_wizard(self, checks, **vals):
        action = checks.action_check_reject()
        return self.env[action["res_model"]].with_context(**action["context"]).create({"date": self.today, **vals})

    def _reject(self, checks, **vals):
        self._reject_wizard(checks, **vals).action_confirm()
        checks.invalidate_recordset()
        return checks[:1]._get_last_operation()

    def _return_by_hand(self, checks, return_debt):
        """One return of the checks, made on the payment form."""
        return self.env["account.payment"].create(
            {
                "payment_type": "outbound",
                "partner_type": "customer",
                "partner_id": self.partner.id,
                "journal_id": self.rejected_journal.id,
                "payment_method_line_id": self._get_method_line(self.rejected_journal, "out_third_party_checks").id,
                "l10n_latam_move_check_ids": [Command.set(checks.ids)],
                "l10n_latam_check_return_debt": return_debt,
            }
        )

    def _receivable_residual(self, payment):
        return sum(
            payment.move_id.line_ids.filtered(lambda line: line.account_id.account_type == "asset_receivable").mapped(
                "amount_residual"
            )
        )

    def test_return_reopens_the_latest_invoices_and_back_on_reset(self):
        # the receipt paid an old debt of 600 and a recent one of 400 with two checks
        receipt, debts = self._receive([700.0, 300.0], ["00081001", "00081002"], [(600.0, 30), (400.0, 5)])
        old_debt, recent_debt = debts.sorted("date_maturity")
        self.assertFalse(old_debt.amount_residual or recent_debt.amount_residual)
        check = receipt.l10n_latam_new_check_ids.filtered(lambda c: c.amount == 300.0)

        customer_return = self._reject(check, return_to_customer=True, return_debt="invoice")

        self.assertEqual(customer_return.l10n_latam_check_return_debt, "invoice")
        self.assertEqual(recent_debt.amount_residual, 300.0, "The debt due last is the one reopened")
        self.assertFalse(old_debt.amount_residual, "The older debt stays paid")
        self.assertFalse(self._receivable_residual(customer_return), "The return leaves no debt of its own")
        self.assertFalse(self._receivable_residual(receipt))
        self.assertEqual(customer_return.l10n_latam_check_reopened_line_ids, recent_debt)

        customer_return.action_draft()

        self.assertFalse(old_debt.amount_residual or recent_debt.amount_residual, "The receipt pays them again")
        self.assertFalse(customer_return.l10n_latam_check_reopened_line_ids)

    def test_return_keeps_the_debt_in_the_return_receipt_by_default(self):
        receipt, debts = self._receive([500.0], ["00081003"], [(500.0, 10)])

        customer_return = self._reject(receipt.l10n_latam_new_check_ids, return_to_customer=True)

        self.assertEqual(customer_return.l10n_latam_check_return_debt, "return_receipt")
        self.assertFalse(debts.amount_residual, "The invoice stays paid")
        self.assertEqual(self._receivable_residual(customer_return), 500.0)

    def test_return_of_an_advance_takes_the_advance(self):
        # the checks paid an advance: returning them cancels it, there is no invoice to reopen
        receipt, _debts = self._receive([500.0], ["00081004"])

        customer_return = self._reject(receipt.l10n_latam_new_check_ids, return_to_customer=True, return_debt="invoice")

        self.assertFalse(self._receivable_residual(customer_return))
        self.assertFalse(self._receivable_residual(receipt), "The advance is gone")
        self.assertFalse(customer_return.l10n_latam_check_reopened_line_ids)

    def test_reopen_needs_checks_of_one_receipt(self):
        first, _debts = self._receive([100.0], ["00081005"], [(100.0, 10)])
        second, _debts = self._receive([200.0], ["00081006"], [(200.0, 10)])
        checks = first.l10n_latam_new_check_ids | second.l10n_latam_new_check_ids
        self._reject(checks, return_to_customer=False)
        customer_return = self._return_by_hand(checks, "invoice")

        with self.assertRaisesRegex(UserError, "same receipt"):
            customer_return.action_post()

    def test_preview_shows_how_the_invoices_stay(self):
        # returning the check of 700 frees both debts, and the 300 left of the receipt pays the old one first
        receipt, debts = self._receive([700.0, 300.0], ["00081007", "00081008"], [(600.0, 30), (400.0, 5)])
        old_debt, recent_debt = debts.sorted("date_maturity")
        check = receipt.l10n_latam_new_check_ids.filtered(lambda c: c.amount == 700.0)

        wizard = self._reject_wizard(check, return_to_customer=True, return_debt="invoice")
        preview = str(wizard.return_debt_preview)
        self.assertIn(old_debt.move_id.display_name, preview)
        self.assertIn("Partially Paid", preview)
        self.assertIn("Not Paid", preview)
        self.assertFalse(
            self._reject_wizard(check, return_to_customer=True).return_debt_preview,
            "Keeping the debt in the return receipt reopens nothing to preview",
        )

        Payment = self.env["account.payment"]
        expected = Payment._l10n_latam_check_reopen_result(Payment._l10n_latam_check_reopen_plan(receipt, 700.0))
        wizard.action_confirm()

        self.assertEqual(expected, {old_debt: (0.0, 300.0), recent_debt: (0.0, 400.0)})
        self.assertEqual(old_debt.amount_residual, 300.0, "The preview is what the return does")
        self.assertEqual(recent_debt.amount_residual, 400.0)

    def test_payment_preview_needs_checks_of_one_receipt(self):
        first, _debts = self._receive([100.0], ["00081009"], [(100.0, 10)])
        second, _debts = self._receive([200.0], ["00081010"], [(200.0, 10)])
        checks = first.l10n_latam_new_check_ids | second.l10n_latam_new_check_ids
        self._reject(checks, return_to_customer=False)
        customer_return = self._return_by_hand(checks, "invoice")

        self.assertIn("same receipt", str(customer_return.l10n_latam_check_return_preview))

    def test_returns_of_two_checks_of_one_receipt_reopen_the_invoice(self):
        # the second return reopens the invoice, not the debt of the first return reconciled with the receipt
        for together in (False, True):
            with self.subTest(together=together):
                numbers = ["00081011", "00081012"] if together else ["00081013", "00081014"]
                receipt, debt = self._receive([400.0, 600.0], numbers, [(1000.0, 10)])
                first, second = receipt.l10n_latam_new_check_ids.sorted("amount")
                if together:
                    wizard = self._reject_wizard(first | second, return_to_customer=True, return_debt="invoice")
                    self.assertIn("Not Paid", str(wizard.return_debt_preview))
                    wizard.action_confirm()
                    returns = (first | second).operation_ids.filtered("l10n_latam_check_reopened_line_ids")
                else:
                    returns = self._reject(first, return_to_customer=True, return_debt="invoice")
                    self.assertEqual(debt.amount_residual, 400.0)
                    preview = str(
                        self._reject_wizard(second, return_to_customer=True, return_debt="invoice").return_debt_preview
                    )
                    self.assertIn(debt.move_id.display_name, preview)
                    self.assertNotIn(returns.move_id.display_name, preview, "An earlier return is not an invoice")
                    returns |= self._reject(second, return_to_customer=True, return_debt="invoice")

                self.assertEqual(debt.amount_residual, 1000.0, "The invoice is open for both checks")
                self.assertFalse(sum(self._receivable_residual(r) for r in returns), "No debt stays in the returns")
                self.assertFalse(self._receivable_residual(receipt))
                self.assertEqual(len(returns), 2)
                self.assertEqual(returns.l10n_latam_check_reopened_line_ids, debt)

    def test_return_to_customer_asks_where_the_debt_stays(self):
        # rejected without returning them, then Return to Customer: the same choice as when rejecting, and checks of
        # different receipts reopen each its invoice because each check gets its own return
        first, first_debt = self._receive([100.0], ["00081015"], [(100.0, 10)])
        second, second_debt = self._receive([200.0], ["00081016"], [(200.0, 10)])
        checks = first.l10n_latam_new_check_ids | second.l10n_latam_new_check_ids
        self._reject(checks, return_to_customer=False)

        action = checks.action_check_return()
        wizard = self.env[action["res_model"]].with_context(**action["context"]).create({"date": self.today})
        self.assertEqual(wizard.return_debt, "return_receipt", "By default the debt stays in the return receipt")
        self.assertFalse(wizard.return_debt_preview)
        wizard.return_debt = "invoice"
        self.assertIn(first_debt.move_id.display_name, str(wizard.return_debt_preview))
        self.assertIn(second_debt.move_id.display_name, str(wizard.return_debt_preview))
        wizard.action_confirm()

        self.assertEqual(first_debt.amount_residual, 100.0)
        self.assertEqual(second_debt.amount_residual, 200.0)
        returns = checks.operation_ids.filtered("l10n_latam_check_reopened_line_ids")
        self.assertEqual(returns.l10n_latam_check_reopened_line_ids, first_debt | second_debt)
        self.assertFalse(sum(self._receivable_residual(r) for r in returns), "No debt stays in the returns")
