"""An employee paid more than their accrued salary holds the difference as a credit (Q-060).

The author's case: E001 is owed 5,000.00 CAD of net pay for November, accrued
on November 30, and is paid 6,000.00 CAD on December 15 in error. The
1,000.00 CAD paid past the salary is E001's credit on Salaries Payable. It is
either returned by E001, or deducted from the next month's net pay: December's
salary is still accrued at 5,000.00 CAD, and it is settled by 4,000.00 CAD from
the bank and the 1,000.00 CAD credit.

Paid in December, the 1,000.00 CAD must not raise the year's T4 salary:
Expenses:Salaries for the year holds only the two accruals, 10,000.00 CAD.

The year is the next December from the day the test runs, so the overpayment
falls in December, as in the author's case.
"""

import re
from datetime import date

from click.testing import CliRunner

from tests.conftest import _run

YEAR = date.today().year + (1 if date.today().month == 12 else 0)
NOV_30, DEC_15, DEC_31 = f'{YEAR}-11-30', f'{YEAR}-12-15', f'{YEAR}-12-31'
JAN_10, JAN_15 = f'{YEAR + 1}-01-10', f'{YEAR + 1}-01-15'

PAID_6000 = 'e0010000000000000000000000000001'
PAID_4000 = 'e0010000000000000000000000000002'

ACCOUNTS = ''.join(
    f'{YEAR}-01-01 open {path}\n\ttype: "{kind}"\n'
    f'\tcommodity.namespace: "CURRENCY"\n\tcommodity.mnemonic: "CAD"\n'
    for path, kind in [
        ('Assets', 'Asset'), ('Assets:Bank', 'Bank'), ('Assets:Suspense', 'Asset'),
        ('Liabilities', 'Liability'), ('Liabilities:Salaries Payable', 'Payable'),
        ('Expenses', 'Expense'), ('Expenses:Salaries', 'Expense')]) + """
employee "E001"
\tname: "Employee E001"
\tcurrency: CAD
"""

BANK = f"""
{DEC_15} * "Salary: E001"
\tguid: "{PAID_6000}"
\tAssets:Bank -6000.00 CAD
\tAssets:Suspense 6000.00 CAD

{JAN_15} * "Salary: E001"
\tguid: "{PAID_4000}"
\tAssets:Bank -4000.00 CAD
\tAssets:Suspense 4000.00 CAD
"""


def _voucher(voucher_id, month, accrued_on, payment='', header=''):
    return (f'\nexpense_voucher "{voucher_id}"\n\temployee_id: "E001"\n'
            f'\tcurrency: CAD\n\tdate_opened: {accrued_on}\n' + header
            + f'\tentry:\n\t\tdate: {accrued_on}\n\t\tdescription: "{month} salary, net pay"\n'
              f'\t\taccount: "Expenses:Salaries"\n\t\tquantity: 1\n\t\tprice: 5000.00\n'
              f'\t\ttaxable: false\n'
              f'\tposted:\n\t\tdate: {accrued_on}\n\t\tdue: {accrued_on}\n'
              f'\t\tap_account: "Liabilities:Salaries Payable"\n'
              f'\t\tmemo: "{month} salary: E001"\n\t\taccumulate: true\n' + payment)


NOVEMBER = _voucher(
    'EXP-E001-NOV', 'November', NOV_30,
    payment=(f'\tpayment:\n\t\tdate: {DEC_15}\n\t\tamount: 5000.00\n'
             f'\t\tbank_account: "Assets:Bank"\n\t\ttxn_guid: "{PAID_6000}"\n'
             f'\t\tprepayment: 1000.00\n'))

DECEMBER_DEDUCTED = _voucher(
    'EXP-E001-DEC', 'December', DEC_31, header='\tauto_apply_credit: true\n',
    payment=(f'\tpayment:\n\t\tdate: {JAN_15}\n\t\tamount: 4000.00\n'
             f'\t\tbank_account: "Assets:Bank"\n\t\ttxn_guid: "{PAID_4000}"\n'))

RETURNED = f"""
{JAN_10} * "E001 returns the 1,000.00 CAD paid in error"
\tAssets:Bank 1000.00 CAD
\tLiabilities:Salaries Payable -1000.00 CAD
\t\tlot_owner: employee:E001
"""


def _import(book, tmp_path, text, *flags):
    ledger = tmp_path / 'file.txt'
    ledger.write_text(text)
    return _run(CliRunner(), 'import', str(book), str(ledger), *flags)


def _overpaid_book(tmp_path):
    book = tmp_path / 'book.gnucash'
    done = _import(book, tmp_path, ACCOUNTS + BANK + NOVEMBER,
                   '--new', '--include-business-objects')
    assert done.exit_code == 0, done.output
    return book


def _credits(book):
    return _run(CliRunner(), 'find-prepayments', str(book), '--employee', 'E001')


def _salaries_for_the_year(book):
    done = _run(CliRunner(), 'income-statement', str(book),
                '--start', f'{YEAR}-01-01', '--end', f'{YEAR}-12-31')
    assert done.exit_code == 0, done.output
    return re.search(r'^\s*(?:Expenses:)?Salaries\s+.*?([\d,]+\.\d\d)', done.output, re.M)


def test_the_1000_paid_past_the_salary_is_e001s_credit(tmp_path):
    book = _overpaid_book(tmp_path)
    listed = _credits(book)
    assert listed.exit_code == 0, listed.output
    assert 'employee E001 (Employee E001)  CAD 1000.00  in Liabilities:Salaries Payable' \
        in listed.output, listed.output
    assert 'Total credit available: CAD 1000.00 for employee E001 (Employee E001).' \
        in listed.output, listed.output


def test_the_1000_paid_in_december_is_not_salary_of_the_year(tmp_path):
    book = _overpaid_book(tmp_path)
    december = _voucher('EXP-E001-DEC', 'December', DEC_31)
    assert _import(book, tmp_path, december, '--include-business-objects').exit_code == 0
    salaries = _salaries_for_the_year(book)
    assert salaries is not None and salaries.group(1) in ('10,000.00', '10000.00'), salaries


def test_the_credit_is_deducted_from_decembers_net_pay(tmp_path):
    book = _overpaid_book(tmp_path)
    done = _import(book, tmp_path, DECEMBER_DEDUCTED, '--include-business-objects')
    assert done.exit_code == 0, done.output
    assert 'No pre-payment credits found for employee E001.' in _credits(book).output
    printed = _run(CliRunner(), 'print-bill', str(book), 'EXP-E001-DEC',
                   '--format', 'plaintext', '-o', '-')
    assert printed.exit_code == 0, printed.output
    payments = re.findall(r'\tpayment:\n((?:\t\t[^\n]*\n)+)', printed.output)
    assert len(payments) == 2, printed.output
    assert any('\t\tamount: 4000.00\n' in each and f'\t\ttxn_guid: "{PAID_4000}"\n' in each
               for each in payments), printed.output
    assert any('\t\tamount: 1000.00\n' in each and '\t\tfrom_credit: #True\n' in each
               and f'\t\tcredit_dated: {DEC_15}\n' in each
               for each in payments), printed.output
    salaries = _salaries_for_the_year(book)
    assert salaries is not None and salaries.group(1) in ('10,000.00', '10000.00'), salaries


def test_the_credit_is_returned_by_e001(tmp_path):
    book = _overpaid_book(tmp_path)
    done = _import(book, tmp_path, RETURNED)
    assert done.exit_code == 0, done.output
    assert 'No pre-payment credits found for employee E001.' in _credits(book).output


def test_a_return_stating_an_employee_the_book_has_not_got_is_refused(tmp_path):
    book = _overpaid_book(tmp_path)
    done = _import(book, tmp_path, RETURNED.replace('employee:E001', 'employee:E002'))
    assert done.exit_code != 0
    assert "lot_owner states employee 'E002', and this book has no employee with that id" \
        in done.output, done.output
    assert 'CAD 1000.00  in Liabilities:Salaries Payable' in _credits(book).output


def test_the_credit_is_exported_and_read_into_a_fresh_book(tmp_path):
    book = _overpaid_book(tmp_path)
    ledger = tmp_path / 'exported.txt'
    done = _run(CliRunner(), 'export', str(book), str(ledger), '--include-business-objects')
    assert done.exit_code == 0, done.output
    text = ledger.read_text()
    paid = re.search(rf'^\S[^\n]*\n\tguid: "{PAID_6000}"\n(?:\t[^\n]*\n)*', text, re.M).group(0)
    assert sorted(re.findall(r'^\t(\S[^\n]*?) (-?[\d.]+) CAD$', paid, re.M)) == [
        ('Assets:Bank', '-6000.00'),
        ('Liabilities:Salaries Payable', '1000.00'),
        ('Liabilities:Salaries Payable', '5000.00')], paid
    assert re.search(r'lot_owner: "?employee:E001:[0-9a-f]{32}', text), text
    fresh = tmp_path / 'fresh.gnucash'
    done = _run(CliRunner(), 'import', str(fresh), str(ledger), '--new',
                '--include-business-objects')
    assert done.exit_code == 0, done.output
    assert 'CAD 1000.00  in Liabilities:Salaries Payable' in _credits(fresh).output
