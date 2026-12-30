##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################
from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    product_surcharge_id = fields.Many2one("product.product", "Product for use in financial surcharge")

    def _get_product_surcharge(self):
        """Surcharge product of the closest company in the hierarchy that has it set, so branches use the one of
        their parent company unless they set their own."""
        self.ensure_one()
        # sudo: a user of the branch may not have access to the parent company
        companies = reversed(self.sudo().parent_ids)
        product = next((company.product_surcharge_id for company in companies if company.product_surcharge_id), False)
        return product.sudo(self.env.su) if product else self.env["product.product"]
