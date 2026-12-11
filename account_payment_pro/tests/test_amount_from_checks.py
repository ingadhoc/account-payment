##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################
from odoo import Command, fields
from odoo.addons.l10n_ar.tests.common import TestArCommon
from odoo.tests import Form, tagged


@tagged("post_install", "-at_install")
class TestAmountFromChecks(TestArCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_ri
        cls.company.use_payment_pro = True
        cls.env = cls.env(context=dict(cls.env.context, allowed_company_ids=cls.company.ids))
        cls.partner = cls.res_partner_adhoc
        cls.receivable = cls.partner.with_company(cls.company).property_account_receivable_id
        cls.income = cls.env["account.account"].search(
            [("company_ids", "in", cls.company.id), ("account_type", "=", "income")], limit=1
        )
        cls.misc_journal = cls.env["account.journal"].search(
            [("company_id", "=", cls.company.id), ("type", "=", "general")], limit=1
        )
        cls.debt_line = cls._create_debt(1_200_000)
        cls._create_debt(300_000)

    @classmethod
    def _create_debt(cls, amount):
        move = cls.env["account.move"].create(
            {
                "journal_id": cls.misc_journal.id,
                "date": fields.Date.today(),
                "line_ids": [
                    Command.create({"account_id": cls.receivable.id, "partner_id": cls.partner.id, "debit": amount}),
                    Command.create({"account_id": cls.income.id, "credit": amount}),
                ],
            }
        )
        move.action_post()
        return move.line_ids.filtered(lambda line: line.account_id == cls.receivable)

    def _receipt_form(self, method_code):
        method_line = self.env["account.payment.method.line"].search(
            [
                ("journal_id.company_id", "=", self.company.id),
                ("payment_type", "=", "inbound"),
                ("code", "=", method_code),
            ],
            limit=1,
        )
        receipt = Form(
            self.env["account.payment"].with_context(default_payment_type="inbound", default_partner_type="customer")
        )
        receipt.partner_id = self.partner
        receipt.journal_id = method_line.journal_id
        receipt.payment_method_line_id = method_line
        return receipt

    def test_amount_from_checks_after_changing_debt(self):
        receipt = self._receipt_form("new_third_party_checks")
        with receipt.l10n_latam_new_check_ids.new() as check:
            check.name = "00000001"
            check.payment_date = fields.Date.today()
            check.amount = 1_000_000
        receipt.to_pay_move_line_ids.clear()
        receipt.to_pay_move_line_ids.add(self.debt_line)
        # the debt onchange still moves the amount away from the checks
        self.assertEqual(receipt.amount, 1_200_000)
        payment = receipt.save()
        payment.action_amount_from_checks()
        self.assertEqual(payment.amount, 1_000_000)
        self.assertEqual(payment.payment_difference, 200_000)
        payment.action_post()
        # paid or reconciled depending on the journal outstanding account
        self.assertIn(payment.state, ("paid", "reconciled"))

    def test_amount_from_checks_ignores_other_methods(self):
        receipt = self._receipt_form("manual")
        receipt.amount = 1_000_000
        payment = receipt.save()
        payment.action_amount_from_checks()
        self.assertEqual(payment.amount, 1_000_000)

    def test_payment_total_follows_the_amount_of_an_edited_check(self):
        receipt = self._receipt_form("new_third_party_checks")
        for number, amount in (("00000011", 100_000), ("00000012", 200_000)):
            with receipt.l10n_latam_new_check_ids.new() as check:
                check.name = number
                check.payment_date = fields.Date.today()
                check.amount = amount
        receipt.to_pay_move_line_ids.clear()
        receipt.to_pay_move_line_ids.add(self.debt_line)
        payment = receipt.save()
        payment.action_amount_from_checks()
        payment.action_post()
        wizard = self.env["account.payment.check.edit.wizard"].with_context(default_payment_id=payment.id).create({})
        wizard.line_ids.filtered(lambda line: line.check_id.name == "00000012").amount = 150_000

        wizard.action_confirm()

        self.assertEqual(payment.amount, 250_000)
        self.assertEqual(payment.payment_total, 250_000)

    def test_payment_total_follows_a_check_edited_in_the_form(self):
        receipt = self._receipt_form("new_third_party_checks")
        with receipt.l10n_latam_new_check_ids.new() as check:
            check.name = "00000021"
            check.payment_date = fields.Date.today()
            check.amount = 100_000
        self.assertEqual(receipt.payment_total, 100_000)

        with receipt.l10n_latam_new_check_ids.edit(0) as check:
            check.amount = 300_000

        self.assertEqual(receipt.amount, 300_000)
        self.assertEqual(receipt.payment_total, 300_000)

    def test_payment_total_includes_what_the_amount_adds_to_several_checks(self):
        """With several checks the total is not only their sum: withholdings add to the amount of the payment."""
        receipt = self._receipt_form("new_third_party_checks")
        for number, amount in (("00000031", 100_000), ("00000032", 200_000)):
            with receipt.l10n_latam_new_check_ids.new() as check:
                check.name = number
                check.payment_date = fields.Date.today()
                check.amount = amount
        payment = receipt.save()

        payment.amount = 350_000

        self.assertEqual(payment.payment_total, 350_000)
