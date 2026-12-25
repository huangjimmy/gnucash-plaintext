"""An MPF transfer and the salary transfers each have a bank fee, and are linked to the employees' salary accruals (Q-060).

Reported by another team of the author's: a Hong Kong bank charges 1.00 HKD
for each FPS transfer, and the fee is a split of the transfer's own
transaction. Their MPF contribution payment, as their book holds it:

    Expenses:Employee benefits expense:Wages and salaries:Staff salaries   4800.00 HKD   轉數快轉賬
    Expenses:Other expenses, by nature:Bank charges                           1.00 HKD   FPS匯出收費
    ZA Bank Chequing                                                      -4800.00 HKD   轉數快轉賬 成功
    ZA Bank Chequing                                                         -1.00 HKD   FPS匯出收費 成功

The import refused to link it to the remittances, because it has two splits
the remittances could replace. A `remittance:` block now gives the split in
`txn_split_guid:`, as a `payment:` block does for the salary transfer.

Two employees, B01 and B02, each earn 24,000.00 HKD a month: 22,800.00 HKD of
net pay, 1,200.00 HKD of the employee's MPF contribution and 1,200.00 HKD of
the employer's, all booked to Staff salaries and the MPF owed on
Liabilities:MPF Payable. For next month, next month + 1 and next month + 2,
counted from the day the test runs:

- on the month's last day, each employee's salary accrual is posted;
- on the 3rd of the month after, each employee's net pay is paid by one FPS
  transfer: the bank -22,801.00, Bank charges +1.00, Staff salaries +22,800.00;
- on the 10th of the month after, one FPS transfer pays the trustee both
  employees' MPF, 4,800.00, with the four splits above.

The first month's salary accruals are also imported with their `remittance:` blocks
changed, and each change is refused with the MPF transfer left as the bank
brought it in: no `txn_split_guid:`, `txn_split_guid:` with no `txn_guid:`,
one block giving the fee's split beside three giving Staff salaries, a guid
the transfer has no split of, and the fee's split, whose 1.00 is not the
4,800.00 the remittances add up to.
"""

import calendar
import re
from datetime import date
from fractions import Fraction

from click.testing import CliRunner

from tests.conftest import _run

SALARIES = 'Expenses:Employee benefits expense:Wages and salaries:Staff salaries'
CHARGES = 'Expenses:Other expenses, by nature:Bank charges'
BANKS = 'Assets:Current assets:Cash and cash equivalents:Cash:Balances with banks'
BANK = f'{BANKS}:ZA Bank Chequing 865023295259'
EMPLOYEES = ['B01', 'B02']


def _the_three_months(today):
    """Each month's label and last day, and the 3rd and the 10th of the month after."""
    months = []
    year, month = today.year, today.month
    for _ in range(3):
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        after = (year + 1, 1) if month == 12 else (year, month + 1)
        months.append((f'{year:04d}-{month:02d}',
                       date(year, month, calendar.monthrange(year, month)[1]),
                       date(*after, 3), date(*after, 10)))
    return months


MONTHS = _the_three_months(date.today())

ACCOUNTS = ''.join(
    f'2026-01-01 open {path}\n\ttype: "{kind}"\n'
    f'\tcommodity.namespace: "CURRENCY"\n\tcommodity.mnemonic: "HKD"\n'
    for path, kind in [
        ('Assets', 'Asset'), ('Assets:Current assets', 'Asset'),
        ('Assets:Current assets:Cash and cash equivalents', 'Asset'),
        ('Assets:Current assets:Cash and cash equivalents:Cash', 'Asset'),
        (BANKS, 'Asset'), (BANK, 'Bank'),
        ('Liabilities', 'Liability'),
        ('Liabilities:Salaries Payable', 'Payable'),
        ('Liabilities:MPF Payable', 'Liability'),
        ('Expenses', 'Expense'), ('Expenses:Employee benefits expense', 'Expense'),
        ('Expenses:Employee benefits expense:Wages and salaries', 'Expense'),
        (SALARIES, 'Expense'), ('Expenses:Other expenses, by nature', 'Expense'),
        (CHARGES, 'Expense')]) + """
company
\tname: "A Hong Kong Company Paying Two Employees"
\tbase_currency: "HKD"
""" + ''.join(f"""
employee "{employee}"
\tname: "Employee {employee}"
\tcurrency: HKD
""" for employee in EMPLOYEES)


def _guid(month, what, part):
    """32 hex digits: `e`, the month, the employee (`01`, `02`) or `ff` for the MPF transfer, and the split."""
    return f'e{month}{what}{"0" * 27}{part}'


def _transfers(month):
    """The month's three FPS transfers, as the bank brings them in."""
    label, _, third, tenth = MONTHS[month]
    text = ''.join(f"""
{third} * "Salary: {employee}"
\tguid: "{_guid(month, employee[1:], 1)}"
\t{SALARIES} 22800.00 HKD
\t\tguid: "{_guid(month, employee[1:], 2)}"
\t{CHARGES} 1.00 HKD
\t\tguid: "{_guid(month, employee[1:], 3)}"
\t{BANK} -22801.00 HKD
\t\tguid: "{_guid(month, employee[1:], 4)}"
""" for employee in EMPLOYEES)
    return text + f"""
{tenth} * "MPF contribution: {label}"
\tguid: "{_guid(month, 'ff', 1)}"
\t{SALARIES} 4800.00 HKD
\t\tguid: "{_guid(month, 'ff', 2)}"
\t\tmemo: "轉數快轉賬"
\t{CHARGES} 1.00 HKD
\t\tguid: "{_guid(month, 'ff', 3)}"
\t\tmemo: "FPS匯出收費"
\t{BANK} -4800.00 HKD
\t\tguid: "{_guid(month, 'ff', 4)}"
\t\tmemo: "轉數快轉賬 成功"
\t{BANK} -1.00 HKD
\t\tguid: "{_guid(month, 'ff', 5)}"
\t\tmemo: "FPS匯出收費 成功"
"""


def _remittance(month, whose):
    return f"""\tremittance:
\t\tdescription: "MPF, {whose} contribution"
\t\tamount: 1200.00
\t\texpense_account: "{SALARIES}"
\t\tliability_account: "Liabilities:MPF Payable"
\t\ttxn_guid: "{_guid(month, 'ff', 1)}"
\t\ttxn_split_guid: "{_guid(month, 'ff', 2)}"
"""


def _payroll(month):
    """The month's two salary accruals, each linked to its salary transfer and to the MPF transfer."""
    label, last_day, third, _ = MONTHS[month]
    return ''.join(f"""
expense_voucher "EXP-{label}-{employee}"
\temployee_id: "{employee}"
\tcurrency: HKD
\tdate_opened: {last_day}
\tentry:
\t\tdate: {last_day}
\t\tdescription: "{label} salary, net pay"
\t\taccount: "{SALARIES}"
\t\tquantity: 1
\t\tprice: 22800.00
\t\ttaxable: false
{_remittance(month, "employee's")}{_remittance(month, "employer's")}\tposted:
\t\tdate: {last_day}
\t\tdue: {third}
\t\tap_account: "Liabilities:Salaries Payable"
\t\tmemo: "{label} salary: {employee}"
\t\taccumulate: true
\tpayment:
\t\tdate: {third}
\t\tamount: 22800.00
\t\tbank_account: "{BANK}"
\t\ttxn_guid: "{_guid(month, employee[1:], 1)}"
\t\ttxn_split_guid: "{_guid(month, employee[1:], 2)}"
""" for employee in EMPLOYEES)


def _import(book, tmp_path, name, text, *flags):
    ledger = tmp_path / name
    ledger.write_text(text)
    done = _run(CliRunner(), 'import', str(book), str(ledger), *flags)
    assert done.exit_code == 0 and 'Errors:       0' in done.output, done.output
    return done.output


def _balances(book, on):
    """Every account's balance on a day, as `account-balance` prints it."""
    done = _run(CliRunner(), 'account-balance', str(book), '--as-of', on.isoformat())
    assert done.exit_code == 0, done.output
    return {account: Fraction(amount) for account, amount in
            re.findall(r'^\s+(\S[^\n]*?)\s+(-?\d+(?:\.\d+)?) HKD$', done.output, re.M)}


def _the_book(tmp_path):
    book = tmp_path / 'payroll.gnucash'
    _import(book, tmp_path, 'accounts.txt', ACCOUNTS, '--new', '--include-business-objects')
    for month in range(3):
        _import(book, tmp_path, f'bank-{month}.txt', _transfers(month))
        out = _import(book, tmp_path, f'payroll-{month}.txt', _payroll(month),
                      '--include-business-objects')
        assert 'Expense vouchers: 2 created' in out, out
        assert 'Remittance transactions: 1 linked' in out, out
    return book


def _export(book, tmp_path):
    ledger = tmp_path / 'exported.txt'
    done = _run(CliRunner(), 'export', str(book), str(ledger), '--include-business-objects')
    assert done.exit_code == 0, done.output
    return ledger.read_text()


def _transaction(text, guid):
    return re.search(rf'^\S[^\n]*\n\tguid: "{guid}"\n(?:\t[^\n]*\n)*', text, re.M).group(0)


def test_each_months_last_day_owes_the_net_pay_and_the_mpf(tmp_path):
    book = _the_book(tmp_path)
    for month, (_, last_day, _, _) in enumerate(MONTHS, start=1):
        held = _balances(book, last_day)
        assert held[SALARIES] == 50400 * month
        assert held['Liabilities:Salaries Payable'] == -45600
        assert held['Liabilities:MPF Payable'] == -4800
        assert held[CHARGES] == 3 * (month - 1)
        assert held[BANK] == -50403 * (month - 1)


def test_the_3rd_pays_the_net_pay_and_its_two_fees(tmp_path):
    book = _the_book(tmp_path)
    for month, (_, _, third, _) in enumerate(MONTHS, start=1):
        held = _balances(book, third)
        assert held[SALARIES] == 50400 * month
        assert held['Liabilities:Salaries Payable'] == 0
        assert held['Liabilities:MPF Payable'] == -4800
        assert held[CHARGES] == 3 * (month - 1) + 2
        assert held[BANK] == -50403 * (month - 1) - 45602


def test_the_10th_pays_the_mpf_and_its_fee_and_staff_salaries_holds_the_mpf_once(tmp_path):
    book = _the_book(tmp_path)
    for month, (_, _, _, tenth) in enumerate(MONTHS, start=1):
        held = _balances(book, tenth)
        assert held[SALARIES] == 50400 * month
        assert held['Liabilities:Salaries Payable'] == 0
        assert held['Liabilities:MPF Payable'] == 0
        assert held[CHARGES] == 3 * month
        assert held[BANK] == -50403 * month


def test_only_the_split_the_remittances_replace_is_changed(tmp_path):
    book = _the_book(tmp_path)
    text = _export(book, tmp_path)
    for month in range(3):
        block = _transaction(text, _guid(month, 'ff', 1))
        splits = re.findall(r'^\t(\S[^\n]*?) (-?[\d.]+) HKD\n\t\tguid: "(\w+)"', block, re.M)
        assert sorted(splits) == sorted([
            ('Liabilities:MPF Payable', '4800.00', _guid(month, 'ff', 2)),
            (CHARGES, '1.00', _guid(month, 'ff', 3)),
            (BANK, '-4800.00', _guid(month, 'ff', 4)),
            (BANK, '-1.00', _guid(month, 'ff', 5))]), block
        for memo in ('轉數快轉賬"', 'FPS匯出收費"', '轉數快轉賬 成功"', 'FPS匯出收費 成功"'):
            assert memo in block, block
        for employee in EMPLOYEES:
            paid = _transaction(text, _guid(month, employee[1:], 1))
            splits = re.findall(r'^\t(\S[^\n]*?) (-?[\d.]+) HKD\n\t\tguid: "(\w+)"', paid, re.M)
            assert sorted(splits) == sorted([
                ('Liabilities:Salaries Payable', '22800.00', _guid(month, employee[1:], 2)),
                (CHARGES, '1.00', _guid(month, employee[1:], 3)),
                (BANK, '-22801.00', _guid(month, employee[1:], 4))]), paid


def test_the_export_writes_the_split_and_reads_back_unchanged(tmp_path):
    book = _the_book(tmp_path)
    text = _export(book, tmp_path)
    assert text.count(f'\t\ttxn_split_guid: "{_guid(0, "ff", 2)}"') == 4, text
    out = _import(book, tmp_path, 'whole-again.txt', text, '--include-business-objects')
    assert 'Expense vouchers: 0 created, 0 updated, 6 unchanged' in out, out
    assert 'Remittance transactions: 0 linked, 3 unchanged' in out, out
    again = tmp_path / 'again.gnucash'
    _import(again, tmp_path, 'whole.txt', text, '--new', '--include-business-objects')
    for _, last_day, third, tenth in MONTHS:
        for day in (last_day, third, tenth):
            assert _balances(again, day) == _balances(book, day)


MPF_TRANSFER = _guid(0, 'ff', 1)
STAFF_SALARIES_SPLIT = _guid(0, 'ff', 2)
FEE_SPLIT = _guid(0, 'ff', 3)
AS_THE_BANK_BROUGHT_IT_IN = [
    (SALARIES, '4800.00', STAFF_SALARIES_SPLIT), (CHARGES, '1.00', FEE_SPLIT),
    (BANK, '-4800.00', _guid(0, 'ff', 4)), (BANK, '-1.00', _guid(0, 'ff', 5))]


def _refused(tmp_path, payroll):
    """Import the first month's salary accruals, changed; the refusal, and the MPF transfer left as it was."""
    book = tmp_path / 'payroll.gnucash'
    _import(book, tmp_path, 'accounts.txt', ACCOUNTS, '--new', '--include-business-objects')
    _import(book, tmp_path, 'bank.txt', _transfers(0))
    ledger = tmp_path / 'payroll.txt'
    ledger.write_text(payroll)
    done = _run(CliRunner(), 'import', str(book), str(ledger), '--include-business-objects')
    assert done.exit_code != 0, done.output
    block = _transaction(_export(book, tmp_path), MPF_TRANSFER)
    splits = re.findall(r'^\t(\S[^\n]*?) (-?[\d.]+) HKD\n\t\tguid: "(\w+)"', block, re.M)
    assert sorted(splits) == sorted(AS_THE_BANK_BROUGHT_IT_IN), block
    return done.output


def _the_split_given(guid):
    return f'\t\ttxn_split_guid: "{guid}"\n'


def test_no_split_given_is_refused_with_the_advice_to_give_one(tmp_path):
    out = _refused(tmp_path, _payroll(0).replace(_the_split_given(STAFF_SALARIES_SPLIT), ''))
    assert (f'remittance transaction {MPF_TRANSFER}: the remittances stating it add up to '
            f'4800.00 on Liabilities:MPF Payable, 4800.00 in all, and it has to hold one split '
            f'of that amount on a holding account for them to take its place. It holds: '
            f'4800.00 on {SALARIES}, 1.00 on {CHARGES}. Add `txn_split_guid:` to the '
            f'`remittance:` blocks, with the guid of the split they replace') in out, out


def test_a_split_given_without_its_transaction_is_refused(tmp_path):
    out = _refused(tmp_path, _payroll(0).replace(f'\t\ttxn_guid: "{MPF_TRANSFER}"\n', ''))
    assert 'a `remittance:` block has `txn_split_guid:` and no `txn_guid:`' in out, out


def test_one_block_giving_the_fee_s_split_beside_three_giving_staff_salaries_is_refused(tmp_path):
    """Each split is weighed against the remittances giving it: 3,600.00 against 4,800.00, and 1,200.00 against 1.00 (Q-062)."""
    out = _refused(tmp_path, _payroll(0).replace(
        _the_split_given(STAFF_SALARIES_SPLIT), _the_split_given(FEE_SPLIT), 1))
    assert (f'remittance transaction {MPF_TRANSFER}: the remittances giving the split '
            f'{STAFF_SALARIES_SPLIT} in `txn_split_guid:` add up to 3600.00 on '
            f'Liabilities:MPF Payable, 3600.00 in all, and that split holds 4800.00 on '
            f'{SALARIES}; the remittances giving the split {FEE_SPLIT} in `txn_split_guid:` '
            f'add up to 1200.00 on Liabilities:MPF Payable, 1200.00 in all, and that split '
            f'holds 1.00 on {CHARGES}') in out, out


def test_a_split_the_transfer_has_not_got_is_refused(tmp_path):
    other = _guid(0, 'ff', 9)
    out = _refused(tmp_path, _payroll(0).replace(
        _the_split_given(STAFF_SALARIES_SPLIT), _the_split_given(other)))
    assert (f'remittance transaction {MPF_TRANSFER} has no split with the guid {other} '
            f'that `txn_split_guid:` gives') in out, out


def test_the_fee_split_given_is_refused(tmp_path):
    out = _refused(tmp_path, _payroll(0).replace(
        _the_split_given(STAFF_SALARIES_SPLIT), _the_split_given(FEE_SPLIT)))
    assert (f'remittance transaction {MPF_TRANSFER}: the remittances stating it add up to '
            f'4800.00 on Liabilities:MPF Payable, 4800.00 in all, and the split {FEE_SPLIT} '
            f'that `txn_split_guid:` gives holds 1.00 on {CHARGES}') in out, out
