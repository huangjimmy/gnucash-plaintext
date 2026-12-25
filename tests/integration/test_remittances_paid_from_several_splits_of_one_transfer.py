"""Remittances paid from several splits of one transfer: what is linked and what is refused (Q-062).

Two Hong Kong employees earn 20,000.00 HKD and 19,000.00 HKD a month, and each
side contributes 5% to the MPF: 1,000.00 and 950.00 HKD deducted from the
salaries, and the same from the employer. Next month's salary accruals are
posted on the month's last day, and on the 10th of the month after one
transfer pays the MPF trustee 3,900.00 HKD: 1,950.00 for the employees'
contributions and 1,950.00 for the employer's, each on a split of its own.

- A file in which some `remittance:` blocks give a split in
  `txn_split_guid:`, and others give none while the rest give two, is refused:
  which split a block giving none was paid from is not stated.
- A transfer whose employer's split the bank feed already booked on MPF
  Payable is linked: that split is the employer's remittances' and is left
  alone, and the employees' split is replaced.
- Where that split holds 1,900.00 against the 1,950.00 the employer's
  remittances owe, the import is refused and nothing is changed.
"""

import calendar
import re
from datetime import date

from click.testing import CliRunner

from tests.conftest import _run


def _next_month(today):
    year, month = (today.year + 1, 1) if today.month == 12 else (today.year, today.month + 1)
    after = (year + 1, 1) if month == 12 else (year, month + 1)
    return f'{year:04d}-{month:02d}', date(year, month, calendar.monthrange(year, month)[1]), \
        date(*after, 10)


LABEL, LAST_DAY, TENTH = _next_month(date.today())
EMPLOYEES = {'H01': ('19000.00', '1000.00'), 'H02': ('18050.00', '950.00')}

ACCOUNTS = ''.join(
    f'2026-01-01 open {path}\n\ttype: "{kind}"\n'
    f'\tcommodity.namespace: "CURRENCY"\n\tcommodity.mnemonic: "HKD"\n'
    for path, kind in [
        ('Assets', 'Asset'), ('Assets:Bank', 'Bank'),
        ('Liabilities', 'Liability'), ('Liabilities:Salaries Payable', 'Payable'),
        ('Liabilities:MPF Payable', 'Liability'),
        ('Expenses', 'Expense'), ('Expenses:Salaries', 'Expense'),
        ('Expenses:MPF Employer Contribution', 'Expense')]) + """
company
\tname: "A Hong Kong Company"
\tbase_currency: "HKD"
""" + ''.join(f'\nemployee "{employee}"\n\tname: "Employee {employee}"\n\tcurrency: HKD\n'
              for employee in EMPLOYEES)

TRANSFER = 'c62f0000000000000000000000000001'
EMPLOYEES_SPLIT = 'c62f0000000000000000000000000003'
EMPLOYER_S_SPLIT = 'c62f0000000000000000000000000004'


def _transfer(employer_s_account='Expenses:MPF Employer Contribution', employer_s='1950.00'):
    return f"""
{TENTH} * "MPF contribution: {LABEL}"
\tguid: "{TRANSFER}"
\tAssets:Bank -{3900 - 1950 + float(employer_s):.2f} HKD
\t\tguid: "c62f0000000000000000000000000002"
\tExpenses:Salaries 1950.00 HKD
\t\tguid: "{EMPLOYEES_SPLIT}"
\t{employer_s_account} {employer_s} HKD
\t\tguid: "{EMPLOYER_S_SPLIT}"
"""


def _remittance(whose, amount, expense_account, split):
    text = (f'\tremittance:\n\t\tdescription: "MPF, {whose} contribution"\n'
            f'\t\tamount: {amount}\n\t\texpense_account: "{expense_account}"\n'
            f'\t\tliability_account: "Liabilities:MPF Payable"\n'
            f'\t\ttxn_guid: "{TRANSFER}"\n')
    return text + (f'\t\ttxn_split_guid: "{split}"\n' if split else '')


def _payroll(employees_split=EMPLOYEES_SPLIT, first_employees_split=EMPLOYEES_SPLIT):
    text = ''
    for number, (employee, (net, mpf)) in enumerate(EMPLOYEES.items()):
        text += f"""
expense_voucher "SAL-{LABEL}-{employee}"
\temployee_id: "{employee}"
\tcurrency: HKD
\tdate_opened: {LAST_DAY}
\tentry:
\t\tdate: {LAST_DAY}
\t\tdescription: "{LABEL} salary, net pay"
\t\taccount: "Expenses:Salaries"
\t\tquantity: 1
\t\tprice: {net}
\t\ttaxable: false
{_remittance("employee's", mpf, 'Expenses:Salaries',
             first_employees_split if number == 0 else employees_split)}\
{_remittance("employer's", mpf, 'Expenses:MPF Employer Contribution', EMPLOYER_S_SPLIT)}\
\tposted:
\t\tdate: {LAST_DAY}
\t\tdue: {LAST_DAY}
\t\tap_account: "Liabilities:Salaries Payable"
\t\tmemo: "{LABEL} salary: {employee}"
\t\taccumulate: true
"""
    return text


def _import(book, tmp_path, name, text, *flags):
    ledger = tmp_path / name
    ledger.write_text(text)
    return _run(CliRunner(), 'import', str(book), str(ledger), *flags)


def _the_transfer(book, tmp_path):
    ledger = tmp_path / 'exported.txt'
    assert _run(CliRunner(), 'export', str(book), str(ledger)).exit_code == 0
    block = re.search(rf'^\S[^\n]*\n\tguid: "{TRANSFER}"\n(?:\t[^\n]*\n)*',
                      ledger.read_text(), re.M).group(0)
    return sorted(re.findall(r'^\t(\S[^\n]*?) (-?[\d.]+) HKD\n\t\tguid: "(\w+)"', block, re.M))


def _book(tmp_path, transfer):
    book = tmp_path / 'mpf.gnucash'
    for name, text, flags in [('accounts.txt', ACCOUNTS, ('--new', '--include-business-objects')),
                              ('bank.txt', transfer, ())]:
        done = _import(book, tmp_path, name, text, *flags)
        assert done.exit_code == 0 and 'Errors:       0' in done.output, done.output
    return book


def test_blocks_giving_two_splits_beside_one_giving_none_are_refused(tmp_path):
    book = _book(tmp_path, _transfer())
    before = _the_transfer(book, tmp_path)
    done = _import(book, tmp_path, 'payroll.txt', _payroll(first_employees_split=None),
                   '--include-business-objects')
    assert done.exit_code != 0, done.output
    assert (f'remittance transaction {TRANSFER}: its `remittance:` blocks give the splits '
            f'{EMPLOYEES_SPLIT}, {EMPLOYER_S_SPLIT} in `txn_split_guid:`, and some give no '
            f'split. Where the remittances are paid from more than one split of a '
            f'transaction, each `remittance:` block gives the split its remittance was paid '
            f'from') in done.output, done.output
    assert _the_transfer(book, tmp_path) == before


def test_a_split_the_bank_feed_booked_on_mpf_payable_is_left_and_the_other_is_replaced(tmp_path):
    book = _book(tmp_path, _transfer(employer_s_account='Liabilities:MPF Payable'))
    done = _import(book, tmp_path, 'payroll.txt', _payroll(), '--include-business-objects')
    assert done.exit_code == 0 and 'Errors:       0' in done.output, done.output
    assert 'Remittance transactions: 1 linked' in done.output, done.output
    assert _the_transfer(book, tmp_path) == sorted([
        ('Assets:Bank', '-3900.00', 'c62f0000000000000000000000000002'),
        ('Liabilities:MPF Payable', '1950.00', EMPLOYEES_SPLIT),
        ('Liabilities:MPF Payable', '1950.00', EMPLOYER_S_SPLIT)])


def test_a_split_on_mpf_payable_of_another_figure_than_its_remittances_is_refused(tmp_path):
    book = _book(tmp_path, _transfer(employer_s_account='Liabilities:MPF Payable',
                                     employer_s='1900.00'))
    before = _the_transfer(book, tmp_path)
    done = _import(book, tmp_path, 'payroll.txt', _payroll(), '--include-business-objects')
    assert done.exit_code != 0, done.output
    assert (f'remittance transaction {TRANSFER} already holds 1900.00 on '
            f'Liabilities:MPF Payable, and the remittances stating it add up to 3900.00 on '
            f'Liabilities:MPF Payable') in done.output, done.output
    assert _the_transfer(book, tmp_path) == before
