"""What GnuCash posts for the author's two employees' accrued November salary,
each recorded as GnuCash's expense voucher (Q-060).

Employee A, in CAD: 5000.00 CAD of salary after tax, and 3000.00 CAD of CRA
remittance, both booked to Expenses:Salaries (the simple form). The voucher's
lines: Expenses:Salaries 8000.00, Liabilities:Payroll Remittances -3000.00.

Employee B, in HKD: 20000.00 HKD of salary and 2000.00 HKD of MPF
contribution, 1000.00 HKD deducted from the 20000.00 and 1000.00 HKD paid by
the employer. The voucher's lines: Expenses:Salaries 20000.00,
Expenses:MPF Employer Contribution 1000.00, Liabilities:MPF Payable -2000.00.

Each voucher is posted to Salaries Payable on 2026-11-30. What does the
posting transaction hold, after a save and a reload, and what is each voucher's
total?

Run: ./scripts/test.sh <tag> tests/research/what_the_authors_two_salary_accruals_post_probe.py -s
"""

from datetime import datetime
from decimal import Decimal

import gnucash.gnucash_core_c as gc
from gnucash import Account, GncNumeric, Query
from gnucash.gnucash_business import Bill, Employee, Entry

from infrastructure.gnucash.utils import wrap_invoice_or_bill
from repositories.gnucash_repository import GnuCashRepository, SessionMode

NOVEMBER_30 = datetime(2026, 11, 30)


def _money(amount):
    return GncNumeric(int(Decimal(amount) * 100), 100)


def _account(book, parent, title, kind, currency):
    account = Account(book)
    account.SetName(title)
    account.SetType(kind)
    account.SetCommodity(currency)
    parent.append_child(account)
    return account


def _post(book, currency, employee, voucher_id, lines, payable):
    voucher = Bill(book, voucher_id, currency, employee)
    voucher.SetDateOpened(NOVEMBER_30)
    for account, price in lines:
        entry = Entry(book, voucher, NOVEMBER_30)
        entry.SetQuantity(GncNumeric(1))
        entry.SetBillAccount(account)
        entry.SetBillPrice(_money(price))
        entry.SetBillTaxable(False)
        voucher.AddEntry(entry)
    voucher.PostToAccount(payable, NOVEMBER_30, datetime(2026, 12, 15),
                          voucher_id, True, False)


def test_the_authors_two_salary_accruals(tmp_path):
    path = str(tmp_path / 'book.gnucash')
    repo = GnuCashRepository(path)
    repo.open(SessionMode.NEW)
    try:
        book = repo.book
        table = book.get_table()
        root = book.get_root_account()
        for code, books in [('CAD', [
                ('Salaries', gc.ACCT_TYPE_EXPENSE, '8000'),
                ('Payroll Remittances', gc.ACCT_TYPE_LIABILITY, '-3000')]),
                ('HKD', [
                    ('Salaries', gc.ACCT_TYPE_EXPENSE, '20000'),
                    ('MPF Employer Contribution', gc.ACCT_TYPE_EXPENSE, '1000'),
                    ('MPF Payable', gc.ACCT_TYPE_LIABILITY, '-2000')])]:
            currency = table.lookup('CURRENCY', code)
            parent = _account(book, root, code, gc.ACCT_TYPE_ASSET, currency)
            payable = _account(book, parent, 'Salaries Payable',
                               gc.ACCT_TYPE_PAYABLE, currency)
            lines = [(_account(book, parent, title, kind, currency), price)
                     for title, kind, price in books]
            employee_id = 'A' if code == 'CAD' else 'B'
            employee = Employee(book, employee_id, currency, f'Employee {employee_id}')
            _post(book, currency, employee, f'EXP-2026-11-{employee_id}',
                  lines, payable)
        repo.save()
    finally:
        repo.close()

    report = []
    repo = GnuCashRepository(path)
    repo.open(SessionMode.READ_ONLY)
    try:
        query = Query()
        query.search_for('gncInvoice')
        query.set_book(repo.book)
        for raw in query.run():
            voucher = wrap_invoice_or_bill(raw)
            report.append(f'{voucher.GetID()}: total '
                          f'{voucher.GetTotal().to_string()} '
                          f'{voucher.GetCurrency().get_mnemonic()}, posted '
                          f'{voucher.GetDatePosted():%Y-%m-%d}')
            for split in voucher.GetPostedTxn().GetSplitList():
                in_lot = 'in the voucher lot' if split.GetLot() else ''
                report.append(f'    {split.GetAccount().get_full_name():<32} '
                              f'{split.GetAmount().to_string():>12}  {in_lot}')
        query.destroy()
    finally:
        repo.close()

    print()
    print('\n'.join(report))
