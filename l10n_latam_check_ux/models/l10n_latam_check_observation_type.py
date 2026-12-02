from odoo import fields, models


class L10nLatamCheckObservationType(models.Model):
    """Something to review on a check that the user reached by doing something valid (task 80898).

    One record per rule, loaded by data: the rules live in ``l10n_latam.check._get_observation_rules``.
    """

    _name = "l10n_latam.check.observation.type"
    _description = "Check Observation Type"
    _order = "sequence, id"

    code = fields.Char(required=True, readonly=True)
    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    description = fields.Text(translate=True, help="What the observation means.")
    suggested_action = fields.Text(translate=True, help="What the user has to do to solve it.")
    suggest_ticket = fields.Boolean(
        help="The user cannot fix the data: the warning on the check suggests creating a support ticket."
    )

    _code_unique = models.UniqueIndex("(code)")
