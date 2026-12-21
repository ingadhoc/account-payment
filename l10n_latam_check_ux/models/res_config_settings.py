from odoo import fields, models

from .res_partner import ADD_CHECK_CREDIT_PARAM, ADD_ENDORSED_CHECK_CREDIT_PARAM


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    l10n_latam_check_add_credit = fields.Boolean(
        string="Include Third Party Checks on Hand",
        config_parameter=ADD_CHECK_CREDIT_PARAM,
        help="Add the third party checks on hand to the partner's amount due when checking the credit limit. "
        "Applies to every company of the database.",
    )

    l10n_latam_check_add_endorsed_credit = fields.Boolean(
        string="Include Endorsed Third Party Checks",
        config_parameter=ADD_ENDORSED_CHECK_CREDIT_PARAM,
        help="Adds to the credit taken the third party checks handed over to vendors, up to 30 days "
        "after their payment date, the legal term to present them for collection. "
        "After that term they stop adding up.",
    )
