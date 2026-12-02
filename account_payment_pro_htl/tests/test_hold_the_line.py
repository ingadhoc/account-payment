from unittest.mock import patch

from odoo import Command, fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.l10n_ar.tests.common import TestArCommon
from odoo.tests import Form, tagged

WITHHOLDING_PAYMENT = "odoo.addons.account_payment_pro_withholding.models.account_payment.AccountPayment"


class HoldTheLineMixin:
    @classmethod
    def _setup_hold_the_line(cls, company, partner):
        cls.company = company
        cls.company.use_payment_pro = True
        cls.env = cls.env(context=dict(cls.env.context, allowed_company_ids=cls.company.ids))
        cls.today = fields.Date.today()
        cls.partner = partner
        cls.income = cls.env["account.account"].search(
            [("company_ids", "in", cls.company.id), ("account_type", "=", "income")], limit=1
        )
        cls.misc_journal = cls.env["account.journal"].search(
            [("company_id", "=", cls.company.id), ("type", "=", "general")], limit=1
        )
        cls.big_debt = cls._create_debt(1_200_000)
        cls.small_debt = cls._create_debt(300_000)

    @classmethod
    def _create_debt(cls, amount, partner=None):
        partner = partner or cls.partner
        receivable = partner.with_company(cls.company).property_account_receivable_id
        move = cls.env["account.move"].create(
            {
                "journal_id": cls.misc_journal.id,
                "date": cls.today,
                "line_ids": [
                    Command.create({"account_id": receivable.id, "partner_id": partner.id, "debit": amount}),
                    Command.create({"account_id": cls.income.id, "credit": amount}),
                ],
            }
        )
        move.action_post()
        return move.line_ids.filtered(lambda line: line.account_id == receivable)

    def _receipt_form(self, method_code="manual"):
        method_line = self.env["account.payment.method.line"].search(
            [
                ("journal_id.company_id", "=", self.company.id),
                ("payment_type", "=", "inbound"),
                ("code", "=", method_code),
            ],
            limit=1,
        )
        receipt = Form(self._new_saved_payment().with_context(htl_hold_amount=True))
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

    def test_new_button_replaces_the_create(self):
        payments = self.env["account.payment"]
        # Other modules add primary views that win the default lookup, so ask for the ones the menus open
        list_arch = payments.get_view(self.env.ref("account.view_account_payment_tree").id, "list")["arch"]
        form_arch = payments.get_view(self.env.ref("account.view_account_payment_form").id, "form")["arch"]
        self.assertIn('create="false"', list_arch)
        self.assertIn("action_htl_new_payment", list_arch)
        self.assertIn('js_class="htl_payment_form"', form_arch)

    def test_changing_partner_follows_new_debt(self):
        receipt = self._receipt_form()
        receipt.amount = 1_000_000
        other = self.partner_b
        self._create_debt(2_000_000, other)
        receipt.partner_id = other
        self.assertEqual(receipt.amount, 2_000_000)
        self.assertEqual(receipt.payment_difference, 0)

    def test_adding_debt_keeps_amount(self):
        receipt = self._receipt_form()
        receipt.to_pay_move_line_ids.clear()
        receipt.amount = 1_000_000
        receipt.to_pay_move_line_ids.add(self.big_debt)
        self.assertEqual(receipt.amount, 1_000_000)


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

    def _withholdings_adjusted(self, hold=True, **vals):
        payment = (
            self.env["account.payment"]
            .with_context(htl_hold_amount=hold)
            .new({"currency_id": self.company.currency_id.id, **vals})
        )
        parent = f"{WITHHOLDING_PAYMENT}._follow_selected_debt"
        with patch(parent, autospec=True) as standard:
            payment._follow_selected_debt()
        return standard.call_args.args[0]

    def test_withholdings_keep_loaded_amount(self):
        self.assertFalse(self._withholdings_adjusted(amount=1_000_000))

    def test_withholdings_adjust_empty_amount(self):
        self.assertTrue(self._withholdings_adjusted(amount=0))

    def test_withholdings_adjust_loaded_amount_outside_the_form(self):
        self.assertTrue(self._withholdings_adjusted(hold=False, amount=1_000_000))

    def test_partner_change_follows_debt_in_vendor_payment(self):
        payment = (
            self.env["account.payment"]
            .with_context(htl_hold_amount=True)
            .new(
                {
                    "currency_id": self.company.currency_id.id,
                    "partner_id": self.partner.id,
                    "partner_type": "supplier",
                    "amount": 1_000_000,
                }
            )
        )
        parent = f"{WITHHOLDING_PAYMENT}._follow_selected_debt"
        with patch(parent, autospec=True) as standard:
            payment._onchange_partner_id_follow_debt()
        self.assertTrue(standard.call_args.args[0])
