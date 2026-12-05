"""A payroll provider is paid each month's accrued payroll in one transaction, through one virtual employee, for three months (Q-060).

The author's case, stated on 2026-12-04 in
`docs/issues/Q-060-accrue-and-pay-employees-salaries-through-expense-vouchers.md`,
"Case 2, payroll provider". A company sends its payroll provider one amount a
month, 16,000.00 CAD, and the provider pays the employees and the CRA out of
it. The author:

> not drop, it is still supported as 1 record, but no additional details

> it can still be accrual, why not have a virtual employee, as a
> representation of all employee?

and asked that every test of the feature run three months: "next month, next
month + 1, next month + 2", counted from the day the test runs.

One virtual employee, PAYROLL, stands for all the employees the provider
pays. Each month:

- on the month's last day, the month's whole payroll is accrued as PAYROLL's
  expense voucher: Expenses:Salaries +16,000.00 and Salaries Payable
  -16,000.00;
- on the 15th of the month after, one bank transaction of 16,000.00 pays the
  provider.

The bank transaction is imported first, with its other split on
`Assets:Suspense`, and the voucher's `payment:` block states it.
"""

import calendar
import re
from datetime import date
from fractions import Fraction

from click.testing import CliRunner

from tests.conftest import _run


def _the_three_months(today):
    """Next month, next month + 1 and next month + 2: each month's label, last day and the 15th of the month after."""
    months = []
    year, month = today.year, today.month
    for _ in range(3):
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        after = (year + 1, 1) if month == 12 else (year, month + 1)
        months.append((f'{year:04d}-{month:02d}',
                       date(year, month, calendar.monthrange(year, month)[1]),
                       date(*after, 15)))
    return months


MONTHS = _the_three_months(date.today())

ACCOUNTS = ''.join(
    f'2026-01-01 open {path}\n\ttype: "{kind}"\n'
    f'\tcommodity.namespace: "CURRENCY"\n\tcommodity.mnemonic: "CAD"\n'
    for path, kind in [
        ('Assets', 'Asset'), ('Assets:Bank', 'Bank'), ('Assets:Suspense', 'Asset'),
        ('Liabilities', 'Liability'),
        ('Liabilities:Salaries Payable', 'Payable'),
        ('Expenses', 'Expense'), ('Expenses:Salaries', 'Expense')]) + """
employee "PAYROLL"
\tname: "All employees, paid through the payroll provider"
\tcurrency: CAD
"""


def _guid(month, part):
    return f'd{month}{"0" * 29}{part}'


def _the_bank_transaction(month):
    label, _, fifteenth = MONTHS[month]
    return f"""
{fifteenth} * "Payroll provider: {label}"
\tguid: "{_guid(month, 1)}"
\tAssets:Bank -16000.00 CAD
\t\tguid: "{_guid(month, 2)}"
\tAssets:Suspense 16000.00 CAD
"""


def _payroll(month):
    label, last_day, fifteenth = MONTHS[month]
    return f"""
expense_voucher "EXP-{label}-PAYROLL"
\temployee_id: "PAYROLL"
\tcurrency: CAD
\tdate_opened: {last_day}
\tentry:
\t\tdate: {last_day}
\t\tdescription: "{label} payroll"
\t\taccount: "Expenses:Salaries"
\t\tquantity: 1
\t\tprice: 16000.00
\t\ttaxable: false
\tposted:
\t\tdate: {last_day}
\t\tdue: {fifteenth}
\t\tap_account: "Liabilities:Salaries Payable"
\t\tmemo: "{label} payroll"
\t\taccumulate: true
\tpayment:
\t\tdate: {fifteenth}
\t\tamount: 16000.00
\t\tbank_account: "Assets:Bank"
\t\ttxn_guid: "{_guid(month, 1)}"
"""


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
            re.findall(r'^\s+(\S[^\n]*?)\s+(-?\d+(?:\.\d+)?) CAD$', done.output, re.M)}


def _the_book(tmp_path):
    book = tmp_path / 'payroll.gnucash'
    _import(book, tmp_path, 'accounts.txt', ACCOUNTS, '--new', '--include-business-objects')
    for month in range(3):
        _import(book, tmp_path, f'bank-{month}.txt', _the_bank_transaction(month))
        out = _import(book, tmp_path, f'payroll-{month}.txt', _payroll(month),
                      '--include-business-objects')
        assert 'Expense vouchers: 1 created' in out, out
    return book


def test_each_month_end_owes_the_month_s_payroll_and_books_its_cost(tmp_path):
    book = _the_book(tmp_path)
    for month, (_, last_day, _) in enumerate(MONTHS, start=1):
        held = _balances(book, last_day)
        assert held['Liabilities:Salaries Payable'] == -16000
        assert held['Expenses:Salaries'] == 16000 * month
        assert held['Assets:Bank'] == -16000 * (month - 1)
        assert held['Assets:Suspense'] == 0


def test_after_the_third_payment_nothing_is_owed(tmp_path):
    book = _the_book(tmp_path)
    held = _balances(book, MONTHS[-1][2])
    assert held['Assets:Bank'] == -48000
    assert held['Assets:Suspense'] == 0
    assert held['Liabilities:Salaries Payable'] == 0
    assert held['Expenses:Salaries'] == 48000


def test_the_export_imported_into_a_new_book_is_the_same_book(tmp_path):
    book = _the_book(tmp_path)
    ledger = tmp_path / 'exported.txt'
    assert _run(CliRunner(), 'export', str(book), str(ledger),
                '--include-business-objects').exit_code == 0
    text = ledger.read_text()
    assert 'employee "PAYROLL"' in text and 'expense_voucher "EXP-' in text, text
    again = tmp_path / 'again.gnucash'
    _import(again, tmp_path, 'whole.txt', text, '--new', '--include-business-objects')
    for _, last_day, fifteenth in MONTHS:
        assert _balances(again, last_day) == _balances(book, last_day)
        assert _balances(again, fifteenth) == _balances(book, fifteenth)
    out = _import(book, tmp_path, 'whole-again.txt', text, '--include-business-objects')
    assert 'Expense vouchers: 0 created, 0 updated, 3 unchanged' in out, out
