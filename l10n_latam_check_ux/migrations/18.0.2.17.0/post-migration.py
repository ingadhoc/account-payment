"""Recompute the current journal of deposited checks that were stored without one.

Limited to deposits whose two payments share the operation date: a mass recompute could move checks
that are fine today.
"""

import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    date_field = "l10n_latam_move_check_ids_operation_date"
    not_valid = ("draft", "canceled")

    env = api.Environment(cr, SUPERUSER_ID, {})
    candidates = env["l10n_latam.check"].search(
        [
            ("payment_method_line_id.code", "=", "new_third_party_checks"),
            ("payment_id.state", "not in", not_valid),
            ("current_journal_id", "=", False),
            ("operation_ids", "any", [("payment_type", "=", "inbound"), ("state", "not in", not_valid)]),
        ]
    )

    def is_tied_deposit(check):
        last = check._get_last_operation()
        paired = last.paired_internal_transfer_payment_id
        return (
            last.payment_type == "inbound"
            and paired in check.operation_ids
            and paired.state not in not_valid
            and paired[date_field] == last[date_field]
        )

    affected = candidates.filtered(is_tied_deposit)
    affected._compute_current_journal()
    affected._compute_company_id()

    fixed = affected.filtered("current_journal_id")
    _logger.info(
        "Deposited checks without current journal: %s fixed of %s candidate(s). Check ids: %s",
        len(fixed),
        len(candidates),
        fixed.ids,
    )
    pending = (candidates - fixed).filtered(lambda check: check._get_last_operation().payment_type == "inbound")
    if pending:
        _logger.warning("Checks still without current journal, review them by hand. Check ids: %s", pending.ids)
