##############################################################################
# For copyright and license notices, see __manifest__.py file in module root
# directory
##############################################################################
from odoo import api, fields, models


class ChecksToDateXlsx(models.AbstractModel):
    _name = "report.l10n_latam_check_ux.checks_to_date_xlsx"
    _inherit = "report.report_xlsx.abstract"
    _description = "Checks to Date Spreadsheet"

    def get_workbook_options(self):
        # partner names and check numbers are free text: they must never become formulas or links
        return {**super().get_workbook_options(), "strings_to_formulas": False, "strings_to_urls": False}

    def generate_xlsx_report(self, workbook, data, wizards):
        """Same checks, columns and totals as the PDF (``checks_to_date``), one sheet per kind of check."""
        wizard = wizards.ensure_one()
        journal_id = wizard.journal_id.id
        own_checks = wizard._get_checks_handed(journal_id, wizard.to_date)
        third_party_checks = wizard._get_checks_on_hand(journal_id, wizard.to_date)
        self._write_checks_sheet(
            workbook,
            self.env._("Own checks"),
            self.env._("Partner"),
            [(check, check.partner_id.name) for check in own_checks],
        )
        third_party_sheet = self._write_checks_sheet(
            workbook,
            self.env._("Third party checks"),
            self.env._("VAT"),
            [(check, check.issuer_vat) for check in third_party_checks],
        )
        if third_party_checks and not own_checks:
            # otherwise the file opens on the empty sheet and looks like it has no checks
            third_party_sheet.activate()

    @api.model
    def _write_checks_sheet(self, workbook, title, partner_title, rows):
        """:param rows: list of (check, value of the partner column)"""
        show_company = len(self.env["account.check.to_date.report.wizard"]._get_report_companies()) > 1
        headers = [
            self.env._("Number"),
            self.env._("Accounting date"),
            self.env._("Payment date"),
            partner_title,
            *([self.env._("Check company")] if show_company else []),
            self.env._("Amount"),
        ]
        amount_col = len(headers) - 1

        sheet = workbook.add_worksheet(title)
        bold = workbook.add_format({"bold": True})
        # built-in format 14: the short date of whoever opens the file
        date_format = workbook.add_format({"num_format": 14})
        sheet.set_column(0, 2, 16)
        sheet.set_column(3, amount_col - 1, 35)
        sheet.set_column(amount_col, amount_col, 20)
        sheet.write_row(0, 0, headers, workbook.add_format({"bold": True, "bottom": 1}))

        total = 0.0
        currency = self.env.company.currency_id
        row = 1
        for check, partner_value in rows:
            # as in the PDF: amounts are added up unconverted and the total takes the currency of the last check
            total += check.amount
            currency = check.currency_id
            sheet.write_string(row, 0, check.name or "")
            for col, date in ((1, check.payment_id.date), (2, check.payment_date)):
                if date:
                    sheet.write_datetime(row, col, fields.Datetime.to_datetime(date), date_format)
            sheet.write_string(row, 3, partner_value or "")
            if show_company:
                sheet.write_string(row, 4, check.company_id.name or "")
            amount_format = workbook.add_format({"num_format": self._get_amount_format(currency)})
            sheet.write_number(row, amount_col, check.amount, amount_format)
            row += 1
        sheet.write_string(row, 0, self.env._("Total"), bold)
        total_format = workbook.add_format({"num_format": self._get_amount_format(currency), "bold": True})
        sheet.write_number(row, amount_col, total, total_format)
        return sheet

    @api.model
    def _get_amount_format(self, currency):
        """Number format with the currency symbol inside the cell, so the amount stays a number."""
        number = "#,##0" + ("." + "0" * currency.decimal_places if currency.decimal_places else "")
        symbol = (currency.symbol or "").replace('"', "")
        return f'"{symbol} "{number}' if currency.position == "before" else f'{number}" {symbol}"'
