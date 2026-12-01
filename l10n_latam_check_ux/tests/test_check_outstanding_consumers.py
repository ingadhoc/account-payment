##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################
"""Everything that reads ``l10n_latam.check.outstanding_line_id`` downstream.

These are the places that silently change meaning when the liquidity line of a
check payment moves (split move -> line inside the payment move) or when third
party checks start carrying an outstanding line. Part of the harness of task
70884.
"""

from odoo import fields
from odoo.tests import tagged
from odoo.tools.safe_eval import safe_eval

from .common import LatamCheckCommon


@tagged("post_install", "-at_install")
class TestChecksToDateReport(LatamCheckCommon):
    """``account.check.to_date.report.wizard`` reads outstanding_line_id in raw SQL."""

    def setUp(self):
        super().setUp()
        self.report = self.env["account.check.to_date.report.wizard"]
        self.tomorrow = fields.Date.add(self.today, days=1)

    def _handed(self, journal=None, to_date=None):
        # the report runs raw SQL, so pending ORM values must hit the database
        self.env.flush_all()
        return self.report._get_checks_handed((journal or self.bank_journal).id, to_date or self.tomorrow)

    def _on_hand(self, journal=None, to_date=None):
        self.env.flush_all()
        return self.report._get_checks_on_hand((journal or self.third_party_journal).id, to_date or self.tomorrow)

    def _debit(self, check, date):
        wizard = (
            self.env["account.check.action.wizard"]
            .with_context(active_model="l10n_latam.check", active_ids=check.ids)
            .create({"date": date})
        )
        wizard.action_confirm()

    def test_only_handed_checks_are_listed(self):
        """El reporte lista un renglon por cheque entregado, deja afuera los
        borradores y los anulados, y el QWeb los imprime."""
        handed = self._create_own_check_payment([20, 30, 70], numbers=["00020001", "00020002", "00020003"])
        handed.action_post()
        voided = self._create_own_check_payment([50], numbers=["00020401"])
        voided.action_post()
        voided.l10n_latam_new_check_ids.action_void()
        draft = self._create_own_check_payment([50], numbers=["00020301"])

        reported = self._handed()

        self.assertEqual(
            handed.l10n_latam_new_check_ids,
            reported & handed.l10n_latam_new_check_ids,
            "Every handed check must show up in the report",
        )
        self.assertNotIn(voided.l10n_latam_new_check_ids, reported)
        self.assertNotIn(draft.l10n_latam_new_check_ids, reported)

        wizard = self.report.create({"journal_id": self.bank_journal.id, "to_date": self.tomorrow})
        self.env.flush_all()
        report = self.env.ref("l10n_latam_check_ux.checks_to_date_report")
        html = report._render_qweb_html(report.report_name, wizard.ids)[0]
        self.assertIn(b"00020001", html)
        self.assertIn(b"00020002", html)
        self.assertNotIn(b"00020301", html, "A draft check must not be printed either")

    def test_the_report_date_decides_which_checks_are_still_handed(self):
        """Un cheque debitado antes de la fecha del reporte sale del listado;
        uno debitado despues seguia entregado a esa fecha, asi que queda."""
        payment = self._create_own_check_payment([20, 30, 70], numbers=["00020101", "00020102", "00020103"])
        payment.action_post()
        debited_now, debited_later, untouched = payment.l10n_latam_new_check_ids

        self._debit(debited_now, self.today)
        self._debit(debited_later, fields.Date.add(self.today, days=10))

        reported = self._handed()
        self.assertNotIn(debited_now, reported, "A debited check is no longer handed")
        self.assertEqual(
            debited_later + untouched,
            reported & payment.l10n_latam_new_check_ids,
            "A check debited after the report date was still handed at that date",
        )

    def test_third_party_checks_on_hand_until_deposited(self):
        payment = self._receive_third_party_checks([55, 45], numbers=["00020501", "00020502"])
        payment.action_post()
        checks = payment.l10n_latam_new_check_ids

        self.assertEqual(checks, self._on_hand() & checks, "Checks received and not yet moved are on hand")

        wizard = (
            self.env["l10n_latam.payment.mass.transfer"]
            .with_context(active_model="l10n_latam.check", active_ids=checks.ids)
            .create(
                {
                    "journal_id": self.third_party_journal.id,
                    "destination_journal_id": self.bank_journal.id,
                    "payment_date": self.today,
                }
            )
        )
        wizard._create_payments()

        self.assertFalse(self._on_hand() & checks, "Deposited checks left the third party journal")

    def test_draft_or_canceled_operation_keeps_the_check_on_hand(self):
        """Un endoso en borrador o cancelado no saca al cheque de la cartera."""
        payment = self._receive_third_party_checks([55, 45], numbers=["00020601", "00020602"])
        payment.action_post()
        draft_check, canceled_check = payment.l10n_latam_new_check_ids

        self._deliver_third_party_checks(draft_check)
        canceled = self._deliver_third_party_checks(canceled_check)
        canceled.action_post()
        canceled.action_draft()
        canceled.action_cancel()

        self.assertEqual(draft_check + canceled_check, self._on_hand() & payment.l10n_latam_new_check_ids)


@tagged("post_install", "-at_install")
class TestOutstandingAccountConsumers(LatamCheckCommon):
    """Other places that walk ``outstanding_line_id``."""

    def test_toggling_reconcile_on_the_account_recomputes_issue_state(self):
        """``account.account.write`` recomputes the issue_state of the checks
        whose outstanding line sits on that account."""
        payment = self._create_own_check_payment([20, 30], numbers=["00021001", "00021002"])
        payment.action_post()
        self.assertEqual(payment.l10n_latam_new_check_ids.mapped("issue_state"), ["handed", "handed"])

        self.deferred_check_account.write({"reconcile": False})
        self.assertEqual(
            payment.l10n_latam_new_check_ids.mapped("issue_state"),
            ["debited", "debited"],
            "Without reconciliation there is nothing left to debit",
        )

        self.deferred_check_account.write({"reconcile": True})
        self.assertEqual(payment.l10n_latam_new_check_ids.mapped("issue_state"), ["handed", "handed"])


@tagged("post_install", "-at_install")
class TestOwnChecksAction(LatamCheckCommon):
    """The "Own Checks" menu filters by ``outstanding_line_id``, which third party checks also carry."""

    def test_own_checks_action_excludes_third_party_checks(self):
        """Sin el filtro por defecto, el menu de cheques propios no muestra cheques de terceros."""
        own = self._create_own_check_payment([20], numbers=["00030001"])
        own.action_post()
        received = self._receive_third_party_checks([40], numbers=["00030101"])
        received.action_post()
        third_party = received.l10n_latam_new_check_ids
        self.assertTrue(third_party.outstanding_line_id, "Third party checks keep their outstanding line")

        action = self.env["ir.actions.act_window"]._for_xml_id("l10n_latam_check.action_own_check")
        listed = self.env["l10n_latam.check"].search(safe_eval(action["domain"]))

        self.assertIn(own.l10n_latam_new_check_ids, listed)
        self.assertNotIn(third_party, listed)
