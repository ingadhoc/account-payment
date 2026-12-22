# © 2023 ADHOC SA
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
{
    "name": "Account Payment Super Power",
<<<<<<< 00367ca0105e39a53d409538645250ef8cd91216
    "version": "20.0.1.0.0",
||||||| 9ad821e6d51feddf82478ea92d5418a8fbe4ba3c
    "version": "19.0.3.5.0",
=======
    "version": "19.0.3.6.0",
>>>>>>> 7dcf41a925c9c7416db0f1b9c263c12fea3cbf16
    "category": "Payment",
    "website": "www.adhoc.com.ar",
    "author": "ADHOC SA",
    "license": "AGPL-3",
    "installable": True,
    "external_dependencies": {
        "python": [],
        "bin": [],
    },
    "depends": [
        "account",
        # TODO mover esto a modulo puente
        "l10n_latam_invoice_document",
        "account_internal_transfer",
        "l10n_latam_check_ux",
        "account_ux",
    ],
    "data": [
        "security/payment_security.xml",
        "wizards/account_payment_invoice_wizard_view.xml",
        "wizards/mail_compose_message_view.xml",
        "data/ir_cron.xml",
        "views/account_payment_view.xml",
        "views/account_move.xml",
        "views/account_write_off_type_views.xml",
        "views/res_company_setting.xml",
        "views/report_payment_receipt_template.xml",
        "security/ir.access.csv",
    ],
    "demo": [],
    "post_init_hook": "_post_init_hooks",
}
