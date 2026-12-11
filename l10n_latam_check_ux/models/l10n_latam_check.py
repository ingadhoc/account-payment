from odoo import _, api, fields, models


class l10nLatamAccountPaymentCheck(models.Model):
    _inherit = "l10n_latam.check"

    _unique = models.UniqueIndex("(name, payment_method_line_id) WHERE issue_state IS NOT NULL")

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

    def button_open_check_operations(self):
        action = super(l10nLatamAccountPaymentCheck, self.sudo()).button_open_check_operations()
        self.ensure_one()
        # Filtering comes first: a draft has no operation date yet, and sorting it against the
        # confirmed ones compares None with a datetime.
        # A check can travel between companies of the same hierarchy (branches), so we keep every
        # operation of the tree instead of only the ones of the company the check currently is in.
        operations = (
            (self.operation_ids + self.payment_id)
            .filtered(
                lambda x: x.state not in ["draft", "canceled"] and x.company_id.root_id == self.company_id.root_id
            )
            .sorted(lambda r: r.l10n_latam_move_check_ids_operation_date, reverse=True)
        )
        action = {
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
        return action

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
        "current_journal_id",
        "original_journal_id",
    )
    def _compute_can_reject(self):
        for rec in self:
            if rec.payment_method_code != "new_third_party_checks" or rec.payment_id.state in ("draft", "cancel"):
                rec.can_reject = False
                continue

            # Already returned to customer (rejection already processed).
            # We include both return_third_party_checks and out_third_party_checks because
            # some journals might not have the specific "return" method configured.
            if any(
                op.state == "posted"
                and op.payment_type == "outbound"
                and op.partner_type == "customer"
                and op.payment_method_code in ("return_third_party_checks", "out_third_party_checks")
                for op in rec.operation_ids
            ):
                rec.can_reject = False
                continue

            last_op = rec._get_last_operation()
            if not last_op:
                rec.can_reject = False
                continue

            # Case A: endorsed to a vendor (last outbound op with out_third_party_checks)
            endorsed = last_op.payment_method_code == "out_third_party_checks"
            # Case B: deposited/transferred to another journal (check is in a different journal than original)
            deposited = rec.current_journal_id != rec.original_journal_id

            rec.can_reject = endorsed or deposited
