# © ADHOC SA
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import Command
from odoo.addons.account_payment_pro.tests.common import PaymentProCommon
from odoo.tests import tagged


@tagged("post_install", "-at_install")
class TestWithholdingFromDebt(PaymentProCommon):
    """Payment pro proposes the withholdings of the debt it pays, as "Register Payment" does.

    Each test pays the same documents both ways and compares what the user sees (mode, lines, net
    amount) and what gets booked.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.withholding_tax_base_account_id = cls.env["account.account"].create(
            {
                "code": "WITHB",
                "name": "Withholding Tax Base Account",
                "account_type": "asset_current",
            }
        )
        cls.purchase_withholding = cls._withholding_tax("purchase")
        cls.sale_withholding = cls._withholding_tax("sale")

    @classmethod
    def _withholding_tax(cls, type_tax_use):
        return cls.env["account.tax"].create(
            {
                "name": "2%% WTH %s" % type_tax_use,
                "amount_type": "percent",
                "amount": -2.0,
                "type_tax_use": type_tax_use,
                "is_withholding_tax": True,
            }
        )

    @classmethod
    def _invoice(cls, move_type, tax, price_unit=1000.0, invoice_date="2026-06-01", currency=None, partner=None):
        values = {
            "move_type": move_type,
            "partner_id": (partner or cls.partner_a).id,
            "invoice_date": invoice_date,
            "date": invoice_date,
            "invoice_line_ids": [
                Command.create(
                    {
                        "name": "Product Line",
                        "price_unit": price_unit,
                        "tax_ids": [Command.set(tax.ids)] if tax else [],
                    }
                )
            ],
        }
        if currency:
            values["currency_id"] = currency.id
        invoice = cls.env["account.move"].create(values)
        invoice.action_post()
        return invoice

    @classmethod
    def _debt_lines(cls, invoices):
        return invoices.line_ids.filtered(lambda line: line.display_type == "payment_term")

    def _register_payment(self, invoices):
        """The payment "Register Payment" of the core creates for the same documents."""
        wizard = (
            self.env["account.payment.register"]
            .with_context(active_model="account.move", active_ids=invoices.ids)
            .create({})
        )
        return wizard

    def _payment_pro(self, partner_type, partner=None):
        """The payment the user gets by picking the partner in the payment pro form, with its debt already
        selected."""
        partner = partner or self.partner_a
        form = self._supplier_payment_form(partner) if partner_type == "supplier" else self._receipt_form(partner)
        return form.save()

    def _line_values(self, lines):
        return [{"tax_id": line.tax_id.id, "base_amount": line.base_amount, "amount": line.amount} for line in lines]

    def test_bill_withholding_is_proposed_as_in_register_payment(self):
        bill = self._invoice("in_invoice", self.purchase_withholding)
        self.assertEqual(bill.withholding_residual_amount_currency, 20.0)

        wizard = self._register_payment(bill)
        payment = self._payment_pro("supplier")

        self.assertEqual(payment.withhold, wizard.withhold)
        self.assertEqual(payment.withhold, "withhold_pay")
        self.assertEqual(
            self._line_values(payment.withholding_line_ids), self._line_values(wizard.withholding_line_ids)
        )
        self.assertEqual(
            self._line_values(payment.withholding_line_ids),
            [
                {"tax_id": self.purchase_withholding.id, "base_amount": 1000.0, "amount": 20.0},
            ],
        )
        self.assertEqual(payment.amount, wizard.amount)
        self.assertEqual(payment.withholding_net_amount, wizard.withholding_net_amount)
        self.assertEqual(payment.withholding_net_amount, 980.0)

    def test_invoice_withholding_is_proposed_on_the_receipt(self):
        invoice = self._invoice("out_invoice", self.sale_withholding)

        wizard = self._register_payment(invoice)
        payment = self._payment_pro("customer")

        self.assertEqual(payment.withhold, wizard.withhold)
        self.assertEqual(
            self._line_values(payment.withholding_line_ids), self._line_values(wizard.withholding_line_ids)
        )
        self.assertEqual(
            self._line_values(payment.withholding_line_ids),
            [
                {"tax_id": self.sale_withholding.id, "base_amount": 1000.0, "amount": 20.0},
            ],
        )
        self.assertEqual(payment.withholding_net_amount, 980.0)

    def test_two_bills_add_their_withholdings(self):
        self._invoice("in_invoice", self.purchase_withholding)
        self._invoice("in_invoice", self.purchase_withholding, price_unit=500.0)

        payment = self._payment_pro("supplier")

        self.assertEqual(
            self._line_values(payment.withholding_line_ids),
            [
                {"tax_id": self.purchase_withholding.id, "base_amount": 1500.0, "amount": 30.0},
            ],
        )
        self.assertEqual(payment.withholding_net_amount, 1470.0)

    def test_debt_without_withholdings_proposes_nothing(self):
        self._invoice("in_invoice", False)

        payment = self._payment_pro("supplier")

        self.assertFalse(payment.withholding_line_ids)
        self.assertEqual(payment.withhold, "payment")

    def test_dropping_the_debt_drops_its_withholdings(self):
        if self.env["ir.module.module"].search_count([("name", "=", "l10n_ar_tax"), ("state", "=", "installed")]):
            # with l10n_ar_tax installed the compute of the field is its own, and it leaves the selected debt out
            # of its dependencies on purpose: in Argentina the withholdings come from the fiscal position
            self.skipTest("l10n_ar_tax owns the compute, and it does not follow the debt")
        bills = self._invoice("in_invoice", self.purchase_withholding) + self._invoice(
            "in_invoice", self.purchase_withholding, price_unit=500.0
        )
        payment = self._payment_pro("supplier")

        payment.to_pay_move_line_ids = [Command.set(self._debt_lines(bills[0]).ids)]

        self.assertEqual(
            self._line_values(payment.withholding_line_ids),
            [
                {"tax_id": self.purchase_withholding.id, "base_amount": 1000.0, "amount": 20.0},
            ],
        )

    def test_the_entry_books_what_register_payment_books(self):
        # one bill per partner, so each way pays its own debt and the two entries are comparable
        self._invoice("in_invoice", self.purchase_withholding)
        other_bill = self._invoice("in_invoice", self.purchase_withholding, partner=self.partner_b)

        pro_payment = self._payment_pro("supplier")
        pro_payment.action_post()
        wizard_payment = self._register_payment(other_bill)._create_payments()

        self.assertEqual(
            [(line.balance, line.tax_ids.ids) for line in pro_payment.move_id.line_ids],
            [(line.balance, line.tax_ids.ids) for line in wizard_payment.move_id.line_ids],
        )
