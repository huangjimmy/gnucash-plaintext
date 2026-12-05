"""What GnuCash's Printable Invoice draws for an expense voucher holding a remittance (Q-060).

One employee's month of the author's Canadian case: E01 is owed 5,000.00 CAD
of net pay and the company owes the CRA 3,000.00 CAD for E01. The remittance
is stored as two lines of the voucher, +3,000.00 on Expenses:Salaries and
-3,000.00 on Liabilities:Payroll Remittances. `print-bill --format html` hands
the voucher to GnuCash's Printable Invoice. Which lines does it draw, and what
total?

Prints each table row of the drawn voucher, as text.

Run: ./scripts/test.sh <tag> tests/research/what_gnucashs_printable_invoice_draws_for_an_expense_voucher_probe.py -s
"""

import re

from click.testing import CliRunner

from tests.conftest import _run

TEXT = """
2026-01-01 open Assets
\ttype: "Asset"
\tcommodity.namespace: "CURRENCY"
\tcommodity.mnemonic: "CAD"
2026-01-01 open Liabilities
\ttype: "Liability"
\tcommodity.namespace: "CURRENCY"
\tcommodity.mnemonic: "CAD"
2026-01-01 open Liabilities:Salaries Payable
\ttype: "Payable"
\tcommodity.namespace: "CURRENCY"
\tcommodity.mnemonic: "CAD"
2026-01-01 open Liabilities:Payroll Remittances
\ttype: "Liability"
\tcommodity.namespace: "CURRENCY"
\tcommodity.mnemonic: "CAD"
2026-01-01 open Expenses
\ttype: "Expense"
\tcommodity.namespace: "CURRENCY"
\tcommodity.mnemonic: "CAD"
2026-01-01 open Expenses:Salaries
\ttype: "Expense"
\tcommodity.namespace: "CURRENCY"
\tcommodity.mnemonic: "CAD"

employee "E01"
\tname: "Employee E01"
\tcurrency: CAD

expense_voucher "EXP-2026-11-E01"
\temployee_id: "E01"
\tcurrency: CAD
\tdate_opened: 2026-11-30
\tentry:
\t\tdate: 2026-11-30
\t\tdescription: "2026-11 salary, net pay"
\t\taccount: "Expenses:Salaries"
\t\tquantity: 1
\t\tprice: 5000.00
\t\ttaxable: false
\tremittance:
\t\tdescription: "CRA remittance"
\t\tamount: 3000.00
\t\texpense_account: "Expenses:Salaries"
\t\tliability_account: "Liabilities:Payroll Remittances"
\tposted:
\t\tdate: 2026-11-30
\t\tdue: 2026-11-30
\t\tap_account: "Liabilities:Salaries Payable"
\t\tmemo: "2026-11 salary: E01"
\t\taccumulate: true
"""


def test_what_the_printable_invoice_draws(tmp_path):
    book = tmp_path / 'book.gnucash'
    ledger = tmp_path / 'payroll.txt'
    ledger.write_text(TEXT)
    done = _run(CliRunner(), 'import', str(book), str(ledger), '--new',
                '--include-business-objects')
    assert done.exit_code == 0, done.output
    out = tmp_path / 'voucher.html'
    done = _run(CliRunner(), 'print-bill', str(book), 'EXP-2026-11-E01',
                '--format', 'html', '-o', str(out))
    assert done.exit_code == 0, done.output
    html = out.read_text()
    for row in re.findall(r'<tr[^>]*>(.*?)</tr>', html, re.S):
        cells = [re.sub(r'<[^>]+>|&nbsp;', ' ', cell).split()
                 for cell in re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>', row, re.S)]
        print(' | '.join(' '.join(cell) for cell in cells))
