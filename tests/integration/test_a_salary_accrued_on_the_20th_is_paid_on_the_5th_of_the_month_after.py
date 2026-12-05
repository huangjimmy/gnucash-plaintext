"""A salary accrued on the 20th and paid on the 5th of the month after (Q-060).

An expense voucher is posted on the date its `posted:` block states, and nothing
requires that date to be the month's last day. The scenario tests post on the
last day because the author's books do; this posts E01's salary on the 20th.

For next month, next month + 1 and next month + 2, counted from the day the test
runs:

- on the 20th, E01's salary is accrued as an expense voucher: Expenses:Salaries
  +8,000.00, Payroll Remittances -3,000.00 and Salaries Payable -5,000.00 owed
  to E01;
- on the 5th of the month after, one bank transaction pays E01 5,000.00;
- on the 15th of the month after, one bank transaction pays the CRA 3,000.00.
"""

import re
from datetime import date, timedelta
from fractions import Fraction

from click.testing import CliRunner

from tests.conftest import _run


def _the_three_months(today):
    """Each month's label, the 19th, the 20th and the last day, and the 5th and the 15th of the month after."""
    months = []
    year, month = today.year, today.month
    for _ in range(3):
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        after = (year + 1, 1) if month == 12 else (year, month + 1)
        months.append((f'{year:04d}-{month:02d}', date(year, month, 19),
                       date(year, month, 20), date(*after, 1) - timedelta(days=1),
                       date(*after, 5), date(*after, 15)))
    return months


MONTHS = _the_three_months(date.today())

ACCOUNTS = ''.join(
    f'2026-01-01 open {path}\n\ttype: "{kind}"\n'
    f'\tcommodity.namespace: "CURRENCY"\n\tcommodity.mnemonic: "CAD"\n'
    for path, kind in [
        ('Assets', 'Asset'), ('Assets:Bank', 'Bank'), ('Assets:Suspense', 'Asset'),
        ('Liabilities', 'Liability'),
        ('Liabilities:Salaries Payable', 'Payable'),
        ('Liabilities:Payroll Remittances', 'Liability'),
        ('Expenses', 'Expense'), ('Expenses:Salaries', 'Expense')]) + """
employee "E01"
\tname: "Employee E01"
\tcurrency: CAD
"""


def _guid(month, what):
    """32 hex digits: `d`, the month, and `01` for the net pay or `ff` for the CRA."""
    return f'd{month}{what}{"0" * 28}'


def _bank_transactions(month):
    label, _, _, _, fifth, fifteenth = MONTHS[month]
    return f"""
{fifth} * "Salary: E01"
\tguid: "{_guid(month, '01')}"
\tAssets:Bank -5000.00 CAD
\tAssets:Suspense 5000.00 CAD

{fifteenth} * "CRA remittance: {label}"
\tguid: "{_guid(month, 'ff')}"
\tAssets:Bank -3000.00 CAD
\tAssets:Suspense 3000.00 CAD
"""


def _voucher(month):
    label, _, twentieth, _, fifth, _ = MONTHS[month]
    return f"""
expense_voucher "EXP-{label}-E01"
\temployee_id: "E01"
\tcurrency: CAD
\tdate_opened: {twentieth}
\tentry:
\t\tdate: {twentieth}
\t\tdescription: "{label} salary, net pay"
\t\taccount: "Expenses:Salaries"
\t\tquantity: 1
\t\tprice: 5000.00
\t\ttaxable: false
\tremittance:
\t\tdescription: "CRA remittance"
\t\tamount: 3000.00
\t\texpense_account: "Expenses:Salaries"
\t\tliability_account: "Liabilities:Payroll Remittances"
\t\ttxn_guid: "{_guid(month, 'ff')}"
\tposted:
\t\tdate: {twentieth}
\t\tdue: {fifth}
\t\tap_account: "Liabilities:Salaries Payable"
\t\tmemo: "{label} salary: E01"
\t\taccumulate: true
\tpayment:
\t\tdate: {fifth}
\t\tamount: 5000.00
\t\tbank_account: "Assets:Bank"
\t\ttxn_guid: "{_guid(month, '01')}"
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
        _import(book, tmp_path, f'bank-{month}.txt', _bank_transactions(month))
        out = _import(book, tmp_path, f'payroll-{month}.txt', _voucher(month),
                      '--include-business-objects')
        assert 'Expense vouchers: 1 created' in out, out
        assert 'Remittance transactions: 1 linked' in out, out
    return book


def test_the_day_before_the_20th_owes_nothing_and_books_only_the_months_before(tmp_path):
    book = _the_book(tmp_path)
    for month, (_, nineteenth, _, _, _, _) in enumerate(MONTHS):
        held = _balances(book, nineteenth)
        assert held['Expenses:Salaries'] == 8000 * month
        assert held['Liabilities:Salaries Payable'] == 0
        assert held['Liabilities:Payroll Remittances'] == 0


def test_from_the_20th_to_the_months_last_day_the_net_pay_and_the_cra_are_owed(tmp_path):
    book = _the_book(tmp_path)
    for month, (_, _, twentieth, last_day, _, _) in enumerate(MONTHS, start=1):
        for day in (twentieth, last_day):
            held = _balances(book, day)
            assert held['Expenses:Salaries'] == 8000 * month
            assert held['Liabilities:Salaries Payable'] == -5000
            assert held['Liabilities:Payroll Remittances'] == -3000
            assert held['Assets:Bank'] == -8000 * (month - 1)


def test_the_5th_pays_the_net_pay_and_the_15th_pays_the_cra(tmp_path):
    book = _the_book(tmp_path)
    for month, (_, _, _, _, fifth, fifteenth) in enumerate(MONTHS, start=1):
        held = _balances(book, fifth)
        assert held['Liabilities:Salaries Payable'] == 0
        assert held['Liabilities:Payroll Remittances'] == -3000
        assert held['Assets:Bank'] == -8000 * (month - 1) - 5000
        held = _balances(book, fifteenth)
        assert held['Liabilities:Payroll Remittances'] == 0
        assert held['Assets:Bank'] == -8000 * month
        assert held['Assets:Suspense'] == 0


def test_the_export_states_the_20th_and_reads_back_unchanged(tmp_path):
    book = _the_book(tmp_path)
    ledger = tmp_path / 'exported.txt'
    assert _run(CliRunner(), 'export', str(book), str(ledger),
                '--include-business-objects').exit_code == 0
    text = ledger.read_text()
    for label, _, twentieth, _, fifth, _ in MONTHS:
        block = re.search(rf'^expense_voucher "EXP-{label}-E01"\n(?:\t[^\n]*\n)*',
                          text, re.M).group(0)
        assert (f'\tposted:\n\t\tdate: {twentieth}\n\t\tdue: {fifth}\n') in block, block
    out = _import(book, tmp_path, 'whole-again.txt', text, '--include-business-objects')
    assert 'Expense vouchers: 0 created, 0 updated, 3 unchanged' in out, out
    assert 'Remittance transactions: 0 linked, 3 unchanged' in out, out
