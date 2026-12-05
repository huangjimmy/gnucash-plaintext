"""Employees, their expense vouchers and the remittance link: every field, every refusal (Q-060).

Built on the author's Hong Kong case in
`docs/issues/Q-060-accrue-and-pay-employees-salaries-through-expense-vouchers.md`:
B01 earns 20,000.00 HKD for next month, 1,000.00 HKD of MPF is deducted from
it and the employer contributes another 1,000.00 HKD. The scenario tests run
the whole case for three months; these run one employee's month, and change
one thing at a time.
"""

import calendar
import re
from datetime import date

import pytest
from click.testing import CliRunner

from infrastructure.gnucash.kvp import get_custom_metadata, set_custom_metadata
from repositories.gnucash_repository import GnuCashRepository, SessionMode
from services.gnucash_importer import REMITTANCE_PARTNER_KEY
from tests.conftest import _run


def _next_month(today):
    year, month = (today.year + 1, 1) if today.month == 12 else (today.year, today.month + 1)
    after = (year + 1, 1) if month == 12 else (year, month + 1)
    return (f'{year:04d}-{month:02d}',
            date(year, month, calendar.monthrange(year, month)[1]), date(*after, 10))


LABEL, LAST_DAY, TENTH = _next_month(date.today())
MPF = 'a2000000000000000000000000000001'
NET_PAY = 'b0100000000000000000000000000001'

ACCOUNTS = ''.join(
    f'2026-01-01 open {path}\n\ttype: "{kind}"\n'
    f'\tcommodity.namespace: "CURRENCY"\n\tcommodity.mnemonic: "{code}"\n'
    for path, kind, code in [
        ('Assets', 'Asset', 'HKD'), ('Assets:Bank', 'Bank', 'HKD'),
        ('Assets:Suspense', 'Asset', 'HKD'), ('Assets:Bank CAD', 'Bank', 'CAD'),
        ('Liabilities', 'Liability', 'HKD'),
        ('Liabilities:Company Card', 'Credit Card', 'HKD'),
        ('Liabilities:Salaries Payable', 'Payable', 'HKD'),
        ('Liabilities:MPF Payable', 'Liability', 'HKD'),
        ('Liabilities:MPF Payable:Employee', 'Liability', 'HKD'),
        ('Liabilities:MPF Payable:Employer', 'Liability', 'HKD'),
        ('Expenses', 'Expense', 'HKD'), ('Expenses:Salaries', 'Expense', 'HKD'),
        ('Expenses:MPF Employer Contribution', 'Expense', 'HKD')]) + """
company
\tname: "A Hong Kong Company Paying Ten Employees"
\tbase_currency: "HKD"

employee "B01"
\tname: "Employee B01"
\tcurrency: HKD
"""

BANK = f"""
{LAST_DAY} * "Salary: B01"
\tguid: "{NET_PAY}"
\tAssets:Bank -19000.00 HKD
\tAssets:Suspense 19000.00 HKD

{TENTH} * "MPF contribution: {LABEL}"
\tguid: "{MPF}"
\tAssets:Bank -2000.00 HKD
\t\tguid: "a2000000000000000000000000000002"
\tAssets:Suspense 2000.00 HKD
"""

EMPLOYEE_S = "\tdescription: \"MPF, employee's contribution\"\n"
EMPLOYER_S = "\tdescription: \"MPF, employer's contribution\"\n"


def _remittance(description, expense, liability=None, txn=MPF, amount='1000.00', more=''):
    liability = liability or 'Liabilities:MPF Payable'
    return (f'\tremittance:\n\t\tdescription: "{description}"\n'
            f'\t\tamount: {amount}\n\t\texpense_account: "{expense}"\n'
            f'\t\tliability_account: "{liability}"\n'
            + (f'\t\ttxn_guid: "{txn}"\n' if txn else '') + more)


def _voucher(remittances=None, voucher_id='EXP-B01', currency='HKD', after_entry='',
             payment=True):
    if remittances is None:
        remittances = (_remittance("MPF, employee's contribution", 'Expenses:Salaries')
                       + _remittance("MPF, employer's contribution",
                                     'Expenses:MPF Employer Contribution'))
    return (f'\nexpense_voucher "{voucher_id}"\n\temployee_id: "B01"\n'
            f'\tcurrency: {currency}\n\tdate_opened: {LAST_DAY}\n'
            f'\tentry:\n\t\tdate: {LAST_DAY}\n\t\tdescription: "{LABEL} salary, net pay"\n'
            f'\t\taccount: "Expenses:Salaries"\n\t\tquantity: 1\n\t\tprice: 19000.00\n'
            f'\t\ttaxable: false\n' + after_entry + remittances
            + f'\tposted:\n\t\tdate: {LAST_DAY}\n\t\tdue: {LAST_DAY}\n'
              f'\t\tap_account: "Liabilities:Salaries Payable"\n'
              f'\t\tmemo: "{LABEL} salary: B01"\n\t\taccumulate: true\n'
            + (f'\tpayment:\n\t\tdate: {LAST_DAY}\n\t\tamount: 19000.00\n'
               f'\t\tbank_account: "Assets:Bank"\n\t\ttxn_guid: "{NET_PAY}"\n'
               if payment else ''))


def _import(book, tmp_path, text, *flags, name='file.txt'):
    ledger = tmp_path / name
    ledger.write_text(text)
    return _run(CliRunner(), 'import', str(book), str(ledger), *flags)


def _book(tmp_path):
    book = tmp_path / 'book.gnucash'
    done = _import(book, tmp_path, ACCOUNTS + BANK, '--new', '--include-business-objects')
    assert done.exit_code == 0, done.output
    return book


def _export(book, tmp_path):
    ledger = tmp_path / 'exported.txt'
    done = _run(CliRunner(), 'export', str(book), str(ledger), '--include-business-objects')
    assert done.exit_code == 0, done.output
    return ledger.read_text()


def _mpf_splits(text):
    block = re.search(rf'^\S[^\n]*\n\tguid: "{MPF}"\n(?:\t[^\n]*\n)*', text, re.M).group(0)
    return sorted(re.findall(r'^\t(\S[^\n]*?) (-?[\d.]+) HKD$', block, re.M))


# ── employees ───────────────────────────────────────────────────────────────

EVERY_FIELD = """
employee "B01"
\tname: "Employee B01"
\tcurrency: HKD
\tusername: "b01"
\trate: 125
\tworkday: 8
\tcredit_card_account: "Liabilities:Company Card"
\taddr[0]: "1 Queen's Road"
\tactive: false
\tdepartment: "Kitchen"
"""


def test_every_field_of_an_employee_is_written_exported_and_read_back_unchanged(tmp_path):
    book = _book(tmp_path)
    done = _import(book, tmp_path, EVERY_FIELD, '--include-business-objects')
    assert 'employee "B01": updated' in done.output, done.output
    text = _export(book, tmp_path)
    for line in ('\tusername: "b01"', '\trate: 125', '\tworkday: 8',
                 '\tcredit_card_account: "Liabilities:Company Card"',
                 '\taddr[0]: "1 Queen\'s Road"', '\tactive: #False',
                 '\tdepartment: "Kitchen"'):
        assert line in text, text
    again = _import(book, tmp_path, EVERY_FIELD, '--include-business-objects')
    assert 'employee "B01": unchanged' in again.output, again.output


@pytest.mark.parametrize('was, now', [
    ('\tname: "Employee B01"', '\tname: "Employee B01, Kitchen"'),
    ('\tusername: "b01"', '\tusername: "kitchen01"'),
    ('\trate: 125', '\trate: 130'),
    ('\tcredit_card_account: "Liabilities:Company Card"',
     '\tcredit_card_account: "Liabilities:MPF Payable"'),
    ('\taddr[0]: "1 Queen\'s Road"', '\taddr[0]: "2 Queen\'s Road"'),
    ('\tactive: false', '\tactive: true'),
    ('\tdepartment: "Kitchen"', '\tdepartment: "Office"'),
], ids=['name', 'username', 'rate', 'card', 'address', 'active', 'custom key'])
def test_one_field_changed_is_written(tmp_path, was, now):
    book = _book(tmp_path)
    assert _import(book, tmp_path, EVERY_FIELD, '--include-business-objects').exit_code == 0
    done = _import(book, tmp_path, EVERY_FIELD.replace(was, now), '--include-business-objects')
    assert 'employee "B01": updated' in done.output, done.output
    assert now in _export(book, tmp_path).replace('active: #True', 'active: true') \
        or now == '\tactive: true', now


def test_a_credit_card_account_the_book_has_not_got_is_refused(tmp_path):
    book = _book(tmp_path)
    done = _import(book, tmp_path, EVERY_FIELD.replace('Company Card', 'No Such Card'),
                   '--include-business-objects')
    assert done.exit_code != 0
    assert ('employee "B01": credit_card_account \'Liabilities:No Such Card\' is not '
            'an account of this book') in done.output, done.output


def test_an_employee_s_currency_is_not_changed_by_editing_it(tmp_path):
    book = _book(tmp_path)
    done = _import(book, tmp_path, EVERY_FIELD.replace('currency: HKD', 'currency: CAD'),
                   '--include-business-objects')
    assert done.exit_code != 0
    assert "what an employee's expense vouchers are created in" in done.output, done.output


# ── the file's shape ────────────────────────────────────────────────────────

def test_a_remittance_block_outside_an_expense_voucher_is_refused(tmp_path):
    book = _book(tmp_path)
    done = _import(book, tmp_path, '\nvendor "V1"\n\tname: "V"\n\tcurrency: HKD\n'
                   + _remittance('x', 'Expenses:Salaries'), '--include-business-objects')
    assert done.exit_code != 0
    assert 'a `remittance:` block belongs under an `expense_voucher`' in done.output, done.output


def test_a_block_under_a_remittance_block_is_refused(tmp_path):
    book = _book(tmp_path)
    nested = _remittance('x', 'Expenses:Salaries', more='\t\tposted:\n')
    done = _import(book, tmp_path, _voucher(remittances=nested), '--include-business-objects')
    assert done.exit_code != 0
    assert 'under a `remittance:` block only its keys are read' in done.output, done.output


@pytest.mark.parametrize('remittances, after_entry, said', [
    (_remittance('x', 'Expenses:Salaries').replace('\t\tamount: 1000.00\n', ''), '',
     'this one has no `amount:`'),
    (_remittance('x', 'Expenses:Salaries', more='\t\tpaid_on: "2027-01-10"\n'), '',
     'nothing would read `paid_on:`'),
    (_remittance('x', 'Expenses:Salaries', amount='"a thousand"'), '',
     'amount: "a thousand" is not a figure'),
    (_remittance('x', 'Expenses:Salaries', amount='0'), '', 'amount: 0 is not above zero'),
    (_remittance('x', 'Expenses:Salaries', txn='not-a-guid'), '', 'not-a-guid'),
    (_remittance('x', 'Expenses:Salaries') + '\tentry:\n\t\tdate: 2026-01-01\n', '',
     'an `entry:` block is written after a `remittance:` block'),
], ids=['no amount', 'unread key', 'not a figure', 'zero', 'bad guid', 'entry after'])
def test_a_remittance_block_the_import_cannot_read_is_refused(tmp_path, remittances,
                                                              after_entry, said):
    book = _book(tmp_path)
    done = _import(book, tmp_path, _voucher(remittances=remittances, after_entry=after_entry),
                   '--include-business-objects')
    assert done.exit_code != 0
    assert 'expense_voucher "EXP-B01"' in done.output and said in done.output, done.output


def test_a_remittance_block_after_the_posting_is_refused(tmp_path):
    book = _book(tmp_path)
    text = _voucher(remittances='', payment=False) + _remittance('x', 'Expenses:Salaries')
    done = _import(book, tmp_path, text, '--include-business-objects')
    assert done.exit_code != 0
    assert 'a `remittance:` block is written after `posted:`' in done.output, done.output


# ── the remittance link ─────────────────────────────────────────────────────

A_VENDOR_S_BILL = f"""
vendor "V1"
\tname: "A Supplier"
\tcurrency: HKD

bill "BILL-V1"
\tvendor_id: "V1"
\tcurrency: HKD
\tdate_opened: {LAST_DAY}
\tentry:
\t\tdate: {LAST_DAY}
\t\tdescription: "Office supplies"
\t\taccount: "Expenses:Salaries"
\t\tquantity: 1
\t\tprice: 100.00
\t\ttaxable: false
\tposted: none
"""


def test_the_mpf_payment_is_linked_once_and_unchanged_after(tmp_path):
    """Beside a vendor's bill, whose lines state no remittance."""
    book = _book(tmp_path)
    done = _import(book, tmp_path, A_VENDOR_S_BILL + _voucher(), '--include-business-objects')
    assert done.exit_code == 0, done.output
    assert f'remittance transaction "{MPF}": linked' in done.output, done.output
    assert _mpf_splits(_export(book, tmp_path)) == [
        ('Assets:Bank', '-2000.00'), ('Liabilities:MPF Payable', '2000.00')]
    again = _import(book, tmp_path, _voucher(), '--include-business-objects')
    assert 'expense_voucher "EXP-B01": unchanged' in again.output, again.output
    assert f'remittance transaction "{MPF}": unchanged' in again.output, again.output


def test_a_transaction_stated_after_the_voucher_was_imported_is_linked_then(tmp_path):
    book = _book(tmp_path)
    plain = (_remittance("MPF, employee's contribution", 'Expenses:Salaries', txn=None)
             + _remittance("MPF, employer's contribution",
                           'Expenses:MPF Employer Contribution', txn=None))
    first = _import(book, tmp_path, _voucher(remittances=plain), '--include-business-objects')
    assert first.exit_code == 0 and 'remittance transaction' not in first.output, first.output
    exported = _export(book, tmp_path)
    assert exported.count('\tremittance:') == 2 and '\t\ttxn_guid: "a2' not in exported, exported
    then = _import(book, tmp_path, _voucher(), '--include-business-objects')
    assert 'expense_voucher "EXP-B01": updated' in then.output, then.output
    assert f'remittance transaction "{MPF}": linked' in then.output, then.output
    assert f'txn_guid: "{MPF}"' in _export(book, tmp_path)


def test_each_liability_account_the_blocks_state_gets_one_split(tmp_path):
    book = _book(tmp_path)
    two = (_remittance("MPF, employee's contribution", 'Expenses:Salaries',
                       'Liabilities:MPF Payable:Employee')
           + _remittance("MPF, employer's contribution", 'Expenses:MPF Employer Contribution',
                         'Liabilities:MPF Payable:Employer'))
    done = _import(book, tmp_path, _voucher(remittances=two), '--include-business-objects')
    assert done.exit_code == 0, done.output
    assert _mpf_splits(_export(book, tmp_path)) == [
        ('Assets:Bank', '-2000.00'), ('Liabilities:MPF Payable:Employee', '1000.00'),
        ('Liabilities:MPF Payable:Employer', '1000.00')]


def test_a_transaction_the_book_has_not_got_is_refused(tmp_path):
    book = _book(tmp_path)
    other = 'a3000000000000000000000000000001'
    done = _import(book, tmp_path, _voucher(_remittance('x', 'Expenses:Salaries', txn=other)),
                   '--include-business-objects')
    assert done.exit_code != 0
    assert f'remittance transaction {other}: this book has no transaction' in done.output


def test_a_voucher_in_another_currency_than_the_transaction_is_refused(tmp_path):
    book = _book(tmp_path)
    cad = f'\n{TENTH} * "MPF in CAD"\n\tguid: "a4000000000000000000000000000001"\n' \
          f'\tAssets:Bank CAD -2000.00 CAD\n\tAssets:Suspense 2000.00 HKD\n' \
          f'\t\tvalue: 2000.00\n'
    assert _import(book, tmp_path, cad, name='cad.txt').exit_code == 0
    remit = _remittance('x', 'Expenses:Salaries', txn='a4000000000000000000000000000001',
                        amount='2000.00')
    done = _import(book, tmp_path, _voucher(remit), '--include-business-objects')
    assert done.exit_code != 0
    assert 'is in CAD, and expense voucher "EXP-B01" is in HKD' in done.output, done.output


def test_a_liability_account_kept_in_another_currency_is_refused(tmp_path):
    book = _book(tmp_path)
    cad = ('2026-01-01 open Liabilities:MPF Payable CAD\n\ttype: "Liability"\n'
           '\tcommodity.namespace: "CURRENCY"\n\tcommodity.mnemonic: "CAD"\n')
    assert _import(book, tmp_path, cad, name='cad.txt').exit_code == 0
    remit = _remittance('x', 'Expenses:Salaries', 'Liabilities:MPF Payable CAD',
                        amount='2000.00')
    done = _import(book, tmp_path, _voucher(remit), '--include-business-objects')
    assert done.exit_code != 0
    assert ("a remittance is owed in the voucher's currency, HKD, and Liabilities:MPF "
            "Payable CAD is kept in CAD") in done.output, done.output


def test_blocks_that_do_not_add_up_to_the_suspense_split_are_refused(tmp_path):
    book = _book(tmp_path)
    one = _remittance("MPF, employee's contribution", 'Expenses:Salaries')
    done = _import(book, tmp_path, _voucher(remittances=one), '--include-business-objects')
    assert done.exit_code != 0
    assert ('the remittances stating it add up to 1000.00 on Liabilities:MPF Payable, '
            '1000.00 in all, and it has to hold one split of that amount on a holding '
            'account for them to take its place. It holds: 2000.00 on Assets:Suspense'
            ) in done.output, done.output
    assert _mpf_splits(_export(book, tmp_path)) == [
        ('Assets:Bank', '-2000.00'), ('Assets:Suspense', '2000.00')]


def test_a_second_file_stating_a_linked_transaction_is_refused(tmp_path):
    """The transaction paid B01's 2,000.00 of MPF. A second voucher saying it paid 2,000.00 more is refused."""
    book = _book(tmp_path)
    assert _import(book, tmp_path, _voucher(), '--include-business-objects').exit_code == 0
    other = _voucher(voucher_id='EXP-B01-AGAIN', payment=False)
    done = _import(book, tmp_path, other, '--include-business-objects')
    assert done.exit_code != 0
    assert (f'remittance transaction {MPF} already holds 2000.00 on Liabilities:MPF '
            f'Payable, and the remittances stating it add up to 4000.00 on '
            f'Liabilities:MPF Payable') in done.output, done.output
    assert 'EXP-B01-AGAIN' not in _export(book, tmp_path)


# ── correcting a posted voucher ─────────────────────────────────────────────

def test_a_posted_voucher_is_corrected_by_unposting_it_and_importing_it_again(tmp_path):
    book = _book(tmp_path)
    assert _import(book, tmp_path, _voucher(), '--include-business-objects').exit_code == 0
    corrected = _voucher().replace(f'"{LABEL} salary, net pay"', f'"{LABEL} salary, B01 net pay"')
    refused = _import(book, tmp_path, corrected, '--include-business-objects')
    assert refused.exit_code != 0 and 'unpost-bills <book> EXP-B01' in refused.output
    assert 'this expense voucher is posted, and this file changes it' in refused.output, \
        refused.output
    unposted = _run(CliRunner(), 'unpost-bills', str(book), 'EXP-B01')
    assert unposted.exit_code == 0, unposted.output
    assert '1 bank-side payment transaction is now orphaned' in unposted.output, \
        unposted.output
    assert 'If you intend to re-pay this expense voucher, either:' in unposted.output, \
        unposted.output
    done = _import(book, tmp_path, corrected, '--include-business-objects')
    assert 'expense_voucher "EXP-B01": updated' in done.output, done.output
    assert f'remittance transaction "{MPF}": unchanged' in done.output, done.output
    text = _export(book, tmp_path)
    assert f'"{LABEL} salary, B01 net pay"' in text and f'txn_guid: "{NET_PAY}"' in text
    for account in ('Liabilities:Salaries Payable', 'Liabilities:MPF Payable',
                    'Assets:Suspense'):
        printed = _run(CliRunner(), 'account-balance', str(book), account,
                       '--as-of', TENTH.isoformat()).output
        assert re.search(rf'^\s+{account}\s+0(?:\.00)? HKD$', printed, re.M), printed


# ── the export ──────────────────────────────────────────────────────────────

def test_two_lines_that_do_not_point_at_each_other_are_exported_as_lines(tmp_path):
    book = _book(tmp_path)
    assert _import(book, tmp_path, _voucher(), '--include-business-objects').exit_code == 0
    repo = GnuCashRepository(str(book))
    repo.open(SessionMode.NORMAL)
    try:
        from gnucash import Query

        from infrastructure.gnucash.utils import wrap_invoice_or_bill
        query = Query()
        query.search_for('gncInvoice')
        query.set_book(repo.book)
        voucher = wrap_invoice_or_bill(query.run()[0])
        query.destroy()
        for line in voucher.GetEntries():
            held = get_custom_metadata(line)
            if held:
                line.BeginEdit()
                set_custom_metadata(line, {REMITTANCE_PARTNER_KEY: '0' * 32})
                line.CommitEdit()
        repo.save()
    finally:
        repo.close()
    text = _export(book, tmp_path)
    assert '\tremittance:' not in text, text
    assert text.count('\tentry:') == 5, text
