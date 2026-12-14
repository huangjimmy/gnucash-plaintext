"""Balance sheets of several dates drawn from one open book state what each states drawn alone (Q-061).

A balance sheet's gains are measured from the book's cost bases and the
disposals that drew on them. Most of what that takes does not depend on the
sheet's date: what each cost basis cost, what it has left today, and whether
each disposal was valued at its basis's cost. So on a book open only to read it
is worked out once and kept, and each balance sheet takes what comes before
its own date. Drawn in one `batch`, three itemized balance sheets of a book of
36,500 transactions took 11.8 s on GnuCash 5.10 when each worked all of it out,
and 8.5 s once it was worked out once.

The book here moves between the dates: on 2025-01-10 the company bought 100.00
USD at 1.30 CAD/USD, on 2025-02-10 it sold 50.00 of them for 67.50 CAD, on
2025-03-10 it bought another 100.00 USD at 1.40, on 2025-04-10 it sold 50.00 of
those for 72.50 CAD, and on 2025-06-10 it sold the other 50.00 of the first
purchase for 69.00 CAD. Each sale's difference is on `Income:FX gain`. So each
date has its own cost bases open, its own balances drawn on them, and its own
realized gain, and a balance sheet that took another date's figures would
differ from one drawn alone.

And a disposal whose stored figure cannot be read stops the balance sheet,
whatever its date. It did before the figures were kept, and it does now: each
question about a disposal is asked when a balance sheet first needs it, and one
that raises keeps nothing.
The same test file, run against the code before the figures were kept, passes
as it stands.
"""

from click.testing import CliRunner

from infrastructure.gnucash.kvp import get_custom_metadata, set_custom_metadata
from repositories.gnucash_repository import GnuCashRepository, SessionMode
from tests.conftest import _run
from tests.integration.plaintext_statements import key_of

LEDGER = '''2025-01-01 commodity CAD
\tmnemonic: "CAD"
\tfullname: "Canadian Dollar"
\tnamespace: "CURRENCY"
\tfraction: 100

2025-01-01 commodity USD
\tmnemonic: "USD"
\tfullname: "US Dollar"
\tnamespace: "CURRENCY"
\tfraction: 100

2025-01-01 open Assets
\ttype: "Asset"
\tplaceholder: #True
\tcommodity.namespace: "CURRENCY"
\tcommodity.mnemonic: "CAD"

2025-01-01 open Assets:Chequing
\ttype: "Bank"
\tcommodity.namespace: "CURRENCY"
\tcommodity.mnemonic: "CAD"

2025-01-01 open Assets:Wise USD
\ttype: "Bank"
\tcommodity.namespace: "CURRENCY"
\tcommodity.mnemonic: "USD"

2025-01-01 open Equity
\ttype: "Equity"
\tplaceholder: #True
\tcommodity.namespace: "CURRENCY"
\tcommodity.mnemonic: "CAD"

2025-01-01 open Equity:Opening Balances
\ttype: "Equity"
\tcommodity.namespace: "CURRENCY"
\tcommodity.mnemonic: "CAD"

2025-01-01 open Income
\ttype: "Income"
\tplaceholder: #True
\tcommodity.namespace: "CURRENCY"
\tcommodity.mnemonic: "CAD"

2025-01-01 open Income:FX gain
\ttype: "Income"
\tcommodity.namespace: "CURRENCY"
\tcommodity.mnemonic: "CAD"

2025-01-02 * "Opening balance"
\tcurrency.mnemonic: "CAD"
\tAssets:Chequing 1000.00 CAD
\tEquity:Opening Balances -1000.00 CAD

2025-01-10 * "Dollars bought at 1.30"
\tcurrency.mnemonic: "CAD"
\tAssets:Wise USD 100.00 USD
\t\tguid: "a0000000000000000000000000000001"
\t\taccount.commodity.mnemonic: "USD"
\t\tvalue: "130.00"
\tAssets:Chequing -130.00 CAD

2025-02-10 * "Dollars sold at 1.35"
\tcurrency.mnemonic: "CAD"
\tAssets:Wise USD -50.00 USD
\t\tguid: "a0000000000000000000000000000002"
\t\taccount.commodity.mnemonic: "USD"
\t\tvalue: "-65.00"
\t\tcost_basis_split_guid: "a0000000000000000000000000000001"
\tAssets:Chequing 67.50 CAD
\tIncome:FX gain $residual$ CAD

2025-03-10 * "Dollars bought at 1.40"
\tcurrency.mnemonic: "CAD"
\tAssets:Wise USD 100.00 USD
\t\tguid: "a0000000000000000000000000000003"
\t\taccount.commodity.mnemonic: "USD"
\t\tvalue: "140.00"
\tAssets:Chequing -140.00 CAD

2025-04-10 * "Dollars sold at 1.45"
\tcurrency.mnemonic: "CAD"
\tAssets:Wise USD -50.00 USD
\t\tguid: "a0000000000000000000000000000004"
\t\taccount.commodity.mnemonic: "USD"
\t\tvalue: "-70.00"
\t\tcost_basis_split_guid: "a0000000000000000000000000000003"
\tAssets:Chequing 72.50 CAD
\tIncome:FX gain $residual$ CAD

2025-06-10 * "Dollars sold at 1.38"
\tcurrency.mnemonic: "CAD"
\tAssets:Wise USD -50.00 USD
\t\tguid: "a0000000000000000000000000000005"
\t\taccount.commodity.mnemonic: "USD"
\t\tvalue: "-65.00"
\t\tcost_basis_split_guid: "a0000000000000000000000000000001"
\tAssets:Chequing 69.00 CAD
\tIncome:FX gain $residual$ CAD

price
\tcommodity.namespace: "CURRENCY"
\tcommodity.mnemonic: "USD"
\tcurrency.mnemonic: "CAD"
\ttime: "2025-02-28"
\tvalue: "1.33"
\tsource: "user:price"

price
\tcommodity.namespace: "CURRENCY"
\tcommodity.mnemonic: "USD"
\tcurrency.mnemonic: "CAD"
\ttime: "2025-03-31"
\tvalue: "1.42"
\tsource: "user:price"

price
\tcommodity.namespace: "CURRENCY"
\tcommodity.mnemonic: "USD"
\tcurrency.mnemonic: "CAD"
\ttime: "2025-12-31"
\tvalue: "1.36"
\tsource: "user:price"
'''

DATES = ('2024-12-31', '2025-02-28', '2025-03-31', '2025-12-31')

#: The sale of 2025-04-10, whose stored figure is made unreadable below.
SECOND_SALE = 'a0000000000000000000000000000004'


def _the_book(tmp_path):
    ledger = tmp_path / 'ledger.txt'
    ledger.write_text(LEDGER)
    book = tmp_path / 'book.gnucash'
    done = _run(CliRunner(), 'import', '--new', str(book), str(ledger))
    assert done.exit_code == 0 and 'Errors:       0' in done.output, done.output
    return book


def _alone(book, date, *options):
    return _run(CliRunner(), 'balance-sheet', str(book), '--as-of', date, *options)


def _in_one_batch(tmp_path, book, *options):
    """Every date's balance sheet, in one `batch`, by date."""
    lines = []
    for date in DATES:
        lines += [' '.join(('balance-sheet', '--as-of', date, *options)),
                  str(tmp_path / f'{date}.txt')]
    listed = tmp_path / 'batch.txt'
    listed.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    done = _run(CliRunner(), 'batch', str(book), str(listed))
    return done, {date: (tmp_path / f'{date}.txt').read_text() for date in DATES}


class TestEachDateStatesWhatItStatesAlone:

    def test_itemized(self, tmp_path):
        book = _the_book(tmp_path)
        alone = {date: _alone(book, date) for date in DATES}

        done, batched = _in_one_batch(tmp_path, book)

        assert done.exit_code == 0, done.output
        for date in DATES:
            assert alone[date].exit_code == 0, alone[date].output
            assert batched[date] == alone[date].output, date

    def test_with_no_itemize(self, tmp_path):
        book = _the_book(tmp_path)
        alone = {date: _alone(book, date, '--no-itemize') for date in DATES}

        done, batched = _in_one_batch(tmp_path, book, '--no-itemize')

        assert done.exit_code == 0, done.output
        for date in DATES:
            assert batched[date] == alone[date].output, date

    def test_each_date_has_a_realized_gain_of_its_own(self, tmp_path):
        """Each sale realized a gain of its own, so the dates are told apart by the realized key.

        Sold on 2025-02-10 for 67.50 CAD, 50.00 USD that cost 65.00 gained
        2.50. Sold on 2025-04-10 for 72.50 CAD, 50.00 USD that cost 70.00
        gained 2.50. Sold on 2025-06-10 for 69.00 CAD, 50.00 USD that cost
        65.00 gained 4.00.
        """
        book = _the_book(tmp_path)

        _, batched = _in_one_batch(tmp_path, book, '--no-itemize')

        assert [key_of(batched[date], 'realized_gains_fx') for date in DATES] == \
            ['0.00 CAD', '2.50 CAD', '2.50 CAD', '9.00 CAD']


class TestWhileAnotherBookIsOpenThatMayChange:
    """Nothing is kept while a book that may change is open in the process, and each balance sheet works its figures out afresh.

    A kept figure is right only while no book can change under it, so the
    process keeps what it reads only while every book open is open only to
    read (`kept_while_reading`). No command holds a book open for writing while
    it draws a balance sheet, so this is a book opened for writing by the test
    itself.
    """

    def test_each_date_states_what_it_states_with_nothing_else_open(self, tmp_path):
        book = _the_book(tmp_path)
        alone = {date: _alone(book, date).output for date in DATES}
        other = tmp_path / 'other'
        other.mkdir()
        held_for_writing = GnuCashRepository(str(_the_book(other)))
        held_for_writing.open(mode=SessionMode.NORMAL)
        try:
            beside_it = {date: _alone(book, date) for date in DATES}
        finally:
            held_for_writing.close()

        for date in DATES:
            assert beside_it[date].exit_code == 0, beside_it[date].output
            assert beside_it[date].output == alone[date], date


def _make_the_second_sale_unreadable(book):
    """Write `cost_basis_brought_in: "oops"` on the 2025-04-10 sale's dollar split, as a book edited elsewhere can hold.

    No file reaches this: an import refuses the key with a value that is not a
    number. Inside the transaction's own edit, since a KVP written outside one
    on an object the book already holds never reaches disk.
    """
    repo = GnuCashRepository(str(book))
    repo.open(mode=SessionMode.NORMAL)
    try:
        dollars = repo.get_account('Assets:Wise USD')
        split = next(each for each in dollars.GetSplitList()
                     if each.GetGUID().to_string() == SECOND_SALE)
        transaction = split.GetParent()
        transaction.BeginEdit()
        set_custom_metadata(split, {**get_custom_metadata(split),
                                    'cost_basis_brought_in': 'oops'})
        transaction.CommitEdit()
        repo.save()
    finally:
        repo.close()


class TestADisposalWhoseStoredFigureCannotBeRead:
    """It stops the balance sheet of every date, alone, and the batch at its first balance sheet.

    Dated before the sale, a balance sheet adds back what the sale took from
    its cost basis, and reading that raises. Dated after it, the balance sheet
    asks whether the sale was valued at its basis's cost, and reading that
    raises. The exception is not one a command turns into a refusal, so the
    command exits 1 with it, and `batch` stops there and writes no file.
    """

    def test_alone(self, tmp_path):
        book = _the_book(tmp_path)
        _make_the_second_sale_unreadable(book)

        for date in DATES:
            done = _alone(book, date)
            assert done.exit_code == 1, (date, done.output)
            assert isinstance(done.exception, ValueError), (date, done.exception)
            assert str(done.exception) == "Invalid literal for Fraction: 'oops'", date

    def test_in_one_batch(self, tmp_path):
        book = _the_book(tmp_path)
        _make_the_second_sale_unreadable(book)
        listed = tmp_path / 'batch.txt'
        listed.write_text('\n'.join(
            line for date in DATES
            for line in (f'balance-sheet --as-of {date}', str(tmp_path / f'{date}.txt'))) + '\n')

        done = _run(CliRunner(), 'batch', str(book), str(listed))

        assert done.exit_code == 1, done.output
        assert str(done.exception) == "Invalid literal for Fraction: 'oops'"
        assert [date for date in DATES if (tmp_path / f'{date}.txt').exists()] == []
