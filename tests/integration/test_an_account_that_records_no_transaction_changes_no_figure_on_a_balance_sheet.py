"""An account that records no transaction changes no figure on a balance sheet (Q-061).

A chart of accounts is set up before a book records anything, and most of it stays empty: a
company's chart lists every line a transaction may one day be classified to. The balance sheet goes
through every account in the book, and every one stays in it.

One figure on the balance sheet is worked out account by account, from what each asset and
liability account's splits were recorded at: `gnucash_balancing_amount`, GnuCash's own revaluation,
which is what those accounts are worth at the price nearest the balance sheet's date less the sum of
their splits' values. Only the splits dated by the balance sheet's date count.

The book here earns US dollars three times and holds one price, 1.5 CAD/USD on 2026-12-31:

    2026-02-01   1,000.00 USD recorded at 1,300.00 CAD
    2026-04-01   2,000.00 USD recorded at 2,700.00 CAD
    2026-06-01   1,000.00 USD recorded at 1,400.00 CAD

- As of 2026-03-31 it holds 1,000.00 USD, worth 1,500.00 CAD and recorded at 1,300.00 CAD:
  `gnucash_balancing_amount` is 200.00 CAD. Counting the two later earnings as well would state
  -3,900.00 CAD.
- As of 2026-12-31 it holds 4,000.00 USD, worth 6,000.00 CAD and recorded at 5,400.00 CAD:
  600.00 CAD.

The accounts added hold nothing, so every figure is the one the book states without them.
"""

from click.testing import CliRunner

from tests.conftest import _run
from tests.integration.plaintext_statements import FIXTURES, block_total_of, key_of

EARNED_THREE_TIMES = FIXTURES / 'a_cad_book_earning_usd_three_times.txt'

BEFORE_THE_SECOND_EARNING = '2026-03-31'
YEAR_END = '2026-12-31'

# Each top-level account, the type of the accounts added below it, and the types of the first few.
CHART = [
    ('Assets', 'Asset', ['Bank', 'A/Receivable', 'Cash']),
    ('Liabilities', 'Liability', ['Credit Card', 'A/Payable', 'A/Payable']),
    ('Equity', 'Equity', []),
    ('Income', 'Income', []),
    ('Expenses', 'Expense', []),
]


def _open(path, kind, placeholder):
    return (f'2026-01-01 open {path}\n'
            f'\ttype: "{kind}"\n'
            f'\tplaceholder: #{placeholder}\n'
            '\tcommodity.namespace: "CURRENCY"\n'
            '\tcommodity.mnemonic: "CAD"\n')


def _accounts_holding_nothing():
    """Twelve accounts under each top-level account, in two placeholder groups of six, every third
    with one account below it: 90 accounts, and `Liabilities`, which the book does not have."""
    blocks = [_open('Liabilities', 'Liability', True)]
    for top, kind, first in CHART:
        kinds = first + [kind] * (12 - len(first))
        for group in (1, 2):
            parent = f'{top}:Group {group:02d}'
            blocks.append(_open(parent, kind, True))
            for number in range(1, 7):
                each = kinds[(group - 1) * 6 + number - 1]
                path = f'{parent}:Account {number:02d}'
                blocks.append(_open(path, each, False))
                if number % 3 == 0:
                    blocks.append(_open(f'{path}:Detail', each, False))
    return '\n'.join(blocks)


def _book(tmp_path, name, with_the_accounts):
    folder = tmp_path / name
    folder.mkdir()
    book = folder / 'book.gnucash'
    runner = CliRunner()
    made = _run(runner, 'import', '--new', str(book), str(EARNED_THREE_TIMES))
    assert made.exit_code == 0, made.output
    if with_the_accounts:
        chart = folder / 'chart.txt'
        chart.write_text(_accounts_holding_nothing(), encoding='utf-8')
        added = _run(runner, 'import', str(book), str(chart))
        assert added.exit_code == 0, added.output
        assert 'Accounts:     91' in added.output, added.output
    return book


def _balance_sheet(book, as_of, *flags):
    drawn = _run(CliRunner(), 'balance-sheet', str(book), '--as-of', as_of, *flags)
    assert drawn.exit_code == 0, drawn.output
    return drawn.output


def test_the_balancing_amount_counts_only_the_splits_dated_by_the_balance_sheet(tmp_path):
    book = _book(tmp_path, 'with-the-accounts', True)

    assert key_of(_balance_sheet(book, BEFORE_THE_SECOND_EARNING, '--no-itemize'),
                  'gnucash_balancing_amount') == '200.00 CAD'
    assert key_of(_balance_sheet(book, YEAR_END, '--no-itemize'),
                  'gnucash_balancing_amount') == '600.00 CAD'


def test_every_figure_is_the_one_the_book_states_without_them(tmp_path):
    with_them = _book(tmp_path, 'with-the-accounts', True)
    without_them = _book(tmp_path, 'without-them', False)

    for as_of in (BEFORE_THE_SECOND_EARNING, YEAR_END):
        assert (_balance_sheet(with_them, as_of, '--no-itemize')
                == _balance_sheet(without_them, as_of, '--no-itemize'))
        assert (block_total_of(_balance_sheet(with_them, as_of), 'gnucash_balancing_amount')
                == block_total_of(_balance_sheet(without_them, as_of),
                                  'gnucash_balancing_amount'))
