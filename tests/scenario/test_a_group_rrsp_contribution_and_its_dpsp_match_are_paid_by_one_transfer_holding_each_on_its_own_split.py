"""Three Canadian employees' Group RRSP contributions and the employer's DPSP match are paid by one transfer to the plan provider, holding each on its own split, for three months (Q-062).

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

C01 earns 6,000.00 CAD a month, C02 5,000.00 CAD and C03 10,325.00 CAD. Each
contributes 5% of salary to the Group RRSP, deducted from the salary: 300.00,
250.00 and 516.25 CAD, 1,066.25 CAD in all. The employer matches into the
DPSP, 1:1 (300.00, 250.00 and 516.25 CAD, 1,066.25 in all) or 1:2 (600.00,
500.00 and 1,032.50 CAD, 2,132.50 in all). CPP, EI and income tax are left
out: they are paid to the CRA by a transfer of their own, which
`test_ten_canadian_employees_are_paid_one_by_one_and_their_cra_remittance_in_one_payment.py`
states. Each month:

- on the month's last day, each employee's salary accrual is posted, and each
  employee is paid the salary less the Group RRSP contribution, 5,700.00,
  4,750.00 and 9,808.75 CAD, by a transaction of its own, booked on
  Expenses:Salaries as a book kept on the cash basis records it;
- on the 15th of the month after, one transfer to the plan provider pays both:
  the bank -2,132.50 CAD at 1:1 or -3,198.75 CAD at 1:2, Expenses:Salaries
  +1,066.25 CAD for the employees' contributions, and Expenses:DPSP Employer
  Contributions +1,066.25 CAD or +2,132.50 CAD for the match.

Each salary accrual states the Group RRSP contribution with `txn_split_guid:`
of the Expenses:Salaries split, owed on Liabilities:Group RRSP Contributions
Payable, and the match with that of the DPSP split, owed on Liabilities:DPSP
Contributions Payable.
"""

import calendar
import re
from datetime import date
from fractions import Fraction

import pytest
from click.testing import CliRunner

from tests.conftest import _run

SALARIES = 'Expenses:Salaries'
DPSP_EXPENSE = 'Expenses:DPSP Employer Contributions'
RRSP_PAYABLE = 'Liabilities:Group RRSP Contributions Payable'
DPSP_PAYABLE = 'Liabilities:DPSP Contributions Payable'

#: Each employee's monthly salary and Group RRSP contribution, 5% of it.
EMPLOYEES = {'C01': (Fraction('6000.00'), Fraction('300.00')),
             'C02': (Fraction('5000.00'), Fraction('250.00')),
             'C03': (Fraction('10325.00'), Fraction('516.25'))}
CONTRIBUTED = sum(rrsp for _, rrsp in EMPLOYEES.values())
NET_PAY = sum(salary - rrsp for salary, rrsp in EMPLOYEES.values())
GROSS = sum(salary for salary, _ in EMPLOYEES.values())

#: The DPSP match: the employer's contribution for each 1 the employee contributes.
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
    f'\tcommodity.namespace: "CURRENCY"\n\tcommodity.mnemonic: "CAD"\n'
    for path, kind in [
        ('Assets', 'Asset'), ('Assets:Bank', 'Bank'),
        ('Liabilities', 'Liability'), ('Liabilities:Salaries Payable', 'Payable'),
        (RRSP_PAYABLE, 'Liability'), (DPSP_PAYABLE, 'Liability'),
        ('Expenses', 'Expense'), (SALARIES, 'Expense'), (DPSP_EXPENSE, 'Expense')]) + """
company
\tname: "A Canadian Company Matching Group RRSP Contributions into a DPSP"
\tbase_currency: "CAD"
""" + ''.join(f"""
employee "{employee}"
\tname: "Employee {employee}"
\tcurrency: CAD
""" for employee in EMPLOYEES)


def _guid(month, what, part):
    """32 hex digits: `b`, the month, the employee (`01`, `02`) or `ff` for the plan provider's transfer, and the split."""
    return f'b{month}{what}{"0" * 27}{part}'


def _money(amount):
    """A figure of whole cents as the ledger writes it, exactly: `-1816.82`."""
    cents = amount * 100
    assert cents.denominator == 1, amount
    sign, cents = ('-' if cents < 0 else ''), abs(cents.numerator)
    return f'{sign}{cents // 100}.{cents % 100:02d}'


def _bank_transactions(month, match):
    """The month's net pay transactions and its transfer to the plan provider, as the bank brings them in."""
    label, last_day, fifteenth = MONTHS[month]
    text = ''.join(f"""
{last_day} * "Salary: {employee}"
\tguid: "{_guid(month, employee[1:], 1)}"
\tAssets:Bank -{_money(salary - rrsp)} CAD
\t{SALARIES} {_money(salary - rrsp)} CAD
\t\tguid: "{_guid(month, employee[1:], 2)}"
""" for employee, (salary, rrsp) in EMPLOYEES.items())
    return text + f"""
{fifteenth} * "Group RRSP and DPSP contributions: {label}"
\tguid: "{_guid(month, 'ff', 1)}"
\tAssets:Bank -{_money(CONTRIBUTED * (1 + match))} CAD
\t\tguid: "{_guid(month, 'ff', 2)}"
\t{SALARIES} {_money(CONTRIBUTED)} CAD
\t\tguid: "{_guid(month, 'ff', 3)}"
\t{DPSP_EXPENSE} {_money(CONTRIBUTED * match)} CAD
\t\tguid: "{_guid(month, 'ff', 4)}"
"""


def _payroll(month, match):
    """The month's three salary accruals, each stating its two contributions and the split each was paid from."""
    label, last_day, _ = MONTHS[month]
    return ''.join(f"""
expense_voucher "SAL-{label}-{employee}"
\temployee_id: "{employee}"
\tcurrency: CAD
\tdate_opened: {last_day}
\tentry:
\t\tdate: {last_day}
\t\tdescription: "{label} salary, less the Group RRSP contribution"
\t\taccount: "{SALARIES}"
\t\tquantity: 1
\t\tprice: {_money(salary - rrsp)}
\t\ttaxable: false
\tremittance:
\t\tdescription: "Group RRSP, employee's contribution"
\t\tamount: {_money(rrsp)}
\t\texpense_account: "{SALARIES}"
\t\tliability_account: "{RRSP_PAYABLE}"
\t\ttxn_guid: "{_guid(month, 'ff', 1)}"
\t\ttxn_split_guid: "{_guid(month, 'ff', 3)}"
\tremittance:
\t\tdescription: "DPSP, employer's match"
\t\tamount: {_money(rrsp * match)}
\t\texpense_account: "{DPSP_EXPENSE}"
\t\tliability_account: "{DPSP_PAYABLE}"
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
\t\tamount: {_money(salary - rrsp)}
\t\tbank_account: "Assets:Bank"
\t\ttxn_guid: "{_guid(month, employee[1:], 1)}"
\t\ttxn_split_guid: "{_guid(month, employee[1:], 2)}"
""" for employee, (salary, rrsp) in EMPLOYEES.items())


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
def test_each_month_end_owes_both_contributions_and_the_transfer_pays_them(tmp_path, match):
    book = _the_book(tmp_path, match)
    paid_out = NET_PAY + CONTRIBUTED * (1 + match)
    for month, (_, last_day, fifteenth) in enumerate(MONTHS, start=1):
        owed = _balances(book, last_day)
        assert owed[SALARIES] == GROSS * month
        assert owed[DPSP_EXPENSE] == CONTRIBUTED * match * month
        assert owed[RRSP_PAYABLE] == -CONTRIBUTED
        assert owed[DPSP_PAYABLE] == -CONTRIBUTED * match
        assert owed['Liabilities:Salaries Payable'] == 0
        assert owed['Assets:Bank'] == -NET_PAY * month - CONTRIBUTED * (1 + match) * (month - 1)
        paid = _balances(book, fifteenth)
        assert paid[SALARIES] == GROSS * month
        assert paid[DPSP_EXPENSE] == CONTRIBUTED * match * month
        assert paid[RRSP_PAYABLE] == 0
        assert paid[DPSP_PAYABLE] == 0
        assert paid['Assets:Bank'] == -paid_out * month


@pytest.mark.parametrize('match', MATCHES)
def test_each_transfer_holds_each_contribution_on_its_own_payable(tmp_path, match):
    book = _the_book(tmp_path, match)
    text = _export(book, tmp_path)
    for month in range(3):
        block = re.search(rf'^\S[^\n]*\n\tguid: "{_guid(month, "ff", 1)}"\n(?:\t[^\n]*\n)*',
                          text, re.M).group(0)
        splits = re.findall(r'^\t(\S[^\n]*?) (-?[\d.]+) CAD\n\t\tguid: "(\w+)"', block, re.M)
        bank, rrsp, dpsp = TRANSFERS[match]
        assert sorted(splits) == sorted([
            ('Assets:Bank', bank, _guid(month, 'ff', 2)),
            (RRSP_PAYABLE, rrsp, _guid(month, 'ff', 3)),
            (DPSP_PAYABLE, dpsp, _guid(month, 'ff', 4))]), block


#: Each transfer after the link, worked out by hand: the bank, Group RRSP and DPSP.
TRANSFERS = {1: ('-2132.50', '1066.25', '1066.25'), 2: ('-3198.75', '1066.25', '2132.50')}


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
