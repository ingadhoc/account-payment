##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################
"""Observations of the checks and the "With Observations" card (task 80898)."""

from datetime import timedelta
from unittest.mock import patch

from odoo.tests import tagged

from .common import LatamCheckCommon


@tagged("post_install", "-at_install")
class TestCheckObservations(LatamCheckCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rejected_journal.l10n_latam_rejected_checks = True

    def _receive(self, amounts, numbers, date=None):
        receipt = self._receive_third_party_checks(amounts, numbers=numbers, date=date)
        receipt.action_post()
        return receipt.l10n_latam_new_check_ids

    def _days_ago(self, days):
        return self.today - timedelta(days=days)

    def _run_wizard(self, action, vals):
        self.env[action["res_model"]].with_context(**action["context"]).create(vals)._create_payments()

    def _codes(self, check):
        check.invalidate_recordset()
        check._update_check_observations()
        return set(check.observation_type_ids.mapped("code"))

    # ------------------------------------------------------------------
    # follow-up rules: checks in a state for too long
    # ------------------------------------------------------------------
    def test_expired_on_hand(self):
        expired, recent = self._receive([100.0, 200.0], ["00090001", "00090002"])
        expired.payment_date = self._days_ago(91)
        recent.payment_date = self._days_ago(89)
        self.assertIn("expired_on_hand", self._codes(expired))
        self.assertNotIn("expired_on_hand", self._codes(recent))

        self._run_wizard(expired.action_check_deposit(), {"to_journal_id": self.bank_journal.id})
        self.assertNotIn("expired_on_hand", self._codes(expired), "Out of portfolio, the observation goes away")

    def test_rejected_unresolved(self):
        old, recent = self._receive([100.0, 200.0], ["00090011", "00090012"], date=self._days_ago(100))
        for check, days in ((old, 91), (recent, 89)):
            action = check.action_check_reject()
            self.env[action["res_model"]].with_context(**action["context"]).create(
                {"date": self._days_ago(days), "return_to_customer": False}
            ).action_confirm()
        self.assertEqual((old + recent).mapped("check_state"), ["rejected", "rejected"])
        self.assertIn("rejected_unresolved", self._codes(old))
        self.assertNotIn("rejected_unresolved", self._codes(recent))

    def test_deposit_not_credited(self):
        """The bank journal receives the deposits on an outstanding account, reconciled against the statement."""
        old, recent = self._receive([100.0, 200.0], ["00090021", "00090022"], date=self._days_ago(40))
        for check, days in ((old, 31), (recent, 29)):
            self._run_wizard(
                check.action_check_deposit(),
                {"to_journal_id": self.bank_journal.id, "payment_date": self._days_ago(days)},
            )
        self.assertIn("deposit_not_credited", self._codes(old))
        self.assertNotIn("deposit_not_credited", self._codes(recent))

        with self.subTest("a bank that uses the liquidity account as outstanding account is left out"):
            old.invalidate_recordset()
            self.bank_journal.default_account_id = old.outstanding_line_id.account_id
            self.assertNotIn("deposit_not_credited", self._codes(old))

    # ------------------------------------------------------------------
    # integrity rules: data left wrong by an import, a script or a hand-edited entry
    # ------------------------------------------------------------------
    def test_wrong_account(self):
        wrong, right = self._receive([100.0, 200.0], ["00090031", "00090032"])
        # what changing the account from Journal Items leaves
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE account_move_line SET account_id = %s WHERE id = %s",
            (self.manual_outstanding_account.id, wrong.outstanding_line_id.id),
        )
        self.env.invalidate_all()
        self.assertIn("wrong_account", self._codes(wrong))
        self.assertNotIn("wrong_account", self._codes(right))

    def test_operation_without_date(self):
        without_date = self._receive([100.0], ["00090041"])
        with_date = self._receive([200.0], ["00090042"])
        without_date.payment_id.l10n_latam_move_check_ids_operation_date = False
        observation = self.env.ref("l10n_latam_check_ux.check_observation_operation_without_date")
        self.assertIn("operation_without_date", self._codes(without_date))
        self.assertNotIn("operation_without_date", self._codes(with_date))

        with self.subTest("the warning of the check suggests a ticket"):
            self.assertIn(observation.name, without_date.observations_message)
            self.assertIn("support ticket", without_date.observations_message)

    def test_current_journal_mismatch(self):
        mismatch, match = self._receive([100.0, 200.0], ["00090051", "00090052"])
        # what a data fix by script can leave; flushed first, or the pending compute writes over it
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE l10n_latam_check SET current_journal_id = %s WHERE id = %s",
            (self.rejected_journal.id, mismatch.id),
        )
        self.env.invalidate_all()
        self.assertIn("current_journal_mismatch", self._codes(mismatch))
        self.assertNotIn("current_journal_mismatch", self._codes(match))

    def test_duplicated_number(self):
        """Same number, issuer and bank account as another check of the company, as the core warns when posting."""
        first, imported, other_issuer = self._receive([100.0, 200.0, 300.0], ["00090061", "00090062", "00090063"])
        # loaded without the control of the receipt, as an import does
        imported.name = first.name
        other_issuer.write({"name": first.name, "issuer_vat": "20000000001"})
        self.assertIn("duplicated_number", self._codes(first))
        self.assertIn("duplicated_number", self._codes(imported))
        self.assertNotIn("duplicated_number", self._codes(other_issuer), "Another issuer is another check")

    # ------------------------------------------------------------------
    # review, card and scheduled action
    # ------------------------------------------------------------------
    def test_review_writes_only_the_checks_that_change(self):
        expired, recent = self._receive([100.0, 200.0], ["00090071", "00090072"])
        expired.payment_date = self._days_ago(91)
        (expired + recent)._update_check_observations()
        self.assertTrue(expired.has_observations)
        self.assertFalse(recent.has_observations)

        check_class = type(self.env["l10n_latam.check"])
        with patch.object(check_class, "write", autospec=True, side_effect=check_class.write) as write:
            (expired + recent)._update_check_observations()
        write.assert_not_called()

    def test_review_observations_on_the_selected_checks(self):
        selected, not_selected = self._receive([100.0, 200.0], ["00090081", "00090082"])
        (selected + not_selected).payment_date = self._days_ago(91)
        selected.action_update_check_observations()
        self.assertTrue(selected.has_observations)
        self.assertFalse(not_selected.has_observations, "Only the selected checks are reviewed")

    def test_card_matches_the_filtered_list(self):
        checks = self._receive([100.0, 200.0, 300.0], ["00090091", "00090092", "00090093"])
        checks[:2].payment_date = self._days_ago(91)
        checks._update_check_observations()
        check_model = self.env["l10n_latam.check"]
        card = next(
            card for card in check_model.get_check_dashboard_data("third_party") if card["key"] == "observations"
        )
        with_observations = check_model.search(
            [
                ("payment_method_line_id.code", "=", "new_third_party_checks"),
                ("company_id", "=", self.company.id),
                ("has_observations", "=", True),
            ]
        )
        self.assertEqual(card["count"], len(with_observations))
        self.assertEqual(sum(amount["amount"] for amount in card["amounts"]), sum(with_observations.mapped("amount")))
        self.assertIn(checks[0], with_observations)
        self.assertEqual(card["filters"], ["has_observations", "groupby_observation"])

    def test_scheduled_action_reviews_every_check(self):
        expired = self._receive([100.0], ["00090101"])
        expired.payment_date = self._days_ago(91)
        params = self.env["ir.config_parameter"].sudo()
        # outside a cron run, _commit_progress commits, which a test cannot do
        with patch.object(type(self.env["ir.cron"]), "_commit_progress", return_value=1):
            self.env["l10n_latam.check"]._cron_update_check_observations()
        expired.invalidate_recordset()
        self.assertIn("expired_on_hand", expired.observation_type_ids.mapped("code"))
        self.assertEqual(params.get_int("l10n_latam_check_ux.observations_last_check_id"), 0, "A full pass")

        with self.subTest("a run cut by the time limit goes on from the last check reviewed"):
            with patch.object(type(self.env["ir.cron"]), "_commit_progress", return_value=0):
                self.env["l10n_latam.check"]._cron_update_check_observations()
            self.assertTrue(params.get_int("l10n_latam_check_ux.observations_last_check_id"))
