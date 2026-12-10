from odoo import api, fields, models


class AccountJournal(models.Model):
    _inherit = "account.journal"

    check_add_debit_button = fields.Boolean(
        string="Agregar botón de débito",
        store=True,
        readonly=False,
        help=(
            "Si marca esta opción podrá debitar los cheques con un botón desde los mismos. "
            "Para realizar el asiento de débito se buscará un método de pago saliente del tipo "
            "Manual con nombre Manual, si no se encuentra uno se utilizará el primero que sea "
            "del tipo Manual (sin importar el nombre). Se utilizará luego la cuenta configurada "
            "en dicho método de ese método de pago."
        ),
    )
    l10n_latam_rejected_checks = fields.Boolean(
        string="Rejected Checks Journal",
        help="Third party checks sitting in this journal are shown as rejected, and the journal is proposed "
        "when rejecting checks. The system cannot tell which journal holds the rejected checks, so it is "
        "flagged here.",
    )

    @api.model_create_multi
    def create(self, vals_list):
        journals = super().create(vals_list)
        # Without statements there is no bank line to reconcile the check debit against.
        # 'no_statement' is added by saas_client_account; without it this never matches.
        journals.filtered(lambda j: j.type in ("bank", "credit") and j.bank_statements_source == "no_statement").write(
            {"check_add_debit_button": True}
        )
        return journals

    @api.model
    def _l10n_latam_check_mark_rejected_journals(self):
        """Flag the rejected third party checks journal that the chart of accounts of l10n_latam_check creates.

        It is found by its xmlid, not by name: the user can rename it.
        """
        data = self.env["ir.model.data"].search(
            [
                ("module", "=", "account"),
                ("model", "=", "account.journal"),
                ("name", "=like", r"%\_rejected\_third\_party\_check"),
            ]
        )
        self.browse(data.mapped("res_id")).exists().l10n_latam_rejected_checks = True

    @api.model
    def _l10n_latam_check_companies_without_rejected_journal(self, companies):
        """The companies that cannot reject checks: a check is rejected into a journal of its own company."""
        return (
            companies
            - self.search([("l10n_latam_rejected_checks", "=", True), ("company_id", "in", companies.ids)]).company_id
        )

    def _get_check_transfer_destination_lines(self):
        """Inbound lines that can receive the checks of a transfer on this journal.

        A transfer never brings new checks, so that line is never offered. On a third party checks
        journal the checks stay in portfolio, and only the third party checks line keeps them there.
        """
        self.ensure_one()
        lines = self._get_available_payment_method_lines("inbound").filtered(
            lambda x: x.code != "new_third_party_checks"
        )
        return lines.filtered(lambda x: x.code == "in_third_party_checks") or lines
