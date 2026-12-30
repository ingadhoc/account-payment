from datetime import timedelta

from odoo import api, fields, models


class PaymentTransaction(models.Model):
    _inherit = "payment.transaction"

    @api.model
    def _get_similar_transactions(self, document, amount, days=1):
        """Return the payments that a new payment of the document would probably repeat.

        They have the same amount and are still on course, or were confirmed in the last days. A provider adds
        its own ones by defining `_<provider code>_get_similar_transactions` with the same arguments.

        :param document: an invoice or a sales order
        """
        document.ensure_one()
        transactions = self.search(
            [
                *self._get_document_transactions_domain(document),
                ("currency_id", "=", document.currency_id.id),
                ("operation", "not in", ("validation", "refund")),
                "|",
                ("state", "in", ("pending", "authorized")),
                "&",
                ("state", "=", "done"),
                ("last_state_change", ">=", fields.Datetime.now() - timedelta(days=days)),
            ]
        ).filtered(lambda tx: document.currency_id.compare_amounts(tx.amount, amount) == 0)
        for code in set(self.env["payment.provider"].search([("state", "!=", "disabled")]).mapped("code")):
            provider_method = getattr(self, f"_{code}_get_similar_transactions", None)
            if provider_method:
                transactions |= provider_method(document, amount, days=days)
        return transactions.sorted("create_date", reverse=True)

    @api.model
    def _get_document_transactions_domain(self, document):
        """An order paid online can be invoiced before its payment is confirmed: look at both documents."""
        if document._name == "sale.order":
            return [
                "|",
                ("sale_order_ids", "in", document.ids),
                ("invoice_ids", "in", document.invoice_ids.ids),
            ]
        # `sale` is not a dependency.
        if "sale_order_ids" not in self._fields:
            return [("invoice_ids", "in", document.ids)]
        orders = document.invoice_line_ids.sale_line_ids.order_id
        return [
            "|",
            ("invoice_ids", "in", document.ids),
            "&",
            ("sale_order_ids", "in", orders.ids),
            ("invoice_ids", "=", False),
        ]

    def _post_process(self):
        super()._post_process()

        for tx in self.filtered(lambda t: t.state == "done" and t.payment_id and t.payment_id.state == "draft"):
            # Si el pago relacionado a la trasaccion esta en draft y coinciden los datos
            # lo publico y concilio
            # No agrego este if al filtered porque seria iligible. El 99.9% de los casos el if es True
            if tx.payment_id.currency_id == tx.currency_id and tx.payment_id.amount == abs(tx.amount):
                tx.payment_id.action_post()
                if tx.invoice_ids:
                    (tx.payment_id.move_id.line_ids + tx.invoice_ids.line_ids).filtered(
                        lambda line: line.account_id == tx.payment_id.destination_account_id and not line.reconciled
                    ).reconcile()
