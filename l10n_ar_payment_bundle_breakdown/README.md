# Argentinean Payment Bundle Breakdown

## Description

Technical bridge module between **Argentinean Payment bundle** and **Account Payment Pro Breakdown**. On a payment bundle, the amount is broken down once, on the main payment, and the money of each linked payment follows that breakdown.

It is installed automatically when both modules are installed.

## Main Features

- **Where it is typed**: the amounts are typed in the debts of the main payment, as in a single payment. The linked payments have no breakdown of their own.
- **What adds up**: the breakdown adds up to the total of the bundle: the linked payments, the withholdings and the write-off.
- **Split of each payment**: when posted, the entry of the main payment (withholdings and write-off) and the entry of each linked payment are split between the debts, in proportion to what each debt still has to receive. Each debt receives the amount typed.
- **Checks before the number**: the checks run before the main payment gets its number. A linked payment changed after breaking down shows a difference and the bundle can't be posted.

## Usage

1. Register a payment from the debts and select the **Multiple payments** journal.
2. Add the linked payments.
3. In the debts of the main payment, use **Break Down Amount** and type how much goes to each debt.
4. Post the main payment.

## Limitations

- A bundle with a linked payment that goes the other way (for example, a rounding adjustment or a returned check paid on the spot) can't be broken down.
