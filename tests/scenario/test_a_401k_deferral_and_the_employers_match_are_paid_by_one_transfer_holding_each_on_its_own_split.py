"""Three US employees' 401(k) deferrals and the employer's match are paid by one transfer to the plan's trustee, holding each on its own split, for three months (Q-062).

The author's case, stated on 2026-12-25 after another user's MPF transfer could
not be linked, and recorded in
`docs/issues/Q-062-a-remittance-transfer-holding-the-employees-and-the-employers-contributions-on-two-splits-could-not-be-linked.md`:

> For Canada and US, there can be 401k match / RRSP DPSP match, which deduct
> some from salary and employer contriubte additional money

> the match tests should cover 1:1 match, and 1 employee amount : 2 employer
> amount, in short 1:2 match

and every test of employees runs three months: "next month, next month + 1,
next month + 2", counted from the day the test runs. The author then asked
for an employee to be added whose salary is not a round figure: "you need to
include some numbers, such as 10325 CAD salary 9899.77 USD salary".

U01 earns 8,000.00 USD a month, U02 6,000.00 USD and U03 9,899.77 USD. Each
defers 5% of salary into the 401(k), deducted from the salary and rounded to
the cent: 400.00, 300.00 and 494.99 USD (from 494.9885), 1,194.99 USD in all.
The employer matches 1:1 (400.00, 300.00 and 494.99 USD, 1,194.99 in all) or
1:2 (800.00, 600.00 and 989.98 USD, 2,389.98 in all). Federal income tax,
Social Security and Medicare are left out: they are deposited with the IRS
separately, and this case is the 401(k). Each month:

- on the month's last day, each employee's salary accrual is posted, and each
  employee is paid the salary less the deferral, 7,600.00, 5,700.00 and
  9,404.78 USD, by a transaction of its own, booked on Expenses:Salaries as a
  book kept on the cash basis records it;
- on the 15th of the month after, one transfer to the plan's trustee pays
  both: the bank -2,389.98 USD at 1:1 or -3,584.97 USD at 1:2,
  Expenses:Salaries +1,194.99 USD for the deferrals, and Expenses:401(k)
  Employer Match +1,194.99 USD or +2,389.98 USD for the match.

Both are owed on one account, Liabilities:401(k) Contributions Payable. Each
salary accrual states the deferral with `txn_split_guid:` of the
Expenses:Salaries split, and the match with that of the match's split.
"""

import calendar
import re
from datetime import date
from fractions import Fraction

import pytest
from click.testing import CliRunner

from tests.conftest import _run

SALARIES = 'Expenses:Salaries'
MATCH_EXPENSE = 'Expenses:401(k) Employer Match'
PAYABLE = 'Liabilities:401(k) Contributions Payable'

#: Each employee's monthly salary and 401(k) deferral, 5% of it to the cent.
EMPLOYEES = {'U01': (Fraction('8000.00'), Fraction('400.00')),
             'U02': (Fraction('6000.00'), Fraction('300.00')),
             'U03': (Fraction('9899.77'), Fraction('494.99'))}
DEFERRED = sum(deferral for _, deferral in EMPLOYEES.values())
NET_PAY = sum(salary - deferral for salary, deferral in EMPLOYEES.values())
GROSS = sum(salary for salary, _ in EMPLOYEES.values())

#: The match: the employer's contribution for each 1 the employee defers.
MATCHES = [1, 2]


def _the_three_months(today):
    """Next month, next month + 1 and next month + 2: each month's label, last day, and the 15th of the month after."""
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
    f'\tcommodity.namespace: "CURRENCY"\n\tcommodity.mnemonic: "USD"\n'
    for path, kind in [
        ('Assets', 'Asset'), ('Assets:Bank', 'Bank'),
        ('Liabilities', 'Liability'), ('Liabilities:Salaries Payable', 'Payable'),
        (PAYABLE, 'Liability'),
        ('Expenses', 'Expense'), (SALARIES, 'Expense'), (MATCH_EXPENSE, 'Expense')]) + """
company
\tname: "A US Company Matching 401(k) Deferrals"
\tbase_currency: "USD"
""" + ''.join(f"""
employee "{employee}"
\tname: "Employee {employee}"
\tcurrency: USD
""" for employee in EMPLOYEES)


def _guid(month, what, part):
    """32 hex digits: `a`, the month, the employee (`01`, `02`) or `ff` for the trustee's transfer, and the split."""
    return f'a{month}{what}{"0" * 27}{part}'


def _money(amount):
    """A figure of whole cents as the ledger writes it, exactly: `-2389.98`."""
    cents = amount * 100
    assert cents.denominator == 1, amount
    sign, cents = ('-' if cents < 0 else ''), abs(cents.numerator)
    return f'{sign}{cents // 100}.{cents % 100:02d}'


def _bank_transactions(month, match):
    """The month's net pay transactions and its transfer to the plan's trustee, as the bank brings them in."""
    label, last_day, fifteenth = MONTHS[month]
    text = ''.join(f"""
{last_day} * "Salary: {employee}"
\tguid: "{_guid(month, employee[1:], 1)}"
\tAssets:Bank -{_money(salary - deferral)} USD
\t{SALARIES} {_money(salary - deferral)} USD
\t\tguid: "{_guid(month, employee[1:], 2)}"
""" for employee, (salary, deferral) in EMPLOYEES.items())
    return text + f"""
{fifteenth} * "401(k) contributions: {label}"
\tguid: "{_guid(month, 'ff', 1)}"
\tAssets:Bank -{_money(DEFERRED * (1 + match))} USD
\t\tguid: "{_guid(month, 'ff', 2)}"
\t{SALARIES} {_money(DEFERRED)} USD
\t\tguid: "{_guid(month, 'ff', 3)}"
\t{MATCH_EXPENSE} {_money(DEFERRED * match)} USD
\t\tguid: "{_guid(month, 'ff', 4)}"
"""


def _payroll(month, match):
    """The month's three salary accruals, each stating the deferral and the match and the split each was paid from."""
    label, last_day, _ = MONTHS[month]
    return ''.join(f"""
expense_voucher "SAL-{label}-{employee}"
\temployee_id: "{employee}"
\tcurrency: USD
\tdate_opened: {last_day}
\tentry:
\t\tdate: {last_day}
\t\tdescription: "{label} salary, less the 401(k) deferral"
\t\taccount: "{SALARIES}"
\t\tquantity: 1
\t\tprice: {_money(salary - deferral)}
\t\ttaxable: false
\tremittance:
\t\tdescription: "401(k), employee's deferral"
\t\tamount: {_money(deferral)}
\t\texpense_account: "{SALARIES}"
\t\tliability_account: "{PAYABLE}"
\t\ttxn_guid: "{_guid(month, 'ff', 1)}"
\t\ttxn_split_guid: "{_guid(month, 'ff', 3)}"
\tremittance:
\t\tdescription: "401(k), employer's match"
\t\tamount: {_money(deferral * match)}
\t\texpense_account: "{MATCH_EXPENSE}"
\t\tliability_account: "{PAYABLE}"
\t\ttxn_guid: "{_guid(month, 'ff', 1)}"
\t\ttxn_split_guid: "{_guid(month, 'ff', 4)}"
\tposted:
\t\tdate: {last_day}
\t\tdue: {last_day}
\t\tap_account: "Liabilities:Salaries Payable"
\t\tmemo: "{label} salary: {employee}"
\t\taccumulate: true
\tpayment:
\t\tdate: {last_day}
\t\tamount: {_money(salary - deferral)}
\t\tbank_account: "Assets:Bank"
\t\ttxn_guid: "{_guid(month, employee[1:], 1)}"
\t\ttxn_split_guid: "{_guid(month, employee[1:], 2)}"
""" for employee, (salary, deferral) in EMPLOYEES.items())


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
            re.findall(r'^\s+(\S[^\n]*?)\s+(-?\d+(?:\.\d+)?) USD$', done.output, re.M)}


def _the_book(tmp_path, match):
    book = tmp_path / 'plan.gnucash'
    _import(book, tmp_path, 'accounts.txt', ACCOUNTS, '--new', '--include-business-objects')
    for month in range(3):
        _import(book, tmp_path, f'bank-{month}.txt', _bank_transactions(month, match))
        out = _import(book, tmp_path, f'payroll-{month}.txt', _payroll(month, match),
                      '--include-business-objects')
        assert 'Expense vouchers: 3 created' in out, out
        assert 'Remittance transactions: 1 linked' in out, out
    return book


def _export(book, tmp_path):
    ledger = tmp_path / 'exported.txt'
    done = _run(CliRunner(), 'export', str(book), str(ledger), '--include-business-objects')
    assert done.exit_code == 0, done.output
    return ledger.read_text()


@pytest.mark.parametrize('match', MATCHES)
def test_each_month_end_owes_the_deferrals_and_the_match_and_the_transfer_pays_them(
        tmp_path, match):
    book = _the_book(tmp_path, match)
    sent = DEFERRED * (1 + match)
    for month, (_, last_day, fifteenth) in enumerate(MONTHS, start=1):
        owed = _balances(book, last_day)
        assert owed[SALARIES] == GROSS * month
        assert owed[MATCH_EXPENSE] == DEFERRED * match * month
        assert owed[PAYABLE] == -sent
        assert owed['Liabilities:Salaries Payable'] == 0
        assert owed['Assets:Bank'] == -NET_PAY * month - sent * (month - 1)
        paid = _balances(book, fifteenth)
        assert paid[SALARIES] == GROSS * month
        assert paid[MATCH_EXPENSE] == DEFERRED * match * month
        assert paid[PAYABLE] == 0
        assert paid['Assets:Bank'] == -(NET_PAY + sent) * month


@pytest.mark.parametrize('match', MATCHES)
def test_each_transfer_holds_the_deferrals_and_the_match_on_the_payable(tmp_path, match):
    book = _the_book(tmp_path, match)
    text = _export(book, tmp_path)
    for month in range(3):
        block = re.search(rf'^\S[^\n]*\n\tguid: "{_guid(month, "ff", 1)}"\n(?:\t[^\n]*\n)*',
                          text, re.M).group(0)
        splits = re.findall(r'^\t(\S[^\n]*?) (-?[\d.]+) USD\n\t\tguid: "(\w+)"', block, re.M)
        bank, deferrals, matched = TRANSFERS[match]
        assert sorted(splits) == sorted([
            ('Assets:Bank', bank, _guid(month, 'ff', 2)),
            (PAYABLE, deferrals, _guid(month, 'ff', 3)),
            (PAYABLE, matched, _guid(month, 'ff', 4))]), block


#: Each transfer after the link, worked out by hand: the bank, the deferrals and the match.
TRANSFERS = {1: ('-2389.98', '1194.99', '1194.99'), 2: ('-3584.97', '1194.99', '2389.98')}


@pytest.mark.parametrize('match', MATCHES)
def test_the_export_imported_into_a_new_book_is_the_same_book(tmp_path, match):
    book = _the_book(tmp_path, match)
    text = _export(book, tmp_path)
    again = tmp_path / 'again.gnucash'
    _import(again, tmp_path, 'whole.txt', text, '--new', '--include-business-objects')
    for _, last_day, fifteenth in MONTHS:
        assert _balances(again, last_day) == _balances(book, last_day)
        assert _balances(again, fifteenth) == _balances(book, fifteenth)
    out = _import(book, tmp_path, 'whole-again.txt', text, '--include-business-objects')
    assert 'Expense vouchers: 0 created, 0 updated, 9 unchanged' in out, out
    assert 'Remittance transactions: 0 linked, 3 unchanged' in out, out
