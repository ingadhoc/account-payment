{
    "name": "Account Payment Personal Loan",
<<<<<<< 43579ccb189693b972e5c36c439fbae53f1e3193
    "version": "20.0.1.0.0",
||||||| 6126a6766c66019c56a58607ff3d996ab75dfaab
    "version": "19.0.1.2.0",
=======
    "version": "19.0.1.3.0",
>>>>>>> c7cefff63cd126353902b07290865541840a30fd
    "category": "Accounting",
    "sequence": 14,
    "summary": "",
    "author": "ADHOC SA",
    "website": "www.adhoc.com.ar",
    "license": "AGPL-3",
    "images": [],
    "depends": ["card_installment", "account_debit_note", "account_payment_financial_surcharge"],
    "demo": [
        "demo/account_card.xml",
    ],
    "data": [
        "security/ir.access.csv",
        "security/res.groups.xml",
        "views/report_promissory_note.xml",
        "views/account_card.xml",
        "views/res_company_setting.xml",
        "views/account_move_views.xml",
        "views/account_payment.xml",
        "views/account_move_line_views.xml",
        "wizards/account_loan_register.xml",
        "wizards/account_loan_debt_report.xml",
        "wizards/account_loan_extra_charges.xml",
    ],
    "installable": True,
    "auto_install": False,
    "application": False,
}
