"""An MPF transfer holding the employees' contributions on one split and the employer's on another is linked to two employees' salary accruals, for three months (Q-062).

Reported to the author by another user on 2026-12-25, and recorded in
`docs/issues/Q-062-a-remittance-transfer-holding-the-employees-and-the-employers-contributions-on-two-splits-could-not-be-linked.md`.
Two employees earn 20,000.00 HKD and 19,000.00 HKD a month, and each side
contributes 5% to the MPF: 1,000.00 + 950.00 = 1,950.00 HKD deducted from the
salaries, and 1,950.00 HKD from the employer. Their book is kept on the cash
basis, so the bank brought the MPF transfer in as:

    2027-04-10 * "FPS transfer to the MPF trustee"
        ZA Bank Chequing 0001 -3900.00 HKD
        Expenses:…:Wages and salaries:Staff salaries 1950.00 HKD
        Expenses:…:Mandatory provident fund contribution 1950.00 HKD
        ZA Bank Chequing 0001 -1.00 HKD
        Expenses:Other expenses, by nature:Bank charges 1.00 HKD

They linked the Mandatory provident fund contribution split to the two
salary accruals' employer's contributions, which the import did, and then the
Staff salaries split to the employees' contributions, which it refused:

    Error: remittance transaction b6f10000000000000000000000000001 already
    holds 1950.00 on …:MPF contributions payable, and the remittances stating
    it add up to 3900.00 on …:MPF contributions payable

The author asked for it to be fixed, with this case as a scenario test, and
that every test of employees run three months: "next month, next month + 1,
next month + 2", counted from the day the test runs. Each month:

- on the month's last day, each employee's salary accrual is posted, and each
  employee's net pay, 19,000.00 and 18,050.00 HKD, is paid by a transaction of
  its own, booked on Staff salaries as the bank brings it in;
- on the 10th of the month after, the MPF transfer above.

Each salary accrual states the employee's contribution with `txn_split_guid:`
of the Staff salaries split, and the employer's with that of the Mandatory
provident fund contribution split. It is run both ways: the four remittances
linked in one import, and as the user did, the employer's first and then the
employees'.
"""

import calendar
import re
from datetime import date
from fractions import Fraction

import pytest
from click.testing import CliRunner

from tests.conftest import _run

BANKS = 'Assets:Current assets:Cash and cash equivalents:Cash:Balances with banks'
BANK = f'{BANKS}:ZA Bank Chequing 0001'
STAFF_SALARIES = 'Expenses:Employee benefits expense:Wages and salaries:Staff salaries'
MPF_CONTRIBUTION = ('Expenses:Employee benefits expense:Post-employment benefit expense, '
                    'defined contribution plans:Mandatory provident fund contribution')
BANK_CHARGES = 'Expenses:Other expenses, by nature:Bank charges'
ACCRUALS = ('Liabilities:Current liabilities:Trade and other current payables:'
            'Accruals classified as current:Short-term employee benefits accruals')
MPF_PAYABLE = f'{ACCRUALS}:MPF contributions payable'
SALARIES_PAYABLE = f'{ACCRUALS}:Salaries payable'

#: Each employee's monthly salary and MPF contribution, deducted and matched.
EMPLOYEES = {'H01': (Fraction(20000), Fraction(1000)), 'H02': (Fraction(19000), Fraction(950))}


def _the_three_months(today):
    """Next month, next month + 1 and next month + 2: each month's label, last day, and the 10th of the month after."""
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


def _accounts():
    kinds = {BANK: 'Bank', SALARIES_PAYABLE: 'Payable'}
    opened = []
    for leaf in (BANK, MPF_PAYABLE, SALARIES_PAYABLE, STAFF_SALARIES, MPF_CONTRIBUTION,
                 BANK_CHARGES):
        parts = leaf.split(':')
        for depth in range(1, len(parts) + 1):
            path = ':'.join(parts[:depth])
            if path not in opened:
                opened.append(path)
    text = ''
    for path in opened:
        kind = kinds.get(path, {'Assets': 'Asset', 'Liabilities': 'Liability',
                                'Expenses': 'Expense'}[path.split(':')[0]])
        text += (f'2026-01-01 open {path}\n\ttype: "{kind}"\n'
                 f'\tcommodity.namespace: "CURRENCY"\n\tcommodity.mnemonic: "HKD"\n')
    text += '\ncompany\n\tname: "A Hong Kong Company on the Cash Basis"\n\tbase_currency: "HKD"\n'
    return text + ''.join(f'\nemployee "{employee}"\n\tname: "Employee {employee}"\n'
                          f'\tcurrency: HKD\n' for employee in EMPLOYEES)


def _guid(month, what, part):
    """32 hex digits: `d`, the month, the employee (`01`, `02`) or `ff` for the MPF transfer, and the split."""
    return f'd{month}{what}{"0" * 27}{part}'


def _money(amount):
    return f'{float(amount):.2f}'


def _bank_transactions(month):
    """The month's net pay transactions and its MPF transfer, as the bank brings them in."""
    label, last_day, tenth = MONTHS[month]
    text = ''.join(f"""
{last_day} * "Salary: {employee}"
\tguid: "{_guid(month, employee[1:], 1)}"
\t{BANK} -{_money(salary - mpf)} HKD
\t{STAFF_SALARIES} {_money(salary - mpf)} HKD
\t\tguid: "{_guid(month, employee[1:], 2)}"
""" for employee, (salary, mpf) in EMPLOYEES.items())
    return text + f"""
{tenth} * "FPS transfer to the MPF trustee: {label}"
\tguid: "{_guid(month, 'ff', 1)}"
\t{BANK} -3900.00 HKD
\t\tguid: "{_guid(month, 'ff', 2)}"
\t{STAFF_SALARIES} 1950.00 HKD
\t\tguid: "{_guid(month, 'ff', 3)}"
\t{MPF_CONTRIBUTION} 1950.00 HKD
\t\tguid: "{_guid(month, 'ff', 4)}"
\t{BANK} -1.00 HKD
\t\tguid: "{_guid(month, 'ff', 5)}"
\t{BANK_CHARGES} 1.00 HKD
\t\tguid: "{_guid(month, 'ff', 6)}"
"""


def _remittance(month, whose, amount, expense_account, split, linked):
    text = f"""\tremittance:
\t\tdescription: "MPF, {whose} contribution"
\t\tamount: {_money(amount)}
\t\texpense_account: "{expense_account}"
\t\tliability_account: "{MPF_PAYABLE}"
"""
    if linked:
        text += (f'\t\ttxn_guid: "{_guid(month, "ff", 1)}"\n'
                 f'\t\ttxn_split_guid: "{_guid(month, "ff", split)}"\n')
    return text


def _payroll(month, employees_linked=True):
    """The month's two salary accruals; the employees' contributions stated without the transfer where `employees_linked` is false."""
    label, last_day, tenth = MONTHS[month]
    return ''.join(f"""
expense_voucher "SAL-{label}-{employee}"
\temployee_id: "{employee}"
\tcurrency: HKD
\tdate_opened: {last_day}
\tentry:
\t\tdate: {last_day}
\t\tdescription: "{label} salary, net pay"
\t\taccount: "{STAFF_SALARIES}"
\t\tquantity: 1
\t\tprice: {_money(salary - mpf)}
\t\ttaxable: false
{_remittance(month, "employee's", mpf, STAFF_SALARIES, 3, employees_linked)}\
{_remittance(month, "employer's", mpf, MPF_CONTRIBUTION, 4, True)}\tposted:
\t\tdate: {last_day}
\t\tdue: {last_day}
\t\tap_account: "{SALARIES_PAYABLE}"
\t\tmemo: "{label} salary: {employee}"
\t\taccumulate: true
\tpayment:
\t\tdate: {last_day}
\t\tamount: {_money(salary - mpf)}
\t\tbank_account: "{BANK}"
\t\ttxn_guid: "{_guid(month, employee[1:], 1)}"
\t\ttxn_split_guid: "{_guid(month, employee[1:], 2)}"
""" for employee, (salary, mpf) in EMPLOYEES.items())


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


def _the_book(tmp_path, how):
    book = tmp_path / 'mpf.gnucash'
    _import(book, tmp_path, 'accounts.txt', _accounts(), '--new', '--include-business-objects')
    for month in range(3):
        _import(book, tmp_path, f'bank-{month}.txt', _bank_transactions(month))
        if how == 'in two imports':
            out = _import(book, tmp_path, f'employer-{month}.txt',
                          _payroll(month, employees_linked=False), '--include-business-objects')
            assert 'Expense vouchers: 2 created' in out, out
            assert 'Remittance transactions: 1 linked' in out, out
        out = _import(book, tmp_path, f'payroll-{month}.txt', _payroll(month),
                      '--include-business-objects')
        assert 'Remittance transactions: 1 linked' in out, out
    return book


def _export(book, tmp_path):
    ledger = tmp_path / 'exported.txt'
    done = _run(CliRunner(), 'export', str(book), str(ledger), '--include-business-objects')
    assert done.exit_code == 0, done.output
    return ledger.read_text()


HOW = ['in one import', 'in two imports']


@pytest.mark.parametrize('how', HOW)
def test_each_month_end_owes_the_mpf_and_the_transfer_pays_it(tmp_path, how):
    book = _the_book(tmp_path, how)
    for month, (_, last_day, tenth) in enumerate(MONTHS, start=1):
        owed = _balances(book, last_day)
        assert owed[STAFF_SALARIES] == 39000 * month
        assert owed[MPF_CONTRIBUTION] == 1950 * month
        assert owed[MPF_PAYABLE] == -3900
        assert owed[SALARIES_PAYABLE] == 0
        assert owed[BANK] == -37050 * month - 3901 * (month - 1)
        paid = _balances(book, tenth)
        assert paid[STAFF_SALARIES] == 39000 * month
        assert paid[MPF_CONTRIBUTION] == 1950 * month
        assert paid[MPF_PAYABLE] == 0
        assert paid[BANK_CHARGES] == month
        assert paid[BANK] == -40951 * month


@pytest.mark.parametrize('how', HOW)
def test_each_transfer_holds_both_contributions_on_mpf_contributions_payable(tmp_path, how):
    book = _the_book(tmp_path, how)
    text = _export(book, tmp_path)
    for month in range(3):
        block = re.search(rf'^\S[^\n]*\n\tguid: "{_guid(month, "ff", 1)}"\n(?:\t[^\n]*\n)*',
                          text, re.M).group(0)
        splits = re.findall(r'^\t(\S[^\n]*?) (-?[\d.]+) HKD\n\t\tguid: "(\w+)"', block, re.M)
        assert sorted(splits) == sorted([
            (BANK, '-3900.00', _guid(month, 'ff', 2)),
            (MPF_PAYABLE, '1950.00', _guid(month, 'ff', 3)),
            (MPF_PAYABLE, '1950.00', _guid(month, 'ff', 4)),
            (BANK, '-1.00', _guid(month, 'ff', 5)),
            (BANK_CHARGES, '1.00', _guid(month, 'ff', 6))]), block


@pytest.mark.parametrize('how', HOW)
def test_the_export_imported_into_a_new_book_is_the_same_book(tmp_path, how):
    book = _the_book(tmp_path, how)
    text = _export(book, tmp_path)
    again = tmp_path / 'again.gnucash'
    _import(again, tmp_path, 'whole.txt', text, '--new', '--include-business-objects')
    for _, last_day, tenth in MONTHS:
        assert _balances(again, last_day) == _balances(book, last_day)
        assert _balances(again, tenth) == _balances(book, tenth)
    out = _import(book, tmp_path, 'whole-again.txt', text, '--include-business-objects')
    assert 'Expense vouchers: 0 created, 0 updated, 6 unchanged' in out, out
    assert 'Remittance transactions: 0 linked, 3 unchanged' in out, out
