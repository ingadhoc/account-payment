# © 2026 ADHOC SA
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from unittest.mock import patch

from odoo import Command, fields
from odoo.addons.account_payment_pro_receiptbook.models.account_payment import AccountPayment as ReceiptbookPayment
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install")
class TestBundleReceiptMail(TransactionCase):
    """The customer gets one receipt mail per bundle: the main payment one, never one per linked payment."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.use_payment_pro = True
        cls.company.use_receiptbook = True

        cls.receiptbook = cls.env["account.payment.receiptbook"].search(
            [("company_id", "=", cls.company.id), ("partner_type", "=", "customer")], limit=1
        )
        cls.receiptbook.mail_template_id = cls.env.ref("account.mail_template_data_payment_receipt")

        cls.bundle_journal = cls.env["account.journal"].browse(cls.company._get_bundle_journal("inbound"))
        cls.bundle_method_line = cls.bundle_journal.inbound_payment_method_line_ids.filtered(
            lambda x: x.code == "payment_bundle"
        )
        cls.cash_journal, cls.cash_journal_2 = cls.env["account.journal"].create(
            [
                {"name": "Caja Test", "type": "cash", "code": "CSHM1", "company_id": cls.company.id},
                {"name": "Caja Test 2", "type": "cash", "code": "CSHM2", "company_id": cls.company.id},
            ]
        )
        cls.sale_journal = cls.env["account.journal"].search(
            [("company_id", "=", cls.company.id), ("type", "=", "sale")], limit=1
        )
        # account_multi_store demo restricts reconciliation to the journal store
        if "store_id" in cls.env["account.journal"]._fields:
            (cls.bundle_journal | cls.cash_journal | cls.cash_journal_2).store_id = cls.sale_journal.store_id

        cls.product = cls.env["product.product"].create({"name": "Servicio Test", "type": "service"})
        cls.partner = cls.env["res.partner"].create(
            {
                "name": "Cliente Recibo",
                "email": "cliente.recibo@example.com",
                "vat": "34278580484",
                "country_id": cls.env.ref("base.ar").id,
            }
        )

    def _debt_line(self, amount):
        invoice = self.env["account.move"].create(
            {
                "partner_id": self.partner.id,
                "invoice_date": fields.Date.today(),
                "move_type": "out_invoice",
                "journal_id": self.sale_journal.id,
                "invoice_line_ids": [
                    Command.create(
                        {
                            "product_id": self.product.id,
                            "quantity": 1,
                            "price_unit": amount,
                            "tax_ids": [Command.clear()],
                        }
                    ),
                ],
            }
        )
        invoice.action_post()
        return invoice.line_ids.filtered(lambda x: x.account_id.account_type == "asset_receivable")

    def _post_and_get_sent(self, payment):
        """Post the payment and return the payments that reached the receiptbook sender.

        Checking the sender instead of the chatter keeps the test valid whether
        the mail goes out right away or is queued for the background cron."""
        sent = self.env["account.payment"]
        original = ReceiptbookPayment._send_receiptbook_mail

        def _record(payments):
            nonlocal sent
            sent |= payments
            return original(payments)

        with patch.object(ReceiptbookPayment, "_send_receiptbook_mail", _record):
            payment.action_post()
        return sent

    def _post_bundle(self, amounts_per_journal):
        debt = self._debt_line(sum(amount for _journal, amount in amounts_per_journal))
        main = self.env["account.payment"].create(
            {
                "payment_type": "inbound",
                "partner_type": "customer",
                "partner_id": self.partner.id,
                "journal_id": self.bundle_journal.id,
                "payment_method_line_id": self.bundle_method_line.id,
                "amount": 0,
                "to_pay_move_line_ids": [Command.set(debt.ids)],
            }
        )
        linked = self.env["account.payment"].create(
            [
                {
                    "payment_type": "inbound",
                    "partner_type": "customer",
                    "journal_id": journal.id,
                    "amount": amount,
                    "main_payment_id": main.id,
                }
                for journal, amount in amounts_per_journal
            ]
        )
        return main, linked, self._post_and_get_sent(main)

    def test_bundle_sends_only_main_receipt(self):
        """With one or several linked payments, only the main payment sends its receipt."""
        for amounts in ([(self.cash_journal, 1000.0)], [(self.cash_journal, 600.0), (self.cash_journal_2, 400.0)]):
            with self.subTest(linked=len(amounts)):
                main, linked, sent = self._post_bundle(amounts)
                self.assertEqual(sent, main)
                self.assertEqual(len(linked), len(amounts))

    def test_single_payment_sends_its_receipt(self):
        """A payment outside a bundle still sends its own receipt."""
        debt = self._debt_line(1000.0)
        payment = self.env["account.payment"].create(
            {
                "payment_type": "inbound",
                "partner_type": "customer",
                "partner_id": self.partner.id,
                "journal_id": self.cash_journal.id,
                "amount": 1000.0,
                "to_pay_move_line_ids": [Command.set(debt.ids)],
            }
        )
        self.assertEqual(self._post_and_get_sent(payment), payment)
