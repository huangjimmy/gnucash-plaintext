"""What GnuCash does when a payment transaction already in the book is linked
to employees' expense vouchers (Q-060), in the author's two cases.

GnuCash links an existing transaction from the register, with Actions →
Assign as payment. That opens the Process Payment dialog on the transaction,
and the dialog's OK calls `gncOwnerApplyPaymentSecs` with the transaction as
its second argument.

On 2026-11-30 the company posts one voucher for each of E001 and E002. Each
voucher puts 8000.00 CAD on Salaries, owes the employee 5000.00 CAD of net
pay on Salaries Payable, and owes the CRA 3000.00 CAD on Payroll Remittances.

Case 2. On 2026-12-15 the company pays E001 5000.00 CAD by one transaction,
   in the book as Bank -5000.00 CAD and Suspense +5000.00 CAD. It is linked
   to E001 for 5000.00 CAD.
Case 1. On 2026-12-15 the company sends the payroll provider 16000.00 CAD by
   one transaction, which pays both employees' net pay and the CRA. It is in
   the book as Bank -16000.00 CAD, Payroll Remittances +3000.00 CAD for E001,
   Payroll Remittances +3000.00 CAD for E002 and Suspense +10000.00 CAD. It is linked to E001 for 5000.00 CAD, then to
   E002 for 5000.00 CAD.

What does the transaction hold after each link, does the bank split keep its
guid and its amount, and which vouchers read as paid?

Run: ./scripts/test.sh <tag> tests/research/what_gnucash_s_assign_as_payment_does_to_a_transaction_already_in_the_book_probe.py -s
"""

import ctypes
from datetime import datetime
from decimal import Decimal

import gnucash.gnucash_core_c as gc
from gnucash import Account, GncLot, GncNumeric, Split, Transaction
from gnucash.gnucash_business import Bill, Employee, Entry

from infrastructure.gnucash.engine import load_gnc_engine
from infrastructure.gnucash.utils import qof_instance, qof_pointer
from repositories.gnucash_repository import GnuCashRepository, SessionMode

NOVEMBER_30 = datetime(2026, 11, 30)
DECEMBER_15_SECONDS = int(datetime(2026, 12, 15, 12).timestamp())


class _Numeric(ctypes.Structure):
    _fields_ = [('num', ctypes.c_int64), ('denom', ctypes.c_int64)]


def _cad(amount):
    return GncNumeric(int(Decimal(amount) * 100), 100)


def _account(book, cad, title, kind):
    account = Account(book)
    account.SetName(title)
    account.SetType(kind)
    account.SetCommodity(cad)
    book.get_root_account().append_child(account)
    return account


def _voucher(book, cad, employee, voucher_id, accounts):
    """Gross 8000.00 on Salaries, 3000.00 owed to the CRA, 5000.00 net pay."""
    voucher = Bill(book, voucher_id, cad, employee)
    voucher.SetDateOpened(NOVEMBER_30)
    for account, price in [(accounts['salaries'], '8000'),
                           (accounts['remittances'], '-3000')]:
        entry = Entry(book, voucher, NOVEMBER_30)
        entry.SetQuantity(GncNumeric(1))
        entry.SetBillAccount(account)
        entry.SetBillPrice(_cad(price))
        entry.SetBillTaxable(False)
        voucher.AddEntry(entry)
    voucher.PostToAccount(accounts['payable'], NOVEMBER_30,
                          datetime(2026, 12, 15), voucher_id, True, False)
    return voucher


def _transaction_from_the_bank(book, cad, splits):
    transaction = Transaction(book)
    transaction.BeginEdit()
    transaction.SetCurrency(cad)
    transaction.SetDate(15, 12, 2026)
    transaction.SetDescription('Payroll: November')
    for account, figure in splits:
        split = Split(book)
        split.SetParent(transaction)
        split.SetAccount(account)
        split.SetAmount(_cad(figure))
        split.SetValue(_cad(figure))
    transaction.CommitEdit()
    return transaction


def _link(employee, transaction, voucher, accounts, amount):
    """The call the dialog's OK makes, with the transaction preset.

    Through ctypes: SWIG refuses the transaction on every build ("argument 2
    of type 'Transaction **'"). The lots are a GList holding the voucher's
    posted lot, which is what the dialog passes for a document ticked in it.
    The call frees that list itself: freeing it here as well aborts with
    "double free or corruption".
    """
    lib = load_gnc_engine()
    lib.gncOwnerNew.restype = ctypes.c_void_p
    lib.gncOwnerNew.argtypes = []
    lib.gncOwnerInitEmployee.restype = None
    lib.gncOwnerInitEmployee.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    lib.gncOwnerFree.restype = None
    lib.gncOwnerFree.argtypes = [ctypes.c_void_p]
    lib.g_list_append.restype = ctypes.c_void_p
    lib.g_list_append.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    lib.gncOwnerApplyPaymentSecs.restype = None
    lib.gncOwnerApplyPaymentSecs.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_void_p, _Numeric, _Numeric, ctypes.c_int64,
        ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
    owner = lib.gncOwnerNew()
    lib.gncOwnerInitEmployee(owner, qof_pointer(employee))
    lots = lib.g_list_append(None, qof_pointer(voucher.GetPostedLot()))
    preset = ctypes.c_void_p(qof_pointer(transaction))
    lib.gncOwnerApplyPaymentSecs(
        owner, ctypes.byref(preset), lots, qof_pointer(accounts['payable']),
        qof_pointer(accounts['bank']), _Numeric(-int(Decimal(amount) * 100), 100),
        _Numeric(1, 1), DECEMBER_15_SECONDS, b'Payroll', b'', 1)
    lib.gncOwnerFree(owner)
    return preset.value == qof_pointer(transaction)


def _lot_title(split):
    lot = split.GetLot()
    return GncLot(instance=qof_instance(lot)).get_title() if lot else 'no lot'


def _describe(report, transaction, vouchers, bank_guid):
    report.append(f'    transaction type {transaction.GetTxnType()!r}:')
    for split in transaction.GetSplitList():
        kept = ('  (the bank split from the bank)'
                if split.GetGUID().to_string() == bank_guid else '')
        report.append(f'        {split.GetAccount().GetName():<20} '
                      f'{split.GetAmount().to_string():>14}  '
                      f'{_lot_title(split)}{kept}')
    report += [f'    {v.GetID()} paid: {v.IsPaid()}' for v in vouchers]


def _balances(report, accounts):
    report.append('    balances: ' + ', '.join(
        f'{account.GetName()} {account.GetBalance().to_string()}'
        for account in accounts.values()))


def test_assign_as_payment_in_the_authors_two_cases(tmp_path):
    report = []
    for case in ('2', '1'):
        repo = GnuCashRepository(str(tmp_path / f'case{case}.gnucash'))
        repo.open(SessionMode.NEW)
        try:
            book = repo.book
            cad = book.get_table().lookup('CURRENCY', 'CAD')
            accounts = {
                'bank': _account(book, cad, 'Bank', gc.ACCT_TYPE_BANK),
                'suspense': _account(book, cad, 'Suspense', gc.ACCT_TYPE_ASSET),
                'payable': _account(book, cad, 'Salaries Payable',
                                    gc.ACCT_TYPE_PAYABLE),
                'remittances': _account(book, cad, 'Payroll Remittances',
                                        gc.ACCT_TYPE_LIABILITY),
                'salaries': _account(book, cad, 'Salaries', gc.ACCT_TYPE_EXPENSE),
            }
            e001 = Employee(book, 'E001', cad, 'Pat Lee')
            e002 = Employee(book, 'E002', cad, 'Sam Wu')
            first = _voucher(book, cad, e001, 'EXP-2026-11-E001', accounts)
            second = _voucher(book, cad, e002, 'EXP-2026-11-E002', accounts)
            vouchers = [first, second]

            if case == '2':
                report.append('Case 2: one transaction pays E001 5000.00 CAD')
                transaction = _transaction_from_the_bank(book, cad, [
                    (accounts['bank'], '-5000'), (accounts['suspense'], '5000')])
                links = [(e001, first)]
            else:
                report.append('Case 1: one transaction of 16000.00 CAD to the '
                              'payroll provider')
                transaction = _transaction_from_the_bank(book, cad, [
                    (accounts['bank'], '-16000'),
                    (accounts['remittances'], '3000'),
                    (accounts['remittances'], '3000'),
                    (accounts['suspense'], '10000')])
                links = [(e001, first), (e002, second)]
            bank_guid = next(s.GetGUID().to_string()
                             for s in transaction.GetSplitList()
                             if s.GetAccount().GetName() == 'Bank')
            report.append('  before linking:')
            _describe(report, transaction, vouchers, bank_guid)
            for employee, voucher in links:
                same = _link(employee, transaction, voucher, accounts, '5000')
                report.append(f'  after linking it to {employee.GetID()} for '
                              f'5000.00 CAD (the same transaction: {same}):')
                _describe(report, transaction, vouchers, bank_guid)
            _balances(report, accounts)
        finally:
            repo.close()

    report.append('Case 1 as the author states it, written directly: Bank '
                  '-16000.00, E001 5000.00, E002 5000.00, E001 CRA remittance '
                  '3000.00, E002 CRA remittance 3000.00, in one transaction')
    path = str(tmp_path / 'case1-as-stated.gnucash')
    repo = GnuCashRepository(path)
    repo.open(SessionMode.NEW)
    try:
        book = repo.book
        cad = book.get_table().lookup('CURRENCY', 'CAD')
        accounts = {
            'bank': _account(book, cad, 'Bank', gc.ACCT_TYPE_BANK),
            'payable': _account(book, cad, 'Salaries Payable',
                                gc.ACCT_TYPE_PAYABLE),
            'remittances': _account(book, cad, 'Payroll Remittances',
                                    gc.ACCT_TYPE_LIABILITY),
            'salaries': _account(book, cad, 'Salaries', gc.ACCT_TYPE_EXPENSE),
        }
        first = _voucher(book, cad, Employee(book, 'E001', cad, 'Pat Lee'),
                         'EXP-2026-11-E001', accounts)
        second = _voucher(book, cad, Employee(book, 'E002', cad, 'Sam Wu'),
                          'EXP-2026-11-E002', accounts)
        transaction = _transaction_from_the_bank(book, cad, [
            (accounts['bank'], '-16000'),
            (accounts['payable'], '5000'),
            (accounts['payable'], '5000'),
            (accounts['remittances'], '3000'),
            (accounts['remittances'], '3000')])
        on_the_payable = [s for s in transaction.GetSplitList()
                          if s.GetAccount().GetName() == 'Salaries Payable']
        first.GetPostedLot().add_split(on_the_payable[0])
        second.GetPostedLot().add_split(on_the_payable[1])
        transaction_guid = transaction.GetGUID().to_string()
        repo.save()
    finally:
        repo.close()
    repo = GnuCashRepository(path)
    repo.open(SessionMode.READ_ONLY)
    try:
        transaction = next(t for t in repo.get_all_transactions()
                           if t.GetGUID().to_string() == transaction_guid)
        report.append('  after a save and a reload:')
        report += [f'        {s.GetAccount().GetName():<20} '
                   f'{s.GetAmount().to_string():>14}  {_lot_title(s)}'
                   for s in transaction.GetSplitList()]
        accounts = {name: repo.get_account(name) for name in
                    ('Bank', 'Salaries Payable', 'Payroll Remittances',
                     'Salaries')}
        report.append('    balances: ' + ', '.join(
            f'{name} {account.GetBalance().to_string()}'
            for name, account in accounts.items()))
        for lot in accounts['Salaries Payable'].GetLotList():
            lot = GncLot(instance=qof_instance(lot))
            report.append(f'    lot {lot.get_title()}: balance '
                          f'{lot.get_balance().to_string()}, closed '
                          f'{lot.is_closed()}')
    finally:
        repo.close()

    print()
    print('\n'.join(report))
