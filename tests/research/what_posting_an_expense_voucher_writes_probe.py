"""What posting an employee's expense voucher writes, and whether one
transaction can pay two employees' vouchers (Q-060).

An expense voucher is a `gncInvoice` owned by an employee. Its lines are priced
on the bill side, so it is built with the `Bill` class (CLAUDE.md finding 8).

1. E001's voucher has a 4000.00 CAD line paid in cash and a 50.00 CAD line
   paid by card, and E001's credit card account is `Card`. Which account does
   each line post to?
2. E002's voucher owes 6000.00 CAD. One transaction of -10000.00 CAD from the
   bank has a 4000.00 CAD split in E001's lot and a 6000.00 CAD split in
   E002's lot. Do both vouchers read as paid?

Run: ./scripts/test.sh <tag> tests/research/what_posting_an_expense_voucher_writes_probe.py -s
"""

from datetime import datetime
from decimal import Decimal

import gnucash.gnucash_core_c as gc
from gnucash import Account, GncNumeric, Split, Transaction
from gnucash.gnucash_business import Bill, Employee, Entry

from repositories.gnucash_repository import GnuCashRepository, SessionMode

NOVEMBER_30 = datetime(2026, 11, 30)
DECEMBER_15 = datetime(2026, 12, 15)


def _cad(amount):
    return GncNumeric(int(Decimal(amount) * 100), 100)


def _account(book, cad, name, kind):
    account = Account(book)
    account.SetName(name)
    account.SetType(kind)
    account.SetCommodity(cad)
    book.get_root_account().append_child(account)
    return account


def _voucher(book, cad, employee, voucher_id, lines, expense, payable):
    voucher = Bill(book, voucher_id, cad, employee)
    voucher.SetDateOpened(NOVEMBER_30)
    for amount, paid_by in lines:
        entry = Entry(book, voucher, NOVEMBER_30)
        entry.SetDescription('November salary')
        entry.SetQuantity(GncNumeric(1))
        entry.SetBillAccount(expense)
        entry.SetBillPrice(_cad(amount))
        entry.SetBillTaxable(False)
        entry.SetBillPayment(paid_by)
        voucher.AddEntry(entry)
    voucher.PostToAccount(payable, NOVEMBER_30, DECEMBER_15,
                          voucher_id, True, False)
    return voucher


def _splits(transaction):
    return [f'    {s.GetAccount().GetName():<18} {s.GetAmount().to_string():>12}'
            f'  {"in a lot" if s.GetLot() else "no lot"}'
            for s in transaction.GetSplitList()]


def test_what_posting_and_paying_two_vouchers_writes(tmp_path):
    report = []
    repo = GnuCashRepository(str(tmp_path / 'book.gnucash'))
    repo.open(SessionMode.NEW)
    try:
        book = repo.book
        cad = book.get_table().lookup('CURRENCY', 'CAD')
        bank = _account(book, cad, 'Bank', gc.ACCT_TYPE_BANK)
        payable = _account(book, cad, 'Salaries Payable', gc.ACCT_TYPE_PAYABLE)
        salary = _account(book, cad, 'Salary', gc.ACCT_TYPE_EXPENSE)
        card = _account(book, cad, 'Card', gc.ACCT_TYPE_CREDIT)

        pat = Employee(book, 'E001', cad, 'Pat Lee')
        pat.SetCCard(card)
        sam = Employee(book, 'E002', cad, 'Sam Wu')
        first = _voucher(book, cad, pat, 'EXP-E001',
                         [('4000', gc.GNC_PAYMENT_CASH),
                          ('50', gc.GNC_PAYMENT_CARD)], salary, payable)
        second = _voucher(book, cad, sam, 'EXP-E002',
                          [('6000', gc.GNC_PAYMENT_CASH)], salary, payable)
        report.append(f'owner type of a voucher: {first.GetOwnerType()}')
        report.append('posting EXP-E001:')
        report += _splits(first.GetPostedTxn())

        payment = Transaction(book)
        payment.BeginEdit()
        payment.SetCurrency(cad)
        payment.SetDate(15, 12, 2026)
        payment.SetDescription('Payroll provider: November salaries')
        settling = []
        for account, amount, voucher in [(bank, '-10000', None),
                                         (payable, '4000', first),
                                         (payable, '6000', second)]:
            split = Split(book)
            split.SetParent(payment)
            split.SetAccount(account)
            split.SetAmount(_cad(amount))
            split.SetValue(_cad(amount))
            if voucher is not None:
                settling.append((voucher, split))
        payment.CommitEdit()
        for voucher, split in settling:
            voucher.GetPostedLot().add_split(split)
        report.append(f'payment, type {payment.GetTxnType()!r}:')
        report += _splits(payment)
        for voucher in (first, second):
            report.append(f'{voucher.GetID()} paid: {voucher.IsPaid()}')
        repo.save()
    finally:
        repo.close()

    print()
    print('\n'.join(report))
