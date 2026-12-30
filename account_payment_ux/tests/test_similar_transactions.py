from datetime import timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.addons.account_payment.tests.common import AccountPaymentCommon
from odoo.addons.payment.tests.http_common import PaymentHttpCommon
from odoo.tests import JsonRpcException, tagged
from odoo.tools import mute_logger


@tagged("-at_install", "post_install")
class TestSimilarTransactions(AccountPaymentCommon, PaymentHttpCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.invoice = cls.init_invoice(
            "out_invoice", partner=cls.partner, amounts=[1000.0], currency=cls.currency, post=True
        )
        cls.amount = cls.invoice.amount_total

    def _make_tx(self, state="pending", **values):
        self.tx_count = getattr(self, "tx_count", 0) + 1
        links = {} if "sale_order_ids" in values else {"invoice_ids": [Command.set(self.invoice.ids)]}
        return self._create_transaction(
            "redirect", state=state, reference=f"SIMILAR-{self.tx_count}", **{"amount": self.amount, **links, **values}
        )

    def _similar(self, document=None, amount=None):
        return self.env["payment.transaction"]._get_similar_transactions(
            document or self.invoice, amount or self.amount
        )

    def _create_order(self):
        if "sale.order" not in self.env:
            self.skipTest("sale is not installed")
        order = (
            self.env["sale.order"]
            .sudo()
            .create(
                {
                    "partner_id": self.partner.id,
                    "order_line": [
                        Command.create({"product_id": self.product_a.id, "price_unit": self.amount, "tax_ids": False})
                    ],
                }
            )
        )
        # The currency of an order comes from its pricelist.
        order.currency_id = self.currency
        self.assertEqual(order.currency_id, self.currency)
        return order

    def test_which_payments_are_similar(self):
        other_invoice = self.invoice.copy()
        yesterday = fields.Datetime.now() - timedelta(hours=20)
        last_week = fields.Datetime.now() - timedelta(days=7)
        for label, values, is_similar in (
            ("pending", {}, True),
            ("pending for a week", {"last_state_change": last_week}, True),
            ("confirmed yesterday", {"state": "done", "last_state_change": yesterday}, True),
            ("confirmed a week ago", {"state": "done", "last_state_change": last_week}, False),
            ("abandoned", {"state": "draft"}, False),
            ("rejected", {"state": "error"}, False),
            ("canceled", {"state": "cancel"}, False),
            ("another amount", {"amount": self.amount / 2}, False),
            ("another invoice", {"invoice_ids": [Command.set(other_invoice.ids)]}, False),
        ):
            with self.subTest(label):
                tx = self._make_tx(**values)
                self.assertEqual(self._similar(), tx if is_similar else tx.browse())
                tx.state = "cancel"

    def test_provider_adds_its_own_payments(self):
        tx = self._make_tx(state="draft")
        method = f"_{self.provider.code}_get_similar_transactions"
        with patch.object(type(tx), method, lambda self, document, amount, days=1: tx, create=True):
            self.assertEqual(self._similar(), tx)

    def test_order_payment_is_similar_for_its_invoice(self):
        order = self._create_order()
        tx = self._make_tx(sale_order_ids=[Command.set(order.ids)])
        self.assertEqual(self._similar(order), tx)
        self.assertFalse(self._similar())
        self.invoice.sudo().invoice_line_ids.sale_line_ids = order.order_line
        self.assertEqual(self._similar(), tx)

    def _check(self, route, access_token, amount=None):
        return self.make_jsonrpc_request(
            "/payment/similar_transaction",
            {"transaction_route": route, "amount": amount or self.amount, "access_token": access_token},
        )

    def test_portal_warning(self):
        documents = [(self.invoice, f"/invoice/transaction/{self.invoice.id}", "invoice_ids")]
        if "sale.order" in self.env:
            order = self._create_order()
            documents.append((order, order.get_portal_url(suffix="/transaction"), "sale_order_ids"))
        for document, route, link in documents:
            token = document._portal_ensure_token()
            with self.subTest(document._name):
                self.assertFalse(self._check(route, token))
                tx = self._make_tx(**{link: [Command.set(document.ids)]})
                self.assertIn("in process", self._check(route, token))
                self.assertFalse(self._check(route, token, amount=self.amount / 2))
                tx.write({"state": "done", "last_state_change": fields.Datetime.now()})
                self.assertIn("already made", self._check(route, token))
                with mute_logger("odoo.http"), self.assertRaises(JsonRpcException):
                    self._check(route, "wrong")

    def test_other_routes_are_not_checked(self):
        self.assertFalse(self._check("/payment/transaction", "any"))
