# © 2023 ADHOC SA
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
{
    "name": "Account Payment UX",
    "version": "19.0.1.1.0",
    "category": "Payment",
    "website": "www.adhoc.com.ar",
    "author": "ADHOC SA",
    "license": "AGPL-3",
    "application": False,
    "installable": True,
    "auto_install": True,
    "external_dependencies": {
        "python": [],
        "bin": [],
    },
    "depends": [
        "account_payment",
    ],
    "data": [],
    "assets": {
        "web.assets_frontend": [
            "account_payment_ux/static/src/interactions/payment_form.js",
        ],
    },
    "demo": [],
}
