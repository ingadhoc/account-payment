from unittest.mock import patch

from dateutil.relativedelta import relativedelta
from odoo import fields
from odoo.addons.account_payment.tests.common import AccountPaymentCommon
from odoo.addons.account_payment_ux.controllers.portal import PortalAccountInherit
from odoo.addons.http_routing.tests.common import MockRequest
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools import mute_logger


@tagged("-at_install", "post_install")
class TestAccountPaymentUx(AccountPaymentCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.today = fields.Date.today()
        cls.env["ir.config_parameter"].sudo().set_bool("account_payment.enable_portal_payment", True)

    def _create_posted_invoice(self, **values):
        invoice = self.init_invoice("out_invoice", partner=self.partner, amounts=[1000.0], currency=self.currency)
        invoice.write(values)
        invoice.action_post()
        return invoice

    def _overdue_invoices(self, partner):
        with MockRequest(self.env):
            domain = PortalAccountInherit()._get_overdue_invoices_domain(partner_id=partner.id)
        return self.env["account.move"].search(domain)

    def test_pending_transaction_blocks_online_payment(self):
        """Given an overdue customer invoice, a pending transaction of any provider
        hides "Pay now" and removes the invoice from the portal overdue invoices.

        The dummy provider has code 'none', which the core does not block: the
        block measured here is the one of this module.
        """
        invoice = self._create_posted_invoice(invoice_date_due=self.today - relativedelta(days=10))

        with self.subTest("without a pending transaction, the invoice can be paid and is overdue"):
            self.assertTrue(invoice._has_to_be_paid())
            self.assertIn(invoice, self._overdue_invoices(invoice.partner_id))

        self._create_transaction(
            "redirect", state="pending", amount=invoice.amount_total, invoice_ids=[(6, 0, invoice.ids)]
        )
        invoice.invalidate_recordset(["transaction_ids"])

        with self.subTest("with a pending transaction, the invoice cannot be paid and is not overdue"):
            self.assertFalse(invoice._has_to_be_paid())
            self.assertNotIn(invoice, self._overdue_invoices(invoice.partner_id))

    def test_post_process_posts_and_reconciles_draft_payment(self):
        """Given a done transaction whose payment went back to draft, the post-process
        posts the payment and reconciles it with the invoice, but only when the
        payment keeps the amount and currency of the transaction.
        """
        for label, amount_delta, expect_posted in (
            ("with the same amount, the payment is posted and the invoice is paid", 0.0, True),
            ("with another amount, the payment stays in draft", 1.0, False),
        ):
            with self.subTest(label):
                invoice = self._create_posted_invoice()
                tx = self._create_transaction(
                    "redirect",
                    state="done",
                    amount=invoice.amount_total,
                    reference=f"TX-{invoice.id}",
                    invoice_ids=[(6, 0, invoice.ids)],
                )
                self._run_post_processing()
                payment = tx.payment_id.with_context(payment_safe_write=True)
                payment.action_draft()
                payment.amount += amount_delta
                tx.with_context(payment_safe_write=True).is_post_processed = False

                self._run_post_processing()

                self.assertEqual(tx.payment_id, payment, "The post-process must not create another payment")
                if expect_posted:
                    self.assertEqual(payment.move_id.state, "posted")
                    self.assertTrue(invoice.currency_id.is_zero(invoice.amount_residual))
                else:
                    self.assertEqual(payment.state, "draft")
                    self.assertEqual(invoice.amount_residual, invoice.amount_total)

    def test_confirmed_after_error_recovers_cancelled_payment(self):
        """Given a done transaction that goes to error and is confirmed again, the
        payment that core cancelled on the error is posted again and reconciled
        with the invoice, without creating another payment.
        """
        invoice = self._create_posted_invoice()
        tx = self._create_transaction(
            "redirect", state="done", amount=invoice.amount_total, invoice_ids=[(6, 0, invoice.ids)]
        )
        self._run_post_processing()
        payment = tx.payment_id

        with self.subTest("on error, core cancels the payment and the invoice is not paid"):
            tx.with_context(payment_safe_write=True)._set_error("Amount mismatch", extra_allowed_states=("done",))
            self._run_post_processing()
            self.assertEqual(payment.state, "canceled")
            self.assertEqual(invoice.amount_residual, invoice.amount_total)

        with self.subTest("confirmed again, the same payment is posted and the invoice is paid"):
            tx.with_context(payment_safe_write=True)._set_done()
            self._run_post_processing()
            self.assertEqual(tx.payment_id, payment, "The post-process must not create another payment")
            self.assertEqual(payment.move_id.state, "posted")
            self.assertTrue(invoice.currency_id.is_zero(invoice.amount_residual))

    def test_confirmed_transaction_without_payment_leaves_a_note(self):
        """Given three done transactions, the post-processing cron leaves a note only on
        the invoice of the one whose payment could not be created and that was confirmed
        more than one hour ago: the payment of a recent one may still be in process.
        """
        txs = self.env["payment.transaction"]
        for reference, hours in (("fails", 2), ("fails, recent", 0), ("works", 2)):
            invoice = self._create_posted_invoice()
            txs += self._create_transaction(
                "redirect",
                state="done",
                amount=invoice.amount_total,
                reference=reference,
                last_state_change=fields.Datetime.now() - relativedelta(hours=hours),
                invoice_ids=[(6, 0, invoice.ids)],
            )
        failed, recent, processed = txs
        create_payment = type(txs)._create_payment

        def _create_payment(tx, **values):
            if tx in failed + recent:
                raise UserError("Missing ARCA responsibility")
            return create_payment(tx, **values)

        with (
            patch.object(type(txs), "_create_payment", _create_payment),
            mute_logger("odoo.addons.payment.models.payment_transaction"),
        ):
            self._run_post_processing()

        def notes(tx):
            return tx.invoice_ids.message_ids.filtered(lambda m: "could not register its payment" in (m.body or ""))

        self.assertFalse(failed.payment_id)
        self.assertEqual(len(notes(failed)), 1)
        self.assertEqual(notes(failed).subtype_id, self.env.ref("mail.mt_note"))
        self.assertFalse(recent.payment_id)
        self.assertFalse(notes(recent))
        self.assertTrue(processed.payment_id)
        self.assertFalse(notes(processed))
