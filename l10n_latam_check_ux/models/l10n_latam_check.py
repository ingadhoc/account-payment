from collections import defaultdict
from datetime import timedelta

from markupsafe import Markup
from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import split_every

THIRD_PARTY_CHECK_STATES = [
    ("on_hand", "In Portfolio"),
    ("deposited", "Deposited"),
    ("endorsed", "Endorsed"),
    ("rejected", "Rejected"),
    ("returned", "Returned"),
]
OWN_CHECK_STATES = [
    ("handed", "Issued"),
    ("debited", "Debited"),
    ("voided", "Voided"),
]

# Which check states each list action accepts (the matrix of task 80427). An action is offered for a
# selection only when it applies to every selected check. The list views hide each action when the
# state filters of the search leave none of its states: keep their invisible in line with this.
CHECK_ACTION_STATES = {
    "deposit": ("on_hand",),
    # a rejected check can be moved to another journal that is not a bank, e.g. back to portfolio (task 80801)
    "transfer": ("on_hand", "rejected"),
    "endorse": ("on_hand",),
    # returning a check in portfolio is an option of rejecting it (task 78297)
    "return": ("rejected",),
    "reject": ("on_hand", "deposited", "endorsed"),
    "debit": ("handed",),
    "void": ("handed",),
}

# Days after which a check is flagged by the follow-up observations (task 80898), fixed by decision of the task
OBSERVATION_EXPIRED_ON_HAND_DAYS = 90
OBSERVATION_REJECTED_UNRESOLVED_DAYS = 90
OBSERVATION_DEPOSIT_NOT_CREDITED_DAYS = 30
# Checks reviewed by the scheduled action between two commits
OBSERVATION_BATCH_SIZE = 500


class l10nLatamAccountPaymentCheck(models.Model):
    _inherit = "l10n_latam.check"

    _unique = models.UniqueIndex("(name, payment_method_line_id) WHERE issue_state IS NOT NULL")

    # same name as the check state ("Issued"), so the card, the column and the filter agree
    issue_state = fields.Selection(selection_add=[("handed", "Issued")])
    name = fields.Char(tracking=True)
    issuer_vat = fields.Char(tracking=True)
    payment_date = fields.Date(tracking=True)
    bank_account_id = fields.Many2one(tracking=True)
    # Odoo 20 replaced the bank of the check with a bank account of the partner, which an endorsed
    # check usually does not have: the issuer bank is chosen from the catalog again, as in 19.0
    bank_id = fields.Many2one(
        "res.bank", compute="_compute_bank_id", store=True, readonly=False, tracking=True, index="btree_not_null"
    )

    check_add_debit_button = fields.Boolean(related="original_journal_id.check_add_debit_button", readonly=True)
    can_reject = fields.Boolean(
        compute="_compute_can_reject",
    )
    date = fields.Date(related="payment_id.date")
    memo = fields.Char(related="payment_id.memo")
    # related=False: otherwise the core related field wins and _compute_company_id never triggers
    company_id = fields.Many2one(
        related=False, compute="_compute_company_id", store=True, compute_sudo=True, comodel_name="res.company"
    )
    payment_state = fields.Selection(
        related="payment_id.state",
        readonly=True,
    )
    operation_ids = fields.Many2many(check_company=False)
    outstanding_line_id = fields.Many2one(check_company=False)
    user_can_write = fields.Boolean(
        compute="_compute_user_can_write",
    )
    has_later_operation = fields.Boolean(
        compute="_compute_has_later_operation",
        help="The check was moved by a confirmed operation after the payment that created it.",
    )
    observation_type_ids = fields.Many2many(
        comodel_name="l10n_latam.check.observation.type",
        string="Observations",
        readonly=True,
        copy=False,
        help="Situations to review on the check, found by the daily review or by Review Observations.",
    )
    has_observations = fields.Boolean(
        compute="_compute_has_observations",
        store=True,
        index=True,
    )
    observations_message = fields.Html(
        compute="_compute_observations_message",
        sanitize=False,
    )
    check_state = fields.Selection(
        selection=THIRD_PARTY_CHECK_STATES + OWN_CHECK_STATES,
        compute="_compute_check_state",
        store=True,
        index=True,
        help="Where the check stands. Third party checks: in portfolio, deposited, endorsed, rejected or returned. "
        "Own checks: issued, debited or voided.",
    )

    @api.depends(
        "payment_method_line_id.code",
        "issue_state",
        "current_journal_id.type",
        "current_journal_id.l10n_latam_rejected_checks",
        "payment_id.state",
        "operation_ids.state",
        "operation_ids.payment_type",
        "operation_ids.partner_type",
        "operation_ids.l10n_latam_move_check_ids_operation_date",
    )
    def _compute_check_state(self):
        for rec in self:
            rec.check_state = rec._get_check_state()

    def _get_check_state(self):
        self.ensure_one()
        code = self.payment_method_line_id.code
        if code == "own_checks":
            return self.issue_state
        if code != "new_third_party_checks":
            return False
        last_operation = self._get_last_operation()
        if not last_operation:
            return False
        if last_operation.payment_type == "outbound":
            # an internal transfer is always followed by its inbound pair, so it is never the last operation
            if last_operation.is_internal_transfer:
                return False
            # same criteria as _compute_can_reject: some journals have no specific "return" method
            if last_operation.partner_type == "customer":
                return "returned"
            return "endorsed"
        journal = self.current_journal_id
        # the rejected checks journal can be of type cash, so it goes before "in portfolio"
        if journal.l10n_latam_rejected_checks:
            return "rejected"
        if journal.type == "bank":
            return "deposited"
        if journal.type == "cash":
            return "on_hand"
        return False

    # ------------------------------------------------------------------
    # observations (task 80898)
    # ------------------------------------------------------------------
    def _get_observation_rules(self):
        """Code of each observation type and the method that returns, among the given checks, the ones it flags.

        Integrity rules look at every check whose original payment is posted, also the ones that already left (returned,
        endorsed); follow-up rules only at the checks in the state they name.
        """
        return {
            "wrong_account": self._get_observation_wrong_account,
            "operation_without_date": self._get_observation_operation_without_date,
            "current_journal_mismatch": self._get_observation_current_journal_mismatch,
            "duplicated_number": self._get_observation_duplicated_number,
            "expired_on_hand": self._get_observation_expired_on_hand,
            "rejected_unresolved": self._get_observation_rejected_unresolved,
            "deposit_not_credited": self._get_observation_deposit_not_credited,
        }

    def _get_observation_line(self):
        """The line of the check in the journal entry of its last operation, when it is posted.

        The link from a line to its checks is the inverse of ``outstanding_line_id``: each operation takes it over, so
        only the line of the last operation is still known. A draft operation also takes it over, so the line has to be
        the one of the last posted operation.
        """
        self.ensure_one()
        line = self.outstanding_line_id
        last_operation = self._get_last_operation()
        if line.move_id.state != "posted" or not line.payment_id or line.payment_id != last_operation:
            return self.env["account.move.line"]
        return line

    def _get_observation_wrong_account(self):
        def is_wrong(check):
            line = check._get_observation_line()
            if not line:
                return False
            payment = line.payment_id
            return line.account_id != (payment.outstanding_account_id or payment.journal_id.default_account_id)

        return self.filtered(is_wrong)

    def _get_observation_operation_without_date(self):
        return self.filtered(
            lambda check: any(
                operation.state not in ("draft", "canceled") and not operation.l10n_latam_move_check_ids_operation_date
                for operation in check.payment_id + check.operation_ids
            )
        )

    def _get_observation_current_journal_mismatch(self):
        """Same rule as the core ``_compute_current_journal``, against the stored journal."""

        def expected_journal(check):
            last_operation = check._get_last_operation()
            return (
                last_operation.journal_id if last_operation.payment_type == "inbound" else self.env["account.journal"]
            )

        return self.filtered(
            lambda check: check.payment_method_line_id.code == "new_third_party_checks"
            and check.current_journal_id != expected_journal(check)
        )

    def _get_observation_duplicated_number(self):
        """The duplicates the core warns about when posting a receipt (``l10n_latam_check_warning_msg``), for the checks
        that got in without that control, e.g. imported: same company, issuer, number and bank account."""
        candidates = self.filtered(
            lambda check: check.payment_method_line_id.code == "new_third_party_checks"
            and check.name
            and check.issuer_vat
        )
        if not candidates:
            return candidates
        groups = self.env["l10n_latam.check"]._read_group(
            [
                ("payment_method_line_id.code", "=", "new_third_party_checks"),
                ("payment_id.state", "not in", ("draft", "canceled")),
                ("payment_id.company_id", "in", candidates.payment_id.company_id.ids),
                ("name", "in", list(set(candidates.mapped("name")))),
                ("issuer_vat", "in", list(set(candidates.mapped("issuer_vat")))),
            ],
            ["payment_id.company_id", "issuer_vat", "name", "bank_account_id"],
            having=[("__count", ">", 1)],
        )
        duplicated = {(company.id, vat, name, bank_account.id) for company, vat, name, bank_account in groups}
        return candidates.filtered(
            lambda check: (check.payment_id.company_id.id, check.issuer_vat, check.name, check.bank_account_id.id)
            in duplicated
        )

    def _get_observation_expired_on_hand(self):
        limit = fields.Date.context_today(self) - timedelta(days=OBSERVATION_EXPIRED_ON_HAND_DAYS)
        return self.filtered(
            lambda check: check.check_state == "on_hand" and check.payment_date and check.payment_date < limit
        )

    def _get_observation_rejected_unresolved(self):
        """Rejected since the operation that took the check to the rejected checks journal: the last one."""
        limit = fields.Date.context_today(self) - timedelta(days=OBSERVATION_REJECTED_UNRESOLVED_DAYS)
        return self.filtered(lambda check: check.check_state == "rejected" and check._get_last_operation().date < limit)

    def _get_observation_deposit_not_credited(self):
        """The bank reconciles the deposit against an outstanding account: the line of the check stays there, open,
        until the deposit is matched with the bank statement. Banks that use the liquidity account itself as
        outstanding account are left out."""
        limit = fields.Date.context_today(self) - timedelta(days=OBSERVATION_DEPOSIT_NOT_CREDITED_DAYS)

        def not_credited(check):
            if check.check_state != "deposited":
                return False
            line = check._get_observation_line()
            return (
                line
                and line.account_id.reconcile
                and line.account_id != check.current_journal_id.default_account_id
                and not line.reconciled
                and line.payment_id.date < limit
            )

        return self.filtered(not_credited)

    def _update_check_observations(self):
        """Evaluate the observation rules and write them only on the checks where they change.

        It is not a compute: some rules depend on today and others go through the entries of every operation. The
        scheduled action runs it every day, and "Review Observations" on the selected checks.
        """
        types = self.env["l10n_latam.check.observation.type"].sudo().search([])
        type_by_code = {observation_type.code: observation_type for observation_type in types}
        reviewed = self.filtered(lambda check: check.payment_id.state not in ("draft", "canceled"))
        found = defaultdict(lambda: types.browse())
        for code, rule in reviewed._get_observation_rules().items():
            observation_type = type_by_code.get(code)
            if not observation_type:
                continue
            for check in rule():
                found[check] |= observation_type
        # checks whose original payment is not posted anymore lose their observations
        to_write = defaultdict(lambda: self.browse())
        for check in self:
            new_types = found[check]
            if check.observation_type_ids != new_types:
                to_write[new_types] |= check
        for new_types, checks in to_write.items():
            checks.write({"observation_type_ids": [Command.set(new_types.ids)]})

    @api.model
    def _cron_update_check_observations(self):
        """Review the observations of every check with its original payment posted, of every company, in batches.

        A run that is cut by the time limit goes on from the last check reviewed, kept in a system parameter.
        """
        params = self.env["ir.config_parameter"].sudo()
        cursor_key = "l10n_latam_check_ux.observations_last_check_id"
        last_id = params.get_int(cursor_key)
        checks = (
            self.sudo()
            .with_context(active_test=False)
            .search(
                [
                    ("id", ">", last_id),
                    "|",
                    ("payment_id.state", "not in", ("draft", "canceled")),
                    ("has_observations", "=", True),
                ],
                order="id",
            )
        )
        cron = self.env["ir.cron"]
        cron._commit_progress(remaining=len(checks))
        for batch_ids in split_every(OBSERVATION_BATCH_SIZE, checks.ids):
            self.sudo().browse(batch_ids)._update_check_observations()
            params.set_int(cursor_key, batch_ids[-1])
            if not cron._commit_progress(len(batch_ids)):
                return
        params.set_int(cursor_key, 0)

    def action_update_check_observations(self):
        """Review Observations, on the list: see the result after fixing something, without waiting for the
        scheduled action."""
        self._update_check_observations()
        return True

    @api.depends("observation_type_ids")
    def _compute_has_observations(self):
        for rec in self:
            rec.has_observations = bool(rec.observation_type_ids)

    @api.depends("observation_type_ids")
    def _compute_observations_message(self):
        for rec in self:
            if not rec.observation_type_ids:
                rec.observations_message = False
                continue
            items = Markup("").join(
                Markup("<li><strong>%s</strong>: %s %s</li>")
                % (observation.name, observation.description or "", observation.suggested_action or "")
                for observation in rec.observation_type_ids
            )
            message = Markup("<ul class='mb-0'>%s</ul>") % items
            if any(rec.observation_type_ids.mapped("suggest_ticket")):
                message += Markup("<p class='mb-0'>%s</p>") % _(
                    "If you do not know how to solve it, create a support ticket."
                )
            rec.observations_message = message

    def _compute_user_can_write(self):
        for rec in self:
            rec.user_can_write = rec.env.user.has_group("account.group_account_user")

    # Both computes below resolve the last operation of the chain, and that order comes from the
    # operation date. The core depends only on the states, so fixing the date of an operation --a
    # migration script, an import, a manual correction-- reordered the chain but left these stored
    # fields with the old value, and the check kept showing in the portfolio after it was handed
    # over. Adding a depends does not recompute the existing records, so installing this does not
    # move checks that are fine today.
    @api.depends(
        "operation_ids.state",
        "payment_id.state",
    )
    def _compute_company_id(self):
        for rec in self:
            last_operation = rec._get_last_operation() or rec.payment_id
            rec.company_id = last_operation.company_id

    @api.depends(
        "operation_ids.state",
        "payment_id.state",
        "operation_ids.l10n_latam_move_check_ids_operation_date",
        "payment_id.l10n_latam_move_check_ids_operation_date",
    )
    def _compute_current_journal(self):
        super()._compute_current_journal()

    @api.depends(
        "payment_id",
        "operation_ids.state",
        "operation_ids.l10n_latam_move_check_ids_operation_date",
    )
    def _compute_has_later_operation(self):
        for check in self:
            last_operation = check._get_last_operation()
            check.has_later_operation = bool(last_operation) and last_operation != check.payment_id

    def button_open_check_operations(self):
        super(l10nLatamAccountPaymentCheck, self.sudo()).button_open_check_operations()
        return self.action_view_check_operations()

    def action_view_check_operations(self):
        """The operations of the selected checks in one list, newest first (task 80427)."""
        operations = self.env["account.payment"]
        for check in self:
            # Filtering comes first: a draft has no operation date yet, and sorting it against the
            # confirmed ones compares None with a datetime.
            # A check can travel between companies of the same hierarchy (branches), so we keep every
            # operation of the tree instead of only the ones of the company the check currently is in.
            operations |= (check.operation_ids + check.payment_id).filtered(
                lambda x, check=check: x.state not in ["draft", "canceled"]
                and x.company_id.root_id == check.company_id.root_id
            )
        operations = operations.sorted(lambda r: r.l10n_latam_move_check_ids_operation_date, reverse=True)
        return {
            "name": _("Check Operations"),
            "type": "ir.actions.act_window",
            "res_model": "account.payment",
            "views": [
                (self.env.ref("l10n_latam_check.view_account_third_party_check_operations_tree").id, "list"),
                (False, "form"),
            ],
            "context": {"create": False},
            "domain": [("id", "in", operations.ids)],
        }

    @api.ondelete(at_uninstall=False)
    def _unlink_if_payment_is_draft(self):
        # The edit checks wizard removes a free check from a confirmed payment.
        if self.env.context.get("l10n_latam_check_edit_remove"):
            return
        super()._unlink_if_payment_is_draft()

    def _get_operations(self):
        self.ensure_one()
        # El desempate por id es necesario: sin el, dos operaciones con la misma fecha quedan en el
        # orden en que las devolvio el recordset, que no es estable ni significativo.
        return (
            (self.payment_id + self.operation_ids)
            .filtered(lambda x: x.state not in ["draft", "canceled"] and x.l10n_latam_move_check_ids_operation_date)
            .sorted(key=lambda payment: (payment.l10n_latam_move_check_ids_operation_date, payment._origin.id))
        )

    @api.depends("payment_method_line_id.code", "payment_id.partner_id")
    def _compute_bank_id(self):
        # Only a change of method or partner proposes the bank again, so the one chosen by hand is kept
        payment_method_change = self._origin.payment_method_line_id != self.payment_method_line_id
        partner_id_change = self._origin.payment_id.partner_id != self.payment_id.partner_id
        if not (payment_method_change or partner_id_change):
            return
        new_third_party_checks = self.filtered(lambda x: x.payment_method_line_id.code == "new_third_party_checks")
        for rec in new_third_party_checks:
            rec.bank_id = rec.partner_id.bank_ids[:1].bank_id
        (self - new_third_party_checks).bank_id = False

    @api.depends("payment_method_line_id.code", "payment_id.partner_id", "bank_id")
    def _compute_bank_account_id(self):
        payment_method_change = self._origin.payment_method_line_id != self.payment_method_line_id
        partner_id_change = self._origin.payment_id.partner_id != self.payment_id.partner_id
        if payment_method_change or partner_id_change:
            super()._compute_bank_account_id()
        for rec in self.filtered(lambda x: x.bank_id and x.payment_method_line_id.code == "new_third_party_checks"):
            rec.bank_account_id = rec.partner_id.bank_ids.filtered(lambda a: a.bank_id == rec.bank_id)[:1]

    @api.depends("payment_method_line_id.code", "payment_id.partner_id")
    def _compute_issuer_vat(self):
        payment_method_change = self._origin.payment_method_line_id != self.payment_method_line_id
        partner_id_change = self._origin.payment_id.partner_id != self.payment_id.partner_id
        if payment_method_change or partner_id_change:
            super()._compute_issuer_vat()

    @api.depends("outstanding_line_id.amount_residual")
    def _compute_issue_state(self):
        """Solo los cheques propios tienen estado de emisión (tarea 70884).

        Con una línea de liquidez por cheque los de terceros también tienen ``outstanding_line_id``,
        así que un core anterior a odoo/odoo@d85e16a les daría un estado y entrarían al índice único
        de arriba, donde el mismo número de dos libradores distintos es válido. Desde d85e16a base
        filtra igual; esto queda para las imágenes con un core anterior.

        El ``@api.depends`` no se puede sacar: el ORM lee las dependencias del método más derivado
        del MRO. Efecto colateral pinneado por los tests ``_today``: un cheque propio en borrador
        queda 'debited', porque su línea todavía no tiene residual.
        """
        super()._compute_issue_state()
        self.filtered(lambda r: r.payment_method_code != "own_checks").issue_state = False

        # si la cuenta no es conciliable no queda nada por debitar
        for rec in self.filtered(lambda r: r.payment_method_code == "own_checks"):
            account = rec.outstanding_line_id.account_id
            if account and not account.reconcile:
                rec.issue_state = "debited"

    @api.depends(
        "payment_method_line_id",
        "payment_id.state",
        "operation_ids.state",
        "operation_ids.payment_method_line_id",
        "operation_ids.partner_type",
        "current_journal_id",
        "original_journal_id",
        "check_state",
    )
    def _compute_can_reject(self):
        for rec in self:
            if rec.payment_method_code != "new_third_party_checks" or rec.payment_id.state in ("draft", "canceled"):
                rec.can_reject = False
                continue

            last_op = rec._get_last_operation()
            if not last_op:
                rec.can_reject = False
                continue

<<<<<<< 7d838c105511a09541143221c2c34557159f9c67
            # Case A: endorsed to a vendor (last outbound op with out_third_party_checks)
            endorsed = last_op.payment_method_code == "out_third_party_checks"
            # Case B: deposited/transferred to another journal (check is in a different journal than original)
            deposited = rec.current_journal_id != rec.original_journal_id
            # Case C: still in portfolio, it goes straight to the rejected checks journal (task 78297)
            on_hand = rec.check_state == "on_hand"
||||||| 5ccce7c66631276c2339a9f73bcecda8f8fe0550
            # Case A: endorsed to a vendor (last outbound op with out_third_party_checks)
            endorsed = last_op.payment_method_code == "out_third_party_checks"
            # Case B: deposited/transferred to another journal (check is in a different journal than original)
            deposited = rec.current_journal_id != rec.original_journal_id
=======
            if last_op.payment_type == "outbound":
                # Case A: endorsed to a vendor. An outbound to a customer means the check was
                # already returned (with the "return" or the "out" method, whichever the journal has).
                # An internal transfer is always followed by its inbound pair, so it is never the last one.
                rec.can_reject = last_op.partner_type == "supplier" and not last_op.is_internal_transfer
                continue
>>>>>>> 89e34268a7ffa156f5a5cd4eaaa9ce9db74e472e

<<<<<<< 7d838c105511a09541143221c2c34557159f9c67
            rec.can_reject = endorsed or deposited or on_hand

    # ------------------------------------------------------------------
    # List actions: each one is offered only for the states of the matrix
    # ------------------------------------------------------------------
    def _get_check_action_label(self, action):
        return {
            "deposit": _("Deposit"),
            "transfer": _("Transfer"),
            "endorse": _("Endorse"),
            "return": _("Return to Customer"),
            "reject": _("Reject"),
            "debit": _("Debit"),
            "void": _("Void"),
        }[action]

    def _get_check_action_errors(self, action):
        """Return the reasons why ``action`` does not apply to these checks, one line per problem.

        An empty list means the action can run on the whole selection.
        """
        if not self:
            return [_("Select at least one check.")]
        state_labels = dict(self._fields["check_state"]._description_selection(self.env))
        allowed_states = CHECK_ACTION_STATES[action]
        errors = []
        for check in self:
            if check.check_state not in allowed_states:
                errors.append(
                    _(
                        "%(check)s is %(state)s; it must be %(allowed)s.",
                        check=check.display_name,
                        state=state_labels.get(check.check_state, _("without state")),
                        allowed=_(" or ").join(state_labels[state] for state in allowed_states),
                    )
                )
            elif action == "reject" and not check.can_reject:
                errors.append(_("%(check)s cannot be rejected.", check=check.display_name))
            elif action == "debit" and not check.check_add_debit_button:
                errors.append(
                    _(
                        "%(check)s: the journal %(journal)s does not allow debiting checks with a button.",
                        check=check.display_name,
                        journal=check.original_journal_id.display_name,
                    )
                )
        if errors:
            return errors
        if action in ("deposit", "transfer", "endorse", "return") and len(self.current_journal_id) > 1:
            errors.append(
                _(
                    "The checks are on different journals (%(journals)s); they are moved one journal at a time.",
                    journals=", ".join(self.current_journal_id.mapped("display_name")),
                )
            )
        if action == "return" and len(self.partner_id) > 1:
            errors.append(_("The checks belong to different customers; they are returned one customer at a time."))
        if action == "reject" and len(self.company_id) > 1:
            errors.append(_("All selected checks must belong to the same company."))
        if action == "void" and len(self) > 1:
            errors.append(_("Checks are voided one at a time."))
        return errors

    def _check_action_allowed(self, action):
        errors = self._get_check_action_errors(action)
        if errors:
            raise UserError(
                _(
                    "%(action)s cannot be applied to the selected checks:\n%(errors)s",
                    action=self._get_check_action_label(action),
                    errors="\n".join("- %s" % error for error in errors),
                )
            )

    def _get_check_wizard_action(self, xml_id, name=None, **context):
        action = self.env["ir.actions.act_window"]._for_xml_id(xml_id)
        action["context"] = {
            "active_model": self._name,
            "active_ids": self.ids,
            "active_id": self[:1].id,
            **context,
        }
        if name:
            action["name"] = name
        return action

    def action_check_deposit(self):
        self._check_action_allowed("deposit")
        return self._get_check_wizard_action(
            "l10n_latam_check.action_view_l10n_latam_payment_mass_transfer",
            name=_("Deposit Checks"),
            default_transfer_mode="deposit",
        )

    def action_check_transfer(self):
        self._check_action_allowed("transfer")
        return self._get_check_wizard_action(
            "l10n_latam_check.action_view_l10n_latam_payment_mass_transfer",
            name=_("Transfer Checks"),
            default_transfer_mode="transfer",
        )

    def action_check_reject(self):
        self._check_action_allowed("reject")
        return self._get_check_wizard_action("l10n_latam_check_ux.action_reject_check_wizard")

    def action_check_debit(self):
        self._check_action_allowed("debit")
        return self._get_check_wizard_action("l10n_latam_check_ux.action_debit_check_wizard", name=_("Debit Checks"))

    def action_check_void(self):
        self._check_action_allowed("void")
        self.action_void()
        return True

    def action_check_endorse(self):
        """Open a draft vendor payment with the checks already loaded.

        It is not posted from here: debts, withholdings and other payment methods are completed on the payment
        form, as when the payment is created by hand.
        """
        self._check_action_allowed("endorse")
        journal = self.current_journal_id
        method_line = journal._get_available_payment_method_lines("outbound").filtered(
            lambda x: x.code == "out_third_party_checks"
        )[:1]
        if not method_line:
            raise UserError(
                _(
                    "The journal %(journal)s has no outbound payment method of type 'Existing Third Party Checks'.",
                    journal=journal.display_name,
                )
            )
        return {
            "name": _("Endorse Checks"),
            "type": "ir.actions.act_window",
            "res_model": "account.payment",
            "views": [(False, "form")],
            "target": "current",
            # No default_company_id: the payment takes the company from the journal, and account_payment_pro makes
            # the partner read only when that key is in the context
            "context": {
                "default_payment_type": "outbound",
                "default_partner_type": "supplier",
                "default_journal_id": journal.id,
                "default_payment_method_line_id": method_line.id,
                "default_l10n_latam_move_check_ids": [fields.Command.set(self.ids)],
                # The flag makes the vendor required on the payment form: without a partner, l10n_latam_check posts
                # the payment as an internal transfer instead of an endorsement
                "l10n_latam_check_endorse": True,
            },
        }

    def action_check_return(self):
        """Open the wizard that returns the checks to the customer, asking where the debt stays as when rejecting."""
        self._check_action_allowed("return")
        # fail before the wizard opens, not when it is confirmed
        self.env["account.check.return.wizard"]._get_return_method_line(self.current_journal_id)
        return self._get_check_wizard_action("l10n_latam_check_ux.action_return_check_wizard")

    def _l10n_latam_check_company_amount(self, date=None):
        """Amount of the checks in the currency of their company, at the date of the operation."""
        date = date or fields.Date.context_today(self)
        return sum(
            check.currency_id._convert(check.amount, check.company_id.currency_id, check.company_id, date)
            for check in self
        )

    # ------------------------------------------------------------------
    # Dashboard
    # ------------------------------------------------------------------
    @api.model
    def _get_dashboard_sections(self):
        return {
            "third_party": {
                "domain": [("payment_method_line_id.code", "=", "new_third_party_checks")],
                "states": [state for state, _label in THIRD_PARTY_CHECK_STATES],
                "due_state": "on_hand",
                "filters": {state: "check_state_%s" % state for state, _label in THIRD_PARTY_CHECK_STATES},
            },
            "own": {
                "domain": [("payment_method_line_id.code", "=", "own_checks")],
                "states": [state for state, _label in OWN_CHECK_STATES],
                "due_state": "handed",
                # the core filters of own checks, on issue_state, which check_state copies
                "filters": {"handed": "checks_handed", "debited": "checks_debited", "voided": "checks_voided"},
            },
        }

    @api.model
    def _get_dashboard_due_domain(self):
        today = fields.Date.context_today(self)
        return [("payment_date", ">=", today), ("payment_date", "<=", today + timedelta(days=7))]

    @api.model
    def get_check_dashboard_data(self, section_key, domain=None):
        """Cards of the KPIs shown on top of a checks list: count and amount per state, for the active companies.

        Amounts are grouped by currency: checks in different currencies are never added up. Each card carries the
        names of the search filters that show its checks.

        :param domain: the checks a dialog lists, e.g. the ones that can be added to a payment. The cards count only
            those, and only the cards with checks are returned.
        """
        section = self._get_dashboard_sections()[section_key]
        state_labels = dict(self._fields["check_state"]._description_selection(self.env))
        base_domain = [("company_id", "in", self.env.companies.ids)] + section["domain"] + (domain or [])
        filters = section["filters"]
        cards = {
            state: {
                "key": state,
                "label": state_labels[state],
                "count": 0,
                "amounts": [],
                "filters": [filters[state]],
            }
            for state in section["states"]
        }
        for state, currency, count, amount in self._read_group(
            base_domain + [("check_state", "in", section["states"])],
            ["check_state", "payment_id.currency_id"],
            ["__count", "amount:sum"],
        ):
            cards[state]["count"] += count
            cards[state]["amounts"].append({"currency_id": currency.id, "amount": amount})
        due = {
            "key": "due_week",
            "label": _("Due This Week"),
            "count": 0,
            "amounts": [],
            "filters": [filters[section["due_state"]], "due_week"],
        }
        for currency, count, amount in self._read_group(
            base_domain + [("check_state", "=", section["due_state"])] + self._get_dashboard_due_domain(),
            ["payment_id.currency_id"],
            ["__count", "amount:sum"],
        ):
            due["count"] += count
            due["amounts"].append({"currency_id": currency.id, "amount": amount})
        if "rejected" in cards:
            cards["rejected"].update(self._get_dashboard_rejected_warning())
        # A check with observations still counts in its state card (task 80898)
        observations = {
            "key": "observations",
            "label": _("With Observations"),
            "count": 0,
            "amounts": [],
            "filters": ["has_observations", "groupby_observation"],
        }
        for currency, count, amount in self._read_group(
            base_domain + [("has_observations", "=", True)],
            ["payment_id.currency_id"],
            ["__count", "amount:sum"],
        ):
            observations["count"] += count
            observations["amounts"].append({"currency_id": currency.id, "amount": amount})
        result = list(cards.values()) + [due, observations]
        if domain is not None:
            result = [card for card in result if card["count"]]
        return result

    @api.model
    def _get_dashboard_rejected_warning(self):
        """Warn on the rejected card when an active company has no rejected checks journal (task 80427).

        A check is rejected into a journal of its own company, so a company without one cannot reject checks.
        """
        missing = self.env["account.journal"]._l10n_latam_check_companies_without_rejected_journal(self.env.companies)
        if not missing:
            return {}
        if len(self.env.companies) == 1:
            warning = _("No rejected checks journal")
        else:
            warning = _("No rejected checks journal in %(companies)s", companies=", ".join(missing.mapped("name")))
        return {"warning": warning, "warning_company_ids": missing.ids}

    @api.model
    def action_open_rejected_checks_journals(self, company_ids):
        """The bank and cash journals of the given companies, to mark one as the rejected checks journal."""
        action = self.env["ir.actions.act_window"]._for_xml_id("account.action_account_journal_form")
        action["domain"] = [("type", "in", ("bank", "cash")), ("company_id", "in", company_ids)]
        return action
||||||| 5ccce7c66631276c2339a9f73bcecda8f8fe0550
            rec.can_reject = endorsed or deposited
=======
            # Case B: deposited/transferred to another journal (check is in a different journal than original)
            rec.can_reject = bool(rec.current_journal_id) and rec.current_journal_id != rec.original_journal_id
>>>>>>> 89e34268a7ffa156f5a5cd4eaaa9ce9db74e472e
