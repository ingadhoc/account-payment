.. |company| replace:: ADHOC SA

.. |company_logo| image:: https://raw.githubusercontent.com/ingadhoc/maintainer-tools/master/resources/adhoc-logo.png
   :alt: ADHOC SA
   :target: https://www.adhoc.com.ar

.. |icon| image:: https://raw.githubusercontent.com/ingadhoc/maintainer-tools/master/resources/adhoc-icon.png

.. image:: https://img.shields.io/badge/license-AGPL--3-blue.png
   :target: https://www.gnu.org/licenses/agpl
   :alt: License: AGPL-3

===============================
Account Payment Pro Withholding
===============================

Brings the withholding taxes of Odoo (``l10n_account_withholding_tax``) to the
payments of Account Payment Pro, which do not go through the "Register Payment"
wizard. It is installed on its own as soon as both modules are there.

Features
========

* A payment or a receipt proposes the withholdings of the debt it pays: the
  same lines (tax, base and amount) "Register Payment" proposes for the same
  invoices, taken from the withholding taxes set on their lines.
* The lines follow the selected debt: adding or removing an invoice updates
  them, and lines typed by hand are left alone (they carry no source tax).
* The withholding mode (pay, withhold and pay, withhold only) is deduced from
  the lines, so the user never picks it.
* The payment amount is the gross one (paid + withheld), and the user types and
  reads the net one, also in the currency of the debt.
* With a withholding, what the list and the company currency amounts show is
  the net amount, which is what goes through the bank.

Installation
============

To install this module, you need to:

#. Nothing: it is installed automatically with ``account_payment_pro`` and
   ``l10n_account_withholding_tax``.

Configuration
=============

To configure this module, you need to:

#. Set the withholding taxes on the invoice and bill lines, as the withholding
   module of Odoo asks for.

Usage
=====

To use this module, you need to:

#. Create a payment with Payment Pro and pick the debt to pay. The withholding
   tab shows the withholdings of those invoices, and the amount is the net one.

Known issues / Roadmap
======================

* In Argentina the withholdings of a payment pro come from the fiscal position
  (``l10n_ar_tax``), which owns the computation of the lines: there the
  proposal from the debt does not apply.

Bug Tracker
===========

Bugs are tracked on `GitHub Issues
<https://github.com/ingadhoc/account-payment/issues>`_. In case of trouble, please
check there if your issue has already been reported. If you spotted it first,
help us smashing it by providing a detailed and welcomed feedback.

Credits
=======

Images
------

* |company| |icon|

Contributors
------------

Maintainer
----------

|company_logo|

This module is maintained by the |company|.

To contribute to this module, please visit https://www.adhoc.com.ar.
