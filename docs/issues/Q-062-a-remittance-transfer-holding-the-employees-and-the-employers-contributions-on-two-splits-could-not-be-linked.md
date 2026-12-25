---
id: Q-062
title: "A transfer to the MPF trustee or to a plan's trustee holding the employees' contributions on one split and the employer's on another could not be linked to the salary accruals: the import took every remittance stating a transaction as paid from one split of it"
category: bug
severity: high
status: open
---

## What was reported

Another user of gnucash-plaintext reported this to the author on 2026-12-25. Two Hong Kong employees earn 20,000.00 HKD and 19,000.00 HKD a month, and each side contributes 5% to the MPF:

| | employee's contribution, deducted from the salary | employer's contribution |
|---|---|---|
| first employee, 20,000.00 HKD | 1,000.00 HKD | 1,000.00 HKD |
| second employee, 19,000.00 HKD | 950.00 HKD | 950.00 HKD |
| both | 1,950.00 HKD | 1,950.00 HKD |

Two salary accruals state each employee's two contributions as `remittance:` blocks, owed on MPF contributions payable. The book is kept on the cash basis, so the bank brought the transfer to the MPF trustee in as:

```
2027-04-10 * "FPS transfer to the MPF trustee"
	Assets:…:ZA Bank Chequing 0001 -3900.00 HKD
	Expenses:Employee benefits expense:Wages and salaries:Staff salaries 1950.00 HKD
	Expenses:Employee benefits expense:Post-employment benefit expense, defined contribution plans:Mandatory provident fund contribution 1950.00 HKD
	Assets:…:ZA Bank Chequing 0001 -1.00 HKD
	Expenses:Other expenses, by nature:Bank charges 1.00 HKD
```

They linked the employer's contributions to the Mandatory provident fund contribution split first, with `txn_split_guid:`, and the import did it: that split became MPF contributions payable 1,950.00. Linking the employees' contributions to the Staff salaries split next was refused:

```
Error: remittance transaction b6f10000000000000000000000000001 already holds 1950.00 on …:MPF contributions payable, and the remittances stating it add up to 3900.00 on …:MPF contributions payable
```

They also reported that GnuCash takes the transaction they were trying to reach: imported directly, with both splits on MPF contributions payable, it imports at exit 0 and exports back as written.

The author: "this is also a big bug, For Canada and US, there can be 401k match / RRSP DPSP match, which deduct some from salary and employer contriubte additional money". A US employee's 401(k) deferral and the employer's match, and a Canadian employee's Group RRSP contribution and the employer's DPSP match, are paid to the plan's trustee in one transfer. A book kept on the cash basis records that transfer the same way: the deduction on the salary account, and the match on an expense account of its own.

## Why it was refused

GnuCash has no remittance. A remittance's liability line is on a plain liability account, in no lot, and a transaction may hold any number of splits on it. The refusal is gnucash-plaintext's.

`_link_remittance_transactions` in `services/gnucash_importer.py` was built on the rule that the remittances one transaction pays replace **one** split of it. It added up every remittance the book holds stating the transaction, 3,900.00 HKD, and compared that with what the transaction held on MPF contributions payable:

- equal: `unchanged`;
- not equal, and the transaction holds anything there: refused with "already holds";
- otherwise: one split, whose amount had to be the whole 3,900.00, was replaced.

So no file could reach the transaction the user wanted. Measured on Debian 13 (GnuCash 5.10) with the report's figures, on main at `1d296b0`:

| the file | the import | the transfer afterwards |
|---|---|---|
| the employer's remittances giving the MPF contribution split, then a second import with the employees' giving the Staff salaries split | the first linked; the second refused, "already holds 1950.00 … add up to 3900.00" | MPF Payable 1,950.00, Staff salaries 1,950.00 |
| one import, each side giving its own split | refused, "its `remittance:` blocks give different splits in `txn_split_guid:` … replace one split of it" | as the bank brought it in |
| one import, all four giving the MPF contribution split | refused, "add up to 3900.00 … and the split … holds 1950.00" | as the bank brought it in |
| the transfer first rewritten by `--strategy update` with both splits on MPF Payable, then each side giving its own split | `unchanged`, exit 0; the export writes both `txn_split_guid:` values, and imports again `unchanged` | MPF Payable 1,950.00 twice |

The last row shows that gnucash-plaintext could already hold the transaction, export it and read it back. What it could not do was get there from what the bank brings in.

## What the import does now

A `remittance:` block's `txn_split_guid:` gives the split its remittance was paid from. The remittances giving one split are taken together:

- their total must be that split's amount;
- that split is replaced by one split per liability account they are owed on, of their total on it.

A split already on a liability account its remittances are owed on was replaced by an earlier import, or booked there by the bank feed. It is left alone, and what the transaction holds on the liability accounts must then be exactly what those remittances owe. So the user's two imports link, and an export imported again is `unchanged`.

The rest is as before. Where no block gives a split, the remittances replace the transaction's only split off the liability accounts of an amount above zero. Where one split is given, blocks giving none are taken with it. Refused, with nothing changed:

- some blocks giving no split while the others give two or more: which split a block giving none was paid from is not stated;
- a split the transaction has no split of;
- a split whose amount is not the total of the remittances giving it, every such split listed in one refusal;
- a transaction holding other amounts on the liability accounts than the remittances already linked owe.

The report's transfer then holds:

| split | as the bank brought it in | after the link |
|---|---|---|
| ZA Bank Chequing 0001 | −3,900.00 | −3,900.00, the same split |
| the employees' split | Staff salaries +1,950.00 | MPF contributions payable +1,950.00, the same split |
| the employer's split | Mandatory provident fund contribution +1,950.00 | MPF contributions payable +1,950.00, the same split |
| ZA Bank Chequing 0001 | −1.00 | −1.00 |
| Bank charges | +1.00 | +1.00 |

## Tests

The author asked for three scenario tests: this report, a Canadian Group RRSP with a DPSP match, and a US 401(k) with a match, the Canadian and US ones at a 1:1 match and at a 1:2 match. Each runs three months, counted from the day it runs.

- `tests/scenario/test_an_mpf_transfer_holding_the_employees_and_the_employers_contributions_on_two_splits_is_linked.py`: the report's figures and accounts. It is run in one import and in the user's two imports. On main every one of its six tests fails, with the two refusals above.
- `tests/scenario/test_a_group_rrsp_contribution_and_its_dpsp_match_are_paid_by_one_transfer_holding_each_on_its_own_split.py`: C01 earns 6,000.00 CAD, C02 5,000.00 CAD and C03 10,325.00 CAD a month, each contributing 5% to the Group RRSP (300.00, 250.00 and 516.25 CAD). The employer matches into the DPSP, 1:1 (300.00, 250.00 and 516.25 CAD) or 1:2 (600.00, 500.00 and 1,032.50 CAD). The transfer is −2,132.50 CAD at 1:1 and −3,198.75 CAD at 1:2. The employees' contributions are owed on Group RRSP Contributions Payable and the match on DPSP Contributions Payable, so each split becomes a split of another account.
- `tests/scenario/test_a_401k_deferral_and_the_employers_match_are_paid_by_one_transfer_holding_each_on_its_own_split.py`: U01 earns 8,000.00 USD, U02 6,000.00 USD and U03 9,899.77 USD a month, each deferring 5%, rounded to the cent: 400.00, 300.00 and 494.99 USD (from 494.9885). The employer matches 1:1 (400.00, 300.00 and 494.99 USD) or 1:2 (800.00, 600.00 and 989.98 USD). The transfer is −2,389.98 USD at 1:1 and −3,584.97 USD at 1:2. Both are owed on 401(k) Contributions Payable, so both splits become splits of one account.

The author asked for the third employee in each, with a salary that is not a round figure: "you need to include some numbers, such as 10325 CAD salary 9899.77 USD salary".
- `tests/integration/test_remittances_paid_from_several_splits_of_one_transfer.py`: the refusal of blocks giving two splits beside one giving none, a split the bank feed booked on MPF Payable left alone while the other is replaced, and the refusal where that split holds 1,900.00 against the 1,950.00 its remittances owe.

`tests/integration/test_an_mpf_transfer_with_its_bank_fee_is_linked_to_the_remittances.py` asserted that two blocks giving different splits are refused. That was the rule this issue removes. The same file is still refused, because the block giving the fee's split owes 1,200.00 against the 1.00 it holds, and the test now asserts that refusal.

The Canadian and US cases leave out CPP, EI, income tax, Social Security and Medicare. Those are paid to the CRA or the IRS by transfers of their own. `tests/scenario/test_ten_canadian_employees_are_paid_one_by_one_and_their_cra_remittance_in_one_payment.py` covers the CRA transfer.
