.. |company| replace:: ADHOC SA

.. |company_logo| image:: https://raw.githubusercontent.com/ingadhoc/maintainer-tools/master/resources/adhoc-logo.png
   :alt: ADHOC SA
   :target: https://www.adhoc.com.ar

.. |icon| image:: https://raw.githubusercontent.com/ingadhoc/maintainer-tools/master/resources/adhoc-icon.png

.. image:: https://img.shields.io/badge/license-AGPL--3-blue.png
   :target: https://www.gnu.org/licenses/agpl
   :alt: License: AGPL-3

=======================
Account Payment Pro HTL
=======================

In a new payment, the standard behavior raises the amount up to the selected debt
every time debt lines are added or removed, and changes it every time the
withholdings change in a vendor payment. A saved payment never does the first one.

With this module, the "New" button of the payments list creates the draft right away
and opens it, so the payment already has an id and keeps the amount loaded by the
user, by the checks or by an integration. The difference is shown.

The amount still follows the debt in two cases:

#. The amount is the one proposed by "Register Payment" from an invoice, so the
   currency rate correction keeps working. That payment is opened by the invoice,
   not by the "New" button.
#. The partner changes: the new partner brings a new debt and the amount follows it.

In a vendor payment, a change in the withholdings doesn't change the amount loaded
by the user.

All of this only applies to what the user does in the payment form. Code that
changes payments without the form (wizards, imports, other modules) keeps the
standard behavior.

Known limitation: if the user types the same amount that "Register Payment"
proposed, it is taken as proposed and it still follows the debt.

Leaving the form without loading anything leaves an empty draft payment in the list.

Installation
============

To install this module, you need to:

#. Check that the module ``l10n_ar_tax`` is installed in the database. This module
   depends on it and, if it is missing, the installation will also install it.
#. Enable "Keep the payment amount when the debt changes" in the Accounting settings,
   or install it from Apps. It is not auto-installed. Disabling the setting uninstalls it.

**Important:** the module applies to the whole database and to all its companies;
it can't be enabled for only one company.

Configuration
=============

No configuration is needed.

Usage
=====

To use this module, you need to:

#. Have the setting 'Use payment pro module' activated for your company.
#. Click "New" in the payments list and load the amount.
#. Add or remove debt lines: the amount doesn't change.

.. image:: https://odoo-community.org/website/image/ir.attachment/5784_f2813bd/datas
   :alt: Try me on Runbot
   :target: http://runbot.adhoc.com.ar/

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
