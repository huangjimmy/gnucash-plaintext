"""`balance-sheet`, `income-statement` and `report` print the statements through customized GnuCash reports, in the book's currency.

Q-042: the plaintext balance sheet and income statement are printed by the customized GnuCash reports in
`infrastructure/gnucash/reports/balance-sheet-and-income-statement-as-text.scm`, so every figure is
added up by GnuCash and converted through the book's price database by GnuCash;
gnucash-plaintext calculates none of them. The statements are in the currency
the book is kept in (`test_the_currency_a_book_is_kept_in.py`), which is not
taken to be CAD. `--output-format html` is GnuCash's report as GnuCash ships it.

Every expected figure below is the one GnuCash's Balance Sheet and Income
Statement reports print for the same book.
"""

from fractions import Fraction

from click.testing import CliRunner

from tests.conftest import _run
from tests.integration.plaintext_statements import a_book_using_trading_accounts
from tests.integration.plaintext_statements import amount_of as _amount
from tests.integration.plaintext_statements import block_of as _block_of
from tests.integration.plaintext_statements import block_total_of as _block_total_of
from tests.integration.plaintext_statements import book_from as _book
from tests.integration.plaintext_statements import directive_of as _directive
from tests.integration.plaintext_statements import directives_of as _directives
from tests.integration.plaintext_statements import key_of as _key
from tests.integration.plaintext_statements import lines_for as _lines_for
from tests.integration.plaintext_statements import under as _under


class TestABookKeptInHkd:
    """Top-level accounts in HKD, beneath them HKD, USD and CAD, and no `company` block.

    The reports are in HK$. The book prices USD at 7.80 HKD and CAD at 5.70 HKD,
    and GnuCash's report converts the USD and the CAD by those prices, showing
    each foreign balance beside its value in HK$.
    """

    FIXTURE = 'a_book_kept_in_hkd.txt'

    def test_the_balance_sheet_is_in_hkd(self, tmp_path):
        book = _book(tmp_path, self.FIXTURE)

        result = _run(CliRunner(), 'balance-sheet', str(book), '--as-of', '2026-03-31')

        assert result.exit_code == 0, result.output
        assert _key(result.output, 'currency.mnemonic') == 'HKD'
        assert _amount(result.output, 'Assets:HKD Bank') == '14800.00 HKD'
        assert _amount(result.output, 'Assets:USD Bank') == '1500.00 USD'
        assert _under(result.output, 'Assets:USD Bank')['value'] == '11700.00'
        assert _amount(result.output, 'Assets:CAD Bank') == '1900.00 CAD'
        assert _under(result.output, 'Assets:CAD Bank')['value'] == '10830.00'
        assert _key(result.output, 'total_assets') == '37330.00 HKD'
        assert _key(result.output, 'retained_earnings') == '8130.00 HKD'
        assert _key(result.output, 'total_liabilities_and_equity') == '37330.00 HKD'
        # The scope limit, pinned rather than assumed: a cost is recorded
        # against one currency, so a book kept in another measures no gain
        # from its cost bases. The realized keys are left off altogether —
        # anchored on the colon, since `realized_gains_fx` is a substring of
        # `unrealized_gains_fx` and an unanchored check could never fail.
        assert '\trealized_gains_fx:' not in result.output, result.output
        assert '\ttotal_realized_gains:' not in result.output, result.output
        assert _key(result.output, 'unrealized_gains_fx') == '0.00 HKD'
        assert _block_total_of(result.output, 'unrealized_gains_other') == 0

    def test_the_income_statement_is_in_hkd(self, tmp_path):
        book = _book(tmp_path, self.FIXTURE)

        result = _run(CliRunner(), 'income-statement', str(book),
                      '--start', '2026-01-01', '--end', '2026-03-31')

        assert result.exit_code == 0, result.output
        assert _amount(result.output, 'Income:Consulting') == '5000.00 HKD'
        assert _amount(result.output, 'Income:US Consulting') == '500.00 USD'
        assert _under(result.output, 'Income:US Consulting')['value'] == '3900.00'
        assert _amount(result.output, 'Expenses:Canadian Fees') == '100.00 CAD'
        assert _under(result.output, 'Expenses:Canadian Fees')['value'] == '570.00'
        assert _key(result.output, 'total_revenue') == '8900.00 HKD'
        assert _key(result.output, 'total_expenses') == '770.00 HKD'
        assert _key(result.output, 'net_income') == '8130.00 HKD'

    def test_report_writes_a_block_for_each_statement(self, tmp_path):
        """Both statements in one output, each opened by its own directive."""
        book = _book(tmp_path, self.FIXTURE)

        result = _run(CliRunner(), 'report', str(book), 'income-statement', 'balance-sheet',
                      '--start', '2026-01-01', '--end', '2026-03-31')

        assert result.exit_code == 0, result.output
        assert _directives(result.output) == ['2026-01-01 income-statement',
                                              '2026-03-31 balance-sheet']
        assert '8130.00 HKD' in result.output, result.output
        assert '37330.00 HKD' in result.output, result.output


class TestAFiscalYearThatIsNotTheCalendars:
    """A fiscal year ending anywhere cuts the book's trading wherever it falls.

    Consulting is billed every quarter across 2025 and 2026 and each quarter
    differs, so a year ending 03-31, 04-25 or 06-30 picks up a different four —
    and the 06-30 year catches the share sale on its last day, valued at the
    price nearest that day rather than the year end's.

    A Canadian filer's year rarely ends on 12-31, and a period that lines up
    with the calendar hides every date arithmetic defect there is.
    """

    FIXTURE = 'a_cad_book_with_usd_hkd_and_shares_priced_in_its_price_database.txt'

    def test_a_year_ending_march_31(self, tmp_path):
        book = _book(tmp_path, self.FIXTURE)

        result = _run(CliRunner(), 'income-statement', str(book),
                      '--fiscal-year-end', '2026-03-31')

        assert result.exit_code == 0, result.output
        assert _directive(result.output) == '2025-04-01 income-statement'
        assert _key(result.output, 'end') == '2026-03-31'
        # Q1 1,000 + Q2 1,200 + Q3 1,400 + Q4 1,600, and no gain taken yet.
        assert _amount(result.output, 'Income:Consulting') == '5200.00 CAD'
        assert 'Income:Realized Gains' not in result.output, result.output
        assert _key(result.output, 'net_income') == '5150.00 CAD'

    def test_a_year_ending_april_25(self, tmp_path):
        """A year end on no quarter boundary, which the 04-10 bill falls inside."""
        book = _book(tmp_path, self.FIXTURE)

        result = _run(CliRunner(), 'income-statement', str(book),
                      '--fiscal-year-end', '2026-04-25')

        assert result.exit_code == 0, result.output
        assert _directive(result.output) == '2025-04-26 income-statement'
        assert _key(result.output, 'end') == '2026-04-25'
        assert _amount(result.output, 'Income:Consulting') == '6100.00 CAD'
        assert _key(result.output, 'net_income') == '6050.00 CAD'

    def test_a_year_ending_june_30_catches_the_sale_on_its_last_day(self, tmp_path):
        """The shares are sold on 06-30, and the gain is valued at the 1.38 nearest that day."""
        book = _book(tmp_path, self.FIXTURE)

        result = _run(CliRunner(), 'income-statement', str(book),
                      '--fiscal-year-end', '2026-06-30')

        assert result.exit_code == 0, result.output
        assert _directive(result.output) == '2025-07-01 income-statement'
        assert _amount(result.output, 'Income:Consulting') == '6900.00 CAD'
        # 728.00 CAD, stated in the book's own currency by the sale itself:
        # 8 shares costing 260.00 CAD each against their proceeds of 2,080.00 USD at
        # the 1.35 of the day. An account kept in Canadian dollars has no
        # price or value line, because there is nothing to convert.
        assert _amount(result.output, 'Income:Realized Gains') == '728.00 CAD'
        assert _under(result.output, 'Income:Realized Gains') == {}
        assert _key(result.output, 'net_income') == '7578.00 CAD'

    def test_an_account_the_period_never_touched_is_left_off(self, tmp_path):
        """The FX sale is in 2026-07 and the interest in 2026-09, so a year ending 03-31 has neither.

        This statement's choice, not GnuCash's: with its shipped defaults GnuCash
        prints such an account with a zero figure, and its own Income Statement
        report for this year shows `Realized FX Gains`, `Realized Gains` and `Interest`
        (measured on 5.10). A line for one states nothing twice — the figure is
        zero, and an empty balance knows no commodity, so a US dollar account
        would read `0.00 CAD`, which is false of the account.
        """
        book = _book(tmp_path, self.FIXTURE)

        result = _run(CliRunner(), 'income-statement', str(book),
                      '--fiscal-year-end', '2026-03-31')

        assert result.exit_code == 0, result.output
        assert _lines_for(result.output, 'Income:Realized FX Gains') == [], result.output
        assert _lines_for(result.output, 'Expenses:Interest') == [], result.output
        assert _amount(result.output, 'Expenses:Fees') == '50.00 CAD'


class TestACadBookOverOneFiscalYear:
    """One CAD book: currency and shares bought against a cost basis and partly sold, business income billed across two years, and a USD loan still owed at the year end.

    GnuCash's reports price at the price nearest in time by default, so at the
    2026 year end the US dollars are at 1.42, the shares at 280.00 USD and a
    Hong Kong dollar at 0.2 CAD.
    """

    FIXTURE = 'a_cad_book_with_usd_hkd_and_shares_priced_in_its_price_database.txt'

    def test_the_balance_sheet_at_the_year_end(self, tmp_path):
        book = _book(tmp_path, self.FIXTURE)

        result = _run(CliRunner(), 'balance-sheet', str(book), '--as-of', '2026-12-31')

        assert result.exit_code == 0, result.output
        assert _under(result.output, 'Assets:AMZN')['value'] == '4771.20'
        assert _under(result.output, 'Assets:USD Bank')['value'] == '10621.60'
        assert _under(result.output, 'Assets:HKD Bank')['value'] == '1100.00'
        assert _amount(result.output, 'Assets:CAD Bank') == '19840.00 CAD'
        assert _amount(result.output, 'Assets:Receivable') == '2200.00 CAD'
        assert _key(result.output, 'total_assets') == '38532.80 CAD'

    def test_what_is_still_owed_on_the_loan_is_a_liability_line(self, tmp_path):
        """1,500.00 USD of the 4,000.00 borrowed was repaid, and the rest is valued at the year-end rate."""
        book = _book(tmp_path, self.FIXTURE)

        result = _run(CliRunner(), 'balance-sheet', str(book), '--as-of', '2026-12-31')

        assert result.exit_code == 0, result.output
        assert _amount(result.output, 'Liabilities:USD Loan') == '2500.00 USD'
        assert _under(result.output, 'Liabilities:USD Loan')['value'] == '3550.00'
        assert _key(result.output, 'total_liabilities') == '3550.00 CAD'
        assert _key(result.output, 'total_liabilities_and_equity') == '38532.80 CAD'

    def test_a_gain_taken_is_income_and_a_gain_on_what_is_held_is_a_key(self, tmp_path):
        """Both kinds of gain on one balance sheet, reached by different routes.

        The 728.00 CAD taken on the shares and the 240.00 CAD taken on the
        currency are income, so on a balance sheet they are inside
        `retained_earnings` along with the consulting and the fees. What the
        holdings have made since they were bought is held by no account, so it
        is a key of the block.

        The US dollars are the one holding here the cost bases cannot speak
        for: they hold 3,480.00 where the bank holds 7,480.00, the 4,000.00
        between them being the borrowing, which is stated wholly in US dollars
        and so says nothing about what those dollars cost. Those keep GnuCash's
        revaluation at 505.60; the Hong Kong dollars are measured from their own
        cost bases at 100.00, and the two come to the 605.60 the key states.
        """
        book = _book(tmp_path, self.FIXTURE)

        result = _run(CliRunner(), 'balance-sheet', str(book), '--as-of', '2026-12-31')

        assert result.exit_code == 0, result.output
        assert _key(result.output, 'retained_earnings') == '12726.00 CAD'
        # The two parts, never one line: 605.60 on the foreign currency and
        # 1,651.20 on the shares. The book's HKD cost basis accounts for
        # 100.00 of the currency figure; its USD cost bases hold 3,480.00
        # where the book owns 4,980.00, so those dollars keep GnuCash's own
        # revaluation instead — they are currency either way, which is why
        # they are here and not in `_other`.
        # All 605.60 of the currency figure is on the asset side. The USD loan
        # was borrowed in a transaction stated wholly in US dollars, so it has
        # no cost basis and its split values convert at the same price as its
        # balance — neither the book nor GnuCash can see what it has cost, and
        # the key says 0.00 rather than leaving the reader to wonder.
        assert _block_total_of(result.output, 'unrealized_gains_liabilities_fx') == 0
        assert _key(result.output, 'unrealized_gains_fx') == '605.60 CAD'
        # And the items add to the key they sit under: the HKD group measured
        # from its own cost bases at 100.00, the USD group under
        # `measured_from: gnucash_revaluation` at 505.60.
        assert _block_total_of(result.output, 'unrealized_gains_assets_fx') == Fraction('605.60')
        # In full: 20 AMZN bought and 8 sold leave 12, and their cost is what
        # the cost bases hold — 260.00 a share, being the 200.00 USD they were
        # bought at converted at the 1.30 those dollars cost. Worth 4,771.20
        # at the year-end price, so the gain is 1,651.20 and it holds both
        # movements, the share's and the dollar's.
        assert _block_of(result.output, 'unrealized_gains_other') == '\n'.join((
            '\t\tsecurities: # security, fund, etc',
            '\t\t\tsecurity:',
            '\t\t\t\tcommodity.namespace: "NASDAQ"',
            '\t\t\t\tcommodity.mnemonic: "AMZN"',
            '\t\t\t\tquantity: 12.0000',
            '\t\t\t\tshare_price: 397.6 # what price-fn returns for this commodity',
            '\t\t\t\tcost_bases:',
            '\t\t\t\t\tcost_basis:',
            '\t\t\t\t\t\tsplit_guid: <guid>',
            '\t\t\t\t\t\taccount: "Assets:AMZN"',
            '\t\t\t\t\t\tcost_basis_balance: 12.0000',
            '\t\t\t\t\t\tcost_share_price: 260 # AMZN in CAD, on the day it was'
            ' bought',
            '\t\t\t\t\t\tcost_rate: 1 # CAD per CAD, on that same day',
            '\t\t\t\t\t\tcost_share_price_in_base: 260 # cost_share_price *'
            ' cost_rate',
            '\t\t\t\t\t\tcost_value: 3120.00 # cost_basis_balance *'
            ' cost_share_price_in_base',
            '\t\t\t\t\t\tvalue: 4771.20 # cost_basis_balance * share_price',
            '\t\t\t\t\t\tunrealized_gains_other: 1651.20 # value - cost_value',
            '\t\t\t\taccounts:',
            '\t\t\t\t\taccount:',
            '\t\t\t\t\t\tguid: <guid>',
            '\t\t\t\t\t\tname: "Assets:AMZN"',
            '\t\t\t\t\t\tbalance: 12.0000',
            '\t\t\t\t\t\tsplits:',
            '\t\t\t\t\t\t\tsplit_amount 20.0000 | value 5200.00 CAD',
            '\t\t\t\t\t\t\tsplit_amount -8.0000 | value -2080.00 CAD',
            "\t\t\t\tvalue: 4771.20 # the holding converted at the sheet's price",
            '\t\t\t\tcost_value: 3120.00 # what its cost bases say the units cost',
            '\t\t\t\tunrealized_gains_other: 1651.20 # value - cost_value',
            "\t\tvalue: 4771.20 # sum of each security's value",
            "\t\tcost_value: 3120.00 # sum of each security's cost_value",
            '\t\tunrealized_gains_other: 1651.20 # value - cost_value')), result.output
        assert _key(result.output, 'total_unrealized_gains') == '2256.80 CAD'

    def test_each_account_states_what_it_holds_and_what_gnucash_made_of_it(self, tmp_path):
        """The plaintext format's own shape: the account, then a split's keys."""
        book = _book(tmp_path, self.FIXTURE)

        result = _run(CliRunner(), 'balance-sheet', str(book), '--as-of', '2026-12-31')

        assert result.exit_code == 0, result.output
        assert '<' not in result.output, result.output
        assert _directive(result.output) == '2026-12-31 balance-sheet'
        assert _key(result.output, 'currency.mnemonic') == 'CAD'
        assert _amount(result.output, 'Assets:USD Bank') == '7480.00 USD'
        assert _under(result.output, 'Assets:USD Bank') == {
            'account.commodity.mnemonic': 'USD',
            'share_price': '1.42',
            'value': '10621.60'}
        assert _amount(result.output, 'Assets:HKD Bank') == '5500.00 HKD'
        assert _under(result.output, 'Assets:HKD Bank') == {
            'account.commodity.mnemonic': 'HKD',
            # The book prices CAD in HKD at 5.0 at the year end, so a Hong Kong
            # dollar is exactly a fifth of a Canadian one.
            'share_price': '0.2',
            'value': '1100.00'}
        # Held in the report's own currency: no price and no value to state.
        assert _under(result.output, 'Assets:CAD Bank') == {}

    def test_the_balance_sheet_as_html_is_gnucash_own_balance_sheet_report(self, tmp_path):
        book = _book(tmp_path, self.FIXTURE)
        html_file = tmp_path / 'balance-sheet.html'

        result = _run(CliRunner(), 'balance-sheet', str(book), '--as-of', '2026-12-31',
                      '--output-format', 'html', '--output', str(html_file))

        assert result.exit_code == 0, result.output
        html = html_file.read_text(encoding='utf-8')
        assert '<table' in html and 'C$38,532.80' in html, html

    def test_the_balance_sheet_as_pdf_states_gnucash_figures_as_text(self, tmp_path):
        """The PDF is GnuCash's HTML Balance Sheet laid out by WebKit, and its figures can be selected."""
        import pypdf

        from tests.integration.rendered_invoice import readable

        book = _book(tmp_path, self.FIXTURE)
        pdf = tmp_path / 'balance-sheet.pdf'

        result = _run(CliRunner(), 'balance-sheet', str(book), '--as-of', '2026-12-31',
                      '--output-format', 'pdf', '--output', str(pdf))

        assert result.exit_code == 0, result.output
        text = ' '.join(readable('\n'.join(
            sheet.extract_text() for sheet in pypdf.PdfReader(str(pdf)).pages)).split())
        for figure in ('C$38,532.80', 'C$10,621.60', 'C$2,256.80'):
            assert figure in text, text
        # GnuCash's own Balance Sheet report dates itself the way every date this format
        # writes is dated, rather than the way the machine's locale would.
        assert 'Balance Sheet 2026-12-31' in text, text

    def test_the_income_statement_for_the_fiscal_year(self, tmp_path):
        book = _book(tmp_path, self.FIXTURE)

        result = _run(CliRunner(), 'income-statement', str(book),
                      '--fiscal-year-end', '2026-12-31')

        assert result.exit_code == 0, result.output
        assert _key(result.output, 'total_revenue') == '9468.00 CAD'
        assert _key(result.output, 'total_expenses') == '292.00 CAD'
        assert _key(result.output, 'net_income') == '9176.00 CAD'

    def test_the_income_statement_states_its_period_and_its_accounts(self, tmp_path):
        book = _book(tmp_path, self.FIXTURE)

        result = _run(CliRunner(), 'income-statement', str(book),
                      '--fiscal-year-end', '2026-12-31')

        assert result.exit_code == 0, result.output
        assert '<' not in result.output, result.output
        assert _directive(result.output) == '2026-01-01 income-statement'
        assert _key(result.output, 'end') == '2026-12-31'
        assert _amount(result.output, 'Income:Consulting') == '8500.00 CAD'
        assert _amount(result.output, 'Income:Realized FX Gains') == '240.00 CAD'
        assert _amount(result.output, 'Income:Realized Gains') == '728.00 CAD'
        assert _under(result.output, 'Income:Realized Gains') == {}
        assert _amount(result.output, 'Expenses:Fees') == '150.00 CAD'
        assert _amount(result.output, 'Expenses:Interest') == '100.00 USD'
        assert _under(result.output, 'Expenses:Interest')['value'] == '142.00'

    def test_a_currency_passed_on_the_command_is_the_report_currency(self, tmp_path):
        """`--currency USD` on the CAD book: the statement is printed in USD.

        The prices are the book's own read the other way round: it holds USD in
        CAD at 1.42, so a Canadian dollar is 50/71 of a US one, and a Hong Kong
        dollar — a fifth of a Canadian — is 10/71.
        """
        book = _book(tmp_path, self.FIXTURE)

        result = _run(CliRunner(), 'balance-sheet', str(book), '--as-of', '2026-12-31',
                      '--currency', 'USD')

        assert result.exit_code == 0, result.output
        assert _key(result.output, 'currency.mnemonic') == 'USD'
        assert _under(result.output, 'Assets:CAD Bank') == {
            'account.commodity.mnemonic': 'CAD',
            'share_price': '50/71',
            'value': '13971.83'}
        assert _under(result.output, 'Assets:HKD Bank') == {
            'account.commodity.mnemonic': 'HKD',
            'share_price': '10/71',
            'value': '774.65'}
        # Held in the report's currency now, so it states neither.
        assert _under(result.output, 'Assets:USD Bank') == {}
        assert _key(result.output, 'total_assets') == '27135.78 USD'


class TestABookOwingForeignCurrency:
    """A CAD book owing 1,000.00 USD it borrowed with Canadian dollars.

    The liability side of a balance sheet's unrealized gains, which no other
    book here reaches: every other fixture holds assets alone, and a loan whose
    two splits are both in US dollars states no CAD figure, so what it cost and
    what it is worth are one number and the liability terms cancel.

    Borrowed with CAD they do not. The book records the loan at the 1.30 it was
    drawn at; by 2026-01-25 GnuCash's nearest price is the 02-02 rate of 1.40,
    so the debt is worth C$1,400.00 against C$1,300.00 of assets and the book
    owes 100.00 CAD more than it borrowed.
    """

    FIXTURE = 'a_cad_book_that_borrowed_usd_into_its_cad_bank.txt'

    def test_what_the_loan_has_cost_so_far_is_an_unrealized_loss(self, tmp_path):
        book = _book(tmp_path, self.FIXTURE)

        result = _run(CliRunner(), 'balance-sheet', str(book), '--as-of', '2026-01-25')

        assert result.exit_code == 0, result.output
        assert _amount(result.output, 'Liabilities:USD Loan') == '1000.00 USD'
        assert _under(result.output, 'Liabilities:USD Loan')['value'] == '1400.00'
        assert _key(result.output, 'total_liabilities') == '1400.00 CAD'
        # One key whatever the sign, where GnuCash's own Balance Sheet report switches between
        # `Unrealized Gains` and `Unrealized Losses`.
        # The whole of it is on the liability: the book's only foreign thing is
        # the loan, and its cost basis — 1,000.00 USD at 1.3 CAD/USD, opened
        # because it was borrowed with Canadian dollars — is what the 1,400.00
        # it is now worth is measured against. The two sides come to the third.
        # The asset side holds none of it and the owed side holds all of
        # it, which is what `unrealized_gains_fx` adds up to and what the
        # equity total is built on.
        assert _block_total_of(result.output, 'unrealized_gains_assets_fx') == 0
        assert _block_total_of(result.output, 'unrealized_gains_liabilities_fx') == -100
        # And the loan's cost basis is listed under it, as a cost basis the
        # book holds is listed under the asset side.
        owed = _block_of(result.output, 'unrealized_gains_liabilities_fx')
        assert 'account: "Liabilities:USD Loan"' in owed, owed
        assert 'cost_basis_balance: -1000.00\n' in owed, owed
        assert _key(result.output, 'unrealized_gains_fx') == '-100.00 CAD'
        # A loan is currency, so what it has cost belongs on the `_fx` keys.
        # `_other` is for a holding that is not a currency at all, and this
        # book has none.
        assert _block_total_of(result.output, 'unrealized_gains_other') == 0
        assert _key(result.output, 'total_unrealized_gains') == '-100.00 CAD'

    def test_the_sheet_balances_against_what_the_loan_put_in_the_bank(self, tmp_path):
        """A sign error in the liability term would show here and nowhere else."""
        book = _book(tmp_path, self.FIXTURE)

        result = _run(CliRunner(), 'balance-sheet', str(book), '--as-of', '2026-01-25')

        assert result.exit_code == 0, result.output
        assert _key(result.output, 'total_assets') == '1300.00 CAD'
        assert _key(result.output, 'total_liabilities_and_equity') == '1300.00 CAD'

    def test_on_the_day_it_was_drawn_nothing_is_unrealized(self, tmp_path):
        """Cost and value are the same figure that day, so the term is zero — and says so.

        The key states `0.00` rather than dropping off. The book holds the
        money either way; what a zero says is that none of it has moved yet,
        which is a different thing from the book having no such money at all.
        """
        book = _book(tmp_path, self.FIXTURE)

        result = _run(CliRunner(), 'balance-sheet', str(book), '--as-of', '2026-01-03')

        assert result.exit_code == 0, result.output
        assert _amount(result.output, 'Liabilities:USD Loan') == '1000.00 USD'
        assert _under(result.output, 'Liabilities:USD Loan')['value'] == '1300.00'
        assert _block_total_of(result.output, 'unrealized_gains_assets_fx') == 0
        assert _block_total_of(result.output, 'unrealized_gains_liabilities_fx') == 0
        assert _key(result.output, 'unrealized_gains_fx') == '0.00 CAD'
        assert _block_total_of(result.output, 'unrealized_gains_other') == 0
        assert _key(result.output, 'total_unrealized_gains') == '0.00 CAD'
        assert _key(result.output, 'total_liabilities_and_equity') == '1300.00 CAD'


class TestABookWhoseCurrencyIsNotKnown:
    """Top-level accounts in CAD and USD, and no `base_currency:`."""

    FIXTURE = 'a_book_whose_top_level_accounts_are_in_two_currencies.txt'

    def test_the_balance_sheet_is_refused_and_says_how_to_state_the_currency(self, tmp_path):
        book = _book(tmp_path, self.FIXTURE)

        result = _run(CliRunner(), 'balance-sheet', str(book), '--as-of', '2026-03-31')

        assert result.exit_code != 0, result.output
        assert '--currency' in result.output and 'base_currency' in result.output, result.output

    def test_the_income_statement_is_refused_too(self, tmp_path):
        book = _book(tmp_path, self.FIXTURE)

        result = _run(CliRunner(), 'income-statement', str(book),
                      '--start', '2026-01-01', '--end', '2026-03-31')

        assert result.exit_code != 0, result.output
        assert '--currency' in result.output, result.output

    def test_a_currency_passed_on_the_command_lets_it_run(self, tmp_path):
        book = _book(tmp_path, self.FIXTURE)

        result = _run(CliRunner(), 'balance-sheet', str(book), '--as-of', '2026-03-31',
                      '--currency', 'CAD')

        assert result.exit_code == 0, result.output
        assert _key(result.output, 'total_liabilities_and_equity') == '0.00 CAD'


class TestABookUsingTradingAccounts:
    """The CAD book of the tests above, in a book whose "Use Trading Accounts" option is on.

    GnuCash's shipped Balance Sheet then prints the shares' gain as Trading
    Gains rather than as Unrealized Gains
    (`what_the_balance_sheet_prints_for_a_book_using_trading_accounts_probe.py`).
    """

    LEDGER = 'a_cad_book_with_usd_hkd_and_shares_priced_in_its_price_database.txt'

    def test_the_balance_sheet_prints_trading_gains(self, tmp_path):
        """The same money the other book states as `unrealized_gains`, and only one of the two keys.

        GnuCash books the revaluation into Trading accounts as each transaction
        happens, so what the holdings have made is an account balance here
        rather than a figure the report derives.
        """
        book = a_book_using_trading_accounts(tmp_path, self.LEDGER)

        result = _run(CliRunner(), 'balance-sheet', str(book), '--as-of', '2026-12-31')

        assert result.exit_code == 0, result.output
        assert _key(result.output, 'trading_gains') == '2256.80 CAD'
        assert 'unrealized_gains_assets_fx' not in result.output, result.output
        assert 'unrealized_gains_liabilities_fx' not in result.output, result.output
        assert 'unrealized_gains_fx' not in result.output, result.output
        assert 'unrealized_gains_other' not in result.output, result.output
        assert 'total_unrealized_gains' not in result.output, result.output
        # 46.40 more than the same book's retained earnings once included, and
        # the same 46.40 less is in `trading_gains` above. The share sale
        # realized 728.00 CAD — 8 shares costing 260.00 CAD against their
        # proceeds of 2,080.00 USD at the 1.35 CAD/USD of that day. Booked in US dollars it was
        # 480.00 USD, which the report converted at the year-end 1.42 to
        # 681.60, retranslating a gain months after the day it was realized.
        assert _key(result.output, 'retained_earnings') == '12726.00 CAD'
        assert _key(result.output, 'total_liabilities_and_equity') == '38532.80 CAD'


class TestAWarningWhileTheReportIsDrawn:
    """The book's `date_format` is `%d %B %Y`, which GnuCash has no date style for."""

    def test_the_warning_is_printed_and_so_is_the_balance_sheet(self, tmp_path):
        book = _book(tmp_path, 'a_cad_book_whose_company_writes_dates_as_day_month_year.txt',
                     '--include-business-objects')

        result = _run(CliRunner(), 'balance-sheet', str(book), '--as-of', '2026-01-31')

        assert result.exit_code == 0, result.output
        assert '⚠' in result.output and '%d %B %Y' in result.output, result.output
        assert _key(result.output, 'total_assets') == '500.00 CAD'

    def test_it_is_printed_once_however_many_statements_one_run_draws(self, tmp_path):
        """`report` renders each statement in the one process, and the book's
        date format is a property of the book rather than of a statement."""
        book = _book(tmp_path, 'a_cad_book_whose_company_writes_dates_as_day_month_year.txt',
                     '--include-business-objects')

        result = _run(CliRunner(), 'report', str(book), 'income-statement', 'balance-sheet',
                      '--start', '2026-01-01', '--end', '2026-01-31')

        assert result.exit_code == 0, result.output
        assert result.output.count('%d %B %Y') == 1, result.output


class TestABookRunningALoss:
    """Expenses of 300.00 CAD against income of 100.00 CAD in 2026."""

    FIXTURE = 'a_cad_book_whose_expenses_exceed_its_income.txt'

    def test_the_income_statement_prints_a_net_loss(self, tmp_path):
        book = _book(tmp_path, self.FIXTURE)

        result = _run(CliRunner(), 'income-statement', str(book),
                      '--start', '2026-01-01', '--end', '2026-12-31')

        assert result.exit_code == 0, result.output
        assert _key(result.output, 'total_revenue') == '100.00 CAD'
        assert _key(result.output, 'total_expenses') == '300.00 CAD'
        # A loss is the same key with a negative figure, where GnuCash's own Income Statement report
        # changes the label to `Net loss for Period`.
        assert _key(result.output, 'net_income') == '-200.00 CAD'

    def test_the_balance_sheet_prints_retained_losses(self, tmp_path):
        book = _book(tmp_path, self.FIXTURE)

        result = _run(CliRunner(), 'balance-sheet', str(book), '--as-of', '2026-12-31')

        assert result.exit_code == 0, result.output
        assert _key(result.output, 'total_assets') == '800.00 CAD'
        assert _key(result.output, 'retained_earnings') == '-200.00 CAD'
        assert _key(result.output, 'total_liabilities_and_equity') == '800.00 CAD'


class TestABookWithNoAccounts:
    """A `company` block and nothing else, reported in a currency passed on the command."""

    FIXTURE = 'a_company_with_no_accounts.txt'

    def test_the_balance_sheet_says_no_accounts_are_selected(self, tmp_path):
        book = _book(tmp_path, self.FIXTURE, '--include-business-objects')

        result = _run(CliRunner(), 'balance-sheet', str(book), '--as-of', '2026-03-31',
                      '--currency', 'CAD')

        assert result.exit_code == 0, result.output
        assert _key(result.output, 'accounts') == 'none selected'

    def test_the_income_statement_says_no_accounts_are_selected(self, tmp_path):
        book = _book(tmp_path, self.FIXTURE, '--include-business-objects')

        result = _run(CliRunner(), 'income-statement', str(book),
                      '--start', '2026-01-01', '--end', '2026-03-31', '--currency', 'CAD')

        assert result.exit_code == 0, result.output
        assert _key(result.output, 'accounts') == 'none selected'
