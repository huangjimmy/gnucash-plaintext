"""An income or expense account kept in another currency is warned about on the statement.

A book may keep one, but its cost bases are then not expected to be correct,
and the statement says so, and says to keep the account in the book's own
currency or turn cost bases off, rather than refusing to draw the statement. An
expense is what it cost on the day it was
incurred, and the account's balance is a sum of amounts from many days, each of
those days having had a rate of its own. No one rate turns that sum into the
book's own currency, so both statements convert it at the report date's rate:
the expense is stated at a rate it was never incurred at, and a statement drawn a
month later states it differently.

The statement is still drawn, because every other amount on it is right and because
it states what a reader needs to work the expense out: the account line states
what the account holds in its own currency and the rate the statement converted it
at.

`tests/fixtures/a_cad_book_with_usd_hkd_and_shares_priced_in_its_price_database.txt`
keeps `Expenses:Interest` in US dollars, which is the account these tests read.
"""

from click.testing import CliRunner

from cli.main import cli
from tests.conftest import _run
from tests.integration.plaintext_statements import book_from

IN_US_DOLLARS = 'a_cad_book_with_usd_hkd_and_shares_priced_in_its_price_database.txt'
ALL_IN_CANADIAN_DOLLARS = 'a_broker_fee_two_us_loans_and_part_of_the_shares_sold.txt'


def _sheet(book, *flags):
    drawn = _run(CliRunner(), 'balance-sheet', str(book), '--as-of', '2026-12-31',
                 '--no-itemize', *flags)
    assert drawn.exit_code == 0, drawn.output
    return drawn.output


class TestTheWarningTheBalanceSheetStates:
    def test_the_balance_sheet_is_drawn_rather_than_refused(self, tmp_path):
        """Every other amount on it is right, so refusing would withhold them."""
        sheet = _sheet(book_from(tmp_path, IN_US_DOLLARS))

        assert '\ttotal_assets: 38532.80 CAD' in sheet, sheet
        assert '\ttotal_liabilities_and_equity: 38532.80 CAD' in sheet, sheet

    def test_it_lists_the_account_and_the_currency_it_is_kept_in(self, tmp_path):
        sheet = _sheet(book_from(tmp_path, IN_US_DOLLARS))

        assert 'WARNING' in sheet, sheet
        assert '# These income and expense accounts are not kept in CAD:' in sheet, sheet
        assert '#   Expenses:Interest — USD' in sheet, sheet

    def test_it_says_the_cost_bases_are_not_expected_to_be_correct(self, tmp_path):
        sheet = _sheet(book_from(tmp_path, IN_US_DOLLARS))

        assert "# cost, so this book's cost bases are not expected to be correct," in sheet, sheet
        assert '# and every amount on this statement those accounts reach can be wrong.' \
            in sheet, sheet
        assert 'does not support' not in sheet, sheet

    def test_it_says_to_turn_cost_bases_off(self, tmp_path):
        sheet = _sheet(book_from(tmp_path, IN_US_DOLLARS))

        assert '# Keep an income or expense account in CAD, or turn cost' in sheet, sheet
        assert '# bases off with `cost_bases: "off"` in the company block. Record a' in sheet, \
            sheet

    def test_it_says_why_no_one_rate_converts_the_balance(self, tmp_path):
        sheet = _sheet(book_from(tmp_path, IN_US_DOLLARS))

        assert '# those days had a rate of its own. No one rate turns that sum' in sheet
        assert '# into CAD. This statement converts it at the rate of its own date,' in sheet

    def test_it_says_the_reader_can_work_the_amount_out_from_the_line(self, tmp_path):
        """Which is what the account line beneath it states: the holding and the rate."""
        sheet = _sheet(book_from(tmp_path, IN_US_DOLLARS))

        assert '# knows what each amount cost on its own day can work the right' in sheet

    def test_a_book_keeping_them_all_in_its_own_currency_is_not_warned(self, tmp_path):
        book = book_from(tmp_path, ALL_IN_CANADIAN_DOLLARS)
        drawn = _run(CliRunner(), 'balance-sheet', str(book),
                     '--as-of', '2028-12-31', '--no-itemize')
        assert drawn.exit_code == 0, drawn.output

        assert 'WARNING' not in drawn.output, drawn.output

    def test_a_statement_drawn_in_another_currency_says_to_draw_it_in_the_books_own(self, tmp_path):
        """The accounts are kept right, and it is the statement's currency that converts them.

        Every income and expense account of this book is in Canadian dollars,
        its own currency. Drawn in US dollars, the statement listed every one of
        them as "not kept in USD" and told the reader to keep them in US
        dollars — advice that is wrong for a Canadian book. What is true is
        that a statement in US dollars converts them at its own date's rate, and the
        advice for that is to draw the statement in Canadian dollars.
        """
        book = book_from(tmp_path, ALL_IN_CANADIAN_DOLLARS)
        for command, dated in (('balance-sheet', ['--as-of', '2028-12-31', '--no-itemize']),
                               ('income-statement', ['--start', '2028-01-01',
                                                     '--end', '2028-12-31'])):
            drawn = _run(CliRunner(), command, str(book), '--currency', 'USD', *dated)
            assert drawn.exit_code == 0, drawn.output

            assert 'not kept in' not in drawn.output, drawn.output
            assert '# This statement is drawn in USD, and the book is kept in CAD.' \
                in drawn.output, drawn.output
            assert '# Draw the statement in CAD for those amounts to be right.' \
                in drawn.output, drawn.output


class TestTheWarningTheIncomeStatementStates:
    def _statement(self, book):
        drawn = _run(CliRunner(), 'income-statement', str(book),
                     '--start', '2026-01-01', '--end', '2026-12-31')
        assert drawn.exit_code == 0, drawn.output
        return drawn.output

    def test_the_same_accounts_are_listed(self, tmp_path):
        """The statement the error reaches most directly: the expense is a line of it."""
        statement = self._statement(book_from(tmp_path, IN_US_DOLLARS))

        assert '#   Expenses:Interest — USD' in statement, statement

    def test_the_account_line_states_the_holding_and_the_rate(self, tmp_path):
        """100.00 USD at the sheet's 1.42, which is the 142.00 the warning is about.

        The dollars that paid the interest cost 1.30, so the expense was 130.00
        CAD on the day. A reader with the warning and these three lines can
        work that out; the income statement cannot, because nothing in the book says which
        day each amount of the balance belongs to once they are summed.
        """
        statement = self._statement(book_from(tmp_path, IN_US_DOLLARS))

        assert '\tExpenses:Interest 100.00 USD' in statement, statement
        assert '\t\tshare_price: "1.42"' in statement, statement
        assert '\t\tvalue: "142.00"' in statement, statement


class TestWhatVerifyIntegritySays:
    def test_it_reports_the_account_and_exits_one(self, tmp_path):
        book = book_from(tmp_path, IN_US_DOLLARS)

        checked = CliRunner().invoke(cli, ['--verify-integrity', str(book)])

        assert checked.exit_code == 1, checked.output
        assert 'Expenses:Interest (USD)' in checked.output, checked.output
        assert ("checked: every income and expense account is kept in the "
                "book's own currency") in checked.output, checked.output

    def test_a_book_keeping_them_all_in_its_own_currency_passes(self, tmp_path):
        book = book_from(tmp_path, ALL_IN_CANADIAN_DOLLARS)

        checked = CliRunner().invoke(cli, ['--verify-integrity', str(book)])

        assert checked.exit_code == 0, checked.output
        assert 'The book is consistent and balanced.' in checked.output, checked.output
