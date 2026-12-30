from odoo import Command
from odoo.addons.account_payment.tests.common import AccountPaymentCommon
from odoo.tests import tagged


@tagged("-at_install", "post_install")
class TestRetrySimilarTransactions(AccountPaymentCommon):
    def test_only_payments_of_the_invoice_are_similar(self):
        self.partner.email = "customer@example.com"
        token = self._create_token()
        invoice, other_invoice = (
            self.init_invoice("out_invoice", partner=self.partner, amounts=[1000.0], currency=self.currency, post=True)
            for _i in range(2)
        )
        wizard = (
            self.env["payment.transaction.retry"]
            .with_context(active_model="account.move", active_ids=invoice.ids)
            .create({})
        )
        self.assertEqual(wizard.line_ids.payment_token_id, token)
        values = {"state": "pending", "operation": "offline", "amount": invoice.amount_total, "token_id": token.id}

        self._create_transaction("token", reference="OTHER", invoice_ids=[Command.set(other_invoice.ids)], **values)
        self.assertFalse(wizard._check_for_similar_transactions())

        self._create_transaction("token", reference="SAME", invoice_ids=[Command.set(invoice.ids)], **values)
        self.assertEqual(wizard._check_for_similar_transactions().count("similar transaction"), 1)
