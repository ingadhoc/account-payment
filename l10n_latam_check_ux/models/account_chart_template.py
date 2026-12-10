from odoo import models
from odoo.addons.account.models.chart_template import template


class AccountChartTemplate(models.AbstractModel):
    _inherit = "account.chart.template"

    @template(model="account.journal")
    def _get_latam_check_account_journal(self, template_code):
        journals = super()._get_latam_check_account_journal(template_code)
        if journals and "rejected_third_party_check" in journals:
            journals["rejected_third_party_check"]["l10n_latam_rejected_checks"] = True
        return journals
