from unittest.mock import patch

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestReceiptbookBackgroundSend(TransactionCase):
    """The receiptbook mail is sent by the background cron, not inside the request that posts the payment."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.use_payment_pro = True
        cls.company.use_receiptbook = True
        cls.bank_journal = cls.env["account.journal"].search(
            [("company_id", "=", cls.company.id), ("type", "=", "bank")], limit=1
        )
        cls.receiptbook = cls.env["account.payment.receiptbook"].search(
            [("company_id", "=", cls.company.id), ("partner_type", "=", "customer")], limit=1
        )
        cls.template = cls.env.ref("account.mail_template_data_payment_receipt").copy(
            {"subject": "Receiptbook receipt {{ object.name }}"}
        )
        cls.receiptbook.mail_template_id = cls.template
        cls.partner = cls.env["res.partner"].create(
            {"name": "Receiptbook Partner", "email": "receiptbook.partner@example.com"}
        )
        cls.cron = cls.env.ref("account_payment_pro.ir_cron_background_send_payment_receipts")

    def _post_payment(self):
        payment = self.env["account.payment"].create(
            {
                "payment_type": "inbound",
                "partner_type": "customer",
                "partner_id": self.partner.id,
                "amount": 100.0,
                "date": fields.Date.today(),
                "journal_id": self.bank_journal.id,
                "receiptbook_id": self.receiptbook.id,
            }
        )
        payment.action_post()
        return payment

    def _sent_receipts(self, payment):
        return payment.message_ids.filtered(
            lambda m: m.message_type == "email_outgoing" or m.subtype_id == self.env.ref("mail.mt_comment")
        )

    def _run_cron(self):
        with patch.object(type(self.env["account.payment"]), "_background_send_commit", lambda *args, **kw: None):
            self.env["account.payment"]._cron_background_send_payment_receipts()

    def test_post_queues_receipt_and_cron_sends_it(self):
        """Posting only queues the receipt; the cron sends it with the receiptbook template."""
        payment = self._post_payment()
        self.assertTrue(payment.background_send)
        self.assertEqual(payment.background_send_data["template_id"], self.template.id)
        self.assertFalse(self._sent_receipts(payment))

        self._run_cron()

        self.assertFalse(payment.background_send)
        sent = self._sent_receipts(payment)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent.subject, f"Receiptbook receipt {payment.name}")

    def test_post_sends_right_away_without_cron(self):
        """With the cron inactive, posting still works and sends the receipt as before."""
        self.cron.active = False
        payment = self._post_payment()
        self.assertFalse(payment.background_send)
        self.assertEqual(len(self._sent_receipts(payment)), 1)
