from datetime import timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.l10n_ar.tests.common import TestArCommon
from odoo.tests import Form, tagged


class HoldTheLineMixin:
    @classmethod
    def _setup_hold_the_line(cls, company, partner):
        cls.company = company
        cls.company.use_payment_pro = True
        cls.env = cls.env(context=dict(cls.env.context, allowed_company_ids=cls.company.ids))
        cls.today = fields.Date.today()
        cls.partner = partner
        cls.receivable = cls.partner.with_company(cls.company).property_account_receivable_id
        cls.income = cls.env["account.account"].search(
            [("company_ids", "in", cls.company.id), ("account_type", "=", "income")], limit=1
        )
        cls.misc_journal = cls.env["account.journal"].search(
            [("company_id", "=", cls.company.id), ("type", "=", "general")], limit=1
        )
        cls.big_debt = cls._create_debt(1_200_000)
        cls.small_debt = cls._create_debt(300_000)

    @classmethod
    def _create_debt(cls, amount):
        move = cls.env["account.move"].create(
            {
                "journal_id": cls.misc_journal.id,
                "date": cls.today,
                "line_ids": [
                    Command.create({"account_id": cls.receivable.id, "partner_id": cls.partner.id, "debit": amount}),
                    Command.create({"account_id": cls.income.id, "credit": amount}),
                ],
            }
        )
        move.action_post()
        return move.line_ids.filtered(lambda line: line.account_id == cls.receivable)

    def _receipt_form(self, method_code="manual"):
        method_line = self.env["account.payment.method.line"].search(
            [
                ("journal_id.company_id", "=", self.company.id),
                ("payment_type", "=", "inbound"),
                ("code", "=", method_code),
            ],
            limit=1,
        )
        receipt = Form(self._new_saved_payment())
        receipt.partner_id = self.partner
        receipt.journal_id = method_line.journal_id
        receipt.payment_method_line_id = method_line
        return receipt

    def _new_saved_payment(self):
        action = (
            self.env["account.payment"]
            .with_context(default_payment_type="inbound", default_partner_type="customer")
            .action_htl_new_payment()
        )
        return self.env["account.payment"].browse(action["res_id"])


@tagged("post_install", "-at_install")
class TestHoldTheLine(HoldTheLineMixin, AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_hold_the_line(cls.company_data["company"], cls.partner_a)

    def test_debt_follows_amount_when_empty(self):
        receipt = self._receipt_form()
        self.assertEqual(receipt.amount, 1_500_000)

    def test_removing_debt_keeps_amount(self):
        receipt = self._receipt_form()
        receipt.amount = 1_000_000
        receipt.to_pay_move_line_ids.remove(id=self.small_debt.id)
        self.assertEqual(receipt.amount, 1_000_000)
        self.assertEqual(receipt.payment_difference, 200_000)

    def test_new_button_creates_a_draft(self):
        payment = self._new_saved_payment()
        self.assertTrue(payment.id)
        self.assertEqual(payment.state, "draft")
        self.assertEqual(payment.payment_type, "inbound")
        self.assertEqual(payment.partner_type, "customer")

    def test_new_button_called_from_the_list_header(self):
        # the web client calls a header button with the (empty) selection as the ids
        payments = self.env["account.payment"]
        action = payments.with_context(default_payment_type="inbound").action_htl_new_payment()
        self.assertTrue(self.env["account.payment"].browse(action["res_id"]).exists())

    def test_new_button_replaces_the_list_create(self):
        view = self.env["account.payment"].get_view(view_type="list")
        self.assertIn('create="false"', view["arch"])
        self.assertIn("action_htl_new_payment", view["arch"])

    def test_changing_partner_follows_new_debt(self):
        receipt = self._receipt_form()
        receipt.amount = 1_000_000
        other = self.partner_b
        other_receivable = other.with_company(self.company).property_account_receivable_id
        move = self.env["account.move"].create(
            {
                "journal_id": self.misc_journal.id,
                "date": self.today,
                "line_ids": [
                    Command.create({"account_id": other_receivable.id, "partner_id": other.id, "debit": 2_000_000}),
                    Command.create({"account_id": self.income.id, "credit": 2_000_000}),
                ],
            }
        )
        move.action_post()
        receipt.partner_id = other
        self.assertEqual(receipt.amount, 2_000_000)
        self.assertEqual(receipt.payment_difference, 0)

    def test_adding_debt_keeps_amount(self):
        receipt = self._receipt_form()
        receipt.to_pay_move_line_ids.clear()
        receipt.amount = 1_000_000
        receipt.to_pay_move_line_ids.add(self.big_debt)
        self.assertEqual(receipt.amount, 1_000_000)

    def test_proposed_amount_still_follows_debt(self):
        eur = self.env["res.currency"].with_context(active_test=False).search([("name", "=", "EUR")])
        eur.active = True
        old_date = self.today - timedelta(days=10)
        self.env["res.currency.rate"].create(
            [
                {"name": old_date, "currency_id": eur.id, "company_id": self.company.id, "inverse_company_rate": 1000},
                {
                    "name": self.today,
                    "currency_id": eur.id,
                    "company_id": self.company.id,
                    "inverse_company_rate": 1200,
                },
            ]
        )
        invoice = self.env["account.move"].create(
            {
                "partner_id": self.partner.id,
                "move_type": "out_invoice",
                "invoice_date": old_date,
                "date": old_date,
                "journal_id": self.company_data["default_journal_sale"].id,
                "currency_id": eur.id,
                "invoice_line_ids": [
                    Command.create({"name": "Test", "quantity": 1, "price_unit": 100, "tax_ids": [Command.clear()]})
                ],
            }
        )
        invoice.action_post()
        context = invoice.action_register_payment()["context"]
        # register payment proposes the amount at the invoice rate (100 EUR x 1000); being
        # the proposed one, it follows the debt at today's rate
        self.assertEqual(context["default_amount"], 100_000)
        # register payment opens an unsaved payment, handled by the standard
        receipt = Form(self.env["account.payment"].with_context(**context))
        self.assertAlmostEqual(receipt.amount, 120_000, delta=10)
        self.assertAlmostEqual(receipt.payment_difference, 0, delta=0.01)
        debt = receipt.to_pay_move_line_ids[0]
        receipt.to_pay_move_line_ids.clear()
        receipt.to_pay_move_line_ids.add(debt)
        self.assertAlmostEqual(receipt.amount, 120_000, delta=10)
        self.assertAlmostEqual(receipt.payment_difference, 0, delta=0.01)


@tagged("post_install", "-at_install")
class TestHoldTheLineChecks(HoldTheLineMixin, TestArCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_hold_the_line(cls.company_ri, cls.res_partner_adhoc)

    def test_changing_debt_keeps_checks_amount(self):
        receipt = self._receipt_form("new_third_party_checks")
        with receipt.l10n_latam_new_check_ids.new() as check:
            check.name = "00000001"
            check.payment_date = self.today
            check.amount = 1_000_000
        receipt.to_pay_move_line_ids.clear()
        receipt.to_pay_move_line_ids.add(self.big_debt)
        self.assertEqual(receipt.amount, 1_000_000)
        payment = receipt.save()
        payment.action_post()
        self.assertIn(payment.state, ("in_process", "paid"))

    def _withholdings_adjusted(self, **vals):
        payment = self.env["account.payment"].new({"currency_id": self.company.currency_id.id, **vals})
        parent = "odoo.addons.l10n_ar_tax.models.account_payment.AccountPayment._onchange_withholdings"
        with patch(parent, autospec=True) as standard:
            payment._onchange_withholdings()
        return standard.call_args.args[0]

    def test_withholdings_keep_loaded_amount(self):
        self.assertFalse(self._withholdings_adjusted(amount=1_000_000))

    def test_withholdings_adjust_empty_amount(self):
        self.assertTrue(self._withholdings_adjusted(amount=0))


@tagged("post_install", "-at_install")
class TestHoldTheLineDebtCurrency(TestArCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_ri
        cls.company.use_payment_pro = True
        cls.company.reconcile_on_company_currency = True
        cls.env = cls.env(context=dict(cls.env.context, allowed_company_ids=cls.company.ids))
        cls.today = fields.Date.today()
        cls.old_date = cls.today - timedelta(days=10)
        cls.partner = cls.res_partner_adhoc
        cls.eur = cls.env["res.currency"].with_context(active_test=False).search([("name", "=", "EUR")])
        cls.eur.active = True
        cls.env["res.currency.rate"].create(
            [
                {
                    "name": date,
                    "currency_id": cls.eur.id,
                    "company_id": cls.company.id,
                    "inverse_company_rate": rate,
                }
                for date, rate in ((cls.old_date, 1000), (cls.today, 1200))
            ]
        )
        receivable = cls.partner.with_company(cls.company).property_account_receivable_id
        income = cls.env["account.account"].search(
            [("company_ids", "in", cls.company.id), ("account_type", "=", "income")], limit=1
        )
        misc_journal = cls.env["account.journal"].search(
            [("company_id", "=", cls.company.id), ("type", "=", "general")], limit=1
        )
        move = cls.env["account.move"].create(
            {
                "journal_id": misc_journal.id,
                "date": cls.old_date,
                "line_ids": [
                    Command.create(
                        {
                            "account_id": receivable.id,
                            "partner_id": cls.partner.id,
                            "debit": 100_000,
                            "currency_id": cls.eur.id,
                            "amount_currency": 100,
                        }
                    ),
                    Command.create(
                        {
                            "account_id": income.id,
                            "credit": 100_000,
                            "currency_id": cls.eur.id,
                            "amount_currency": -100,
                        }
                    ),
                ],
            }
        )
        move.action_post()

    def _receipt_in_debt_currency(self, amount):
        method_line = self.env["account.payment.method.line"].search(
            [
                ("journal_id.company_id", "=", self.company.id),
                ("payment_type", "=", "inbound"),
                ("code", "=", "manual"),
            ],
            limit=1,
        )
        action = (
            self.env["account.payment"]
            .with_context(default_payment_type="inbound", default_partner_type="customer")
            .action_htl_new_payment()
        )
        receipt = Form(self.env["account.payment"].browse(action["res_id"]))
        receipt.partner_id = self.partner
        receipt.journal_id = method_line.journal_id
        receipt.payment_method_line_id = method_line
        receipt.counterpart_currency_id = self.eur
        receipt.counterpart_currency_amount = amount
        return receipt

    def test_rate_change_keeps_debt_currency_amount(self):
        receipt = self._receipt_in_debt_currency(50)
        self.assertEqual(receipt.amount, 60_000)
        receipt.date = self.old_date
        self.assertEqual(receipt.counterpart_currency_amount, 50)
        self.assertEqual(receipt.amount, 50_000)
        receipt.date = self.today
        self.assertEqual(receipt.counterpart_currency_amount, 50)
        self.assertEqual(receipt.amount, 60_000)
