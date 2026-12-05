"""Ten Hong Kong employees are paid one transaction each, and their MPF in one transaction, for three months (Q-060).

The author's case, stated on 2026-12-04 in
`docs/issues/Q-060-accrue-and-pay-employees-salaries-through-expense-vouchers.md`,
"Case 1, Hong Kong":

> say I have 10 employee, 20K HKD salary each month, the I need 10 bank tx to
> pay each 19K HKD, and 1 bank tx … to MPF, which handles 10 employees' MPF
> contribution

and the author asked that every test of the feature run three months: "next
month, next month + 1, next month + 2", counted from the day the test runs.

Each of B01 to B10 earns 20,000.00 HKD a month. 1,000.00 HKD of MPF is
deducted from the salary, and the employer contributes another 1,000.00 HKD.
Each month:

- on the month's last day, each employee's salary for the month is accrued as
  an expense voucher: Expenses:Salaries +20,000.00, Expenses:MPF Employer
  Contribution +1,000.00, MPF Payable -2,000.00 and Salaries Payable
  -19,000.00 owed to the employee;
- on the same day, ten bank transactions pay each employee 19,000.00;
- on the 10th of the month after, one bank transaction pays the MPF trustee
  20,000.00 for all ten.

Every bank transaction is imported first, with its other split on
`Assets:Suspense`, as a bank feed brings it in. Then the month's payroll file is
imported. Each voucher's `payment:` block states its own employee's transaction,
and its two `remittance:` blocks state the month's one MPF transaction.
"""

import calendar
import re
from datetime import date
from fractions import Fraction

from click.testing import CliRunner

from tests.conftest import _run

EMPLOYEES = [f'B{number:02d}' for number in range(1, 11)]


def _the_three_months(today):
    """Next month, next month + 1 and next month + 2: each month's label, last day and the 10th of the month after."""
    months = []
    year, month = today.year, today.month
    for _ in range(3):
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        after = (year + 1, 1) if month == 12 else (year, month + 1)
        months.append((f'{year:04d}-{month:02d}',
                       date(year, month, calendar.monthrange(year, month)[1]),
                       date(*after, 10)))
    return months


MONTHS = _the_three_months(date.today())

ACCOUNTS = ''.join(
    f'2026-01-01 open {path}\n\ttype: "{kind}"\n'
    f'\tcommodity.namespace: "CURRENCY"\n\tcommodity.mnemonic: "HKD"\n'
    for path, kind in [
        ('Assets', 'Asset'), ('Assets:Bank', 'Bank'), ('Assets:Suspense', 'Asset'),
        ('Liabilities', 'Liability'),
        ('Liabilities:Salaries Payable', 'Payable'),
        ('Liabilities:MPF Payable', 'Liability'),
        ('Expenses', 'Expense'), ('Expenses:Salaries', 'Expense'),
        ('Expenses:MPF Employer Contribution', 'Expense')]) + """
company
\tname: "A Hong Kong Company Paying Ten Employees"
\tbase_currency: "HKD"
""" + ''.join(f"""
employee "{employee}"
\tname: "Employee {employee}"
\tcurrency: HKD
""" for employee in EMPLOYEES)


def _guid(month, what, part):
    """32 hex digits: the month, the employee (`01`..`10`) or `ff` for the MPF transaction, and the part."""
    return f'{month}{what}{"0" * 28}{part}'


def _bank_transactions(month):
    """The month's eleven bank transactions, each with its other split on Assets:Suspense."""
    label, last_day, tenth = MONTHS[month]
    text = ''.join(f"""
{last_day} * "Salary: {employee}"
\tguid: "{_guid(month, employee[1:], 1)}"
\tAssets:Bank -19000.00 HKD
\t\tguid: "{_guid(month, employee[1:], 2)}"
\tAssets:Suspense 19000.00 HKD
""" for employee in EMPLOYEES)
    return text + f"""
{tenth} * "MPF contribution: {label}"
\tguid: "{_guid(month, 'ff', 1)}"
\tAssets:Bank -20000.00 HKD
\t\tguid: "{_guid(month, 'ff', 2)}"
\tAssets:Suspense 20000.00 HKD
"""


def _payroll(month):
    """The month's payroll file: each employee's salary, accrued once, stating the transactions that paid it."""
    label, last_day, _ = MONTHS[month]
    return ''.join(f"""
expense_voucher "EXP-{label}-{employee}"
\temployee_id: "{employee}"
\tcurrency: HKD
\tdate_opened: {last_day}
\tentry:
\t\tdate: {last_day}
\t\tdescription: "{label} salary, net pay"
\t\taccount: "Expenses:Salaries"
\t\tquantity: 1
\t\tprice: 19000.00
\t\ttaxable: false
\tremittance:
\t\tdescription: "MPF, employee's contribution"
\t\tamount: 1000.00
\t\texpense_account: "Expenses:Salaries"
\t\tliability_account: "Liabilities:MPF Payable"
\t\ttxn_guid: "{_guid(month, 'ff', 1)}"
\tremittance:
\t\tdescription: "MPF, employer's contribution"
\t\tamount: 1000.00
\t\texpense_account: "Expenses:MPF Employer Contribution"
\t\tliability_account: "Liabilities:MPF Payable"
\t\ttxn_guid: "{_guid(month, 'ff', 1)}"
\tposted:
\t\tdate: {last_day}
\t\tdue: {last_day}
\t\tap_account: "Liabilities:Salaries Payable"
\t\tmemo: "{label} salary: {employee}"
\t\taccumulate: true
\tpayment:
\t\tdate: {last_day}
\t\tamount: 19000.00
\t\tbank_account: "Assets:Bank"
\t\ttxn_guid: "{_guid(month, employee[1:], 1)}"
""" for employee in EMPLOYEES)


def _import(book, tmp_path, name, text, *flags):
    ledger = tmp_path / name
    ledger.write_text(text)
    done = _run(CliRunner(), 'import', str(book), str(ledger), *flags)
    assert done.exit_code == 0 and 'Errors:       0' in done.output, done.output
    return done.output


def _balances(book, on):
    """Every account's balance on a day, as `account-balance` prints it."""
    done = _run(CliRunner(), 'account-balance', str(book), '--as-of', on.isoformat())
    assert done.exit_code == 0, done.output
    return {account: Fraction(amount) for account, amount in
            re.findall(r'^\s+(\S[^\n]*?)\s+(-?\d+(?:\.\d+)?) HKD$', done.output, re.M)}


def _the_book(tmp_path):
    book = tmp_path / 'payroll.gnucash'
    _import(book, tmp_path, 'accounts.txt', ACCOUNTS, '--new', '--include-business-objects')
    for month in range(3):
        _import(book, tmp_path, f'bank-{month}.txt', _bank_transactions(month))
        out = _import(book, tmp_path, f'payroll-{month}.txt', _payroll(month),
                      '--include-business-objects')
        assert 'Expense vouchers: 10 created' in out, out
        assert 'Remittance transactions: 1 linked' in out, out
    return book


def test_each_month_end_owes_the_mpf_trustee_and_books_the_month_s_cost(tmp_path):
    book = _the_book(tmp_path)
    for month, (_, last_day, _) in enumerate(MONTHS, start=1):
        held = _balances(book, last_day)
        assert held['Liabilities:Salaries Payable'] == 0
        assert held['Liabilities:MPF Payable'] == Fraction(-20000)
        assert held['Expenses:Salaries'] == 200000 * month
        assert held['Expenses:MPF Employer Contribution'] == 10000 * month
        assert held['Assets:Bank'] == -190000 * month - 20000 * (month - 1)
        assert held['Assets:Suspense'] == 0


def test_after_the_third_mpf_payment_everything_owed_is_paid(tmp_path):
    book = _the_book(tmp_path)
    held = _balances(book, MONTHS[-1][2])
    assert held['Assets:Bank'] == Fraction(-630000)
    assert held['Assets:Suspense'] == 0
    assert held['Liabilities:Salaries Payable'] == 0
    assert held['Liabilities:MPF Payable'] == 0
    assert held['Expenses:Salaries'] == 600000
    assert held['Expenses:MPF Employer Contribution'] == 30000


def test_each_mpf_payment_is_one_transaction_of_two_splits(tmp_path):
    book = _the_book(tmp_path)
    ledger = tmp_path / 'exported.txt'
    done = _run(CliRunner(), 'export', str(book), str(ledger), '--include-business-objects')
    assert done.exit_code == 0, done.output
    text = ledger.read_text()
    for month in range(3):
        block = re.search(rf'^\S[^\n]*\n\tguid: "{_guid(month, "ff", 1)}"\n(?:\t[^\n]*\n)*',
                          text, re.M).group(0)
        splits = re.findall(r'^\t(Assets:\S+|Liabilities:[^\n]+?) (-?[\d.]+) HKD$', block, re.M)
        assert sorted(splits) == [('Assets:Bank', '-20000.00'),
                                  ('Liabilities:MPF Payable', '20000.00')], block
        # The bank split the bank feed brought in, kept.
        assert f'guid: "{_guid(month, "ff", 2)}"' in block, block


def test_the_export_imported_into_a_new_book_is_the_same_book(tmp_path):
    book = _the_book(tmp_path)
    ledger = tmp_path / 'exported.txt'
    assert _run(CliRunner(), 'export', str(book), str(ledger),
                '--include-business-objects').exit_code == 0
    again = tmp_path / 'again.gnucash'
    _import(again, tmp_path, 'whole.txt', ledger.read_text(), '--new',
            '--include-business-objects')
    for _, last_day, tenth in MONTHS:
        assert _balances(again, last_day) == _balances(book, last_day)
        assert _balances(again, tenth) == _balances(book, tenth)
    out = _import(book, tmp_path, 'whole-again.txt', ledger.read_text(),
                  '--include-business-objects')
    assert 'Expense vouchers: 0 created, 0 updated, 30 unchanged' in out, out
    assert 'Remittance transactions: 0 linked, 3 unchanged' in out, out
