"""Whether an expense voucher can hold payroll withholdings and the
employer's contributions as lines of its own (Q-060).

The amounts are round illustrative numbers, not computed from CRA tables: a
gross salary of 4000.00 CAD; 200.00 CAD of CPP, 60.00 CAD of EI and 500.00 CAD
of income tax withheld; an employer's CPP of 200.00 CAD and EI of 84.00 CAD.

A withholding is a negative line on a liability. An employer's contribution is
a positive line on an expense and an equal negative line on the liability. The
voucher's total should then be the net pay, 3240.00 CAD.

Then one transaction of -4284.00 CAD from the bank pays the net pay into the
voucher's lot and clears the three liabilities. Is the voucher paid, and does
everything read back after a save and a reload?

Run: ./scripts/test.sh <tag> tests/research/whether_a_voucher_can_hold_payroll_withholdings_probe.py -s
"""

from datetime import datetime
from decimal import Decimal

import gnucash.gnucash_core_c as gc
from gnucash import Account, GncNumeric, Query, Split, Transaction
from gnucash.gnucash_business import Bill, Employee, Entry

from repositories.gnucash_repository import GnuCashRepository, SessionMode

NOVEMBER_30 = datetime(2026, 11, 30)


def _cad(amount):
    return GncNumeric(int(Decimal(amount) * 100), 100)


def _account(book, cad, name, kind):
    account = Account(book)
    account.SetName(name)
    account.SetType(kind)
    account.SetCommodity(cad)
    book.get_root_account().append_child(account)
    return account


def test_a_voucher_holding_withholdings_posts_the_net_pay_to_the_payable(tmp_path):
    report = []
    path = str(tmp_path / 'book.gnucash')
    repo = GnuCashRepository(path)
    repo.open(SessionMode.NEW)
    try:
        book = repo.book
        cad = book.get_table().lookup('CURRENCY', 'CAD')
        bank = _account(book, cad, 'Bank', gc.ACCT_TYPE_BANK)
        payable = _account(book, cad, 'Salaries Payable', gc.ACCT_TYPE_PAYABLE)
        salary = _account(book, cad, 'Salaries', gc.ACCT_TYPE_EXPENSE)
        employer_cpp = _account(book, cad, 'Employer CPP', gc.ACCT_TYPE_EXPENSE)
        employer_ei = _account(book, cad, 'Employer EI', gc.ACCT_TYPE_EXPENSE)
        cpp = _account(book, cad, 'CPP Payable', gc.ACCT_TYPE_LIABILITY)
        ei = _account(book, cad, 'EI Payable', gc.ACCT_TYPE_LIABILITY)
        tax = _account(book, cad, 'Income Tax Withheld', gc.ACCT_TYPE_LIABILITY)

        voucher = Bill(book, 'EXP-E001', cad, Employee(book, 'E001', cad, 'Pat Lee'))
        voucher.SetDateOpened(NOVEMBER_30)
        for description, account, amount in [
                ('Gross salary', salary, '4000'),
                ('CPP withheld', cpp, '-200'),
                ('EI withheld', ei, '-60'),
                ('Income tax withheld', tax, '-500'),
                ('Employer CPP', employer_cpp, '200'),
                ('Employer CPP owed to CRA', cpp, '-200'),
                ('Employer EI', employer_ei, '84'),
                ('Employer EI owed to CRA', ei, '-84')]:
            entry = Entry(book, voucher, NOVEMBER_30)
            entry.SetDescription(description)
            entry.SetQuantity(GncNumeric(1))
            entry.SetBillAccount(account)
            entry.SetBillPrice(_cad(amount))
            entry.SetBillTaxable(False)
            voucher.AddEntry(entry)
        report.append(f'voucher total: {voucher.GetTotal().to_string()}')
        voucher.PostToAccount(payable, NOVEMBER_30, datetime(2026, 12, 15),
                              'Salary E001', True, False)
        report.append('posting:')
        report += [f'    {s.GetAccount().GetName():<20} {s.GetAmount().to_string():>12}'
                   for s in voucher.GetPostedTxn().GetSplitList()]

        payment = Transaction(book)
        payment.BeginEdit()
        payment.SetCurrency(cad)
        payment.SetDate(15, 12, 2026)
        payment.SetDescription('Payroll provider: November')
        net_pay = None
        for account, amount in [(bank, '-4284'), (payable, '3240'),
                                (cpp, '400'), (ei, '144'), (tax, '500')]:
            split = Split(book)
            split.SetParent(payment)
            split.SetAccount(account)
            split.SetAmount(_cad(amount))
            split.SetValue(_cad(amount))
            if account is payable:
                net_pay = split
        payment.CommitEdit()
        voucher.GetPostedLot().add_split(net_pay)
        report.append(f'voucher paid: {voucher.IsPaid()}')
        for account in (payable, cpp, ei, tax):
            report.append(f'    balance {account.GetName():<20} '
                          f'{account.GetBalance().to_string():>8}')
        repo.save()
    finally:
        repo.close()

    repo = GnuCashRepository(path)
    repo.open(SessionMode.READ_ONLY)
    try:
        query = Query()
        query.search_for('gncInvoice')
        query.set_book(repo.book)
        for raw in query.run():
            reloaded = Bill(instance=raw)
            report.append(f'reloaded {reloaded.GetID()}: '
                          f'{len(reloaded.GetEntries())} lines, '
                          f'total {reloaded.GetTotal().to_string()}, '
                          f'paid {reloaded.IsPaid()}')
        query.destroy()
    finally:
        repo.close()

    print()
    print('\n'.join(report))
