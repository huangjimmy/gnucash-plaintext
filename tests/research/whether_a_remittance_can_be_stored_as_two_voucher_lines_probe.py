"""Whether a remittance can be stored as two lines of an expense voucher, and
the two lines found again after a save and a reload (Q-060).

A remittance is an amount the company owes the CRA or an MPF trustee because
it pays a salary. It is stored as two lines of the employee's voucher: the
amount on an expense account, and minus the amount on a liability account.
Each line is a GnuCash object with its own guid, but nothing in GnuCash says
which two lines belong to one remittance. So each line holds a key whose
value is the guid of the other line.

Two vouchers, with round illustrative amounts, not computed from CRA tables:

- the simple form: a net-pay line of 3240.00 CAD on Expenses:Salaries, and one
  remittance of 1044.00 CAD booked to Expenses:Salaries and owed on
  Liabilities:Payroll Remittances;
- the itemized form: the same net pay, and five remittances. CPP 200.00 CAD,
  EI 60.00 CAD and income tax 500.00 CAD are withheld, so they are booked to
  Expenses:Salaries. The employer's CPP of 200.00 CAD and EI of 84.00 CAD are
  booked to expense accounts of their own.

What does each posting write, and does each line's key read back after a save
and a reload?

Run: ./scripts/test.sh <tag> tests/research/whether_a_remittance_can_be_stored_as_two_voucher_lines_probe.py -s
"""

from datetime import datetime
from decimal import Decimal

import gnucash.gnucash_core_c as gc
from gnucash import Account, GncNumeric, Query
from gnucash.gnucash_business import Bill, Employee, Entry

from infrastructure.gnucash.kvp import get_custom_metadata, set_custom_metadata
from repositories.gnucash_repository import GnuCashRepository, SessionMode
from services.gnucash_importer import _guid_of_a_qof_instance

NOVEMBER_30 = datetime(2026, 11, 30)
PARTNER_KEY = 'remittance_partner'


def _cad(amount):
    return GncNumeric(int(Decimal(amount) * 100), 100)


def _account(book, cad, name, kind):
    account = Account(book)
    account.SetName(name)
    account.SetType(kind)
    account.SetCommodity(cad)
    book.get_root_account().append_child(account)
    return account


def _line(book, voucher, description, account, amount):
    entry = Entry(book, voucher, NOVEMBER_30)
    entry.SetDescription(description)
    entry.SetQuantity(GncNumeric(1))
    entry.SetBillAccount(account)
    entry.SetBillPrice(_cad(amount))
    entry.SetBillTaxable(False)
    voucher.AddEntry(entry)
    return entry


def _voucher(book, cad, employee, voucher_id, net_pay_account, remittances,
             payable):
    voucher = Bill(book, voucher_id, cad, employee)
    voucher.SetDateOpened(NOVEMBER_30)
    _line(book, voucher, 'Net pay', net_pay_account, '3240')
    for description, amount, expense, liability in remittances:
        expense_line = _line(book, voucher, description, expense, amount)
        liability_line = _line(book, voucher, description, liability,
                               f'-{amount}')
        for line, partner in [(expense_line, liability_line),
                              (liability_line, expense_line)]:
            line.BeginEdit()
            set_custom_metadata(line, {PARTNER_KEY: _guid_of_a_qof_instance(partner)})
            line.CommitEdit()
    voucher.PostToAccount(payable, NOVEMBER_30, datetime(2026, 12, 15),
                          voucher_id, True, False)
    return voucher


def test_a_remittance_stored_as_two_lines(tmp_path):
    report = []
    path = str(tmp_path / 'book.gnucash')
    repo = GnuCashRepository(path)
    repo.open(SessionMode.NEW)
    try:
        book = repo.book
        cad = book.get_table().lookup('CURRENCY', 'CAD')
        payable = _account(book, cad, 'Salaries Payable', gc.ACCT_TYPE_PAYABLE)
        salaries = _account(book, cad, 'Salaries', gc.ACCT_TYPE_EXPENSE)
        employer_cpp = _account(book, cad, 'Employer CPP', gc.ACCT_TYPE_EXPENSE)
        employer_ei = _account(book, cad, 'Employer EI', gc.ACCT_TYPE_EXPENSE)
        remittances = _account(book, cad, 'Payroll Remittances',
                               gc.ACCT_TYPE_LIABILITY)
        cpp = _account(book, cad, 'CPP Payable', gc.ACCT_TYPE_LIABILITY)
        ei = _account(book, cad, 'EI Payable', gc.ACCT_TYPE_LIABILITY)
        tax = _account(book, cad, 'Income Tax Withheld', gc.ACCT_TYPE_LIABILITY)

        simple = _voucher(book, cad, Employee(book, 'E001', cad, 'Pat Lee'),
                          'EXP-SIMPLE', salaries,
                          [('CRA remittance', '1044', salaries, remittances)],
                          payable)
        itemized = _voucher(book, cad, Employee(book, 'E002', cad, 'Sam Wu'),
                            'EXP-ITEMIZED', salaries,
                            [('CPP withheld', '200', salaries, cpp),
                             ('EI withheld', '60', salaries, ei),
                             ('Income tax withheld', '500', salaries, tax),
                             ('Employer CPP', '200', employer_cpp, cpp),
                             ('Employer EI', '84', employer_ei, ei)],
                            payable)
        for voucher in (simple, itemized):
            report.append(f'{voucher.GetID()}: total '
                          f'{voucher.GetTotal().to_string()}, posting:')
            report += [f'    {s.GetAccount().GetName():<20} '
                       f'{s.GetAmount().to_string():>12}'
                       for s in voucher.GetPostedTxn().GetSplitList()]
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
            voucher = Bill(instance=raw)
            lines = list(voucher.GetEntries())
            by_guid = {_guid_of_a_qof_instance(line): line for line in lines}
            report.append(f'reloaded {voucher.GetID()}, {len(lines)} lines, '
                          'in the order GnuCash returns them:')
            for line in lines:
                partner_guid = get_custom_metadata(line).get(PARTNER_KEY)
                partner = by_guid.get(partner_guid)
                points_back = (partner is not None and
                               get_custom_metadata(partner).get(PARTNER_KEY)
                               == _guid_of_a_qof_instance(line))
                report.append(
                    f'    {line.GetDescription():<20} '
                    f'{line.GetBillPrice().to_string():>10}  '
                    + ('no partner' if partner_guid is None else
                       f'partner {partner.GetBillPrice().to_string() if partner else "MISSING"}'
                       f', points back: {points_back}'))
        query.destroy()
    finally:
        repo.close()

    print()
    print('\n'.join(report))
