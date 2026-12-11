def post_init_hook(env):
    # on a new database l10n_ar loads the chart of accounts before this module is installed
    env["account.journal"]._l10n_latam_check_mark_rejected_journals()
