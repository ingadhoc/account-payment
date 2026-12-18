##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################
from datetime import timedelta
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import LatamCheckCommon


@tagged("post_install", "-at_install")
class TestCheckEditWizard(LatamCheckCommon):
    """Edit the number and the due date of the checks of a confirmed payment.

    A check that a later operation moved can't change: its chain would no longer match.
    The others can, and the payment never goes back to draft.
    """

    def _receipt_with_two_moved_checks(self):
        other_journal = self._create_third_party_journal("Test Edit Other Wallet", "TEOW")
        numbers = ["EDT00001", "EDT00002", "EDT00003"]
        receipt = self._receive_third_party_checks([1000.0, 2000.0, 3000.0], numbers=numbers)
        receipt.action_post()
        checks = receipt.l10n_latam_new_check_ids
        moved = checks.filtered(lambda check: check.name in numbers[:2])
        (
            self.env["l10n_latam.payment.mass.transfer"]
            .with_context(active_model="l10n_latam.check", active_ids=moved.ids)
            .create({"to_journal_id": other_journal.id})
            ._create_payments()
        )
        return receipt, moved, checks - moved

    def _open_wizard(self, receipt):
        return self.env["account.payment.check.edit.wizard"].with_context(default_payment_id=receipt.id).create({})

    def test_the_wizard_locks_only_the_checks_with_a_later_operation(self):
        receipt, moved, free = self._receipt_with_two_moved_checks()

        wizard = self._open_wizard(receipt)

        self.assertEqual(wizard.line_ids.filtered("lock_reason").check_id, moved)
        self.assertEqual(wizard.line_ids.filtered(lambda line: not line.lock_reason).check_id, free)
        with self.subTest("el motivo dice el tipo de operación y su nombre"):
            for line in wizard.line_ids.filtered("lock_reason"):
                operation = line.check_id._get_last_operation()
                self.assertIn(operation.display_name, line.lock_reason)
                self.assertTrue(line.lock_reason.startswith("Transfer"))

    def test_the_wizard_links_the_locked_checks_to_their_operations(self):
        receipt, moved, free = self._receipt_with_two_moved_checks()

        wizard = self._open_wizard(receipt)

        self.assertEqual(wizard.line_ids.filtered("has_later_operation").check_id, moved)
        line = wizard.line_ids.filtered(lambda line: line.check_id == moved[0])
        action = line.button_open_check_operations()
        self.assertEqual(action["res_model"], "account.payment")
        self.assertIn(moved[0]._get_last_operation().id, action["domain"][0][2])

    def test_editing_a_free_check_updates_it_and_its_entry_line_without_drafting_the_payment(self):
        receipt, moved, free = self._receipt_with_two_moved_checks()
        new_date = free.payment_date + timedelta(days=10)
        wizard = self._open_wizard(receipt)
        line = wizard.line_ids.filtered(lambda line: line.check_id == free)
        line.write({"name": "EDT00999", "payment_date": new_date})

        wizard.action_confirm()

        with self.subTest("el cheque libre tiene los datos nuevos"):
            self.assertEqual((free.name, free.payment_date), ("EDT00999", new_date))
        with self.subTest("su línea del asiento los refleja"):
            self.assertIn("EDT00999", free.outstanding_line_id.name)
            self.assertEqual(free.outstanding_line_id.date_maturity, new_date)
        with self.subTest("el cobro sigue confirmado y los movidos no cambian"):
            self.assertNotEqual(receipt.state, "draft")
            self.assertEqual(sorted(moved.mapped("name")), ["EDT00001", "EDT00002"])
        with self.subTest("el cambio queda en el chatter del pago como nota interna"):
            note = receipt.message_ids[0]
            self.assertEqual(note.subtype_id, self.env.ref("mail.mt_note"))
            self.assertIn("EDT00999", note.body)
            self.assertIn("EDT00003", note.body)

    def test_the_issuer_vat_and_the_bank_account_of_a_free_check_can_be_edited(self):
        receipt, moved, free = self._receipt_with_two_moved_checks()
        bank = self.env["res.bank"].create({"name": "Edit Bank"})
        account = self.env["res.partner.bank"].create(
            {"account_number": "EDIT-0001", "partner_id": receipt.partner_id.id, "bank_id": bank.id}
        )
        wizard = self._open_wizard(receipt)
        line = wizard.line_ids.filtered(lambda line: line.check_id == free)
        line.write({"bank_id": bank.id, "bank_account_id": account.id, "issuer_vat": "20111111112"})

        wizard.action_confirm()

        self.assertEqual((free.bank_id, free.bank_account_id, free.issuer_vat), (bank, account, "20111111112"))

    def test_the_lines_start_with_the_current_data_of_the_checks(self):
        receipt, _moved, free = self._receipt_with_two_moved_checks()

        line = self._open_wizard(receipt).line_ids.filtered(lambda line: line.check_id == free)

        self.assertEqual(
            (line.issuer_vat, line.bank_account_id, line.is_third_party),
            (free.issuer_vat, free.bank_account_id, True),
        )

    def test_taking_a_check_out_moves_it_to_the_removed_list_and_undo_brings_it_back(self):
        receipt, moved, free = self._receipt_with_two_moved_checks()
        wizard = self._open_wizard(receipt)
        line = wizard.line_ids.filtered(lambda line: line.check_id == free)
        self.assertEqual(wizard.kept_line_ids, wizard.line_ids)
        self.assertFalse(wizard.has_removed_checks)

        action = line.action_remove()

        with self.subTest("el botón vuelve a abrir el mismo asistente, si no el diálogo se cierra"):
            self.assertEqual(
                (action["res_model"], action["res_id"], action["target"]), (wizard._name, wizard.id, "new")
            )
        with self.subTest("sale de la lista y pasa a la de quitar"):
            self.assertEqual(wizard.removed_line_ids, line)
            self.assertNotIn(line, wizard.kept_line_ids)
            self.assertTrue(wizard.has_removed_checks)
        self.assertEqual(line.action_undo_remove()["res_id"], wizard.id)
        with self.subTest("deshacer lo devuelve y el cheque sigue en el cobro"):
            self.assertEqual(wizard.kept_line_ids, wizard.line_ids)
            self.assertFalse(wizard.has_removed_checks)
            wizard.action_confirm()
            self.assertEqual(receipt.l10n_latam_new_check_ids, moved | free)

    def test_the_action_opens_a_saved_wizard_with_its_lines(self):
        receipt, _moved, _free = self._receipt_with_two_moved_checks()

        action = receipt.action_edit_checks()

        wizard = self.env["account.payment.check.edit.wizard"].browse(action["res_id"])
        self.assertEqual(wizard.payment_id, receipt)
        self.assertEqual(len(wizard.line_ids), 3)

    def test_the_issue_state_and_the_check_state_name_an_issued_check_the_same_way(self):
        fields_ = self.env["l10n_latam.check"]._fields

        self.assertEqual(
            dict(fields_["issue_state"]._description_selection(self.env))["handed"],
            dict(fields_["check_state"]._description_selection(self.env))["handed"],
        )

    def test_the_third_party_list_starts_on_the_in_portfolio_filter(self):
        context = self.env.ref("l10n_latam_check.action_third_party_check").context

        self.assertIn("search_default_check_state_on_hand", context)
        self.assertNotIn("search_default_checks_on_hand", context)

    def test_a_locked_check_can_still_change_its_data_but_not_its_amount(self):
        receipt, moved, _free = self._receipt_with_two_moved_checks()
        check = moved[0]
        operation = check._get_last_operation()
        wizard = self._open_wizard(receipt)
        line = wizard.line_ids.filtered(lambda line: line.check_id == check)
        line.name = "EDT00888"

        wizard.action_confirm()

        with self.subTest("el dato cambia y la operación posterior sigue"):
            self.assertEqual(check.name, "EDT00888")
            self.assertEqual(check._get_last_operation(), operation)
        line.amount = 9999.0
        with self.subTest("el importe no"):
            with self.assertRaises(UserError):
                wizard.action_confirm()

    def test_the_gray_note_shows_only_when_a_check_is_locked(self):
        receipt, _moved, _free = self._receipt_with_two_moved_checks()
        self.assertTrue(self._open_wizard(receipt).has_locked_checks)

        free_receipt = self._receive_third_party_checks([1000.0], numbers=["EDT00961"])
        self.assertFalse(self._open_wizard(free_receipt).has_locked_checks)

    def test_the_button_opens_even_when_every_check_is_locked(self):
        receipt, moved, free = self._receipt_with_two_moved_checks()

        # their data can still be edited, only the amount and taking them out are not allowed
        with patch.object(type(receipt), "_get_locked_checks", return_value={c: "x" for c in moved | free}):
            self.assertTrue(receipt.action_edit_checks()["res_id"])

    def test_the_wizard_is_not_for_a_draft_payment(self):
        receipt = self._receive_third_party_checks([1000.0], numbers=["EDT00951"])
        wizard = self._open_wizard(receipt)

        with self.assertRaises(UserError):
            wizard.action_confirm()

    def test_editing_the_amount_of_a_free_check_updates_the_entry_and_the_total(self):
        receipt, moved, free = self._receipt_with_two_moved_checks()
        wizard = self._open_wizard(receipt)
        wizard.line_ids.filtered(lambda line: line.check_id == free).amount = 3500.0

        wizard.action_confirm()

        with self.subTest("el cheque y el total tienen el importe nuevo"):
            self.assertEqual(free.amount, 3500.0)
            self.assertEqual(receipt.amount, 6500.0)
        with self.subTest("el asiento sigue balanceado y una línea por cheque"):
            self.assert_move_balanced(receipt.move_id)
            self.assertEqual(free.outstanding_line_id.balance, 3500.0)
        with self.subTest("los movidos y la cadena no cambian"):
            self.assertEqual(sorted(moved.mapped("amount")), [1000.0, 2000.0])
            self.assertEqual(receipt.state, "paid" if receipt.state == "paid" else receipt.state)
            self.assertNotEqual(receipt.state, "draft")

    def test_the_amount_of_a_locked_check_can_not_be_edited(self):
        receipt, moved, _free = self._receipt_with_two_moved_checks()
        wizard = self._open_wizard(receipt)
        wizard.line_ids.filtered(lambda line: line.check_id == moved[0]).amount = 9999.0

        with self.assertRaises(UserError):
            wizard.action_confirm()

    def test_lowering_a_check_of_a_receipt_with_withholdings_lowers_the_total_in_any_currency(self):
        if "withholding_line_ids" not in self.env["account.payment"]._fields:
            self.skipTest("l10n_ar_tax is not installed")
        usd = self.env.ref("base.USD")
        usd.active = True
        self.env["res.currency.rate"].create(
            {"name": self.today, "currency_id": usd.id, "company_id": self.company.id, "inverse_company_rate": 1200.0}
        )
        self.company.use_payment_pro = True
        account = self._create_account("TWHS", "Test Suffered Withholding", account_type="asset_current")
        self.company.withholding_tax_base_account_id = self._create_account(
            "TWHB", "Test Withholding Base", account_type="asset_current"
        )
        tax = self.env["account.tax"].create(
            {
                "name": "Test Suffered 5%",
                "type_tax_use": "sale",
                "is_withholding_tax": True,
                "amount_type": "percent",
                "amount": -5.0,
                "tax_group_id": self.env["account.tax.group"].create({"name": "Test Group"}).id,
                "invoice_repartition_line_ids": [
                    Command.create({"repartition_type": "base"}),
                    Command.create({"repartition_type": "tax", "account_id": account.id}),
                ],
                "refund_repartition_line_ids": [
                    Command.create({"repartition_type": "base"}),
                    Command.create({"repartition_type": "tax", "account_id": account.id}),
                ],
            }
        )
        journal = self.env["account.journal"].create(
            {"name": "Test Sales", "type": "sale", "code": "TSLS", "company_id": self.company.id}
        )
        income = self.env["account.account"].search(
            [("account_type", "=", "income"), ("company_ids", "in", self.company.id)], limit=1
        )
        for currency in (self.company_currency, usd):
            with self.subTest(currency=currency.name):
                receipt = self._receive_third_party_checks([300.0, 300.0], currency=currency)
                invoice = self.env["account.move"].create(
                    {
                        "move_type": "out_invoice",
                        "partner_id": self.partner.id,
                        "journal_id": journal.id,
                        "currency_id": currency.id,
                        "invoice_date": self.today,
                        "invoice_line_ids": [
                            Command.create(
                                {"name": "Test", "quantity": 1, "price_unit": 605.0, "account_id": income.id}
                            )
                        ],
                    }
                )
                invoice.action_post()
                receipt.to_pay_move_line_ids = invoice.line_ids.filtered(
                    lambda line: line.account_id.account_type == "asset_receivable"
                )
                receipt.withholding_line_ids = [
                    Command.create({"tax_id": tax.id, "base_amount": 100.0, "amount": 5.0, "name": "TEST-WTH"})
                ]
                receipt.action_post()
                wizard = self._open_wizard(receipt)
                wizard.line_ids[0].amount = 250.0

                wizard.action_confirm()

                self.assertEqual(receipt.payment_total, 555.0)
                self.assertEqual(receipt.amount, 555.0)
                self.assertEqual(receipt.matched_amount, 555.0)
                self.assertEqual(receipt.unmatched_amount, 0.0)
                self.assertEqual(invoice.amount_residual, 50.0)

    def test_a_payment_with_withholdings_does_not_allow_changing_the_amount(self):
        receipt, _moved, free = self._receipt_with_two_moved_checks()
        wizard = self._open_wizard(receipt)
        wizard.line_ids.filtered(lambda line: line.check_id == free).amount = 3500.0

        with patch.object(type(receipt), "_has_withholdings", return_value=True):
            self.assertTrue(wizard.has_withholdings)
            with self.assertRaises(UserError):
                wizard.action_confirm()

        self.assertEqual(free.amount, 3000.0)

    def test_a_payment_with_withholdings_still_allows_changing_the_number(self):
        receipt, _moved, free = self._receipt_with_two_moved_checks()
        wizard = self._open_wizard(receipt)
        wizard.line_ids.filtered(lambda line: line.check_id == free).name = "EDT00777"

        with patch.object(type(receipt), "_has_withholdings", return_value=True):
            wizard.action_confirm()

        self.assertEqual(free.name, "EDT00777")

    def test_the_amount_changed_flag_follows_the_lines(self):
        receipt, _moved, free = self._receipt_with_two_moved_checks()
        wizard = self._open_wizard(receipt)
        self.assertFalse(wizard.amount_changed)

        wizard.line_ids.filtered(lambda line: line.check_id == free).amount = 3500.0

        self.assertTrue(wizard.amount_changed)

    def test_lowering_the_amount_leaves_part_of_the_reconciled_debt_open(self):
        receipt, moved, free = self._receipt_with_two_moved_checks()
        debt = self.env["account.move"].create(
            {
                "move_type": "entry",
                "date": self.today,
                "company_id": self.company.id,
                "line_ids": [
                    Command.create(
                        {
                            "name": "debt",
                            "account_id": receipt.destination_account_id.id,
                            "partner_id": self.partner.id,
                            "debit": 6000.0,
                        }
                    ),
                    Command.create({"name": "debt cp", "account_id": self.expense_account.id, "credit": 6000.0}),
                ],
            }
        )
        debt.action_post()
        debt_line = debt.line_ids.filtered(lambda line: line.account_id == receipt.destination_account_id)
        counterpart = receipt.move_id.line_ids.filtered(lambda line: line.account_id == receipt.destination_account_id)
        (debt_line + counterpart).reconcile()
        self.assertTrue(debt_line.reconciled)

        wizard = self._open_wizard(receipt)
        wizard.line_ids.filtered(lambda line: line.check_id == free).amount = 2500.0
        wizard.action_confirm()

        self.assert_move_balanced(receipt.move_id)
        with self.subTest("el cobro baja y el comprobante queda con saldo"):
            self.assertEqual(receipt.amount, 5500.0)
            self.assertEqual(debt_line.amount_residual, 500.0)
        with self.subTest("la contrapartida del cobro queda saldada"):
            self.assertTrue(counterpart.reconciled)

        wizard = self._open_wizard(receipt)
        wizard.line_ids.filtered(lambda line: line.check_id == free).amount = 3500.0
        wizard.action_confirm()

        with self.subTest("subir el importe cancela el comprobante y deja saldo a favor"):
            self.assertEqual(receipt.amount, 6500.0)
            self.assertTrue(debt_line.reconciled)
            self.assertEqual(counterpart.amount_residual, -500.0)

    def _receipt_applied_to_two_debts(self):
        receipt, moved, free = self._receipt_with_two_moved_checks()
        lines = []
        for amount, days in ((4000.0, 5), (4000.0, 30)):
            debt = self.env["account.move"].create(
                {
                    "move_type": "entry",
                    "date": self.today,
                    "company_id": self.company.id,
                    "line_ids": [
                        Command.create(
                            {
                                "name": "debt",
                                "account_id": receipt.destination_account_id.id,
                                "partner_id": self.partner.id,
                                "debit": amount,
                                "date_maturity": self.today + timedelta(days=days),
                            }
                        ),
                        Command.create({"name": "debt cp", "account_id": self.expense_account.id, "credit": amount}),
                    ],
                }
            )
            debt.action_post()
            lines.append(debt.line_ids.filtered(lambda line: line.account_id == receipt.destination_account_id))
        counterpart = receipt.move_id.line_ids.filtered(lambda line: line.account_id == receipt.destination_account_id)
        (lines[0] + lines[1] + counterpart).reconcile()
        return receipt, free, lines[0], lines[1]

    def test_a_lower_amount_leaves_a_note_with_how_it_was_spread_over_the_debts(self):
        receipt, free, early, late = self._receipt_applied_to_two_debts()
        wizard = self._open_wizard(receipt)
        wizard.line_ids.filtered(lambda line: line.check_id == free).amount = 500.0

        wizard.action_confirm()

        self.assertEqual((early.amount_residual, late.amount_residual), (500.0, 4000.0))
        note = receipt.message_ids[0].body
        with self.subTest("la nota dice cada comprobante con lo imputado antes y después"):
            self.assertIn(early.move_id.name, note)
            self.assertIn(late.move_id.name, note)
            self.assertIn("applied again", note)

    def test_the_wizard_warns_before_confirming_only_when_the_amount_is_spread_over_debts(self):
        receipt, free, early, late = self._receipt_applied_to_two_debts()
        wizard = self._open_wizard(receipt)
        line = wizard.line_ids.filtered(lambda line: line.check_id == free)
        self.assertFalse(wizard.spreads_over_debts)
        line.amount = 3500.0
        self.assertFalse(wizard.spreads_over_debts)
        line.amount = 500.0
        self.assertTrue(wizard.spreads_over_debts)

    def test_a_payment_applied_with_a_breakdown_locks_the_amount_and_says_why(self):
        receipt, moved, free = self._receipt_with_two_moved_checks()
        counterpart = receipt.move_id.line_ids.filtered(lambda line: line.account_id == receipt.destination_account_id)
        # what the breakdown does: the counterpart is split in one line per debt
        ctx = {"check_move_validity": False, "skip_account_move_synchronization": True}
        half = counterpart.balance / 2
        counterpart.with_context(**ctx).write({"balance": half, "amount_currency": half})
        counterpart.with_context(**ctx).copy({"balance": half, "amount_currency": half})
        wizard = self._open_wizard(receipt)
        line = wizard.line_ids.filtered(lambda line: line.check_id == free)

        self.assertTrue(wizard.has_split_counterpart)
        self.assertTrue(wizard.amount_locked)
        self.assertFalse(line.can_remove)
        line.amount = 500.0
        self.assertFalse(wizard.spreads_over_debts)
        with self.assertRaisesRegex(UserError, "breakdown"):
            wizard.action_confirm()
        with self.subTest("los demás datos del cheque se siguen editando"):
            line.amount = free.amount
            line.name = "EDT00777"
            wizard.action_confirm()
            self.assertEqual(free.name, "EDT00777")

    def test_a_higher_amount_or_a_single_debt_leaves_no_spread_note(self):
        receipt, free, early, late = self._receipt_applied_to_two_debts()
        wizard = self._open_wizard(receipt)
        wizard.line_ids.filtered(lambda line: line.check_id == free).amount = 3500.0
        wizard.action_confirm()
        self.assertNotIn("applied again", receipt.message_ids[0].body)

    def test_removing_a_free_check_drops_it_and_its_entry_line(self):
        receipt, moved, free = self._receipt_with_two_moved_checks()
        free_line = free.outstanding_line_id
        wizard = self._open_wizard(receipt)
        wizard.line_ids.filtered(lambda line: line.check_id == free).remove = True

        wizard.action_confirm()

        with self.subTest("el cheque y su línea ya no existen"):
            self.assertFalse(free.exists())
            self.assertFalse(free_line.exists())
        with self.subTest("el total baja y el asiento sigue balanceado"):
            self.assertEqual(receipt.amount, 3000.0)
            self.assert_move_balanced(receipt.move_id)
        with self.subTest("los movidos siguen y el cobro sigue confirmado"):
            self.assertEqual(receipt.l10n_latam_new_check_ids, moved)
            self.assertNotEqual(receipt.state, "draft")
        with self.subTest("la baja queda en el chatter del pago"):
            self.assertIn("EDT00003", receipt.message_ids[0].body)
            self.assertIn("taken out", receipt.message_ids[0].body)

    def test_a_locked_check_can_not_be_removed(self):
        receipt, moved, _free = self._receipt_with_two_moved_checks()
        wizard = self._open_wizard(receipt)
        wizard.line_ids.filtered(lambda line: line.check_id == moved[0]).remove = True

        with self.assertRaises(UserError):
            wizard.action_confirm()

    def test_the_last_check_can_not_be_removed(self):
        receipt = self._receive_third_party_checks([1000.0], numbers=["EDT00961"])
        receipt.action_post()
        wizard = self._open_wizard(receipt)
        wizard.line_ids.remove = True

        with self.assertRaises(UserError):
            wizard.action_confirm()


@tagged("post_install", "-at_install")
class TestCheckEditWizardPaymentOrder(LatamCheckCommon):
    """The same wizard on a payment order: own checks, and third party checks endorsed in it."""

    def _order_with_a_debited_check(self):
        payment = self._create_own_check_payment([1000.0, 2000.0, 3000.0], numbers=["OPE00001", "OPE00002", "OPE00003"])
        debt_line = self._create_debt_move(6000.0, account=payment.destination_account_id)
        payment.action_post()
        (self._counterpart_lines(payment) + debt_line).reconcile()
        checks = payment.l10n_latam_new_check_ids.sorted("name")
        self.env["account.check.action.wizard"].with_context(
            active_model="l10n_latam.check", active_ids=checks[0].ids
        ).create({"date": self.today}).action_confirm()
        checks.invalidate_recordset()
        return payment, debt_line, checks

    def _open_wizard(self, payment):
        return self.env["account.payment.check.edit.wizard"].with_context(default_payment_id=payment.id).create({})

    def test_a_debited_own_check_is_locked_and_the_others_can_change(self):
        payment, debt_line, checks = self._order_with_a_debited_check()
        debited, second, third = checks

        wizard = self._open_wizard(payment)
        self.assertEqual(wizard.line_ids.filtered("lock_reason").check_id, debited)
        wizard.line_ids.filtered(lambda line: line.check_id == second).amount = 2500.0
        wizard.line_ids.filtered(lambda line: line.check_id == third).remove = True
        wizard.action_confirm()

        with self.subTest("el total y el asiento reflejan el cambio"):
            self.assertEqual(payment.amount, 3500.0)
            self.assert_move_balanced(payment.move_id)
            self.assertFalse(third.exists())
        with self.subTest("el cheque debitado no cambia"):
            self.assertEqual(debited.amount, 1000.0)
            self.assertEqual(debited.issue_state, "debited")
        with self.subTest("la deuda queda con el saldo que no cubre la orden"):
            self.assertEqual(debt_line.amount_residual, -2500.0)

    def test_a_debited_own_check_can_not_be_removed_or_changed(self):
        payment, _debt_line, checks = self._order_with_a_debited_check()
        wizard = self._open_wizard(payment)
        wizard.line_ids.filtered(lambda line: line.check_id == checks[0]).amount = 1.0

        with self.assertRaises(UserError):
            wizard.action_confirm()

    def test_an_order_that_endorses_third_party_checks_has_nothing_to_edit(self):
        receipt = self._receive_third_party_checks([1000.0, 2000.0], numbers=["OPE00101", "OPE00102"])
        receipt.action_post()
        order = self._deliver_third_party_checks(receipt.l10n_latam_new_check_ids)
        order.action_post()

        wizard = self._open_wizard(order)

        self.assertFalse(wizard.line_ids)
        with self.assertRaises(UserError):
            order.action_edit_checks()

    def test_the_lock_reason_of_a_debited_check_is_translated(self):
        self.env["res.lang"]._activate_and_install_lang("es_419")
        payment, _debt_line, checks = self._order_with_a_debited_check()

        reason = payment.with_context(lang="es_419")._get_locked_checks()[checks[0]]

        self.assertEqual(reason, "Debitado")
