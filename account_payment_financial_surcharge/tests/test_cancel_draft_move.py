from odoo import Command
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.tests import tagged


@tagged("post_install", "-at_install")
class TestCancelDraftMove(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.company.use_payment_pro = True

    def _pay_draft_invoice(self, invoice, payment_type, partner_type):
        line = invoice.line_ids.filtered(lambda x: x.account_type in ("asset_receivable", "liability_payable"))
        payment = self.env["account.payment"].create(
            {
                "partner_id": invoice.partner_id.id,
                "payment_type": payment_type,
                "partner_type": partner_type,
                "amount": invoice.amount_total,
                "journal_id": self.company_data["default_journal_bank"].id,
                "to_pay_move_line_ids": [Command.set(line.ids)],
            }
        )
        payment.action_post()
        return payment, line

    def _test_cancel_draft_paid_invoice(self, invoice, payment_type, partner_type):
        payment, debt_line = self._pay_draft_invoice(invoice, payment_type, partner_type)
        self.assertTrue(debt_line.matched_debit_ids or debt_line.matched_credit_ids)

        invoice.button_cancel()

        self.assertEqual(invoice.state, "cancel")
        self.assertFalse(debt_line.matched_debit_ids | debt_line.matched_credit_ids)
        self.assertFalse(invoice.matched_payment_ids)
        self.assertEqual(payment.reconciled_invoices_count + payment.reconciled_bills_count, 0)

    def test_cancel_draft_vendor_bill_paid_in_draft(self):
        bill = self.init_invoice("in_invoice", amounts=[1000.0], post=False)
        self._test_cancel_draft_paid_invoice(bill, "outbound", "supplier")

    def test_cancel_draft_customer_invoice_paid_in_draft(self):
        invoice = self.init_invoice("out_invoice", amounts=[1000.0], post=False)
        self._test_cancel_draft_paid_invoice(invoice, "inbound", "customer")

    def test_cancel_posted_invoice_unchanged(self):
        invoice = self.init_invoice("out_invoice", amounts=[1000.0], post=True)
        payment, debt_line = self._pay_draft_invoice(invoice, "inbound", "customer")
        self.assertTrue(debt_line.matched_credit_ids)

        invoice.button_cancel()

        self.assertEqual(invoice.state, "cancel")
        self.assertFalse(debt_line.matched_credit_ids)

    def test_cancel_draft_bill_paid_with_core_wizard(self):
        self.env.company.use_payment_pro = False
        bill = self.init_invoice("in_invoice", amounts=[1000.0], post=False)
        action = bill.action_force_register_payment()
        payment = self.env[action["res_model"]].with_context(**action["context"]).create({})._create_payments()
        self.assertEqual(payment.reconciled_bills_count, 1)

        bill.button_cancel()

        self.assertFalse(bill.matched_payment_ids)
        self.assertEqual(payment.reconciled_bills_count, 0)
