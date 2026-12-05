"""A payment block's realized difference reaches `realized_gains_fx`.

The commonest realized exchange difference this tool writes is not a
disposal a file states as a transaction at all: it is a settlement. A US dollar invoice is posted
at one rate and paid at another, the payment block's `$residual$` line takes
the difference, and the import marks that split.

That mark is written in `_book_payment_fx_difference`, the only place outside
the transaction create path that writes one, and it counts only because the
settling split holds `cost_basis_split_guid` and the entry is restated in the
book's own currency. Both are conditions of the reader, and neither is obvious
from the payment block a person writes.

Every other test of these keys draws its gain from a transaction the file states,
or from a settlement in the record's own currency, which realizes nothing. So
if either condition changed, the figure would drop to 0.00 with nothing to
notice — on the shape a reader is most likely to have.
"""

from fractions import Fraction

from click.testing import CliRunner

from tests.conftest import _run
from tests.integration.plaintext_statements import block_of, block_total_of, key_of

SETTLED = 'tests/fixtures/fx_invoice_usd_paid_from_cad_bank.txt'
RATES = 'tests/fixtures/fx_rates_usd_dated.yaml'
AS_OF = '2026-12-31'


def _balance_sheet(tmp_path):
    runner = CliRunner()
    book = tmp_path / 'book.gnucash'
    made = _run(runner, 'import', '--new', str(book), SETTLED,
                '--include-business-objects', '--fx-rates', RATES)
    assert made.exit_code == 0, made.output

    drawn = _run(runner, 'balance-sheet', str(book), '--as-of', AS_OF)
    assert drawn.exit_code == 0, drawn.output
    return drawn.output


def test_the_settlement_difference_is_realized(tmp_path):
    """100.00 USD booked at 1.40 and settled for 137.00 CAD: a 3.00 loss."""
    balance_sheet = _balance_sheet(tmp_path)

    assert block_total_of(balance_sheet, 'realized_gains_fx') == Fraction('-3.00')
    assert key_of(balance_sheet, 'total_realized_gains') == '-3.00 CAD'


def test_the_working_lists_the_settlement(tmp_path):
    """A gain counted without its working would be a gain taken on trust.

    One `split:` under the key, stating the account the difference was booked to
    and what it came to, and the key's own figure above them.
    """
    balance_sheet = _balance_sheet(tmp_path)

    block = block_of(balance_sheet, 'realized_gains_fx').splitlines()
    assert '\t\trealized_gains_fx: -3.00' in block, block
    assert [line for line in block if line.strip() == 'split:'] == [
        '\t\t\tsplit:'], block
    assert [line.strip() for line in block
            if line.strip().startswith(('account: ', 'amount: '))] == [
        'account: "Income:FX Gain"', 'amount: -3.00'], block
