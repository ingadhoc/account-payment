##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################
"""Check state, the list actions offered by state and the checks dashboard (task 80427)."""

from lxml import etree
from odoo import Command
from odoo.addons.l10n_latam_check_ux.models.l10n_latam_check import CHECK_ACTION_STATES
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged
from odoo.tools.safe_eval import safe_eval

from .common import LatamCheckCommon


@tagged("post_install", "-at_install")
class TestCheckStateActions(LatamCheckCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rejected_journal.l10n_latam_rejected_checks = True

    def _receive(self, amounts, numbers):
        receipt = self._receive_third_party_checks(amounts, numbers=numbers)
        receipt.action_post()
        return receipt.l10n_latam_new_check_ids

    def _wizard_from_action(self, action, vals):
        """Create the wizard the way the web client does: with the context of the action."""
        return self.env[action["res_model"]].with_context(**action["context"]).create(vals)

    def _deposit(self, checks):
        action = checks.action_check_deposit()
        self._wizard_from_action(action, {"to_journal_id": self.bank_journal.id})._create_payments()
        checks.invalidate_recordset()

    def _endorse(self, checks):
        endorsement = self._deliver_third_party_checks(checks)
        endorsement.action_post()
        checks.invalidate_recordset()
        return endorsement

    def _reject(self, checks, **vals):
        action = checks.action_check_reject()
        wizard = self._wizard_from_action(action, {"date": self.today, **vals})
        self.assertEqual(
            wizard.rejected_journal_id, self.rejected_journal, "The journal flagged as rejected is proposed"
        )
        wizard.action_confirm()
        checks.invalidate_recordset()

    # ------------------------------------------------------------------
    # state
    # ------------------------------------------------------------------
    def test_third_party_check_state_follows_its_operations(self):
        deposited, endorsed = self._receive([100.0, 200.0], ["00080001", "00080002"])

        with self.subTest("a received check is in portfolio"):
            self.assertEqual(deposited.check_state, "on_hand")
            self.assertEqual(endorsed.check_state, "on_hand")

        with self.subTest("deposited on a bank journal"):
            self._deposit(deposited)
            self.assertEqual(deposited.check_state, "deposited")

        with self.subTest("endorsed to a vendor"):
            self._endorse(endorsed)
            self.assertEqual(endorsed.check_state, "endorsed")

        with self.subTest("rejected checks are returned to the customer by the wizard"):
            self._reject(endorsed)
            self.assertEqual(endorsed.check_state, "returned")

    def test_view_operations_of_several_checks(self):
        endorsed = self._receive([100.0], ["00080091"])
        self._endorse(endorsed)
        in_portfolio = self._receive([200.0], ["00080092"])

        def shown(checks):
            return self.env["account.payment"].browse(checks.action_view_check_operations()["domain"][0][2])

        self.assertEqual(
            shown(endorsed | in_portfolio),
            endorsed._get_operations() | in_portfolio._get_operations(),
            "The operations of every selected check are listed together",
        )
        self.assertEqual(
            endorsed.button_open_check_operations()["domain"],
            endorsed.action_view_check_operations()["domain"],
            "The row button shows the same operations as the action for a single check",
        )

    def test_each_operation_of_a_check_says_what_it_did(self):
        def labels(check):
            return check._get_operations().mapped("l10n_latam_check_operation")

        deposited, endorsed, transferred = self._receive([100.0, 200.0, 300.0], ["00080111", "00080112", "00080113"])
        self._deposit(deposited)
        self._reject(deposited)
        self._endorse(endorsed)
        self._reject(endorsed)
        portfolio_b = self._create_third_party_journal("Test Third Party Checks B", "TTPCB")
        self._wizard_from_action(
            transferred.action_check_transfer(), {"to_journal_id": portfolio_b.id}
        )._create_payments()
        transferred.invalidate_recordset()

        with self.subTest("deposited and rejected by the bank"):
            self.assertEqual(
                labels(deposited),
                ["received", "deposit_out", "deposit_in", "rejection_out", "rejection_in", "returned"],
            )
        with self.subTest("endorsed and rejected by the vendor"):
            self.assertEqual(labels(endorsed), ["received", "endorsement", "vendor_recovery", "returned"])
        with self.subTest("transferred to another portfolio"):
            self.assertEqual(labels(transferred), ["received", "transfer_out", "transfer_in"])
        with self.subTest("own checks are not labeled"):
            payment = self._create_own_check_payment([100.0], numbers=["00080114"])
            payment.action_post()
            self.assertFalse(payment.l10n_latam_check_operation)

    def test_rejected_checks_stay_in_the_rejected_journal_until_returned(self):
        """Without "Return to Customer Now", rejecting leaves the checks rejected, and Return to Customer returns them."""
        deposited, endorsed = self._receive([100.0, 200.0], ["00080121", "00080122"])
        self._deposit(deposited)
        self._endorse(endorsed)
        checks = deposited + endorsed

        wizard = self._wizard_from_action(
            checks.action_check_reject(), {"date": self.today, "return_to_customer": False}
        )
        self.assertNotIn("customer debit", wizard.case_description)
        wizard.action_confirm()
        checks.invalidate_recordset()
        self.assertEqual(checks.mapped("check_state"), ["rejected", "rejected"])
        self.assertEqual(checks.current_journal_id, self.rejected_journal)
        self.assertNotIn("returned", checks.operation_ids.mapped("l10n_latam_check_operation"), "No customer debit yet")

        self._wizard_from_action(checks.action_check_return(), {"date": self.today}).action_confirm()
        checks.invalidate_recordset()
        self.assertEqual(checks.mapped("check_state"), ["returned", "returned"])

    def test_check_in_the_rejected_journal_is_rejected(self):
        """The rejected checks journal is of type cash: the flag goes before "in portfolio"."""
        check = self._receive([100.0], ["00080011"])
        action = check.action_check_transfer()
        self._wizard_from_action(action, {"to_journal_id": self.rejected_journal.id})._create_payments()
        check.invalidate_recordset()
        self.assertEqual(check.current_journal_id, self.rejected_journal)
        self.assertEqual(check.check_state, "rejected")

        self.rejected_journal.l10n_latam_rejected_checks = False
        self.assertEqual(check.check_state, "on_hand", "Unflagging the journal recomputes the state")

    def test_transfer_a_rejected_check(self):
        """A rejected check can be moved to a journal that is not a bank, e.g. back to portfolio (task 80801)."""
        check = self._receive([100.0], ["00080141"])
        self._reject(check, return_to_customer=False)
        self.assertEqual(check.check_state, "rejected")

        with self.assertRaises(ValidationError, msg="A bank is still reached with Deposit only"):
            self._wizard_from_action(check.action_check_transfer(), {"to_journal_id": self.bank_journal.id})

        self._wizard_from_action(
            check.action_check_transfer(), {"to_journal_id": self.third_party_journal.id}
        )._create_payments()
        check.invalidate_recordset()
        self.assertEqual(check.current_journal_id, self.third_party_journal)
        self.assertEqual(check.check_state, "on_hand", "Back in portfolio, it can be deposited or endorsed again")
        for operation in check.operation_ids:
            self.assert_move_balanced(operation.move_id)

    def test_own_check_state_copies_issue_state(self):
        payment = self._create_own_check_payment([100.0], numbers=["00080021"])
        payment.action_post()
        check = payment.l10n_latam_new_check_ids
        self.assertEqual(check.issue_state, "handed")
        self.assertEqual(check.check_state, "handed")

    # ------------------------------------------------------------------
    # actions offered by state
    # ------------------------------------------------------------------
    def test_checks_in_portfolio_of_one_journal_accept_every_portfolio_action(self):
        checks = self._receive([100.0, 200.0, 300.0], ["00080031", "00080032", "00080033"])
        for action in ("deposit", "transfer", "endorse", "reject"):
            with self.subTest(action=action):
                self.assertEqual(checks._get_check_action_errors(action), [])
        # returning a check in portfolio is an option of rejecting it (task 78297)
        self.assertTrue(checks._get_check_action_errors("return"))

    def test_action_that_does_not_apply_names_the_check_and_opens_nothing(self):
        on_hand, deposited = self._receive([100.0, 200.0], ["00080041", "00080042"])
        self._deposit(deposited)
        with self.assertRaisesRegex(UserError, "00080042") as error:
            (on_hand + deposited).action_check_deposit()
        self.assertNotIn("00080041", str(error.exception), "Only the check that does not admit it is listed")

    def test_portfolio_actions_move_checks_of_one_journal(self):
        portfolio_b = self._create_third_party_journal("Test Third Party Checks B", "TTPCB")
        check_a, check_b = self._receive([100.0, 200.0], ["00080051", "00080052"])
        self._wizard_from_action(check_b.action_check_transfer(), {"to_journal_id": portfolio_b.id})._create_payments()
        (check_a + check_b).invalidate_recordset()
        for action in ("action_check_deposit", "action_check_transfer"):
            with self.subTest(action=action), self.assertRaisesRegex(UserError, "different journals"):
                getattr(check_a + check_b, action)()

    def test_reject_applies_until_the_check_is_rejected(self):
        check = self._receive([100.0], ["00080061"])
        self.assertEqual(check.action_check_reject()["res_model"], "account.check.reject.wizard", "In portfolio")
        self._endorse(check)
        self.assertEqual(check.action_check_reject()["res_model"], "account.check.reject.wizard", "Endorsed")
        self._reject(check, return_to_customer=False)
        with self.assertRaisesRegex(UserError, "00080061"):
            check.action_check_reject()
        returned = self._receive([100.0], ["00080062"])
        self._reject(returned)
        self.assertEqual(returned.check_state, "returned")
        with self.assertRaisesRegex(UserError, "00080062"):
            returned.action_check_reject()

    def test_reject_button_follows_the_check_state(self):
        """The reject button of the check form is offered for the same states as the list action. A check returned
        to the customer by hand, without the wizard, can not be rejected again: it would charge the customer twice."""
        on_hand, deposited, endorsed, rejected, returned = self._receive(
            [100.0] * 5, ["00080151", "00080152", "00080153", "00080154", "00080155"]
        )
        self._deposit(deposited)
        self._endorse(endorsed)
        self._reject(rejected, return_to_customer=False)
        manual_return = self.env["account.payment"].create(
            {
                "payment_type": "outbound",
                "partner_type": "customer",
                "partner_id": self.partner.id,
                "journal_id": self.third_party_journal.id,
                "company_id": self.company.id,
                "date": self.today,
                "payment_method_line_id": self.out_third_party_line.id,
                "l10n_latam_move_check_ids": [Command.set(returned.ids)],
            }
        )
        manual_return.action_post()
        returned.invalidate_recordset()

        for check, state, can_reject in (
            (on_hand, "on_hand", True),
            (deposited, "deposited", True),
            (endorsed, "endorsed", True),
            (rejected, "rejected", False),
            (returned, "returned", False),
        ):
            with self.subTest(state=state):
                self.assertEqual(check.check_state, state)
                self.assertEqual(check.can_reject, can_reject)

        with self.subTest("rejected once, it can not be rejected again"):
            self._reject(deposited)
            self.assertEqual(deposited.check_state, "returned")
            self.assertFalse(deposited.can_reject)

        with self.subTest("check of a canceled payment"):
            receipt = self._receive_third_party_checks([100.0], numbers=["00080156"])
            receipt.action_post()
            receipt.action_draft()
            receipt.action_cancel()
            self.assertFalse(receipt.l10n_latam_new_check_ids.can_reject)

    def test_reject_checks_in_portfolio(self):
        """A check in portfolio goes straight to the rejected checks journal, without the manual transfer (task 78297)."""
        returned, kept, deposited = self._receive([100.0, 200.0, 300.0], ["00080131", "00080132", "00080133"])

        with self.subTest("returned to the customer in the same step"):
            self._reject(returned)
            self.assertEqual(returned.check_state, "returned")
            self.assertEqual(
                returned._get_operations().mapped("l10n_latam_check_operation"),
                ["received", "rejection_out", "rejection_in", "returned"],
            )
            customer_return = returned.operation_ids.filtered(lambda p: p.l10n_latam_check_operation == "returned")
            self.assertEqual(customer_return.partner_id, self.partner)
            self.assertEqual(customer_return.amount, 100.0)
            for operation in returned.operation_ids:
                self.assert_move_balanced(operation.move_id)

        with self.subTest("kept in the rejected checks journal, along with a deposited one"):
            self._deposit(deposited)
            checks = kept + deposited
            wizard = self._wizard_from_action(
                checks.action_check_reject(), {"date": self.today, "return_to_customer": False}
            )
            self.assertIn("1 check(s) in portfolio", wizard.case_description)
            self.assertIn("1 deposited check(s)", wizard.case_description)
            wizard.action_confirm()
            checks.invalidate_recordset()
            self.assertEqual(checks.mapped("check_state"), ["rejected", "rejected"])
            self.assertEqual(checks.current_journal_id, self.rejected_journal)
            self.assertNotIn("returned", kept.operation_ids.mapped("l10n_latam_check_operation"), "No customer debit")

    def test_reject_check_in_portfolio_needs_another_journal(self):
        check = self._receive([100.0], ["00080081"])
        wizard = self._wizard_from_action(
            check.action_check_reject(), {"date": self.today, "rejected_journal_id": self.third_party_journal.id}
        )
        with self.assertRaisesRegex(UserError, "already in the journal"):
            wizard.action_confirm()

    def test_own_check_actions(self):
        payment = self._create_own_check_payment([100.0, 200.0], numbers=["00080071", "00080072"])
        payment.action_post()
        checks = payment.l10n_latam_new_check_ids
        self.assertEqual(checks.action_check_debit()["res_model"], "account.check.action.wizard")
        with self.assertRaisesRegex(UserError, "one at a time"):
            checks.action_check_void()
        with self.assertRaises(UserError, msg="Third party actions do not apply to own checks"):
            checks.action_check_deposit()

    def test_guide_mode_hides_the_actions_the_filtered_states_do_not_accept(self):
        """Filtering the list by check state leaves only the actions of those states (CHECK_ACTION_STATES)."""
        check_model = self.env["l10n_latam.check"]
        sections = check_model._get_dashboard_sections()
        for section, list_view, search_view in (
            (
                "third_party",
                "l10n_latam_check.view_account_third_party_check_tree",
                "l10n_latam_check.view_account_payment_third_party_checks_search",
            ),
            ("own", "l10n_latam_check.view_account_own_check_tree", "l10n_latam_check.view_account_payment_search"),
        ):
            list_arch = etree.fromstring(check_model.get_view(self.env.ref(list_view).id, "list")["arch"])
            search_arch = etree.fromstring(check_model.get_view(self.env.ref(search_view).id, "search")["arch"])
            buttons = list_arch.xpath("//header/button[starts-with(@name, 'action_check_')]")
            self.assertTrue(buttons)

            def visible(button, context):
                return not safe_eval(button.get("invisible") or "False", {"context": context})

            def filter_context(name):
                return safe_eval(search_arch.xpath("//filter[@name='%s']" % name)[0].get("context"))

            for button in buttons:
                action = button.get("name").removeprefix("action_check_")
                with self.subTest(section=section, action=action, state="no state filter"):
                    self.assertTrue(visible(button, {}))
                for state in sections[section]["states"]:
                    with self.subTest(section=section, action=action, state=state):
                        context = filter_context(sections[section]["filters"][state])
                        self.assertEqual(visible(button, context), state in CHECK_ACTION_STATES[action])
                if section == "third_party":
                    with self.subTest(action=action, state="core On hand filter: portfolio and rejected"):
                        accepted = {"on_hand", "rejected"} & set(CHECK_ACTION_STATES[action])
                        self.assertEqual(visible(button, filter_context("checks_on_hand")), bool(accepted))

    # ------------------------------------------------------------------
    # deposit and transfer narrow the destination
    # ------------------------------------------------------------------
    def test_deposit_goes_to_a_bank_and_transfer_does_not(self):
        portfolio_b = self._create_third_party_journal("Test Third Party Checks B", "TTPCB")
        check = self._receive([100.0], ["00080081"])
        with self.assertRaises(ValidationError):
            self._wizard_from_action(check.action_check_deposit(), {"to_journal_id": portfolio_b.id})
        with self.assertRaises(ValidationError):
            self._wizard_from_action(check.action_check_transfer(), {"to_journal_id": self.bank_journal.id})

    def test_transfer_only_offers_journals_that_can_receive_the_check(self):
        """A journal without a payment method for the check leaves the wizard with nothing to choose (task 83054)."""
        portfolio_b = self._create_third_party_journal("Test Third Party Checks B", "TTPCB")
        only_new_checks = self._create_third_party_journal("Test Only New Checks", "TONC")
        only_new_checks.inbound_payment_method_line_ids.filtered(
            lambda line: line.code != "new_third_party_checks"
        ).unlink()
        others = self.env["account.journal"].create(
            [
                {"name": f"Test {journal_type}", "code": f"TT{index}", "type": journal_type}
                for index, journal_type in enumerate(("sale", "purchase", "general", "credit"))
            ]
        )
        check = self._receive([100.0], ["00080082"])

        def offered(action):
            wizard = self.env[action["res_model"]].with_context(**action["context"]).new({})
            return self.env["account.journal"].search(wizard.to_journal_domain)

        transfer = offered(check.action_check_transfer())
        self.assertIn(portfolio_b, transfer)
        self.assertIn(self.rejected_journal, transfer)
        self.assertFalse(transfer & (others | only_new_checks | self.bank_journal | self.third_party_journal))
        deposit = offered(check.action_check_deposit())
        self.assertIn(self.bank_journal, deposit)
        self.assertEqual(set(deposit.mapped("type")), {"bank"})
        for journal in others:
            with self.subTest(journal=journal.type), self.assertRaises(ValidationError):
                self._wizard_from_action(check.action_check_transfer(), {"to_journal_id": journal.id})

    # ------------------------------------------------------------------
    # endorse and return open a draft payment with the checks loaded
    # ------------------------------------------------------------------
    def test_endorse_prefills_the_payment(self):
        checks = self._receive([100.0, 200.0], ["00080091", "00080092"])
        context = checks.action_check_endorse()["context"]
        self.assertNotIn("default_company_id", context, "With account_payment_pro the partner would be read only")
        self.assertEqual(context["default_partner_type"], "supplier")
        self.assertEqual(context["default_journal_id"], self.third_party_journal.id)
        payment = self.env["account.payment"].with_context(**context).create({"partner_id": self.partner.id})
        self.assertEqual(payment.state, "draft")
        self.assertEqual(payment.payment_method_line_id.code, "out_third_party_checks")
        self.assertEqual(payment.l10n_latam_move_check_ids, checks)
        self.assertEqual(payment.amount, 300.0)

    def test_return_opens_the_wizard_and_returns_each_check(self):
        # the reject wizard returns the checks to the customer itself: here they get to the rejected checks journal
        # by a transfer
        checks = self._receive([100.0, 200.0], ["00080093", "00080094"])
        self._wizard_from_action(
            checks.action_check_transfer(), {"to_journal_id": self.rejected_journal.id}
        )._create_payments()
        checks.invalidate_recordset()

        action = checks.action_check_return()
        self.assertEqual(action["res_model"], "account.check.return.wizard", "Not the payment form")
        self._wizard_from_action(action, {"date": self.today}).action_confirm()

        checks.invalidate_recordset()
        self.assertEqual(checks.mapped("check_state"), ["returned", "returned"])
        returns = checks.operation_ids.filtered(lambda op: op.l10n_latam_check_operation == "returned")
        self.assertEqual(len(returns), 2, "One return per check, as when rejecting")
        self.assertNotIn("draft", returns.mapped("state"), "Posted by the wizard")
        self.assertEqual(returns.journal_id, self.rejected_journal)
        self.assertEqual(returns.partner_id, self.partner)
        self.assertEqual(set(returns.mapped("partner_type")), {"customer"})
        self.assertEqual(set(returns.mapped("l10n_latam_check_return_debt")), {"return_receipt"})

    def test_endorse_requires_the_vendor(self):
        """Without a partner, l10n_latam_check posts the payment as an internal transfer, not as an endorsement.

        Checked on the view arch: odoo.tests.Form combines the required of a field that is several times in the
        view with AND, while the web client combines it with OR, so Form never sees the vendor as required.
        """
        check = self._receive([100.0], ["00080093"])
        context = check.action_check_endorse()["context"]
        self.assertTrue(context.get("l10n_latam_check_endorse"))
        arch = etree.fromstring(self.env["account.payment"].get_view(view_type="form")["arch"])
        vendor = arch.xpath("//field[@name='partner_id'][contains(@invisible, \"partner_type != 'supplier'\")]")
        self.assertEqual(len(vendor), 1, "The vendor field of the payment form was not found")
        self.assertEqual(vendor[0].get("required"), "context.get('l10n_latam_check_endorse')")

    # ------------------------------------------------------------------
    # dashboard
    # ------------------------------------------------------------------
    def test_dashboard_cards_add_up_to_the_third_party_checks(self):
        on_hand, deposited, endorsed = self._receive([100.0, 200.0, 300.0], ["00080101", "00080102", "00080103"])
        self._deposit(deposited)
        self._endorse(endorsed)

        cards = {card["key"]: card for card in self.env["l10n_latam.check"].get_check_dashboard_data("third_party")}
        third_party_checks = self.env["l10n_latam.check"].search(
            [("payment_method_line_id.code", "=", "new_third_party_checks"), ("company_id", "=", self.company.id)]
        )
        state_cards = [card for key, card in cards.items() if key not in ("due_week", "observations")]
        self.assertEqual(sum(card["count"] for card in state_cards), len(third_party_checks))
        self.assertEqual(
            sum(amount["amount"] for card in state_cards for amount in card["amounts"]),
            sum(third_party_checks.mapped("amount")),
        )
        self.assertGreaterEqual(cards["on_hand"]["count"], 1)
        self.assertGreaterEqual(cards["due_week"]["count"], 1, "The checks are payable today")

    def test_dashboard_in_a_dialog_counts_only_its_checks(self):
        """Adding checks to a payment: the cards count only the checks the dialog lists, and show only if they have
        some."""
        check = self._receive([100.0], ["00080111"])
        cards = self.env["l10n_latam.check"].get_check_dashboard_data("third_party", [("id", "=", check.id)])
        counts = {card["key"]: card["count"] for card in cards}
        self.assertEqual(counts["on_hand"], 1)
        self.assertNotIn("rejected", counts)
        self.assertTrue(all(counts.values()), "A card without checks is not shown in a dialog")

    def test_reject_wizard_warns_without_a_rejected_checks_journal(self):
        check = self._receive([100.0], ["00080151"])
        wizard = self._wizard_from_action(check.action_check_reject(), {"date": self.today})
        self.assertFalse(wizard.missing_rejected_journal)

        # also the one of the chart of accounts, if the company has it
        self.env["account.journal"].search(
            [("l10n_latam_rejected_checks", "=", True), ("company_id", "=", self.company.id)]
        ).l10n_latam_rejected_checks = False
        wizard = self._wizard_from_action(
            check.action_check_reject(), {"date": self.today, "rejected_journal_id": self.rejected_journal.id}
        )
        self.assertTrue(wizard.missing_rejected_journal)
        self.assertIn(("company_id", "in", self.company.ids), wizard.action_open_rejected_checks_journals()["domain"])

    def test_the_rejected_checks_journal_of_the_chart_comes_flagged(self):
        ars = self.env.ref("base.ARS")
        ars.active = True
        # with the currency of the country: some databases forbid a company with another one
        company = self.env["res.company"].create(
            {"name": "AR rejected", "country_id": self.env.ref("base.ar").id, "currency_id": ars.id}
        )
        journals = self.env["account.chart.template"].with_company(company)._get_latam_check_account_journal("ar_ri")
        self.assertTrue(journals["rejected_third_party_check"]["l10n_latam_rejected_checks"])
        self.assertNotIn("l10n_latam_rejected_checks", journals["third_party_check"])

        # installed after the chart: the journal is found by its xmlid, also when the user renamed it
        renamed = self._create_third_party_journal("Renamed by the user", "TRRN")
        other = self._create_third_party_journal("Not from the chart", "TNCH")
        self.env["ir.model.data"].create(
            {
                "module": "account",
                "name": "test_rejected_third_party_check",
                "model": "account.journal",
                "res_id": renamed.id,
            }
        )
        self.env["account.journal"]._l10n_latam_check_mark_rejected_journals()
        self.assertTrue(renamed.l10n_latam_rejected_checks)
        self.assertFalse(other.l10n_latam_rejected_checks)

    def test_dashboard_warns_when_a_company_has_no_rejected_checks_journal(self):
        def rejected_card():
            cards = self.env["l10n_latam.check"].get_check_dashboard_data("third_party")
            return next(card for card in cards if card["key"] == "rejected")

        self.assertNotIn("warning", rejected_card(), "The company has a rejected checks journal")

        self.rejected_journal.l10n_latam_rejected_checks = False
        card = rejected_card()
        self.assertTrue(card["warning"])
        self.assertEqual(card["warning_company_ids"], self.company.ids)
        journals = self.env["account.journal"].search(
            self.env["l10n_latam.check"].action_open_rejected_checks_journals(card["warning_company_ids"])["domain"]
        )
        self.assertIn(self.rejected_journal, journals, "The warning opens the journals that can be marked")

    def test_dashboard_cards_use_filters_of_their_list(self):
        """Each card applies search filters that exist on the list it is shown on."""
        check_model = self.env["l10n_latam.check"]
        for section, search_view in (
            ("third_party", "l10n_latam_check.view_account_payment_third_party_checks_search"),
            ("own", "l10n_latam_check.view_account_payment_search"),
        ):
            arch = check_model.get_view(self.env.ref(search_view).id, "search")["arch"]
            for card in check_model.get_check_dashboard_data(section):
                for filter_name in card["filters"]:
                    with self.subTest(section=section, card=card["key"], filter=filter_name):
                        self.assertIn('name="%s"' % filter_name, arch)
