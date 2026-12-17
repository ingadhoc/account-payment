from datetime import timedelta

from odoo import Command, fields
from odoo.tests import Form, tagged

from .test_payment_multimoneda import TestPaymentMultimoneda


@tagged("post_install", "-at_install")
class TestCurrencyDifferencePrecision(TestPaymentMultimoneda):
    """The rate adjustment must not leave extra cents when converting the
    difference from the already rounded debt currency.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        today = fields.Date.from_string(cls.today) if isinstance(cls.today, str) else cls.today
        cls.old_date = fields.Date.to_string(today - timedelta(days=10))
        rate_domain = [
            ("currency_id", "=", cls.usd.id),
            ("company_id", "=", cls.company.id),
        ]
        usd_rate = cls.env["res.currency.rate"].search(rate_domain + [("name", "=", cls.today)], limit=1)
        usd_rate.inverse_company_rate = 1400.0
        old_rate = cls.env["res.currency.rate"].search(rate_domain + [("name", "=", cls.old_date)], limit=1)
        if old_rate:
            old_rate.inverse_company_rate = 1200.0
        else:
            cls.env["res.currency.rate"].create(
                {
                    "name": cls.old_date,
                    "currency_id": cls.usd.id,
                    "company_id": cls.company.id,
                    "inverse_company_rate": 1200.0,
                }
            )

    def _create_usd_invoice_at_old_rate(self):
        return self.env["account.move"].create(
            {
                "partner_id": self.partner.id,
                "invoice_date": self.old_date,
                "date": self.old_date,
                "move_type": "out_invoice",
                "journal_id": self.sale_journal.id,
                "currency_id": self.usd.id,
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "Test",
                            "quantity": 1,
                            "price_unit": 100.0,
                            "account_id": self.account_revenue.id,
                            "tax_ids": [Command.clear()],
                        }
                    )
                ],
            }
        )

    def test_register_payment_onchange_uses_todays_rate_without_drift(self):
        """Loading the payment from a bill at 1,200 with today's rate at 1,400
        gives an amount of 140,000 and no difference.
        """
        invoice = self._create_usd_invoice_at_old_rate()
        invoice.action_post()
        action_context = invoice.action_register_payment()["context"]
        with Form(self.env["account.payment"].with_context(**action_context)) as form:
            form.journal_id = self.bank_ars
        payment = form.record

        self.assertAlmostEqual(payment.amount, 140000.0, places=2, msg="The amount must use today's rate")
        self.assertAlmostEqual(payment.amount_exact, 140000.0, places=4, msg="amount_exact must not carry the drift")
        self.assertAlmostEqual(payment.payment_total, 100.0, places=2, msg="payment_total must cover the USD debt")
        self.assertAlmostEqual(payment.payment_difference, 0.0, places=2, msg="No difference must be left in pesos")

    def test_adjust_amount_for_difference_uses_exact_rate(self):
        """The adjust button sets the amount to 140,000, not 140,006."""
        invoice = self._create_usd_invoice_at_old_rate()
        invoice.action_post()
        debt_lines = self._get_debt_lines(invoice)
        payment = self._create_payment(
            self.bank_ars,
            amount=120000.0,
            to_pay_move_line_ids=[Command.set(debt_lines.ids)],
        )
        payment.amount_exact = 120000.0
        self.assertGreater(payment.payment_difference, 0.0, "The scenario must start with a positive difference")

        payment.action_adjust_amount_for_difference()

        self.assertAlmostEqual(payment.amount_exact, 140000.0, places=4, msg="It must add 20,000, not 20,006")
        self.assertAlmostEqual(payment.amount, 140000.0, places=2)
        self.assertAlmostEqual(payment.payment_difference, 0.0, places=2, msg="The difference must end up at zero")
