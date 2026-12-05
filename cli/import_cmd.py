"""
CLI command for importing plaintext transactions to GnuCash.
"""

import os
import re
from fractions import Fraction

import click

from infrastructure.gnucash.utils import exact_text
from repositories.gnucash_repository import GnuCashRepository, SessionMode
from services.conflict_resolver import ResolutionStrategy
from services.gnucash_importer import GnuCashImporter
from services.plaintext_parser import DirectiveType
from use_cases.export_transactions import ExportTransactionsUseCase
from use_cases.import_transactions import ImportTransactionsUseCase
from use_cases.unpost_business_objects import format_orphan_warning_block


def _named_in(name: str, message: str) -> bool:
    """Whether `message` names exactly this account or commodity.

    Whole name, not substring. `Income:Sales` is a substring of
    `Income:Sales Returns`, so a failure to create the first would be welded
    onto a message about the second — sending the reader to a line that is
    correct, which is the one thing this clause exists to prevent.

    Both ends, because a name has two of them: `ZZ` is the tail of `XZZ`, and
    written on the right alone this offered a refused `ZZ` as the reason an
    account kept in `XZZ` could not be made. That one hides, because it is
    usually accidentally right — a failed `USD` really does explain
    `Assets:Bank:USD`.

    What may sit either side is a character a name could not have continued
    with. Every message these are matched against delimits a name that way —
    quoted (`'Income:Sales' not found`) or in a list (`(FUND, FUNDX)`).

    A name ending a sentence would not match, because a full stop is a
    character a name can contain. No message reads that way, and one reworded
    to would fail the tests that pin this chain rather than quietly stop
    naming causes — so this is written for the shapes that exist, not for a
    period that would have to be told apart from `Sales.Old` on the day one
    appeared.
    """
    if not name:
        return False
    # The quote is not in either set, because quoting is how these messages
    # usually delimit a name — `'Liabilities:GST' not found`. Left in, the
    # whole chain this function serves stopped matching.
    #
    # And a space is on the right only. A name may be *followed* by one and
    # still continue (`Income:Sales Returns`), but it is regularly *preceded*
    # by one as a separator — `Cannot find commodity (CURRENCY, XZZ)` — so
    # forbidding it on the left threw away the correct cause along with the
    # wrong one. What is left on that side are the characters that continue a
    # name with nothing between, which is what `ZZ` inside `XZZ` is.
    before, after = r"[\w.:-]", r"[\w &.:-]"
    return re.search(f'(?<!{before})' + re.escape(name) + f'(?!{after})',
                     message) is not None


def _subject_of(reported: str) -> str:
    """What a `Failed to create X <name>: …` line is about, or ''.

    Cut at the colon-and-space that ends the name, not at the first colon: an
    account's own name is full of colons — `Failed to create account
    Income:Sales: …` is about `Income:Sales`, and splitting on `:` made it
    about `Income`.
    """
    for prefix in ('Failed to create commodity ', 'Failed to create account '):
        if reported.startswith(prefix):
            return re.split(r':\s', reported[len(prefix):])[0].strip()
    return ''


def _report_what_was_already_found(result) -> None:
    """Print the errors this run had collected, before one raises past them.

    A business object that raises leaves by a different door from the summary,
    so everything the commodity, account and transaction passes had gathered
    went unprinted: the reader corrected the one failure they were shown, ran
    again, and met the next. The export half of this release gathers a whole
    book's offenders so it is fixed in one pass; this is the same thing on the
    way in.

    Only what the run found *before* the raise. What comes after is not
    reached, and claiming otherwise would be a summary of a run that stopped.
    """
    for entry in (result.errors or []) if result is not None else ():
        click.echo(f"  error: {entry['error']}", err=True)


def _reraise_with_the_cause(exc, also=()):
    """Re-raise a business-object failure with what actually went wrong.

    An account this run could not make is very often what a business object is
    failing over, and the account's own error says what was wrong with the
    declaration — the line the reader edits. Read only as "account not found",
    the run names something written correctly and sends them to look at it.

    `also` is what the run has already reported: the commodity and account
    steps run before this, and their failures are in `result.errors`.

    Followed as far as it reaches, because the cause can be two steps down. A
    commodity fails, the account kept in it fails naming the mnemonic, and the
    tax table posting to that account fails naming the account — so the tax
    table's own message reaches the account, and the account's reaches the
    commodity. Attached in rounds until nothing new matches.

    And only what a failure actually names. Taken whole, every per-object error
    in the run was welded on, so an invoice failing over a missing tax table
    was told "That account could not be created: the amount on split
    'Expenses:Fuel' states 18.191 CAD".

    Both the owners pass and the invoice pass go through here, because they
    meet the same missing account by different routes and only one of them had
    the handling.
    """
    message = str(exc)
    reaching = message
    remaining = [text for text in also if text and text not in message]
    attached = []
    while True:
        found = [text for text in remaining if _named_in(_subject_of(text),
                                                         reaching)]
        if not found:
            break
        for text in found:
            remaining.remove(text)
            attached.append(text)
            reaching = f'{reaching} {text}'
    if attached:
        # Each kind under its own clause. Put under one worded for an
        # account, a commodity's failure read `That account could not be
        # created: Failed to create commodity XYZ` — the cause correct, and
        # the sentence around it pointing at the account declaration, in the
        # one message written to stop a reader looking in the wrong place.
        for kind, prefix in (('account', 'Failed to create account '),
                             ('commodity', 'Failed to create commodity ')):
            of_this_kind = [t for t in attached if t.startswith(prefix)]
            if of_this_kind:
                message = (f'{message}. That {kind} could not be created: '
                           + '; '.join(of_this_kind))
        raise ValueError(message) from exc
    raise exc


def _what_the_book_gets_wrong(book):
    """Everything wrong with this book's cost bases, as `(identity, sentence)`.

    Called twice on an `--atomic` run — once before the file is applied and
    once after — and only what the second list adds to the first is a reason
    to roll back. A book being repaired is very often wrong somewhere else
    too, and a fault the file neither caused nor claimed to fix must not stop
    it landing; that would leave the damaged book with no way to accept an
    import at all.

    The identity is what those two lists are compared on, and it is not the
    sentence, because a sentence states figures and figures move. A book whose
    USD cost bases hold 20.00 against a ledger of 100.00 reads "hold 20.00 … says
    100.00 — a difference of 80.00"; add an unrelated 50.00 USD purchase and
    the same untouched fault reads "hold 70.00 … says 150.00", which as text
    is a fault the file introduced and would be rolled back over. So a split's
    fault is identified by the split and by what is wrong with it, with the
    numbers taken out. Reading a changed figure as a new fault refuses the
    very thing a repair is.

    **The per-currency totals are not among these questions**, though
    `--verify-costs` prints them. They are a warning there and say so in what
    it prints — "Nothing is refused: every cost basis is within its own bounds, and
    which side is right is not something the book records" — and a warning is
    not something to throw a run away over. What a rollback answers to is the
    questions that set that command's exit code.

    They would also refuse ordinary work. Dividing a credit that has had
    currency sold against it cannot leave those totals level: the arrived side
    counts what the remainder holds, while the sale that drew on the pool is
    still the size it was. A 100.00 USD credit with 80.00 sold, 40.00 of it
    then applied to an invoice, leaves a 60.00 remainder against an 80.00
    sale — and `--atomic` exists for books that have credits and sales in
    them.

    Every check runs and every failure is kept, so one file is told everything
    it got wrong instead of being refused once per attempt.

    These are `--verify-costs`'s own questions, asked of a book this run has
    just written rather than one already on disk. That includes the one this
    needs most — a disposal drawing on a split which is no cost basis in the
    finished book, which `_require_no_cost_basis_edit` used to catch as each
    block was applied. There is nothing here that `--verify-costs` does not
    also report; a book that passes one passes the other.

    What is deliberately **not** among them is any comparison of what the cost bases
    offer against what the accounts hold. That is not an invariant this model
    keeps: an account that received 60.00 USD and paid an 8.00 USD fee out of
    the same transaction holds 52.00 and offers 60.00, and that book is
    correct. The module docstring of `services/foreign_currency.py` sets that
    out, and a check on it reports ordinary books.
    """
    from services.foreign_currency import verify_cost_bases

    problems = []
    # `totals=False`: the per-currency comparison is not asked here, and it is
    # a walk of every split in the book — run once before the file and once
    # after, on a book whose size is why `_priced_bases_in` counts its own
    # walks.
    verified = verify_cost_bases(book, totals=False)
    for row in verified['findings']:
        for problem in row['problems']:
            # The split, and what is wrong with it with the figures taken out.
            # A sentence states figures and figures move: a balance of 150.00
            # on a cost basis that brought in 100.00 is the same fault after an
            # ordinary sale draws it to 140.00, and after a repair lowers it to
            # 120.00 without finishing. Read as text, both are new faults the
            # file introduced, and an unrelated import is rolled back over one
            # while a partial repair is refused for improving it.
            #
            # A guid is not a figure, and the two look alike to a digit
            # matcher: `00e9…` and `11e9…` both mask to `##e#…`, so two
            # findings about different splits would be one identity. The
            # lookarounds leave a run of digits alone where a hex character
            # sits beside it, which is every guid a sentence quotes and no
            # figure any of them states.
            #
            # What this no longer catches is a fault the file makes *worse in
            # the same words*: a balance already above what its cost basis brought in, raised
            # further, reads as the identity that was there before and commits.
            # The alternative is refusing a repair that improves a fault
            # without finishing it, which is the case this exemption exists
            # for; `--verify-costs` reports the book either way.
            identity = re.sub(r'(?<![0-9a-f])[\d,]*\d(?![0-9a-f])', '#',
                              problem)
            problems.append(((row['guid'], identity),
                             f"split {row['guid']}: {problem}"))

    return problems


def _say_what_was_orphaned(book, orphan_warnings) -> None:
    """The payments this run's unposts left loose, as the book now holds them.

    Asked of the book rather than remembered from the unpost, because a later
    step of the same run can put a settlement back, and a run that is refused
    saves nothing and orphans nothing. Both the real run and the dry run ask
    it of the book they are looking at — the real one after saving, the dry
    run of the book in memory, where the unpost and any put-back have both
    already happened and only the save was skipped.
    """
    from services.gnucash_importer import still_orphaned_by_an_unpost
    for kind, ident, orphans in orphan_warnings:
        left = [orphan for orphan in orphans
                if still_orphaned_by_an_unpost(book, orphan.tx_guid)]
        if left:
            click.echo(format_orphan_warning_block(kind, left, ident=ident), err=True)


def _warn_open_prepayment_mismatches(directives, book):
    """Recompute open prepayment credits from the book and warn (never fail)
    when a declared `open_prepayment:` block disagrees with reality.

    The summary is informational and derived, so the book's lots are
    authoritative; a mismatch means the file is stale (e.g. edited since export), and
    the next export rewrites the correct value. We only check accounts whose
    directive actually declares `open_prepayment:` blocks — a file that omits
    the summary is not nagged.
    """
    declared = {}   # (account, kind, owner_id) -> declared total
    for d in directives:
        if d.type != DirectiveType.OPEN_ACCOUNT:
            continue
        account = d.props.get('account')
        if not account:
            continue
        # Each is an `open_prepayment:` block: the parser refuses anything else
        # under an `open` line.
        for child in d.children:
            md = child.metadata
            kind = next((each for each in ('customer', 'vendor', 'employee')
                         if md.get(each)), None)
            if not kind:
                continue
            try:
                amount = Fraction(str(md.get('amount', '0')).split()[0])
            except (ValueError, IndexError, ZeroDivisionError):
                continue
            key = (account, kind, md.get(kind))
            declared[key] = declared.get(key, Fraction(0)) + amount

    if not declared:
        return

    # Compute the actual open credits with the SAME lot-walk the exporter uses
    # (owner via the lot, so standalone credits are seen consistently), keyed by
    # the same account names declared above.
    from services.gnucash_importer import find_account
    from use_cases.export_transactions import open_prepayments_for_account
    root = book.get_root_account()
    actual = {}
    for account_name in {k[0] for k in declared}:
        acct = find_account(root, account_name)
        if acct is None:
            continue
        for kind, oid, _guid, amount in open_prepayments_for_account(acct):
            actual[(account_name, kind, oid)] = (
                actual.get((account_name, kind, oid), Fraction(0)) + amount)

    # Both sides are exact, so a declared credit either matches what the book
    # holds or it does not — no half-cent slack to absorb a float's drift.
    for key in sorted(set(declared) | set(actual)):
        d_amt = declared.get(key, Fraction(0))
        a_amt = actual.get(key, Fraction(0))
        if d_amt != a_amt:
            account, kind, owner_id = key
            click.echo(
                f"  warning: open_prepayment on {account} for {kind} "
                f"{owner_id!r} declares {exact_text(d_amt)} but the book holds "
                f"{exact_text(a_amt)}", err=True)


@click.command()
@click.argument('gnucash_file', required=False, type=click.Path())
@click.argument('input_file', required=False, type=click.Path())
@click.option('-i', '--input', 'gnucash_path', type=click.Path(), help='GnuCash XML file')
@click.option('-f', '--file', 'plaintext_file', type=click.Path(), help='Plaintext transactions file')
@click.option(
    '--strategy',
    type=click.Choice(['skip', 'keep-existing', 'keep-incoming', 'update'], case_sensitive=False),
    default='skip',
    help='Conflict resolution strategy (default: skip). '
         'update: modify existing transactions in-place when a GUID match is found, preserving their GUID.'
)
@click.option(
    '--dry-run',
    is_flag=True,
    help='Preview import without making changes'
)
@click.option(
    '--new',
    'create_new',
    is_flag=True,
    help='Create a new GnuCash file (file must not already exist)'
)
@click.option('--include-business-objects', is_flag=True, help='Include business objects (customers, invoices, etc.)')
@click.option(
    '--output-new',
    'output_new',
    type=click.Path(),
    default=None,
    help='Write newly imported transactions (with GUIDs) to this file. Use "-" for stdout.'
)
@click.option(
    '--fx-rates',
    'fx_rates_file',
    type=click.Path(exists=True),
    default=None,
    help='YAML exchange rates, flat (USD: 1.36) or dated. Required to post a '
         'foreign-currency invoice or bill whose income/expense account is in '
         'another currency — that is the rate its revenue is booked at.'
)
@click.option(
    '--atomic',
    'atomic',
    is_flag=True,
    help='Apply the file the way a database applies a transaction: it all '
         'commits or none of it does. One cost-basis check is deferred to the '
         'end and asked of the finished book — the refusal to edit a '
         'transaction a cost basis rests on, which no repair can get past in '
         'any order. It is deferred for a transaction that holds a cost basis '
         'or re-points a disposal at another one; a block restating what a '
         'disposal takes is refused as it lands, this flag or not, because '
         'nothing draws a cost basis down on the update path. Without this, a file '
         'whose blocks partly fail keeps the ones that worked and reports the '
         'rest, which is what a bank feed wants and what a repair cannot use.'
)
def import_transactions(gnucash_file, input_file, gnucash_path, plaintext_file, strategy, dry_run, create_new, include_business_objects, output_new, fx_rates_file, atomic):
    """
    Import plaintext transactions to GnuCash file.

    Supports both positional and flag-based arguments:

    \b
    Positional style:
        gnucash-plaintext import mybook.gnucash transactions.txt

    \b
    Flag style:
        gnucash-plaintext import -i mybook.gnucash -f transactions.txt

    Examples:

        gnucash-plaintext import mybook.gnucash transactions.txt

        gnucash-plaintext import -i mybook.gnucash -f transactions.txt

        gnucash-plaintext import mybook.gnucash transactions.txt --dry-run

        gnucash-plaintext import -i mybook.gnucash -f transactions.txt --strategy keep-incoming

        gnucash-plaintext import --new mybook.gnucash chart-of-accounts.txt

        gnucash-plaintext import mybook.gnucash transactions.txt --output-new new.txt

        gnucash-plaintext import mybook.gnucash transactions.txt --output-new -
    """
    # Support both positional and flag-based arguments
    gnucash_file = gnucash_path or gnucash_file
    input_file = plaintext_file or input_file

    if not gnucash_file:
        raise click.UsageError("Missing GnuCash file. Use positional argument or -i/--input flag.")
    if not input_file:
        raise click.UsageError("Missing plaintext file. Use positional argument or -f/--file flag.")

    if create_new and dry_run:
        raise click.UsageError("--new and --dry-run are mutually exclusive: --new always creates a file.")
    if output_new and dry_run:
        click.echo("Warning: --output-new is ignored in dry-run mode (no changes are saved)", err=True)

    # Validate all paths before touching the filesystem
    if create_new:
        if os.path.exists(gnucash_file):
            raise click.UsageError(
                f"File already exists: {gnucash_file}. "
                "Remove it first or omit --new to import into existing file."
            )
    else:
        if not os.path.exists(gnucash_file):
            raise click.UsageError(
                f"GnuCash file does not exist: {gnucash_file}. "
                "Use --new to create it."
            )
    if not os.path.exists(input_file):
        raise click.UsageError(f"Plaintext file does not exist: {input_file}")
    if output_new and output_new != '-':
        out_dir = os.path.dirname(os.path.abspath(output_new))
        if not os.path.isdir(out_dir):
            raise click.UsageError(f"--output-new directory does not exist: {out_dir}")

    fx_rates = None
    if fx_rates_file:
        from services.fx_rates import FxRates
        try:
            fx_rates = FxRates.load(fx_rates_file)
        except (OSError, ValueError) as exc:
            raise click.UsageError(f"Could not read --fx-rates file: {exc}") from exc

    # Map CLI strategy to ResolutionStrategy enum
    strategy_map = {
        'skip': ResolutionStrategy.SKIP,
        'keep-existing': ResolutionStrategy.KEEP_EXISTING,
        'keep-incoming': ResolutionStrategy.KEEP_INCOMING,
        'update': ResolutionStrategy.UPDATE,
    }
    resolution_strategy = strategy_map[strategy]

    # Whether anything has reached the book yet, which decides whether a
    # failure below may take a `--new` file away with it.
    saved = False
    # `(kind, id, orphans)` for each unpost the import reports, printed once the
    # book is saved (`still_orphaned_by_an_unpost`).
    orphan_warnings = []
    # Whether the run reported anything it could not do. Read after the
    # session is closed, so the exit and any cleanup happen in that order.
    failed = False
    # Whether an `--atomic` run rolled the file back — either because part of
    # it failed, or because the book it left does not hold together. Kept
    # apart from `failed`, which counts per-block errors, because the second
    # of those has none: every block applied and the result was still wrong.
    rolled_back = False

    try:
        if create_new:
            GnuCashRepository.create_new_file(gnucash_file)

        # Open repository
        mode = SessionMode.DRY_RUN if dry_run else SessionMode.NORMAL
        repo = GnuCashRepository(gnucash_file)
        repo.open(mode=mode)

        try:
            biz_objects_seen = 0
            biz_directives = None
            early_biz_result = None
            all_directives = []
            importer = GnuCashImporter()

            def _owners_and_tax_tables(parser, result):
                """Customers, vendors, tax tables — after the accounts, before
                the transactions.

                A standalone transaction may name an owner or a tax table, so
                they have to be in the book before the transaction pass; they
                name accounts, so the accounts come before them. Invoices and
                bills stay behind until afterwards, because their `txn_guid:`
                resolves against a bank transaction the transaction pass is
                about to create.

                Called by `import_from_file` between those two steps, so the
                declarations in the file are performed once each and in that
                order. Doing it here instead — a second parse and a second run
                of the commodity and account loops — is what made every count,
                every refusal and every remembered fact something that had to
                be reconciled between two passes afterwards.
                """
                nonlocal biz_directives, biz_objects_seen, early_biz_result
                nonlocal all_directives
                if include_business_objects:
                    click.echo("Importing business objects...")
                # The file, read once. What the deferred invoice pass and the
                # `open_prepayment:` check need is here, and reading it again
                # to get it is what this hook exists to stop.
                all_directives = list(parser.root_directive.children)
                # The `company` block is the book's own, and is applied on
                # every import, with or without `--include-business-objects`
                # (Q-056). It states the base currency the run is measured in,
                # and a run measured in a currency the book does not then store
                # left the next run measuring the same book in CAD.
                early_types = ({DirectiveType.COMPANY, DirectiveType.CUSTOMER,
                                DirectiveType.VENDOR, DirectiveType.EMPLOYEE,
                                DirectiveType.TAXTABLE}
                               if include_business_objects
                               else {DirectiveType.COMPANY})
                early_directives = [
                    d for d in parser.root_directive.children
                    if d.type in early_types
                ]
                biz_directives = [
                    d for d in parser.root_directive.children
                    if d.type in (DirectiveType.INVOICE, DirectiveType.BILL)
                ] if include_business_objects else []
                biz_objects_seen = len(early_directives) + len(biz_directives)
                try:
                    early_biz_result = importer.import_business_objects(
                        early_directives, repo.book,
                        on_directive_status=lambda kind, ident, status: click.echo(
                            f'{kind} "{ident}": {status}'
                        ),
                        fx_rates=fx_rates,
                    )
                except Exception as exc:
                    # What the steps above already reported. A tax table
                    # posting to an account whose own line was refused fails
                    # with "account not found" — true, and not the reason,
                    # which is a line above it in the reader's own file.
                    #
                    # Printed as well as attached: the cause is welded onto
                    # this failure, and everything else the run found is still
                    # the reader's to fix on this pass rather than the next.
                    _report_what_was_already_found(result)
                    _reraise_with_the_cause(
                        exc, [e['error'] for e in (result.errors or [])])

            # Create use case
            use_case = ImportTransactionsUseCase(repo)

            # Import standalone transactions (Q-016: BEFORE invoices/bills).
            click.echo(f"Importing transactions from {input_file}...")
            if dry_run:
                click.echo("(Dry run - no changes will be made)")

            # What was already wrong before this file was read, so that a
            # rollback can be limited to what the file itself leaves wrong.
            # A book being repaired is often wrong somewhere else too.
            wrong_before = _what_the_book_gets_wrong(repo.book) if atomic else []

            result = use_case.import_from_file(
                input_file, resolution_strategy,
                on_accounts_ready=_owners_and_tax_tables,
                atomic=atomic,
                applies_payments=include_business_objects)
            # A file that could not be read is refused, not summarised. The
            # hook above never runs for one — the parse is checked before any
            # declaration is performed — so both paths agree on the exit code
            # and on whether a book is left behind.
            if result.parse_failed:
                raise click.ClickException(
                    f'{input_file} could not be read, so nothing was '
                    f'imported:\n  - '
                    + '\n  - '.join(e['error'] for e in result.errors))

            # Now process the deferred invoice/bill directives — by now
            # any bank tx referenced via `txn_guid:` is in the book.
            # Counted with or without the flag: the `company` block is applied
            # on every import, and a run that changes only it has to save.
            biz_result = early_biz_result
            if biz_directives:
                try:
                    late_result = importer.import_business_objects(
                        biz_directives, repo.book,
                        on_directive_status=lambda kind, ident, status: click.echo(
                            f'{kind} "{ident}": {status}'
                        ),
                        on_orphan_warning=lambda kind, ident, orphans:
                            orphan_warnings.append((kind, ident, orphans)),
                        fx_rates=fx_rates,
                    )
                except Exception as exc:
                    # The same step as the early pass, and needed more
                    # here: an entry posting to an income account is the
                    # ordinary way to meet an account that could not be made,
                    # where a tax table is not. This one raises past the
                    # summary, so `result.errors` — which by now holds the
                    # account's own failure from the transaction pass — is
                    # never printed, and the reader was left with `invoice
                    # "INV-1": Account 'Income:Sales' not found`, true and not
                    # the reason.
                    _report_what_was_already_found(result)
                    _reraise_with_the_cause(
                        exc, [e['error'] for e in (result.errors or [])])
                # Merge invoice/bill counts into the early (customer/vendor/
                # taxtable) result for the summary output.
                for kind in ('invoice', 'bill', 'expense_voucher', 'remittance'):
                    for k, v in late_result.counts[kind].items():
                        biz_result.counts[kind][k] += v

            # `--atomic` checks the book the file leaves, so a transaction
            # block refused only because of where it sits in the file is
            # applied again now that the rest of the file is in the book, and
            # again for as long as a pass applies something (Q-053). What is
            # still refused then is a repair no order can make, and those
            # edits are applied in place, their checks asked of the finished
            # book below.
            if atomic and result.refused_blocks:
                from services.foreign_currency import defer_edits_in_place
                while use_case.apply_again_what_was_refused(result):
                    pass
                defer_edits_in_place()
                while use_case.apply_again_what_was_refused(result):
                    pass

            # open_prepayment: the per-account summary is informational and
            # derived, so the book is authoritative — recompute from the live
            # lots and WARN (never fail) when a declared block disagrees. The
            # next export self-heals the file.
            if include_business_objects and not dry_run:
                _warn_open_prepayment_mismatches(all_directives, repo.book)

            # A `payment:` block's memo is the payment transaction's, so a
            # file that corrects one changes a transaction and leaves the
            # invoice alone — counted here with the transactions, above the
            # summary that states the figure and above `has_changes`, so a
            # run whose only change is a memo says so and saves. Read from
            # the invoice and bill paths, which report one line each and have
            # no way to say "a transaction moved".
            # Minus the ones the transaction pass already reported: under
            # `--strategy update` it reports every transaction the file
            # names, and one transaction changed is one transaction
            # changed however many parts of the file describe it. Minus
            # the ones it created, too — a memo written onto a transaction
            # this run made is part of making it, and counting it here
            # reported `Transactions: 1` beside `Updated: 1` for a book
            # where nothing had been updated at all.
            from services.gnucash_importer import (
                TRANSACTIONS_A_MEMO_CORRECTED,
            )
            result.updated_count += len(
                TRANSACTIONS_A_MEMO_CORRECTED
                - getattr(result, 'updated_transaction_guids', set())
                - getattr(result, 'new_transaction_guids', set()))

            # Display results
            click.echo("")
            click.echo("Import Summary:")
            click.echo("=" * 50)
            click.echo(f"  Transactions: {result.imported_count}")
            click.echo(f"  Updated:      {result.updated_count}")
            # Transactions the file states as the book already holds them:
            # no new changes, so they are up to date and were not edited.
            # Only where there were any, so a run that is not an update reads
            # as it always has.
            if result.up_to_date_count:
                click.echo(f"  Up to date:   {result.up_to_date_count} "
                           f"(no new changes, not edited)")
            click.echo(f"  Commodities:  {result.commodities_created} created, "
                       f"{result.commodities_updated} updated")
            if result.prices_seen:
                click.echo(f"  Prices:       {result.prices_created} created, "
                           f"{result.prices_updated} updated, "
                           f"{result.prices_unchanged} unchanged, "
                           f"{result.prices_refused} refused")
            click.echo(f"  Accounts:     {result.accounts_created}")
            click.echo(f"  Skipped:      {result.skipped_count} (duplicates)")
            click.echo(f"  Conflicts:    {len(result.conflicts)}")
            click.echo(f"  Errors:       {result.error_count}")

            # Hint: some skipped "duplicates" actually had edited content — the
            # default strategy matches them by GUID and skips, so the edit was
            # dropped. Point the user at --strategy update (no behaviour change).
            changed = getattr(result, 'guid_changed_skips', 0)
            if changed:
                noun = 'transaction' if changed == 1 else 'transactions'
                click.echo(
                    f"\n  Note: {changed} skipped {noun} matched an existing GUID "
                    f"but had different content — looks like an edit. To apply "
                    f"such edits in place (preserving the GUID), re-run with "
                    f"--strategy update.", err=True)

            # Surface the actual error text, not just the count, so the user
            # knows what failed and why — e.g. a prepayment-settlement split
            # that found no open credit, or an owner/account mismatch. Goes to
            # stderr so it stands out and survives piping stdout elsewhere.
            for err in (result.errors or []):
                # A price refusal already says which block it is.
                if err.get('kind') == 'price':
                    click.echo(f"    error: {err['error']}", err=True)
                    continue
                props = err.get('transaction') or {}
                label = (props.get('tx_desc') or props.get('date')
                         or '<transaction>')
                click.echo(f"    error: {label}: {err['error']}", err=True)

            # Business-objects summary (Q-009): only emit when business
            # objects were actually processed; otherwise this section is
            # noise on transaction-only imports.
            #
            # `seen`, not `changed` — the section's whole content is what the
            # book did about them, `unchanged` included, so a run that changed
            # none of them still has something to report. The two were one
            # counter, and `has_changes` reading it meant an unchanged ledger
            # rewrote the book on every run.
            if include_business_objects and biz_objects_seen > 0:
                click.echo("")
                click.echo("Business Objects:")
                labels = [
                    ('company',  'Company'),
                    ('customer', 'Customers'),
                    ('vendor',   'Vendors'),
                    ('employee', 'Employees'),
                    ('taxtable', 'Tax tables'),
                    ('invoice',  'Invoices'),
                    ('bill',     'Bills'),
                    ('expense_voucher', 'Expense vouchers'),
                ]
                for kind, label in labels:
                    counts = biz_result.counts[kind]
                    if biz_result.total(kind) == 0:
                        continue
                    parts = [
                        f"{counts['created']} created",
                        f"{counts['updated']} updated",
                        f"{counts['unchanged']} unchanged",
                        f"{counts['skipped']} skipped",
                    ]
                    click.echo(f"  {(label + ':'):<12} {', '.join(parts)}")
                # Q-060: a remittance transaction is linked, not created.
                remitted = biz_result.counts['remittance']
                if biz_result.total('remittance'):
                    click.echo(f"  Remittance transactions: "
                               f"{remitted['updated']} linked, "
                               f"{remitted['unchanged']} unchanged")

            if result.errors:
                click.echo("")
                click.echo("Errors:")
                for error in result.errors:
                    click.echo(f"  - {error['error']}")

            # Save if not dry run and something was imported.
            # Business objects must be counted here: they are written to
            # GnuCash memory before import_from_file() runs, so they are never
            # reflected in result.imported_count / accounts_created. Without
            # them, importing into an existing file that already has all
            # accounts produces has_changes=False → repo.save() is skipped →
            # customers/invoices/bills are silently lost on session.end().
            #
            # What the book *did* about them, not how many the file stated.
            # Counting directives, a ledger of one customer and one invoice
            # re-imported unchanged reported every object `unchanged` and then
            # saved the book anyway — every run, with a fresh timestamped
            # backup each time, and two runs in one second meet
            # `ERR_FILEIO_BACKUP_ERROR`. That is the same defect the commodity
            # and account counters were split apart to fix, on the third
            # counter.
            biz_objects_changed = sum(
                counts.get('created', 0) + counts.get('updated', 0)
                for counts in (biz_result.counts.values() if biz_result else ()))
            # Commodities count too: a file that declares one and nothing else
            # changes the book, and leaving it out meant `import --new
            # book.gnucash <commodities>.txt` reported "Nothing to import" and
            # wrote a book without them. That is the file a reader ends up
            # with after being told to declare their unit as a fund rather
            # than a currency.
            has_changes = (
                result.imported_count > 0
                or result.updated_count > 0
                or result.commodities_created > 0
                or result.commodities_updated_on_disk > 0
                or result.accounts_created > 0
                or result.prices_created > 0
                or result.prices_updated > 0
                or biz_objects_changed > 0
            )
            # `--atomic` commits the file or rolls it back, the way a database
            # handles a transaction. Ordinarily an import keeps what worked
            # and reports what did not, which is what a bank feed wants: a
            # statement of two hundred lines should not be thrown away over
            # one account nobody has opened yet. Repairing a book is the
            # opposite. Its blocks are parts of one correction, and half of it
            # applied leaves a book in a state nobody chose — worse than the
            # state it started in, because the reader now has to work out
            # which half landed.
            #
            # The rollback costs nothing, because nothing has been written:
            # the session is simply not saved, so the file on disk is the one
            # that went in. Every refusal in the import already works this way.
            if atomic and result.errors:
                click.echo("")
                click.echo(
                    f"✗ Rolled back: --atomic commits this file or none of "
                    f"it, and {len(result.errors)} block(s) failed. The book "
                    f"is untouched.", err=True)
                has_changes = False
                rolled_back = True
            elif atomic and has_changes:      # noqa: SIM102
                # The per-block check was deferred for this run, so the same
                # question is asked here instead, of the finished book, before
                # a byte of it is saved — a constraint deferred to commit
                # time.
                #
                # Only what this file adds to what was already wrong. A book
                # being repaired is often wrong somewhere else as well, and
                # refusing over a fault the file neither caused nor claimed to
                # fix would leave that book unable to accept any import.
                already = {identity for identity, _ in wrong_before}
                unsound = [sentence
                           for identity, sentence
                           in _what_the_book_gets_wrong(repo.book)
                           if identity not in already]
                if unsound:
                    click.echo("")
                    click.echo(
                        f"✗ Rolled back: --atomic applied this file and then "
                        f"read the book it left, and {len(unsound)} thing(s) "
                        f"about it do not hold. The book is untouched.",
                        err=True)
                    for problem in unsound:
                        click.echo(f"  - {problem}", err=True)
                    has_changes = False
                    rolled_back = True

            # A dry run says what the real run would leave orphaned, whatever
            # else the file did. A file of nine good blocks and one bad one
            # imports the nine, and the records those nine rebuild are
            # unposted in memory here exactly as the real run would unpost
            # them — so a partial dry run has orphans to report, and it is the
            # commonest shape rather than an exotic one. Gated on the errors
            # it said nothing, and the real run that followed printed the
            # warning the preview had been consulted to find.
            #
            # `rolled_back` is the one exception: an `--atomic` run refused by
            # the finished book applies nothing at all.
            if dry_run and not rolled_back:
                _say_what_was_orphaned(repo.book, orphan_warnings)

            # A book keeping a balance in each selected currency has every
            # split's amounts and every account's balances worked out from
            # its first transaction, on the finished book and before a byte
            # of it is saved (Q-057). A transaction whose amounts cannot be
            # worked out stops the save, as a refused block under `--atomic`
            # does.
            if not rolled_back:
                from services.currency_balances import derive_before_a_save
                try:
                    if derive_before_a_save(repo.book):
                        has_changes = True
                except ValueError as not_worked_out:
                    click.echo("")
                    click.echo(f"✗ {not_worked_out}", err=True)
                    has_changes = False
                    rolled_back = True

            if not dry_run and has_changes:
                click.echo("")
                click.echo("Saving changes...")
                repo.save()
                saved = True
                click.echo("✓ Changes saved")

                # The payments the file took off the invoices and bills it
                # states unpaid by them, said now that they are off (Q-053).
                from services.gnucash_importer import payments_the_run_took_off
                for taken in payments_the_run_took_off():
                    click.echo(f'  {taken}', err=True)

                # What the unposts left, as the saved book holds it. A payment
                # the run put back is no orphan, and a run that saves nothing
                # orphans nothing, so the warnings wait for this.
                _say_what_was_orphaned(repo.book, orphan_warnings)

                # Write newly created transactions (transaction blocks only, with GUIDs)
                if output_new and result.new_transactions:
                    exporter = ExportTransactionsUseCase(repo)
                    plaintext = exporter.format_transaction_list(result.new_transactions)
                    if output_new == '-':
                        # Write raw plaintext to stdout — no header so output
                        # remains parseable when piped or redirected
                        click.echo(plaintext, nl=False)
                    else:
                        try:
                            with open(output_new, 'w', encoding='utf-8') as f:
                                f.write(plaintext)
                            click.echo(f"✓ New transactions written to {output_new}")
                        except OSError as exc:
                            raise click.ClickException(f"Could not write --output-new file: {exc}") from exc

            elif dry_run and not (result.error_count or rolled_back):
                # `rolled_back` for the reason it is read below: an `--atomic`
                # run refused by the finished book has no per-block error to
                # its name, so a tick here printed directly under `✗ Rolled
                # back:`.
                click.echo("")
                click.echo("✓ Dry run complete (no changes made)")
            elif dry_run:
                # A dry run reports what would happen, and what would happen
                # here is a refusal. Ticked regardless, it printed its errors,
                # signed off clean, and exited 1 — the same contradiction the
                # branch below was written against, one arm over.
                #
                # And what would happen is rarely all-or-nothing: a file of
                # nine good transactions and one bad one imports the nine and
                # refuses the one. Said as "nothing would be imported", that
                # read four lines under `Transactions: 9` — and it is the
                # sentence a reader consults *before* committing to the real
                # run, which saves those nine. "Nothing to import" and
                # "nothing could be imported" are different answers here too.
                click.echo("")
                if has_changes:
                    click.echo(
                        f"✗ Dry run complete — {result.error_count} "
                        f"object(s) would be refused; the rest would import",
                        err=True)
                else:
                    click.echo(
                        "✗ Dry run complete — nothing would be imported",
                        err=True)
            elif result.error_count or rolled_back:
                # "Nothing to import" and "nothing could be imported" are
                # different answers, and the tick belongs to the first. Said
                # with a tick, a run whose every object was refused printed
                # its errors and then signed off as though the file had
                # simply held nothing new.
                #
                # A rollback is the second answer too, and reaches here with
                # no per-block error to its name: `--atomic` read the finished
                # book, found what the file left, and threw the run away. Left
                # to `result.error_count` alone, every block having applied
                # meant a green tick printed under `✗ Rolled back:`.
                click.echo("")
                click.echo("✗ Nothing was imported", err=True)
            else:
                click.echo("")
                click.echo("✓ Nothing to import")

            # A run that reported errors exits non-zero, whichever path
            # produced them. `Errors: N` printed and the command returned 0,
            # so `import … && next-step` went on over a book that had
            # loaded nothing — while the same file with
            # `--include-business-objects` stopped, because that path raises
            # on the failures this one collects. One file, two answers, and a
            # script is the caller that cannot see the difference.
            #
            # After the save, not instead of it: what did import is imported,
            # and the exit code is how the run says the rest did not.
            # Noted rather than raised here: the `finally` below closes the
            # session, and a `--new` book that never got anything is swept
            # after that — the same order every other cleanup path uses.
            # Unlinking the data file with the session still open leaves the
            # engine holding a path that is gone, which is the state the
            # sweep exists to avoid rather than create.
            # An `--atomic` run can roll back with no per-block error at all:
            # every block applied, and what it left does not hold. That is a
            # failure like any other and the exit code has to say so, or a
            # script sees 0 for a file that changed nothing.
            failed = result.error_count > 0 or rolled_back

        finally:
            # What this file stated about its payments belongs to this run. A
            # command reading a book later in the same process, as the suite
            # does, read the file's `payment:` blocks as applying splits and
            # counted a part payment already in its lot a second time.
            from services.gnucash_importer import note_what_the_file_states
            note_what_the_file_states([])
            repo.close()

        if failed:
            if create_new and not saved and os.path.exists(gnucash_file):
                os.remove(gnucash_file)
            raise SystemExit(1)

    except Exception as e:
        # A book `--new` made and never finished writing is swept up, so a
        # failed run does not leave an empty file where the next attempt
        # cannot write. Only while nothing has been saved, though: the
        # `--output-new` listing is written after `repo.save()` has already
        # reported `✓ Changes saved`, and an unwritable path for that side
        # file used to delete the book the run had just imported into.
        if create_new and not saved and os.path.exists(gnucash_file):
            os.remove(gnucash_file)
        raise click.ClickException(str(e)) from e
