# © 2026 ADHOC SA
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
{
    "name": "Account Payment Pro HTL",
    "summary": "Keep the amount loaded by the user when the selected debt or the withholdings change",
    "version": "20.0.1.0.0",
    "category": "Payment",
    "website": "www.adhoc.com.ar",
    "author": "ADHOC SA",
    "license": "AGPL-3",
    "depends": [
        "account_payment_pro",
        "account_payment_pro_withholding",
        "l10n_ar_tax",
    ],
    "data": [
        "views/account_payment_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "account_payment_pro_htl/static/src/views/payment_form_view.js",
        ],
    },
    "installable": True,
    "auto_install": False,
    "application": False,
}
