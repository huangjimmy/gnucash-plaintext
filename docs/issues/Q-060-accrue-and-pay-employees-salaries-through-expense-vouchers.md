---
id: Q-060
title: "Record employees and their accrued salary as GnuCash expense vouchers, so a salary and its remittances are accrued in the month worked, each employee's net pay is linked to its own bank transaction, and one bank transaction to the CRA or the MPF trustee is linked to every employee's remittance it pays"
category: quality
severity: enhancement
status: open
---

## What was asked

The author keeps a company's books in GnuCash and pays employees. GnuCash has employees, and an Employee menu with expense vouchers. gnucash-plaintext has neither. The author's example:

> a company accrual generated salary for multiple employees and then later use 1 tx to pay all salary (for example, 1 tx to send money to payroll software), or 1 tx per employee next month to pay salary for each employee.

The author then asked how the payroll amounts around a salary are recorded: the CPP and EI contributions and the income tax a Canadian employer withholds and remits to the CRA, and the MPF contributions of a Hong Kong employer. Their requirements:

- The remittances are paid by transactions of their own, separate from the salary payment.
- A person can state the salary and the remittance simply, booking both to one salary expense account. A person who wants CPP and EI on their own accounts can state each one.
- Accrual decides the month. The salary and the remittances are accrued on the same day. The cash moves later, on other days: "even if I pay 10 employees each 5000 CAD on Dec 15, and CRA remittance happen on Dec 20, but accrually the total amount is due in Nov".
- "you should make sure link to pay employee / pay remittance work, this is a common usage". A payment transaction already in the book is linked to the accrued salary it pays, and to the remittances it pays.

The author then set the scope:

> dont handle the remittance to payroll software case, in that case, the whole 16K CAD will be payroll expense only, just handle the 1 bank to pay employee, another bank tx to remit to CRA/MPF, but remittance to CRA/MPF should support 1 tx to pay multiple employee's remittance/MPF contribution

So:

- **Net pay**: one bank transaction pays one employee, and is linked to that employee's accrued salary.
- **Remittance**: one bank transaction to the CRA or to the MPF trustee pays the remittances of every employee it covers, which can be 100 employees or more. It is linked to each of them.
- **Payroll provider**: one transaction to a payroll provider that pays both the employees and the CRA is still supported, as one record with no further detail. It is still accrued: one virtual employee stands for all the employees, its accrued salary is the month's whole payroll, and the provider's transaction pays it.

## What gnucash-plaintext did before this

A book that GnuCash gave employees and expense vouchers can be read, and nothing raises:

- `find-prepayments` and `find-orphan-payments` list an employee's expense voucher under "owner E001 (Pat Employee)". They have no word for an employee.
- `validate` reads an expense voucher's payment without counting a duplicate.
- `export` writes the payment of an expense voucher with `txn_type: P` and no `owner:` line.

The format has no block for an employee or an expense voucher, so neither can be imported:

- `export` writes no expense voucher. `use_cases/export_business_objects.py` writes a record as an invoice only when its owner is a customer, and as a bill only when its owner is a vendor.
- `lot_owner: "employee:E001"` is refused. The test that asserted it is `tests/integration/test_a_lot_owner_that_is_no_customer_vendor_or_employee_is_refused.py` now, and asserts the refusal for a job.
- An export of such a book, imported into a new book, gives a book with no employees and no expense vouchers. It keeps each expense voucher's posting transaction and payment transaction as plain transactions, so their amounts are kept. Which employee each one belonged to is lost.

## What GnuCash has

Every measurement in this section was made on all eleven supported builds, GnuCash 3.4 to 5.16, unless it says otherwise. The results were the same on every build.

### An employee is an owner, and an expense voucher is that owner's bill

GnuCash has three business records, one for each kind of owner. All three are stored as one record type, `gncInvoice`. The owner decides which one a record is:

| Owner | Record | Posted to | Owner type |
|---|---|---|---|
| Customer | Invoice | accounts receivable | 2 |
| Vendor | Bill | accounts payable | 4 |
| Employee | Expense Voucher | accounts payable | 5 |

The name is GnuCash's own. The GUI's menu items read "New Expense Voucher", "Find Expense Voucher" and "Expense Vouchers". The book has a setting called "Expense voucher number". Its description reads "The previous expense voucher number generated", so expense vouchers are numbered by a counter of their own, not the bills' counter. GnuCash's Printable Invoice report titles an expense voucher "Expense Voucher". These strings were read from the GnuCash installed in the Debian 13 image.

The bindings give an `Employee` these fields: `ID`, `Username`, `Name`, `Addr` (a `GncAddress`), `Language`, `Acl`, `Active`, `Currency`, `Workday`, `Rate` and `CCard` (a credit card account).

An expense voucher's lines are priced on the bill side: `SetBillAccount`, `SetBillPrice`, `SetBillTaxable`. So an expense voucher is handled with the `Bill` class, as CLAUDE.md finding 8 requires of a vendor bill. A line also has a payment type, `SetBillPayment`: `GNC_PAYMENT_CASH` (1) or `GNC_PAYMENT_CARD` (2). It also has `SetBillable` and `SetBillTo`, which charge the line to a customer.

### Posting an expense voucher

Each expense voucher posts a transaction of its own. Each line is debited to its own account. The expense voucher's total is credited to the payable account, in a lot owned by the employee. Accruing salary for ten employees therefore makes ten expense vouchers and ten posting transactions.

A line paid by card does not go to the payable. An expense voucher of 4,000.00 CAD paid in cash and 50.00 CAD paid by card, for an employee whose credit card account is `Card`, posted:

| account | amount |
|---|---|
| Salary | 4,050.00 CAD |
| Card | −50.00 CAD |
| Salaries Payable | −4,000.00 CAD, in the employee's lot |

### How GnuCash links a payment transaction already in the book

A payment comes into the book from the bank first. GnuCash links it from the register, with Actions → Assign as payment. That opens the Process Payment dialog on the transaction. The dialog's OK calls `gncOwnerApplyPaymentSecs` with that transaction as its second argument. SWIG refuses the transaction on every build ("argument 2 of type 'Transaction **'"), so the probe makes the call through ctypes.

Measured on all eleven builds, with the author's figures, by `tests/research/what_gnucash_s_assign_as_payment_does_to_a_transaction_already_in_the_book_probe.py`. The salary accrual, on 2026-11-30, for each of E001 and E002:

| account | amount |
|---|---|
| Expenses:Salaries | 8,000.00 CAD |
| Salaries Payable, net pay owed to the employee | −5,000.00 CAD |
| Payroll Remittances, owed to the CRA | −3,000.00 CAD |

**Net pay: one transaction pays E001 5,000.00 CAD. Linked to E001 for 5,000.00 CAD. The same on all eleven builds.**

| | before | after |
|---|---|---|
| transaction | the same transaction, the same guid | |
| Bank | −5,000.00 CAD | −5,000.00 CAD, the same split |
| Suspense | +5,000.00 CAD | — |
| Salaries Payable, against E001's accrued salary | — | +5,000.00 CAD |
| E001's accrued November salary | outstanding | settled |

The after is right.

**Remittance: GnuCash has no link.** A remittance owed to the CRA or the MPF trustee is on a liability account, in no lot and owed to no owner, so Assign as payment does not apply to it. In GnuCash the person edits the remittance transaction in the register, changing its Suspense split's account to the liability account, such as MPF Payable.

Assign as payment on one transaction for two employees, which this doc does not ask for, leaves one employee's accrued salary outstanding on every build, and from 5.5 it changes the bank split's amount. The probe records it.

### How GnuCash records the author's two employees' accrued salary

Each employee's salary accrual is one GnuCash expense voucher, and each of its lines is one account and an amount. The salary accrual's total is what the company owes the employee, and posting puts it on Salaries Payable in the salary accrual's lot. Measured on all eleven builds, after a save and a reload, by `tests/research/what_the_authors_two_salary_accruals_post_probe.py`.

**Employee A, in CAD:** 5,000.00 CAD of salary after tax and 3,000.00 CAD of CRA remittance, both booked to Expenses:Salaries.

| salary accrual line | amount |
|---|---|
| Expenses:Salaries | 8,000.00 CAD |
| Liabilities:Payroll Remittances | −3,000.00 CAD |
| **total, owed to Employee A** | **5,000.00 CAD** |

Posted on 2026-11-30:

| account | amount |
|---|---|
| Expenses:Salaries | +8,000.00 CAD |
| Liabilities:Payroll Remittances | −3,000.00 CAD |
| Liabilities:Salaries Payable, in Employee A's lot | −5,000.00 CAD |

**Employee B, in HKD:** 20,000.00 HKD of salary and 2,000.00 HKD of MPF contribution, 1,000.00 HKD deducted from the 20,000.00 HKD and 1,000.00 HKD paid by the employer.

| salary accrual line | amount |
|---|---|
| Expenses:Salaries | 20,000.00 HKD |
| Expenses:MPF Employer Contribution | 1,000.00 HKD |
| Liabilities:MPF Payable | −2,000.00 HKD |
| **total, owed to Employee B** | **19,000.00 HKD** |

Posted on 2026-11-30:

| account | amount |
|---|---|
| Expenses:Salaries | +20,000.00 HKD |
| Expenses:MPF Employer Contribution | +1,000.00 HKD |
| Liabilities:MPF Payable | −2,000.00 HKD |
| Liabilities:Salaries Payable, in Employee B's lot | −19,000.00 HKD |

The cost of November is 21,000.00 HKD: the 20,000.00 HKD salary and the employer's 1,000.00 HKD. The company owes Employee B 19,000.00 HKD and the MPF trustee 2,000.00 HKD.

## The format

An `employee` block, read like a `vendor` block. Each field is one of GnuCash's:

```
employee "B01"
  name: "Employee B01"
  currency: HKD
  active: true
```

It may also state GnuCash's other employee fields: `username:`, `rate:`, `workday:`, `credit_card_account:` and an address.

An `expense_voucher` block, read like a `bill` block. It states `employee_id:` where a bill states `vendor_id:`. A line states `payment_type: cash` or `payment_type: card`, the key a bill's line already has. A line that states nothing is `cash`, which is GnuCash's default. For a salary accrual, the `entry:` line is the net pay owed to the employee. Its remittances are `remittance:` blocks, described under "Remittances" below. The blocks come in this order: `entry:`, `remittance:`, `posted:`, `payment:`. Case 1's salary accrual, under "The two cases", is the full example.

Everything this doc does not state behaves as it does for a bill today: re-import as `created` / `updated` / `unchanged`, partial payment, linking with `txn_guid:` and `txn_split_guid:`, a `Transaction` block with `PaymentSplit` children, `unapply-payment`, `unlink`, unposting, deleting an unposted record, archiving the owner and printing.

An employee is an owner wherever an owner is written: `lot_owner: "employee:E001"`, `owner:` on a payment transaction, and the listings of `find-prepayments` and `find-orphan-payments`.

## Accrual: the whole cost belongs to the month worked

A month's salary is recorded by three transactions, each on its own date:

1. **The accrual**, on the date each salary accrual's `posted:` block states. Nothing requires a particular day; the author's books, and every example and test here, post it on the last day of the month worked. Each employee's salary accrual is posted. The posting records the whole cost of the salary: the gross salary and the employer's contributions as expenses, the net pay as owed to the employee on the payable, and each remittance as owed on its liability account.
2. **The salary payment**, when the employees are paid. The net pay leaves the bank and the payable is cleared. This is each salary accrual's `payment:` block.
3. **The remittance**, when the CRA or the MPF trustee is paid. The remittance leaves the bank and the liability accounts are cleared. One remittance transaction covers every employee for the month: the CRA takes one payment on the employer's payroll account, and the MPF trustee one contribution payment for all of the employer's employees.

The author's example: ten employees each earn their November salary. On 2026-11-30 each employee's salary accrual is posted. On 2026-12-15 the company pays each employee 5,000.00 CAD of net pay. On 2026-12-20 the company pays the CRA its remittance. The whole cost belongs to November:

- the income statement for November states the gross salaries and the employer's contributions as expenses;
- the balance sheet at 2026-11-30 states the 50,000.00 CAD of net pay as owed on `Liabilities:Salaries Payable`, and every remittance as owed on its liability account;
- the payment on 2026-12-15 and the remittance on 2026-12-20 change no expense. Each one moves money from the bank and clears a liability.

## The three cases, added as scenario tests

> All tests and scenario tests should be based on these two cases, and test should run 3 month

> next month, next month + 1, next month + 2

> where is Canada case? 10 Employees, each 5000 CAD plus 3000 CRA remittance?

The author stated the Hong Kong case and the payroll provider case on 2026-12-04, and then asked for the Canadian case beside them. All three are in `tests/scenario/`. Every test of this feature, scenario and integration, is built on these cases and nothing else. Each test's module docstring cites this doc.

**Every test runs three months: next month, next month + 1 and next month + 2, counted from the day the test runs.** Run on 2026-12-04, they are January, February and March 2027; run in another month, they move with it. Each month's salary is accrued on the month's last day, so February's is accrued on the 28th, or the 29th in a leap year. One integration test, `test_a_salary_accrued_on_the_20th_is_paid_on_the_5th_of_the_month_after.py`, posts the salary accrual on the 20th and pays it on the 5th of the month after, because a salary accrual is posted on whatever date its `posted:` block states.

Each test runs the way the author pays: every bank transaction is imported first, with its other split on `Assets:Suspense`, and is linked afterwards. Every payment pays an amount the company already owes.

The examples below are a run on 2026-12-04.

### Case 1, Hong Kong: ten employees, ten net pay transactions and one MPF transaction a month

> say I have 10 employee, 20K HKD salary each month, the I need 10 bank tx to pay each 19K HKD, and 1 bank tx … to MPF, which handles 10 employees' MPF contribution

Each of B01 to B10 earns 20,000.00 HKD a month. 1,000.00 HKD of MPF is deducted from the salary, and the employer contributes another 1,000.00 HKD. The author wrote 40K HKD for the MPF transaction; by these figures it is 10 × (1,000.00 + 1,000.00) = 20,000.00 HKD.

Each month, the person writes each employee's salary for the month once. The net pay states its own bank transaction, and both MPF contributions state the month's one MPF transaction:

```
expense_voucher "EXP-2027-01-B01"
  employee_id: "B01"
  currency: HKD
  entry:
    date: 2027-01-31
    description: "January salary, net pay"
    account: "Expenses:Salaries"
    quantity: 1
    price: 19000.00
  remittance:
    description: "MPF, employee's contribution"
    amount: 1000.00
    expense_account: "Expenses:Salaries"
    liability_account: "Liabilities:MPF Payable"
    txn_guid: "<the MPF transaction>"
  remittance:
    description: "MPF, employer's contribution"
    amount: 1000.00
    expense_account: "Expenses:MPF Employer Contribution"
    liability_account: "Liabilities:MPF Payable"
    txn_guid: "<January's MPF transaction>"
  posted:
    date: 2027-01-31
    ap_account: "Liabilities:Salaries Payable"
  payment:
    date: 2027-01-31
    amount: 19000.00
    bank_account: "Assets:Bank"
    txn_guid: "<B01's January net pay transaction>"
```

Each month, all amounts HKD:

| date | transaction | before | after |
|---|---|---|---|
| the month's last day | each employee's accrued salary, ten of them | — | Expenses:Salaries +20,000.00, Expenses:MPF Employer Contribution +1,000.00, MPF Payable −2,000.00, Salaries Payable −19,000.00 in the employee's lot |
| the month's last day | each employee's net pay, ten of them | Bank −19,000.00, Suspense +19,000.00 | Bank −19,000.00, Salaries Payable +19,000.00 against the employee's accrued salary |
| the 10th of the month after | the MPF payment, one | Bank −20,000.00, Suspense +20,000.00 | Bank −20,000.00, MPF Payable +20,000.00 |

At each month's last day, all amounts HKD:

| | 2027-01-31 | 2027-02-28 | 2027-03-31 |
|---|---|---|---|
| Salaries Payable | 0.00 | 0.00 | 0.00 |
| MPF Payable, owed to the trustee until the 10th | −20,000.00 | −20,000.00 | −20,000.00 |
| Expenses:Salaries, from the start | 200,000.00 | 400,000.00 | 600,000.00 |
| Expenses:MPF Employer Contribution, from the start | 10,000.00 | 20,000.00 | 30,000.00 |

After the third month's MPF payment: Bank −630,000.00, Suspense 0.00, Salaries Payable 0.00, MPF Payable 0.00, and 30 accrued salaries settled, none outstanding.

### Case 2, Canada: ten employees, ten net pay transactions and one CRA transaction a month

> even if I pay 10 employees each 5000 CAD on Dec 15, and CRA remittance happne on Dec 20, but accrually the total amount is due in Nov

> I pay 5000 CAD salary to employee, and send 3000 remittance to CRA

Each of E01 to E10 is owed 5,000.00 CAD of net pay a month, and the company owes the CRA 3,000.00 CAD for each, booked to Expenses:Salaries (the simple form). It is not Hong Kong's case in Canadian dollars. The net pay is paid on the 15th of the month after, not on the day it is accrued, so at each month end the company still owes its employees. The CRA is paid on the 20th, so from the 15th to the 20th only the CRA is owed. Each salary accrual has one `remittance:` block of 3,000.00 CAD on `Liabilities:Payroll Remittances`, stating the month's one CRA transaction.

Each month, all amounts CAD:

| date | transaction | before | after |
|---|---|---|---|
| the month's last day | each employee's accrued salary, ten of them | — | Expenses:Salaries +8,000.00, Payroll Remittances −3,000.00, Salaries Payable −5,000.00 in the employee's lot |
| the 15th of the month after | each employee's net pay, ten of them | Bank −5,000.00, Suspense +5,000.00 | Bank −5,000.00, Salaries Payable +5,000.00 against the employee's accrued salary |
| the 20th of the month after | the CRA remittance, one | Bank −30,000.00, Suspense +30,000.00 | Bank −30,000.00, Payroll Remittances +30,000.00 |

At each month's last day, and on the 15th after it, all amounts CAD:

| | month end | the 15th after |
|---|---|---|
| Salaries Payable, owed to the employees | −50,000.00 | 0.00 |
| Payroll Remittances, owed to the CRA | −30,000.00 | −30,000.00 |
| Expenses:Salaries, from the start | 80,000.00 a month more | unchanged |

After the third month's CRA payment: Bank −240,000.00, Suspense 0.00, Salaries Payable 0.00, Payroll Remittances 0.00, Expenses:Salaries 240,000.00, and 30 accrued salaries settled, none outstanding.

### Case 3, payroll provider: one virtual employee, one transaction a month

> not drop, it is still supported as 1 record, but no additional details

> it can still be accrual, why not have a virtual employee, as a representation of all employee?

It is supported as one record, accrued, with no further detail. One virtual employee stands for all the employees the provider pays. Its accrued salary for the month is the month's whole payroll, and the provider's transaction pays it:

```
employee "PAYROLL"
  name: "All employees, paid through the payroll provider"
  currency: CAD

expense_voucher "EXP-2027-01-PAYROLL"
  employee_id: "PAYROLL"
  currency: CAD
  entry:
    date: 2027-01-31
    description: "January payroll"
    account: "Expenses:Salaries"
    quantity: 1
    price: 16000.00
  posted:
    date: 2027-01-31
    ap_account: "Liabilities:Salaries Payable"
  payment:
    date: 2027-02-15
    amount: 16000.00
    bank_account: "Assets:Bank"
    txn_guid: "<January's payroll provider transaction>"
```

Each month, all amounts CAD:

| date | transaction | before | after |
|---|---|---|---|
| the month's last day | the accrued payroll | — | Expenses:Salaries +16,000.00, Salaries Payable −16,000.00 in the virtual employee's lot |
| the 15th of the month after | the payroll provider | Bank −16,000.00, Suspense +16,000.00 | Bank −16,000.00, Salaries Payable +16,000.00 against the accrued payroll |

At each month's last day, all amounts CAD:

| | 2027-01-31 | 2027-02-28 | 2027-03-31 |
|---|---|---|---|
| Salaries Payable, owed until the 15th | −16,000.00 | −16,000.00 | −16,000.00 |
| Expenses:Salaries, from the start | 16,000.00 | 32,000.00 | 48,000.00 |

After the third month's payment: Bank −48,000.00, Suspense 0.00, Salaries Payable 0.00, and 3 accrued payrolls settled, none outstanding. No payment changes an expense, and none pays a remittance: the provider pays the CRA out of the 16,000.00 CAD.

### What the scenario tests run

The three cases are scenario tests, written as the author pays and run for the three months counted from the day they run:

- `tests/scenario/test_ten_hong_kong_employees_are_paid_one_by_one_and_their_mpf_in_one_payment.py`
- `tests/scenario/test_ten_canadian_employees_are_paid_one_by_one_and_their_cra_remittance_in_one_payment.py`
- `tests/scenario/test_a_payroll_provider_is_paid_one_accrued_payroll_a_month_through_a_virtual_employee.py`

Each checks the balances in the tables above with `account-balance --as-of`, the balances after the third month's last payment, that each MPF or CRA payment is one transaction of two splits with the bank's split kept, and that the export imported into a new book gives the same balances on every one of those days and imported again into the same book is `unchanged`. All three pass on all eleven builds.

Before the feature was built, the Hong Kong and payroll provider cases were run with vendor bills standing in for the salary accruals, by `tests/research/what_linking_a_payroll_payment_does_today_probe.py`: the accruals and the net pay linked as they do now, and the MPF payment linked only by restating the transaction with `--strategy update` each month.

## Remittances: CPP, EI and income tax owed to the CRA, and MPF owed to the trustee

GnuCash has no payroll. It does not compute a contribution or a tax, and neither will gnucash-plaintext. The person states each amount. A Canadian employer gets the amounts from the CRA's Payroll Deductions Online Calculator or from its payroll provider. A Hong Kong employer gets the MPF contributions from its MPF trustee or payroll provider.

### The `remittance:` block

A salary accrual states each amount owed to the CRA or the MPF trustee as a `remittance:` block. A salary accrual may have any number of them. Each block states:

- `description:`
- `amount:`, in the salary accrual's currency;
- `expense_account:`, the account the amount is an expense on;
- `liability_account:`, the account the amount is owed on until it is remitted.

A remittance is not owed to the employee, so it does not change the salary accrual's total. The salary accrual's total is the net pay.

**The simple form.** The person states the net pay and one remittance, and books both to `Expenses:Salaries`. The author's figures: 5,000.00 CAD of salary after tax and 3,000.00 CAD of CRA remittance.

```
  entry:
    description: "salary, net pay"
    account: "Expenses:Salaries"
    quantity: 1
    price: 5000.00
  remittance:
    description: "CRA remittance"
    amount: 3000.00
    expense_account: "Expenses:Salaries"
    liability_account: "Liabilities:Payroll Remittances"
```

The salary accrual's total is 5,000.00 CAD, and posting it writes Expenses:Salaries +8,000.00 CAD, Payroll Remittances −3,000.00 CAD and Salaries Payable −5,000.00 CAD in the employee's lot (see "How GnuCash records the author's two employees' accrued salary").

**The itemized form.** The person states each amount on its own and books it where it belongs. An amount withheld from the employee's pay is part of the gross salary, so its `expense_account:` is `Expenses:Salaries`. An amount the employer contributes is an expense of its own. Case 1's salary accrual is the itemized form: B01's own MPF contribution on `Expenses:Salaries`, and the employer's on `Expenses:MPF Employer Contribution`, both owed on `Liabilities:MPF Payable`. Posting it writes Expenses:Salaries +20,000.00 HKD, the gross salary, because GnuCash adds up an expense voucher's lines on one account into one split: the 19,000.00 HKD of net pay and the 1,000.00 HKD withheld.

A Canadian salary accrual itemizes the same way, with one `remittance:` block for each of CPP withheld, EI withheld, income tax withheld, the employer's CPP and the employer's EI, each on its own liability account. Hong Kong has no tax withheld from a salary, because the employee pays salaries tax to the Inland Revenue Department directly.

### How a remittance is stored in the book

GnuCash has no remittance. Each `remittance:` block is stored as two lines of the salary accrual:

- a line of `amount:` on `expense_account:`;
- a line of minus `amount:` on `liability_account:`.

Each line is a GnuCash object with a guid of its own. Nothing in GnuCash records that the two lines belong to one remittance: an expense voucher holds a list of lines, and a line knows its own account and amount, not any other line. So each of the two lines holds a key of this tool's, `remittance_partner`, whose value is the guid of the other line. The export reads the key, finds the line with that guid, and writes the two lines as one `remittance:` block.

The lines' order cannot do this, because GnuCash does not keep it. Measured on all eleven builds: after a save and a reload, every line's `remittance_partner` was the guid of its partner, and the partner's `remittance_partner` was the first line's guid. The lines came back in an order other than the order they were added, and that order differed from build to build.

An export writes an `entry:` line's own `guid:` under it (see README, "A line's own `guid:`"), so that a re-import changes the line in place. It writes the guids of a `remittance:` block's two lines under the block for the same reason:

```
  remittance:
    description: "MPF, employee's contribution"
    amount: 1000.00
    expense_account: "Expenses:Salaries"
    liability_account: "Liabilities:MPF Payable"
    txn_guid: "…"
    expense_line_guid: "…"
    liability_line_guid: "…"
```

An expense voucher made in GnuCash's own window has no `remittance_partner` on any line. Its lines are exported as `entry:` lines, and the book is unchanged. A line whose partner is missing, because a person deleted the other line in GnuCash, is exported as an `entry:` line too.

### The remittance transaction, and linking it to the remittances

A remittance is paid by a plain transaction, one a month for every employee. In case 1 it is the MPF payment on the 10th of the month after, in HKD:

| | before, as imported from the bank | after |
|---|---|---|
| Bank | −20,000.00 | −20,000.00, the same split |
| Suspense | +20,000.00 | — |
| MPF Payable | — | +20,000.00 |

It is one bank transaction for all ten employees, and it holds one split per liability account, not one per employee: MPF Payable is one account, and nothing in it is kept per employee. Each of the 20 `remittance:` blocks (each employee's own contribution and the employer's) states `txn_guid:` of this one transaction. The import adds up every remittance the book holds stating it, 20 × 1,000.00 = 20,000.00, checks that against the Suspense split, and writes MPF Payable +20,000.00 in its place. A Canadian employer's CRA payment is made the same way: one transaction, with one split for each liability account its remittances are owed on, such as CPP Payable, EI Payable and Income Tax Withheld, or one split on Payroll Remittances in the simple form.

The remittances are added up across the whole book, not only the file being imported. A second file stating a transaction another file already linked is then refused, because the remittances it would pay add up to more than it paid. The import reports each transaction as `linked` or `unchanged`, and refuses, changing nothing, a transaction it cannot find, one in another currency than the salary accruals, one already holding other amounts on those accounts, and one whose holding split is not the remittances' total. A remittance owed on an account kept in another currency than its salary accrual is refused before the salary accrual is posted. Each refusal is an integration test in `tests/integration/test_employees_expense_vouchers_and_remittances.py`.

A salary accrual's `payment:` blocks pay only the net pay. A remittance never applies to the salary accrual's lot, so a salary accrual is paid once its net pay is paid.

### A transfer with a bank fee

Reported by another team of the author's. A Hong Kong bank charges 1.00 HKD for each FPS transfer, and the fee is a split of the transfer's own transaction. Their MPF contribution payment, as the bank brought it into their book:

```
2027-02-10 * "MPF contribution: 2027-01"
	guid: "e0ff0000000000000000000000000001"
	Expenses:Employee benefits expense:Wages and salaries:Staff salaries 4800.00 HKD
		guid: "e0ff0000000000000000000000000002"
		memo: "轉數快轉賬"
	Expenses:Other expenses, by nature:Bank charges 1.00 HKD
		guid: "e0ff0000000000000000000000000003"
		memo: "FPS匯出收費"
	Assets:Current assets:Cash and cash equivalents:Cash:Balances with banks:ZA Bank Chequing 865023295259 -4800.00 HKD
		guid: "e0ff0000000000000000000000000004"
		memo: "轉數快轉賬 成功"
	Assets:Current assets:Cash and cash equivalents:Cash:Balances with banks:ZA Bank Chequing 865023295259 -1.00 HKD
		guid: "e0ff0000000000000000000000000005"
		memo: "FPS匯出收費 成功"
```

The 4,800.00 HKD is two employees' MPF. B01 and B02 each earn 24,000.00 HKD a month, so each owes 1,200.00 HKD of their own contribution, and the employer owes 1,200.00 HKD for each. Their book keeps both contributions on Staff salaries. Each employee's monthly salary accrual, an `expense_voucher` block, has two `remittance:` blocks of 1,200.00 HKD, owed on Liabilities:MPF Payable, both with this transaction's guid in `txn_guid:`.

The import refused to link it. The link took every split off the liability accounts with an amount above zero as one the remittances could replace, and found two: Staff salaries 4,800.00 and Bank charges 1.00.

A `remittance:` block now has `txn_split_guid:`, the guid of the split the remittances replace, as a `payment:` block has for the split that pays the net pay:

```
	remittance:
		description: "MPF, employee's contribution"
		amount: 1200.00
		expense_account: "Expenses:Employee benefits expense:Wages and salaries:Staff salaries"
		liability_account: "Liabilities:MPF Payable"
		txn_guid: "e0ff0000000000000000000000000001"
		txn_split_guid: "e0ff0000000000000000000000000002"
```

The link replaces only that split, and the transaction then holds:

```
	Liabilities:MPF Payable 4800.00 HKD
		guid: "e0ff0000000000000000000000000002"
		memo: "轉數快轉賬"
	Expenses:Other expenses, by nature:Bank charges 1.00 HKD
	ZA Bank Chequing 865023295259 -4800.00 HKD
	ZA Bank Chequing 865023295259 -1.00 HKD
```

Staff salaries then holds each month's MPF once, from the salary accruals. The split's amount must be the remittances' total. A block with `txn_split_guid:` and no `txn_guid:`, a guid the transaction has no split of, and a split of another amount, such as the fee's, are refused, and nothing is changed. Blocks giving different splits are linked where the remittances giving each split add up to it, which is a transfer holding the employees' contributions on one split and the employer's on another: [Q-062](Q-062-a-remittance-transfer-holding-the-employees-and-the-employers-contributions-on-two-splits-could-not-be-linked.md). A transaction with more than one split the remittances could replace, and no `txn_split_guid:`, gets the refusal it got before this change, with the advice to add `txn_split_guid:` after it. A transaction with one such split is linked, or refused, exactly as before. Each of these refusals is an integration test in `tests/integration/test_an_mpf_transfer_with_its_bank_fee_is_linked_to_the_remittances.py`, and `tests/integration/test_employees_expense_vouchers_and_remittances.py` is unchanged. The liability line keeps the guid under `remittance_txn_split_guid`, and the export writes it back.

Each employee's net pay is paid by an FPS transfer of its own, with a fee too: the bank −22,801.00, Bank charges +1.00 and Staff salaries +22,800.00. A `payment:` block already took `txn_split_guid:`, and with it the Staff salaries split becomes Salaries Payable +22,800.00 in the lot of the employee's salary accrual. Without it the import refuses, because two splits could pay the accrued salary.

The author asked that this be supported. It is the last test of `tests/scenario/test_ten_hong_kong_employees_are_paid_one_by_one_and_their_mpf_in_one_payment.py`, the team's transfers and account names for three months. `tests/integration/test_an_mpf_transfer_with_its_bank_fee_is_linked_to_the_remittances.py` runs this for three months as well: the salary accruals posted on each month's last day, the net pay paid on the 3rd of the month after and the MPF on the 10th. It checks the balances on each of those days, that only the replaced splits change, and that the export reads back unchanged and builds a new book with the same balances.

## What was built

1. `wrap_invoice_or_bill` returns `Bill` for an employee's expense voucher as for a vendor's bill (finding 8), and `kind_of` calls it a bill.
2. The parser reads `employee` blocks, and `expense_voucher` blocks as a `bill` block owned by an employee, so every check and comparison a bill goes through applies to an expense voucher. An expense voucher is found by its id or guid among the records an employee owns, because a bill and an expense voucher may have the same id. `employee_id:` and `employee_guid:` state its owner.
3. `import_employee` writes an employee's name, currency, address, `active:`, `username:`, `rate:`, `workday:`, `credit_card_account:` and custom keys, only the keys a block states, and answers `unchanged` for a block the book already holds.
4. A `remittance:` block is stored as two lines of the salary accrual, each holding the other's guid under `remittance_partner`, and the liability line the transaction's guid under `remittance_txn_guid` and, where the block has `txn_split_guid:`, the replaced split's guid under `remittance_txn_split_guid`. A line block cannot have any of these keys: an entry's keys are its fields.
5. The remittance link, after every salary accrual of the file is in (see "The remittance transaction, and linking it to the remittances").
6. The export writes every employee, and each expense voucher as an `expense_voucher` block with its remittances as `remittance:` blocks.
7. `unpost-bills` takes an expense voucher's id or guid.
8. A line block stating no guid edits a line already holding what it says before the line in its position. GnuCash does not keep a record's line order, so a hand-written salary accrual imported again read as a change to every line, and as a posted one it was refused. This applies to bills and invoices too.
9. The import's summary counts employees, expense vouchers and remittance transactions.
10. An employee holds a credit, as a vendor does: `lot_owner: employee:E001` on a payable split, `prepayment:` on a salary accrual's `payment:` block, `auto_apply_credit: true` on the next salary accrual, and the export's `lot_owner:`, `owner:` and `open_prepayment:` lines. See "An employee paid too much" below.
11. `print-bill` takes an expense voucher, by its id or with `--employee`. `--format plaintext` writes the `employee` and `expense_voucher` blocks, each remittance as its `remittance:` block, and reads back `unchanged`. `delete-bills`, `unapply-payment --bill` and `unlink --bill` take an expense voucher's id, looked for among the expense vouchers where no vendor's bill has it. `find-prepayments` and `find-orphan-payments` take `--employee` and call the owner an employee and the record an expense voucher.
## An employee paid too much

The author's case: "I pay employee 6000 CAD as an error, the correct amount should be 5000, then the extra 1000 should be returned or deducted next payroll, if the overpayment happens in Dec, it should not increase employee T4/IRD reported salary this year."

E001 is owed 5,000.00 CAD of net pay for November, accrued on November 30. A bank transaction of 6,000.00 CAD on December 15 pays it, and the salary accrual's `payment:` block states `amount: 5000.00` and `prepayment: 1000.00`. What the book holds afterwards:

| account | split | lot |
|---|---|---|
| Assets:Bank | −6,000.00 | — |
| Liabilities:Salaries Payable | +5,000.00 | November's salary accrual, closed |
| Liabilities:Salaries Payable | +1,000.00 | E001's credit, open |

Expenses:Salaries holds only the accruals: with December's salary accrued on December 31, the income statement for the year reports 10,000.00 CAD of salaries, not 11,000.00.

Returned, on January 10: `Assets:Bank +1,000.00` and `Liabilities:Salaries Payable −1,000.00` with `lot_owner: employee:E001`, which joins E001's credit lot and closes it. Deducted instead: December's salary accrual is 5,000.00, and with `auto_apply_credit: true` its `payment:` block of 4,000.00 from the bank on January 15 and the 1,000.00 credit settle it. `print-bill` then lists two payments on it, 4,000.00 with the bank transaction's guid and 1,000.00 `from_credit: #True` dated December 15. Each is an integration test in `tests/integration/test_an_employee_paid_too_much_holds_a_credit.py`, with the export read into a fresh book and an employee the book has not got refused.

## What GnuCash's Printable Invoice draws for an expense voucher

Measured on all eleven builds, by `tests/research/what_gnucashs_printable_invoice_draws_for_an_expense_voucher_probe.py`, for one employee's month of the Canadian case:

| line | quantity | unit price | total |
|---|---|---|---|
| 2026-11 salary, net pay | 1.00 | C$5,000.00 | C$5,000.00 |
| CRA remittance | 1.00 | C$3,000.00 | C$3,000.00 |
| CRA remittance | 1.00 | −C$3,000.00 | −C$3,000.00 |
| **Amount Due** | | | **C$5,000.00** |

The two remittance lines came in either order, +3,000.00 first on six builds and −3,000.00 first on five: GnuCash does not keep a record's line order. The amount due is the net pay on every build.

## A remittance entered in GnuCash's own expense voucher window

Measured on all eleven builds, by `tests/research/whether_gnucashs_expense_voucher_window_takes_a_remittance_probe.py`, which drives GnuCash's entry ledger, the register inside the expense voucher window: each line entered in its cells and committed as leaving the row commits it.

- The account column offers every account of the book but the payable the expense voucher posts to: Liabilities, Liabilities.Payroll Remittances, Expenses and Expenses.Salaries, and not Liabilities.Salaries Payable (these images separate an account's path with a dot).
- A line on Liabilities.Payroll Remittances at a price of −3,000.00 is committed and kept: the expense voucher holds it at quantity 1.00 and price −3,000.00.
- Posted, the three lines write what this tool's `remittance:` block writes:

| account | split |
|---|---|
| Expenses:Salaries | +8,000.00 |
| Liabilities:Payroll Remittances | −3,000.00 |
| Liabilities:Salaries Payable | −5,000.00 |

So a person can enter a remittance in GnuCash as its two lines. GnuCash does not write `remittance_partner` on them, so the export writes them as two `entry:` lines rather than one `remittance:` block, and the book holds the same amounts either way.

## Not yet handled

Nothing the author asked for.

Probes, each run on all eleven builds:

- `tests/research/what_posting_an_expense_voucher_writes_probe.py`
- `tests/research/whether_a_voucher_can_hold_payroll_withholdings_probe.py`
- `tests/research/whether_one_payable_split_can_pay_two_vouchers_probe.py`
- `tests/research/whether_a_remittance_can_be_stored_as_two_voucher_lines_probe.py`
- `tests/research/what_linking_a_payroll_payment_does_today_probe.py`
- `tests/research/what_gnucash_s_assign_as_payment_does_to_a_transaction_already_in_the_book_probe.py`
- `tests/research/what_the_authors_two_salary_accruals_post_probe.py`
- `tests/research/what_gnucashs_printable_invoice_draws_for_an_expense_voucher_probe.py`
- `tests/research/whether_gnucashs_expense_voucher_window_takes_a_remittance_probe.py`
