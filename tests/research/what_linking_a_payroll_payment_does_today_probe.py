"""What accruing and linking payroll does today, in the author's two cases,
over three months (Q-060).

Hong Kong. Ten employees, B01 to B10, each earn 20000.00 HKD a month. 1000.00
HKD of MPF is deducted from each salary, and the employer contributes another
1000.00 HKD for each. Each employee's accrued salary, on the month's last day:

    Expenses:Salaries                    20000.00 HKD
    Expenses:MPF Employer Contribution    1000.00 HKD
    Liabilities:MPF Payable              -2000.00 HKD
    Liabilities:Salaries Payable        -19000.00 HKD, in the employee's lot

On the same day ten transactions of -19000.00 HKD pay the employees. On the
10th of the next month one transaction of -20000.00 HKD pays the MPF trustee.

Payroll provider. One virtual employee, P01, stands for all the employees the
provider pays. Its accrued salary, on the month's last day, is the month's
whole payroll:

    Expenses:Salaries                    16000.00 CAD
    Liabilities:Salaries Payable        -16000.00 CAD, in P01's lot

On the 15th of the next month one transaction of -16000.00 CAD pays the
provider.

Both run for three months: next month, next month + 1 and next month + 2,
counted from the day the probe runs. Each month, the
month's bank transactions are imported first, each with its other split on
Assets:Suspense. Then the month's accrued salaries are imported, each stating
its own net pay transaction's `txn_guid:`, and the MPF transaction is linked by
`--strategy update`, its suspense split replaced by one MPF Payable split of
20000.00 HKD.

Vendor bills with those lines stand in for the employees' expense vouchers,
which the format cannot state yet: both are records on the payable, linked by
the same code.

After each month: the balances, and how many accrued salaries are settled.
At the end: what each liability and expense held at each month's last day.

Run: ./scripts/test.sh <tag> tests/research/what_linking_a_payroll_payment_does_today_probe.py -s
"""

import calendar
from datetime import date, datetime

from click.testing import CliRunner
from gnucash import Query
from gnucash.gnucash_business import Bill

from cli.main import cli
from repositories.gnucash_repository import GnuCashRepository, SessionMode


def _the_three_months(today):
    """Next month, next month + 1 and next month + 2, counted from `today`.

    For each: the month, its last day, and the 10th and the 15th of the month
    after it.
    """
    months = []
    year, month = today.year, today.month
    for _ in range(3):
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        after = (year + 1, 1) if month == 12 else (year, month + 1)
        months.append((f'{year:04d}-{month:02d}',
                       date(year, month, calendar.monthrange(year, month)[1]).isoformat(),
                       date(*after, 10).isoformat(), date(*after, 15).isoformat()))
    return months


MONTHS = _the_three_months(date.today())

CASES = [
    {
        'title': 'Hong Kong: ten employees, ten net pay transactions and one '
                 'MPF transaction a month',
        'code': 'HKD', 'prefix': 'B', 'guid': 'b', 'count': 10,
        'lines': [('salary', 'Expenses:Salaries', '20000.00'),
                  ("MPF, the employer's contribution",
                   'Expenses:MPF Employer Contribution', '1000.00'),
                  ('MPF, owed to the trustee', 'Liabilities:MPF Payable',
                   '-2000.00')],
        'net_pay': '19000.00', 'paid': 'last day',
        'remitted': '20000.00', 'liability': 'Liabilities:MPF Payable',
        'expenses': ['Expenses:Salaries', 'Expenses:MPF Employer Contribution'],
    },
    {
        'title': 'Payroll provider: one virtual employee, one transaction a month',
        'code': 'CAD', 'prefix': 'P', 'guid': 'd', 'count': 1,
        'lines': [('payroll', 'Expenses:Salaries', '16000.00')],
        'net_pay': '16000.00', 'paid': '15th',
        'remitted': None, 'liability': None,
        'expenses': ['Expenses:Salaries'],
    },
]


def _employees(case):
    return [f'{case["prefix"]}{number:02d}' for number in range(1, case['count'] + 1)]


def _guid(case, month, what, part):
    """32 hex digits: the case, the month, the employee or 'ff' for the
    remittance, and the part (1 the transaction, 2 its bank split)."""
    return f'{case["guid"]}{month}{what}{"0" * 27}{part}'


def _accounts(case):
    paths = [('Assets', 'Asset'), ('Assets:Bank', 'Bank'),
             ('Assets:Suspense', 'Asset'), ('Liabilities', 'Liability'),
             ('Liabilities:Salaries Payable', 'Accounts Payable'),
             ('Expenses', 'Expense')]
    if case['liability']:
        paths.append((case['liability'], 'Liability'))
    paths += [(path, 'Expense') for path in case['expenses']]
    return ''.join(f'2026-01-01 open {path}\n  type: {kind}\n'
                   f'  commodity.namespace: "CURRENCY"\n'
                   f'  commodity.mnemonic: "{case["code"]}"\n'
                   for path, kind in paths)


def _paid_on(case, month):
    _, last_day, _, fifteenth = MONTHS[month]
    return last_day if case['paid'] == 'last day' else fifteenth


def _transaction(date, description, guid, bank_guid, amount, code, other):
    return (f'\n{date} * "{description}"\n  guid: "{guid}"\n'
            f'  Assets:Bank -{amount} {code}\n    guid: "{bank_guid}"\n{other}')


def _from_the_bank(case, month):
    code = case['code']
    text = ''.join(
        _transaction(_paid_on(case, month), f'Salary: {employee}',
                     _guid(case, month, employee[1:], 1),
                     _guid(case, month, employee[1:], 2), case['net_pay'], code,
                     f'  Assets:Suspense {case["net_pay"]} {code}\n')
        for employee in _employees(case))
    if case['remitted']:
        text += _transaction(MONTHS[month][2], f'MPF contribution: {MONTHS[month][0]}',
                             _guid(case, month, 'ff', 1), _guid(case, month, 'ff', 2),
                             case['remitted'], code,
                             f'  Assets:Suspense {case["remitted"]} {code}\n')
    return text


def _accrued_salaries(case, month):
    label, last_day, _, _ = MONTHS[month]
    text = ''
    for employee in _employees(case):
        if month == 0:
            text += (f'\nvendor "{employee}"\n  name: "Employee {employee}"\n'
                     f'  currency: {case["code"]}\n')
        lines = ''.join(f"""  entry:
    date: {last_day}
    description: "{label} {description}"
    account: "{account}"
    quantity: 1
    price: {price}
    taxable: false
""" for description, account, price in case['lines'])
        text += f"""
bill "EXP-{label}-{employee}"
  vendor_id: "{employee}"
  currency: {case['code']}
  date_opened: {last_day}
{lines}  posted:
    date: {last_day}
    due: {_paid_on(case, month)}
    ap_account: "Liabilities:Salaries Payable"
    memo: "{label} salary"
    accumulate: true
  payment:
    date: {_paid_on(case, month)}
    amount: {case['net_pay']}
    account: "Assets:Bank"
    txn_guid: "{_guid(case, month, employee[1:], 1)}"
"""
    return text


def _remittance_linked(case, month):
    code = case['code']
    return _transaction(
        MONTHS[month][2], f'MPF contribution: {MONTHS[month][0]}',
        _guid(case, month, 'ff', 1), _guid(case, month, 'ff', 2),
        case['remitted'], code,
        f'  {case["liability"]} {case["remitted"]} {code}\n')


def _import(report, book, text, tmp_path, file_name, *options):
    ledger = tmp_path / file_name
    ledger.write_text(text)
    result = CliRunner().invoke(cli, ['import', book, str(ledger), *options])
    if result.exit_code:
        report.append(f'  import {file_name} {" ".join(options)}: exit {result.exit_code}')
        report += [f'    | {line}' for line in result.output.strip().splitlines()
                   if line.strip()][-4:]


def _month_end(report, case, book):
    """What each liability and expense held at each month's last day."""
    repo = GnuCashRepository(book)
    repo.open(SessionMode.READ_ONLY)
    try:
        for _label, last_day, _, _ in MONTHS:
            end = datetime.strptime(last_day, '%Y-%m-%d').replace(hour=23, minute=59)
            report.append(f'  at {last_day}: ' + ', '.join(
                f'{path.split(":")[-1]} '
                f'{repo.get_account(path).GetBalanceAsOfDate(end).to_string()}'
                for path in ['Liabilities:Salaries Payable',
                             *([case['liability']] if case['liability'] else []),
                             *case['expenses']]))
    finally:
        repo.close()


def _state(report, case, book, heading):
    repo = GnuCashRepository(book)
    repo.open(SessionMode.READ_ONLY)
    try:
        balances = ', '.join(
            f'{path.split(":")[-1]} {repo.get_account(path).GetBalance().to_string()}'
            for path in ['Assets:Bank', 'Assets:Suspense',
                         'Liabilities:Salaries Payable',
                         *([case['liability']] if case['liability'] else []),
                         *case['expenses']])
        query = Query()
        query.search_for('gncInvoice')
        query.set_book(repo.book)
        paid = [Bill(instance=raw).IsPaid() for raw in query.run()]
        query.destroy()
    finally:
        repo.close()
    report.append(f'  {heading}: {balances}; accrued salaries '
                  f'{paid.count(True)} settled, {paid.count(False)} outstanding')


def test_three_months_of_the_authors_two_payroll_cases(tmp_path):
    report = []
    for case in CASES:
        report.append(case['title'])
        book = str(tmp_path / f'{case["guid"]}.gnucash')
        _import(report, book, _accounts(case), tmp_path, 'accounts.txt', '--new')
        for month, (label, _, _, _) in enumerate(MONTHS):
            _import(report, book, _from_the_bank(case, month), tmp_path,
                    f'{case["guid"]}-{label}-bank.txt')
            _import(report, book, _accrued_salaries(case, month), tmp_path,
                    f'{case["guid"]}-{label}-salaries.txt',
                    '--include-business-objects')
            if case['remitted']:
                _state(report, case, book, f'{label}, net pay linked')
                _import(report, book, _remittance_linked(case, month), tmp_path,
                        f'{case["guid"]}-{label}-mpf.txt', '--strategy', 'update')
            _state(report, case, book, f'{label}, all linked')
        _month_end(report, case, book)

    print()
    print('\n'.join(report))
