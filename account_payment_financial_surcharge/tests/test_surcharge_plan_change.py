from odoo import Command
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.tests import Form, tagged


@tagged("post_install", "-at_install")
class TestSurchargePlanChange(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        # no taxes on the surcharge product: the case under test is the coefficient, not the rounding
        cls.surcharge_product = cls.env["product.product"].create(
            {"name": "Financial Surcharge", "type": "service", "taxes_id": [Command.clear()]}
        )
        cls.company.product_surcharge_id = cls.surcharge_product

        cls.journal_a, cls.journal_b = cls.env["account.journal"].create(
            [
                {"name": "Card A", "type": "bank", "code": "CARDA", "company_id": cls.company.id},
                {"name": "Card B", "type": "bank", "code": "CARDB", "company_id": cls.company.id},
            ]
        )
        cls.card_a, cls.card_b = cls.env["account.card"].create(
            [
                {"name": "Card A", "company_id": cls.company.id},
                {"name": "Card B", "company_id": cls.company.id},
            ]
        )
        cls.plan_a, cls.plan_b = cls.env["account.card.installment"].create(
            [
                {
                    "card_id": cls.card_a.id,
                    "name": "5% A",
                    "divisor": 1,
                    "installment": 1,
                    "surcharge_coefficient": 1.05,
                },
                {
                    "card_id": cls.card_b.id,
                    "name": "5% B",
                    "divisor": 1,
                    "installment": 1,
                    "surcharge_coefficient": 1.05,
                },
            ]
        )
        cls.line_a = cls.journal_a.inbound_payment_method_line_ids.filtered(lambda line: line.code == "manual")
        cls.line_b = cls.journal_b.inbound_payment_method_line_ids.filtered(lambda line: line.code == "manual")
        cls.line_a.available_card_ids = cls.card_a
        cls.line_b.available_card_ids = cls.card_b

    def _new_payment_form(self):
        return Form(
            self.env["account.payment"].with_context(default_payment_type="inbound", default_partner_type="customer")
        )

    def test_surcharge_after_changing_journal(self):
        """Changing the journal must not charge the surcharge over an amount that already has it."""
        with self._new_payment_form() as form:
            form.partner_id = self.partner_a
            form.journal_id = self.journal_a
            form.payment_method_line_id = self.line_a
            form.amount = 41000
            form.card_id = self.card_a
            form.installment_id = self.plan_a
            self.assertAlmostEqual(form.amount, 43050, places=2)

            form.journal_id = self.journal_b
            form.payment_method_line_id = self.line_b
            self.assertAlmostEqual(form.amount, 41000, places=2)
            form.card_id = self.card_b
            form.installment_id = self.plan_b
            self.assertAlmostEqual(form.net_amount, 41000, places=2)
            self.assertAlmostEqual(form.amount, 43050, places=2)

    def test_surcharge_after_changing_plan(self):
        """Changing the plan on the same card recomputes the surcharge over the net amount."""
        plan_ten = self.env["account.card.installment"].create(
            {"card_id": self.card_a.id, "name": "10%", "divisor": 1, "installment": 1, "surcharge_coefficient": 1.10}
        )
        with self._new_payment_form() as form:
            form.partner_id = self.partner_a
            form.journal_id = self.journal_a
            form.payment_method_line_id = self.line_a
            form.amount = 41000
            form.card_id = self.card_a
            form.installment_id = self.plan_a
            self.assertAlmostEqual(form.amount, 43050, places=2)

            form.installment_id = plan_ten
            self.assertAlmostEqual(form.net_amount, 41000, places=2)
            self.assertAlmostEqual(form.amount, 45100, places=2)

    def test_payments_created_together_use_their_own_plan(self):
        self.plan_b.surcharge_coefficient = 1.50
        payments = self.env["account.payment"].create(
            [
                {
                    "payment_type": "inbound",
                    "partner_type": "customer",
                    "partner_id": self.partner_a.id,
                    "journal_id": line.journal_id.id,
                    "payment_method_line_id": line.id,
                    "card_id": card.id,
                    "amount": amount,
                }
                for line, card, amount in ((self.line_a, self.card_a, 105), (self.line_b, self.card_b, 150))
            ]
        )
        self.assertEqual(payments[0].installment_id, self.plan_a)
        self.assertEqual(payments[1].installment_id, self.plan_b)
        self.assertAlmostEqual(payments[0].net_amount, 100, places=2)
        self.assertAlmostEqual(payments[1].net_amount, 100, places=2)

    def test_debit_note_in_the_currency_of_the_debt(self):
        """The debit note is in the currency of the invoice, whatever the currency of the payment is."""
        self.plan_a.surcharge_coefficient = 1.10
        self.company.use_payment_pro = True
        company_currency = self.company.currency_id
        # 1 company currency unit = 2 units of the foreign currency
        foreign_currency = self.setup_other_currency("EUR", rates=[("2016-01-01", 2.0)])
        foreign_journal = self.env["account.journal"].create(
            {
                "name": "Foreign Card",
                "type": "bank",
                "code": "CARDF",
                "company_id": self.company.id,
                "currency_id": foreign_currency.id,
            }
        )
        foreign_line = foreign_journal.inbound_payment_method_line_ids.filtered(lambda line: line.code == "manual")
        foreign_line.available_card_ids = self.card_a
        for invoice_currency, line, amount, surcharge in (
            (foreign_currency, foreign_line, 110, 10),
            (foreign_currency, self.line_a, 55, 10),
            (company_currency, foreign_line, 220, 10),
            (company_currency, self.line_a, 110, 10),
        ):
            with self.subTest(invoice=invoice_currency.name, payment=line.journal_id.name):
                invoice = self.init_invoice(
                    "out_invoice", partner=self.partner_a, amounts=[100], currency=invoice_currency, post=True
                )
                debt = invoice.line_ids.filtered(lambda aml: aml.account_id.account_type == "asset_receivable")
                payment = self.env["account.payment"].create(
                    {
                        "payment_type": "inbound",
                        "partner_type": "customer",
                        "partner_id": self.partner_a.id,
                        "journal_id": line.journal_id.id,
                        "currency_id": (line.journal_id.currency_id or company_currency).id,
                        "payment_method_line_id": line.id,
                        "card_id": self.card_a.id,
                        "installment_id": self.plan_a.id,
                        "amount": amount,
                        "to_pay_move_line_ids": [Command.set(debt.ids)],
                    }
                )
                payment.action_post()

                debit_note = payment.to_pay_move_line_ids.move_id - invoice
                self.assertEqual(debit_note.currency_id, invoice_currency)
                self.assertAlmostEqual(debit_note.amount_total, surcharge, places=2)
                self.assertAlmostEqual(invoice.amount_residual, 0, places=2)
                self.assertAlmostEqual(debit_note.amount_residual, 0, places=2)
