"""Whether one split on the payable can pay two employees' vouchers (Q-060).

The company owes E001 5000.00 CAD on EXP-E001 and E002 5000.00 CAD on
EXP-E002. One transaction has two splits: Bank -10000.00 CAD and Salaries
Payable 10000.00 CAD. The Salaries Payable split is added to EXP-E001's lot,
then to EXP-E002's lot. What does each lot hold afterwards?

Run: ./scripts/test.sh <tag> tests/research/whether_one_payable_split_can_pay_two_vouchers_probe.py -s
"""

from datetime import datetime
from decimal import Decimal

import gnucash.gnucash_core_c as gc
from gnucash import Account, GncNumeric, Split, Transaction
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


def _voucher(book, cad, employee, voucher_id, amount, expense, payable):
    voucher = Bill(book, voucher_id, cad, employee)
    voucher.SetDateOpened(NOVEMBER_30)
    entry = Entry(book, voucher, NOVEMBER_30)
    entry.SetQuantity(GncNumeric(1))
    entry.SetBillAccount(expense)
    entry.SetBillPrice(_cad(amount))
    entry.SetBillTaxable(False)
    voucher.AddEntry(entry)
    voucher.PostToAccount(payable, NOVEMBER_30, datetime(2026, 12, 15),
                          voucher_id, True, False)
    return voucher


def test_one_payable_split_added_to_two_vouchers_lots(tmp_path):
    report = []
    repo = GnuCashRepository(str(tmp_path / 'book.gnucash'))
    repo.open(SessionMode.NEW)
    try:
        book = repo.book
        cad = book.get_table().lookup('CURRENCY', 'CAD')
        bank = _account(book, cad, 'Bank', gc.ACCT_TYPE_BANK)
        payable = _account(book, cad, 'Salaries Payable', gc.ACCT_TYPE_PAYABLE)
        salary = _account(book, cad, 'Salaries', gc.ACCT_TYPE_EXPENSE)

        first = _voucher(book, cad, Employee(book, 'E001', cad, 'Pat Lee'),
                         'EXP-E001', '5000', salary, payable)
        second = _voucher(book, cad, Employee(book, 'E002', cad, 'Sam Wu'),
                          'EXP-E002', '5000', salary, payable)
        payment = Transaction(book)
        payment.BeginEdit()
        payment.SetCurrency(cad)
        payment.SetDate(15, 12, 2026)
        payment.SetDescription('Payroll provider: November salaries')
        for account, amount in [(bank, '-10000'), (payable, '10000')]:
            split = Split(book)
            split.SetParent(payment)
            split.SetAccount(account)
            split.SetAmount(_cad(amount))
            split.SetValue(_cad(amount))
            if account is payable:
                one_split = split
        payment.CommitEdit()
        first.GetPostedLot().add_split(one_split)
        second.GetPostedLot().add_split(one_split)
        report.append('one payable split added to two lots, in turn:')
        for voucher in (first, second):
            lot = voucher.GetPostedLot()
            report.append(f'    {voucher.GetID()}: lot balance '
                          f'{lot.get_balance().to_string()}, '
                          f'{len(lot.get_split_list())} splits, '
                          f'paid {voucher.IsPaid()}')
    finally:
        repo.close()

    print()
    print('\n'.join(report))
