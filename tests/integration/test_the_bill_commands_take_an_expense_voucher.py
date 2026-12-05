"""`print-bill`, `delete-bills`, `unapply-payment`, `unlink`, `find-prepayments` and `find-orphan-payments` take an expense voucher (Q-060).

Built on one employee's month of the author's Canadian case in
`docs/issues/Q-060-accrue-and-pay-employees-salaries-through-expense-vouchers.md`:
E01's salary for next month is accrued on its last day, 5,000.00 CAD of net
pay owed to E01 and 3,000.00 CAD owed to the CRA, and the net pay is paid by
one bank transaction on the 15th of the month after. An expense voucher is a
bill owned by an employee, so each command reaches it as it reaches a bill:
`--bill`, and an id no vendor's bill has is looked for among the vouchers.
"""

import calendar
import re
from datetime import date

from click.testing import CliRunner

from tests.conftest import _run


def _next_month(today):
    year, month = (today.year + 1, 1) if today.month == 12 else (today.year, today.month + 1)
    after = (year + 1, 1) if month == 12 else (year, month + 1)
    return (f'{year:04d}-{month:02d}',
            date(year, month, calendar.monthrange(year, month)[1]), date(*after, 15))


LABEL, LAST_DAY, FIFTEENTH = _next_month(date.today())
PAID = 'c0010000000000000000000000000001'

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
""" + f"""
{FIFTEENTH} * "Salary: E01"
\tguid: "{PAID}"
\tAssets:Bank -5000.00 CAD
\tAssets:Suspense 5000.00 CAD
"""

LINES = (f'\nexpense_voucher "EXP-{LABEL}-E01"\n\temployee_id: "E01"\n'
         f'\tcurrency: CAD\n\tdate_opened: {LAST_DAY}\n'
         f'\tentry:\n\t\tdate: {LAST_DAY}\n\t\tdescription: "{LABEL} salary, net pay"\n'
         f'\t\taccount: "Expenses:Salaries"\n\t\tquantity: 1\n\t\tprice: 5000.00\n'
         f'\t\ttaxable: false\n'
         f'\tremittance:\n\t\tdescription: "CRA remittance"\n\t\tamount: 3000.00\n'
         f'\t\texpense_account: "Expenses:Salaries"\n'
         f'\t\tliability_account: "Liabilities:Payroll Remittances"\n')

POSTED_AND_PAID = (f'\tposted:\n\t\tdate: {LAST_DAY}\n\t\tdue: {LAST_DAY}\n'
                   f'\t\tap_account: "Liabilities:Salaries Payable"\n'
                   f'\t\tmemo: "{LABEL} salary: E01"\n\t\taccumulate: true\n'
                   f'\tpayment:\n\t\tdate: {FIFTEENTH}\n\t\tamount: 5000.00\n'
                   f'\t\tbank_account: "Assets:Bank"\n\t\ttxn_guid: "{PAID}"\n')

VOUCHER = f'EXP-{LABEL}-E01'


def _import(book, tmp_path, text, *flags):
    ledger = tmp_path / 'file.txt'
    ledger.write_text(text)
    return _run(CliRunner(), 'import', str(book), str(ledger), *flags)


def _book(tmp_path, voucher=LINES + POSTED_AND_PAID):
    book = tmp_path / 'book.gnucash'
    done = _import(book, tmp_path, ACCOUNTS + voucher, '--new', '--include-business-objects')
    assert done.exit_code == 0, done.output
    return book


def _export(book, tmp_path):
    ledger = tmp_path / 'exported.txt'
    done = _run(CliRunner(), 'export', str(book), str(ledger), '--include-business-objects')
    assert done.exit_code == 0, done.output
    return ledger.read_text()


# ── print-bill ──────────────────────────────────────────────────────────────

def test_print_bill_writes_the_expense_voucher_with_its_remittance(tmp_path):
    book = _book(tmp_path)
    printed = _run(CliRunner(), 'print-bill', str(book), '--employee', 'E01',
                   '--format', 'plaintext', '-o', '-')
    assert printed.exit_code == 0, printed.output
    text = printed.output
    assert '# Expense voucher of employee: Employee E01' in text, text
    assert text.startswith('employee "E01"\n\tname: "Employee E01"\n'), text
    assert f'expense_voucher "{VOUCHER}"\n\temployee_id: "E01"\n' in text, text
    assert ('\tremittance:\n\t\tdescription: "CRA remittance"\n\t\tamount: 3000\n'
            '\t\texpense_account: "Expenses:Salaries"\n'
            '\t\tliability_account: "Liabilities:Payroll Remittances"\n') in text, text
    # The remittance is not written a second time as two lines.
    assert text.count('\tentry:') == 1, text
    assert f'\t\ttxn_guid: "{PAID}"' in text, text
    assert '\tbill_total: 5000.00' in text, text


def test_the_printed_expense_voucher_reads_back_unchanged(tmp_path):
    book = _book(tmp_path)
    printed = _run(CliRunner(), 'print-bill', str(book), VOUCHER,
                   '--format', 'plaintext', '-o', '-')
    assert printed.exit_code == 0, printed.output
    again = _import(book, tmp_path, printed.output, '--include-business-objects')
    assert again.exit_code == 0, again.output
    assert f'expense_voucher "{VOUCHER}": unchanged' in again.output, again.output


def test_print_bill_draws_the_expense_voucher_through_gnucashs_report(tmp_path):
    book = _book(tmp_path)
    out = tmp_path / 'voucher.html'
    printed = _run(CliRunner(), 'print-bill', str(book), VOUCHER,
                   '--format', 'html', '-o', str(out))
    assert printed.exit_code == 0, printed.output
    html = out.read_text()
    assert 'Employee E01' in html, html
    assert f'{LABEL} salary, net pay' in html, html


def test_an_employee_s_vouchers_are_selected_and_no_vendor_s_bills(tmp_path):
    book = _book(tmp_path)
    none = _run(CliRunner(), 'print-bill', str(book), '--employee', 'E02',
                '--format', 'plaintext', '-o', '-')
    assert none.exit_code != 0
    assert "no bills matched the selection (employee='E02')" in none.output, none.output
    by_vendor = _run(CliRunner(), 'print-bill', str(book), '--vendor', 'E01',
                     '--format', 'plaintext', '-o', '-')
    assert by_vendor.exit_code != 0
    assert "no bills matched the selection (vendor='E01')" in by_vendor.output


# ── delete-bills ────────────────────────────────────────────────────────────

def test_delete_bills_deletes_an_unposted_expense_voucher(tmp_path):
    book = _book(tmp_path, voucher=LINES)
    done = _run(CliRunner(), 'delete-bills', str(book), VOUCHER)
    assert done.exit_code == 0, done.output
    assert f'expense_voucher "{VOUCHER}"' not in _export(book, tmp_path)


def test_delete_bills_refuses_a_posted_expense_voucher(tmp_path):
    book = _book(tmp_path)
    done = _run(CliRunner(), 'delete-bills', str(book), VOUCHER)
    assert done.exit_code != 0
    assert f'expense_voucher "{VOUCHER}"' in _export(book, tmp_path)


# ── unapply-payment and unlink ──────────────────────────────────────────────

def test_unapply_payment_takes_the_net_pay_off_the_expense_voucher(tmp_path):
    book = _book(tmp_path)
    done = _run(CliRunner(), 'unapply-payment', str(book), VOUCHER, '--bill',
                '--to', 'Assets:Suspense')
    assert done.exit_code == 0, done.output
    assert re.search(rf'^{VOUCHER} \([0-9a-f]{{32}}\): unapplied 1 payment → '
                     r'Assets:Suspense$', done.output, re.M), done.output
    assert ('expense voucher lot balance now 5000.00 CAD (Outstanding); it is still '
            'posted.') in done.output, done.output


def test_an_id_that_is_neither_a_bill_nor_an_expense_voucher_is_not_found(tmp_path):
    """Looked for among the vendors' bills and then the employees' vouchers,
    and reported as a bill when it is neither, since `--bill` is what was asked."""
    book = _book(tmp_path)
    done = _run(CliRunner(), 'unapply-payment', str(book), 'NO-SUCH-BILL', '--bill',
                '--to', 'Assets:Suspense')
    assert done.exit_code != 0, done.output
    assert "bill 'NO-SUCH-BILL' not found" in done.output, done.output


def test_unlink_takes_the_bank_transaction_off_the_expense_voucher(tmp_path):
    book = _book(tmp_path)
    done = _run(CliRunner(), 'unlink', str(book), VOUCHER, '--bill',
                '--to', 'Assets:Suspense')
    assert done.exit_code == 0, done.output
    assert (f'unlinked 5000.00 CAD from expense voucher {VOUCHER} (tx {PAID}) → '
            'Assets:Suspense') in done.output, done.output
    assert f'expense voucher {VOUCHER} now owes 5000.00 CAD' in done.output, done.output


def test_net_pay_left_on_salaries_payable_is_the_employees_credit(tmp_path):
    book = _book(tmp_path)
    done = _run(CliRunner(), 'unlink', str(book), VOUCHER, '--bill',
                '--to', 'Liabilities:Salaries Payable')
    assert done.exit_code == 0, done.output
    assert ("5000.00 CAD stays on Liabilities:Salaries Payable as the employee's "
            'credit') in done.output, done.output
    listed = _run(CliRunner(), 'find-prepayments', str(book), '--employee', 'E01')
    assert 'employee E01 (Employee E01)  CAD 5000.00  in Liabilities:Salaries Payable' \
        in listed.output, listed.output


# ── find-orphan-payments ────────────────────────────────────────────────────

def test_an_unposted_expense_vouchers_payment_is_listed_under_its_employee(tmp_path):
    book = _book(tmp_path)
    assert _run(CliRunner(), 'unpost-bills', str(book), VOUCHER).exit_code == 0
    listed = _run(CliRunner(), 'find-orphan-payments', str(book), '--employee', 'E01')
    assert listed.exit_code == 0, listed.output
    assert 'Found 1 orphan bank-side payment transaction.' in listed.output, listed.output
    assert re.search(r'- .* employee E01 \(Employee E01\)', listed.output), listed.output
    assert 'AP-side split is on Liabilities:Salaries Payable' in listed.output, listed.output
    assert 'expense voucher was unposted' in listed.output, listed.output
    other = _run(CliRunner(), 'find-orphan-payments', str(book), '--employee', 'E02')
    assert 'No orphan bank-side payment transactions found for employee E02.' \
        in other.output, other.output
