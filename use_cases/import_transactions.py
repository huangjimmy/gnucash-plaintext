"""
Use case for importing plaintext transactions to GnuCash.

Orchestrates services and repository to parse and import transactions.
Supports full GnuCash plaintext format with commodity declarations, account declarations,
and transactions.
"""

import logging
from datetime import datetime, timedelta
from typing import Dict, List

from infrastructure.gnucash.kvp import (
    KNOWN_ACCOUNT_METADATA_KEYS,
    KNOWN_BILL_METADATA_KEYS,
    KNOWN_CUSTOMER_METADATA_KEYS,
    KNOWN_EMPLOYEE_METADATA_KEYS,
    KNOWN_EXPENSE_VOUCHER_METADATA_KEYS,
    KNOWN_INVOICE_METADATA_KEYS,
    KNOWN_SPLIT_METADATA_KEYS,
    KNOWN_TX_METADATA_KEYS,
    KNOWN_VENDOR_METADATA_KEYS,
    removes_the_key,
)
from repositories.gnucash_repository import GnuCashRepository
from services.book_currency import BASE_CURRENCY_KEY
from services.conflict_resolver import ConflictResolver, ResolutionStrategy
from services.foreign_currency import (
    THE_TOOL_S_OWN_KEYS,
    begin_import_run,
    measure_in,
    running_atomic,
    the_tool_s_own_keys_as_they_hold,
)
from services.gnucash_importer import (
    COMPANY_FIELD_TO_SLOT,
    GnuCashImporter,
    _echo_note,
    begin_lot_attachments,
    forget_a_transaction_the_run_refused,
    note_a_transaction_the_run_refused,
    note_what_the_file_states,
    the_guid_a_block_names,
)
from services.plaintext_addresses import is_address_key
from services.plaintext_parser import DirectiveType, PlaintextParser
from services.positions_in_the_file import (
    number_the_transactions,
    record_the_guids_it_states,
    resolve_for_an_edit,
    the_custom_keys_stated_as_bare_words,
    the_fields_that_cannot_be_removed,
    the_variables_where_none_is_read,
    what_is_wrong_with_the_positions,
)
from services.prices import apply_price_blocks
from services.transaction_matcher import TransactionMatcher
from use_cases.export_transactions import ExportTransactionsUseCase, UnwritableFigureError

# Each block that keeps custom keys, and which of its keys are fields instead:
# `$None$` removes a custom key, and sets a field to none, with a warning.
_IS_A_FIELD = {
    DirectiveType.TRANSACTION: KNOWN_TX_METADATA_KEYS.__contains__,
    DirectiveType.SPLIT: KNOWN_SPLIT_METADATA_KEYS.__contains__,
    DirectiveType.OPEN_ACCOUNT: KNOWN_ACCOUNT_METADATA_KEYS.__contains__,
    DirectiveType.CUSTOMER: KNOWN_CUSTOMER_METADATA_KEYS.__contains__,
    DirectiveType.VENDOR: KNOWN_VENDOR_METADATA_KEYS.__contains__,
    DirectiveType.INVOICE: KNOWN_INVOICE_METADATA_KEYS.__contains__,
    # A bill's, or an expense voucher's: both parse as `BILL` (Q-060).
    DirectiveType.BILL: (KNOWN_BILL_METADATA_KEYS
                         | KNOWN_EXPENSE_VOUCHER_METADATA_KEYS).__contains__,
    DirectiveType.EMPLOYEE: KNOWN_EMPLOYEE_METADATA_KEYS.__contains__,
    DirectiveType.COMPANY: lambda key: key in COMPANY_FIELD_TO_SLOT or is_address_key(key),
}

# A split's memo and a transaction's notes, which `#None` cannot set to null:
# GnuCash's setters ignore one (`SetMemo(None)`, `SetNotes(None)` change
# nothing), so `#None` and `$None$` on them are read as `""`, with a warning.
# Every other field is set as stated and read back (`_set_a_field`).
_KEPT_AS_TEXT = {
    DirectiveType.TRANSACTION: ('notes',),
    DirectiveType.SPLIT: ('memo',),
}

# gnucash-plaintext's own keys, which are kept as custom KVP and read by
# `the_tool_s_own_keys_as_they_hold` rather than as a user's, and the
# payment's owner and type, which the export writes without quotes, as
# `owner: customer:C001` and `txn_type: P`.
_THE_TOOL_S_OWN_KEYS = frozenset(THE_TOOL_S_OWN_KEYS) | {'owner', 'txn_type', 'lot_owner'}


def _the_book_would_write(exporter, transaction, directive) -> bool:
    """Whether the transaction is up to date: the block has no new changes, and importing it would write nothing.

    Up to date means every value the update writes from the block is the
    value the book already holds: the transaction's date, number, description,
    notes, document link, currency and KVPs; the same splits by guid, none
    added and none removed; each split's account, amount, value, memo,
    action and KVPs, the cost basis it draws on and a stated balance among
    them.

    Decided against the book's own export, which is the statement of what
    the book holds: exported and imported again, a book is the book it was,
    and the suite holds that round trip throughout. So a block reading line
    for line as the export writes this transaction, blank lines and comments
    aside, is up to date. Anything else is edited, even where it comes out the
    same: a figure written another way, keys in another order, `$residual$`,
    a position instead of a guid, a `balance:` line. That errs toward editing,
    which is what every block met before.
    """
    try:
        written = exporter.format_transaction_list([transaction])
    except UnwritableFigureError:
        return False
    return ([line for line in written.splitlines() if line.strip()]
            == [line for line in directive.text if line.strip()])


class ImportResult:
    """Result of import operation"""

    def __init__(self):
        self.imported_count = 0
        self.updated_count = 0
        # Transactions `--strategy update` found up to date: the file states
        # them as the book already holds them, no new changes, so they were
        # not edited.
        self.up_to_date_count = 0
        # The transactions `--strategy update` reported under that figure.
        # A `payment:` block correcting one of their memos adds to the same
        # figure, and one transaction changed is one transaction changed.
        self.updated_transaction_guids: set = set()
        # And the ones this run created, which are counted as transactions
        # imported: a memo written onto one of them by a `payment:` block
        # is part of creating it, not a later change to it. `import --new`
        # reported `Transactions: 1` beside `Updated: 1` for a book where
        # one transaction was made and none was touched afterwards.
        self.new_transaction_guids: set = set()
        # Counted, and not only for the summary: what the run changed is what
        # decides whether the book is saved, and a file that declares a
        # commodity and nothing else changed the book without any of the other
        # counters moving. `import --new book.gnucash <commodities>.txt`
        # reported "Nothing to import" and wrote a book without them —
        # measured, and the route the "declare it as a stock or fund instead"
        # refusal sends a reader down.
        # The file could not be read at all, as opposed to some object in it
        # failing. Nothing was attempted, so the caller refuses rather than
        # reporting a summary of a run that never happened.
        self.parse_failed = False
        self.commodities_created = 0
        # A commodity already in the book whose declared fraction differs.
        # Kept apart from a creation because it is not one — and it happens
        # on every run of a book moved between two supported GnuCash versions
        # that disagree about an ISO fraction, so counting it as a creation
        # reported a book gaining a commodity it already had, forever.
        self.commodities_updated = 0
        # Of those, the ones a save can keep. An ISO currency's fraction is
        # not written to the file, so restating it changes the session and
        # nothing else — reported, but not a reason to write the book.
        self.commodities_updated_on_disk = 0
        self.accounts_created = 0
        # Price blocks (Q-041): how many the file held, and what the book did
        # with each. `seen` decides whether the summary has a line for them.
        self.prices_seen = 0
        self.prices_created = 0
        self.prices_updated = 0
        self.prices_unchanged = 0
        self.prices_refused = 0
        self.skipped_count = 0
        self.error_count = 0
        self.duplicates = []
        self.conflicts = []
        self.errors = []
        self.new_transactions = []  # Transaction objects created during this import
        # GUID-match skips (default strategy) whose incoming content actually
        # DIFFERS from the existing transaction — i.e. the user edited the tx
        # but the edit was skipped as a "duplicate". Drives a hint at
        # --strategy update. A plain re-import of unchanged txs does not count.
        self.guid_changed_skips = 0
        # The transaction blocks refused, each with its entry in `errors` and
        # a way to apply it again. `--atomic` applies them again once the
        # rest of the file is in the book (Q-053).
        self.refused_blocks = []

    def get_summary(self) -> str:
        """Get summary string"""
        lines = []
        lines.append(f"Imported: {self.imported_count}")
        lines.append(f"Updated: {self.updated_count}")
        lines.append(f"Commodities created: {self.commodities_created}")
        lines.append(f"Commodities updated: {self.commodities_updated}")
        lines.append(f"Accounts created: {self.accounts_created}")
        lines.append(f"Skipped: {self.skipped_count} (duplicates)")
        lines.append(f"Conflicts: {len(self.conflicts)}")
        lines.append(f"Errors: {self.error_count}")
        return "\n".join(lines)


def _guid_match_content_differs(child, existing_tx) -> bool:
    """True when an incoming transaction directive's content differs from the
    existing transaction it matched by GUID — i.e. the user edited it.

    Compares each split's (account path, exact amount) as a sorted multiset.
    Amounts are compared exactly via `Fraction(num, denom)`, never float, so an
    unchanged re-import never reports a difference and an edited amount always
    does. Used only to decide whether to hint at `--strategy update`; it never
    changes import behaviour.

    A split stated as `$residual$` has no figure of its own: it takes whatever
    balances the others. So it matches any split on its account, after the
    splits that do state one have found theirs. Compared as the text, the same
    ledger imported twice was reported as an edit."""
    import re
    from decimal import Decimal
    from fractions import Fraction

    from infrastructure.gnucash.utils import get_account_full_name

    def _incoming():
        # Every child is a split: the parser refuses anything else under a
        # transaction.
        out = []
        for s in child.children:
            raw = str(s.props.get('amount', '0')).replace('+', '').strip()
            val = (str(Fraction(Decimal(raw)))
                   if re.fullmatch(r'-?\d+(?:\.\d+)?', raw) else None)
            out.append((s.props['account'], val))
        return out

    def _existing():
        out = []
        # Every split has an account: a book holding one without is dropped by
        # GnuCash 5.x while loading and segfaults 4.x (CLAUDE.md §12), so a
        # null check here could only ever be skipped.
        for sp in existing_tx.GetSplitList():
            a = sp.GetAccount()
            amt = sp.GetAmount()
            out.append((get_account_full_name(a),
                        str(Fraction(amt.num(), amt.denom()))))
        return out

    incoming, remaining = _incoming(), _existing()
    if len(incoming) != len(remaining):
        return True
    for account, value in sorted(incoming, key=lambda pair: pair[1] is None):
        found = next((pair for pair in remaining
                      if pair[0] == account and value in (None, pair[1])), None)
        if found is None:
            return True
        remaining.remove(found)
    return False


def _a_guid_says_it_is_new(child) -> bool:
    """Whether the block's own guid says it is a transaction the book does not have yet.

    A transaction guid in the file decides whether a transaction is new,
    however like a transaction in the book it is otherwise. The duplicate
    check compares no amounts, so the transaction that has a 1.00 USD fee was
    skipped as a copy of a 10.00 USD deposit on the same day and the same two
    accounts, with `Errors: 0`, though its guid was one no transaction in the
    book had. The duplicate check is for a block without a guid (README, "How
    conflicts are detected").

    Asked only after the book is found to have no transaction with the
    block's guid, so a block with a guid is new. `guid: ""` states no guid,
    as it does everywhere else in the format, so that block is matched by
    signature like a block with no `guid:` line.
    """
    return the_guid_a_block_names(child.metadata) is not None


class ImportTransactionsUseCase:
    """Use case for importing transactions from plaintext"""

    def __init__(self, repository: GnuCashRepository):
        """
        Initialize use case.

        Args:
            repository: GnuCash repository instance
        """
        self.repository = repository
        self.matcher = TransactionMatcher()
        self.resolver = ConflictResolver()

    def execute(
        self,
        plaintext_transactions: List[Dict],
        resolution_strategy: ResolutionStrategy = ResolutionStrategy.SKIP,
    ) -> ImportResult:
        """
        Import transactions from plaintext format.

        Args:
            plaintext_transactions: List of transaction dicts
            resolution_strategy: How to handle conflicts

        Returns:
            ImportResult with summary
        """
        result = ImportResult()

        # Get existing transactions
        existing_transactions = self.repository.get_all_transactions()

        # Convert plaintext to GnuCash transactions (not yet committed)
        incoming_transactions = []
        for pt_tx in plaintext_transactions:
            try:
                tx = self._create_transaction_from_plaintext(pt_tx)
                incoming_transactions.append(tx)
            except Exception as e:
                result.errors.append({
                    'transaction': pt_tx,
                    'error': str(e)
                })
                result.error_count += 1

        # Find duplicates and conflicts
        new, duplicates, conflicts = self.matcher.find_duplicates(
            existing_transactions,
            incoming_transactions
        )

        # Store for result
        result.duplicates = duplicates
        result.skipped_count = len(duplicates)

        # No validation step. A transaction reaches here only once it has been
        # built, which it is not without a split or a currency GnuCash knows,
        # and GnuCash balanced it as its edit was committed — so the ledger
        # validator could find only warnings in it, never a reason to stop.

        # Resolve conflicts
        if conflicts:
            # Each conflict beside the first existing transaction with its
            # signature. There always is one: a conflict is an incoming
            # transaction whose signature an existing one already has.
            first_with_signature = {}
            for existing_tx in existing_transactions:
                first_with_signature.setdefault(
                    self.matcher.get_signature(existing_tx), existing_tx)
            conflict_pairs = [
                (first_with_signature[self.matcher.get_signature(conflict_tx)], conflict_tx)
                for conflict_tx in conflicts]

            to_import_from_conflicts, unresolved = self.resolver.resolve(
                conflict_pairs,
                resolution_strategy
            )
            new.extend(to_import_from_conflicts)
            # unresolved is a list of ConflictInfo objects
            result.conflicts = unresolved

        # Counted, not committed: each was built against the book by
        # `_create_transaction_from_plaintext`, which is where a failure
        # happens and where it is already caught and counted. Nothing is left
        # to do here that can fail, so there is no failure to report — the
        # `try` that wrapped this counted an exception the body cannot raise.
        result.imported_count += len(new)

        return result

    def _create_transaction_from_plaintext(self, plaintext_tx: Dict):
        """
        Create GnuCash transaction from plaintext format.

        Args:
            plaintext_tx: Transaction dictionary

        Returns:
            GnuCash Transaction object (created but not yet committed)
        """
        from datetime import datetime

        from gnucash import Split

        from infrastructure.gnucash.utils import transaction_under_construction

        # Parse date
        date_str = plaintext_tx['date']
        date = datetime.strptime(date_str, "%Y-%m-%d")
        date_tuple = (date.day, date.month, date.year)

        # Get currency
        currency_code = plaintext_tx.get('currency', 'USD')
        currency = self.repository.get_commodity('CURRENCY', currency_code)

        # Both refused before the transaction exists. With no splits, GnuCash
        # destroys the transaction as its edit is committed, and reading it
        # afterwards ended the process with a segfault in `get_signature`.
        # With a currency it does not know, the first split failed with
        # "'NoneType' object has no attribute 'get_fraction'"
        # (`tests/research/what_execute_does_with_no_splits_or_an_unknown_currency_probe.py`).
        if not plaintext_tx['splits']:
            raise ValueError('a transaction needs at least one split')
        if currency is None:
            raise ValueError(f'{currency_code} is not a currency GnuCash knows')

        # Everything from the moment the transaction exists is inside the
        # guard — the description is subscripted, not `.get`, so a dict
        # without one raises before a single split is attached and would
        # otherwise leave an allocated transaction with an open edit.
        with transaction_under_construction(self.repository.book) as tx:
            tx.SetCurrency(currency)
            tx.SetDate(*date_tuple)
            tx.SetDescription(plaintext_tx['description'])

            for split_data in plaintext_tx['splits']:
                account_path = split_data['account']
                account = self.repository.get_account(account_path)

                if account is None:
                    raise ValueError(f"Account not found: {account_path}")

                # Convert amount to GncNumeric. A number reaches the currency's
                # smallest unit through GnuCash's own rounding: multiplying a
                # float by 100 and truncating turns 0.07 into 6.999... and books
                # 0.06, and truncation loses the half-cent rounding would keep.
                amount = split_data['amount']
                if isinstance(amount, str):
                    from infrastructure.gnucash.utils import string_to_gnc_numeric
                    gnc_amount = string_to_gnc_numeric(amount, currency)
                else:
                    from fractions import Fraction

                    from infrastructure.gnucash.utils import to_money
                    gnc_amount = to_money(Fraction(str(amount)),
                                          currency.get_fraction())

                split = Split(self.repository.book)
                split.SetParent(tx)
                split.SetAccount(account)
                split.SetValue(gnc_amount)

        return tx

    def import_from_file(
        self,
        input_path: str,
        resolution_strategy: ResolutionStrategy = ResolutionStrategy.SKIP,
        on_accounts_ready=None,
        atomic: bool = False,
        applies_payments: bool = False,
    ) -> ImportResult:
        """
        Import from full GnuCash plaintext format file.

        This properly handles the complete format with:
        - Commodity declarations (commodity CAD, etc.)
        - Account declarations (open Assets:Bank:Checking, etc.)
        - Transactions with full metadata

        Commodities and accounts are created first, then transactions are imported
        with duplicate detection and conflict resolution.

        `on_accounts_ready(parser, result)` is called once, after the accounts
        exist and before any transaction is read. It is where owners and tax
        tables go: a standalone transaction may name either, so they have to be
        in the book before the transaction pass, and they need the accounts
        that come before them.

        A hook rather than a second pass by the caller. `--include-business-
        objects` used to parse the file itself and create the commodities and
        the accounts over again, so every declaration in the file was performed
        twice and the two copies had to be made to agree afterwards: the
        counts (the second pass finds everything already there and reports
        creating nothing), what `has_changes` reads from them, which failures
        were reported and by which pass, and what a commodity's fraction was
        before the file restated it. Each of those was a defect found
        separately, and the last of them — a currency widened past the amount
        rule — was a book that imported cleanly and could never be exported.
        One parse, one pass, one answer.

        Args:
            input_path: Path to plaintext file in GnuCash format
            resolution_strategy: How to handle conflicts
            on_accounts_ready: Called with (parser, result) once the accounts
                exist, before transactions are read
            applies_payments: Whether the caller applies the file's invoice
                and bill blocks after the transactions. Only then does a
                `payment:` block's `txn_split_guid:` say the split will
                settle that record.

        Returns:
            ImportResult with summary
        """
        result = ImportResult()

        # Q-035: a cost basis whose cost basis balance this file states is
        # stating it net of the file's own sales; forget what the last file
        # stated before reading this one.
        begin_import_run(atomic)
        # And which lots the last file attached splits to, which is what tells
        # this one when a lot's own split list can be trusted.
        begin_lot_attachments()

        # Parse the plaintext file using the new parser
        parser = PlaintextParser()
        parser.parse_file(input_path)

        # What only the whole file can say about a payment: the memo its
        # transaction section states for each split, and how many invoices
        # settle from each transaction. Read here because the book cannot
        # answer either while the run is still building it.
        note_what_the_file_states(parser.root_directive.children, applies_payments)

        # Every transaction block numbered by its position in the file, and every
        # position a split states checked before any of the file is applied: one
        # pointing below, past the end, or at itself can never be resolved, and
        # applying the file up to it would leave half of it in the book (Q-050).
        transactions = number_the_transactions(parser.root_directive.children)
        if not parser.errors:
            parser.errors.extend(the_variables_where_none_is_read(parser.root_directive))
            parser.errors.extend(what_is_wrong_with_the_positions(transactions))
            parser.errors.extend(the_tool_s_own_keys_as_they_hold(parser.root_directive))
            parser.errors.extend(the_custom_keys_stated_as_bare_words(
                parser.root_directive, _IS_A_FIELD, _THE_TOOL_S_OWN_KEYS))
            for warning in the_fields_that_cannot_be_removed(parser.root_directive,
                                                             _IS_A_FIELD, _KEPT_AS_TEXT):
                _echo_note(f'⚠ {warning}')

        if parser.errors:
            # Normalise parser (syntax) errors into the same {'error': ...} shape
            # the transaction/account failure paths use, so result.errors is
            # always a list of dicts and every consumer can treat it uniformly.
            result.errors.extend({'error': msg} for msg in parser.errors)
            result.error_count = len(parser.errors)
            # And said apart from the rest, because it is a different kind of
            # failure: the file could not be read at all, so nothing in it was
            # attempted. The caller exits non-zero on this — `import --new
            # book.gnucash broken.txt && next-step` proceeded on an empty book
            # otherwise, while the same command with
            # `--include-business-objects` failed and removed the file. One
            # file, two answers, and a script is the caller that cannot see
            # the difference.
            result.parse_failed = True
            return result

        # Process directives in order: commodities -> accounts -> transactions
        book = self.repository.book
        importer = GnuCashImporter()

        # A run is measured in one base currency (Q-056). The book stated its
        # own when it was opened; a `company` block stating one in this file
        # says it for the run. It is read here, before any part of the file is
        # applied. The block itself is applied on every import, after the
        # accounts and before the transactions, so the book stores what the
        # run was measured in.
        for child in parser.root_directive.children:
            if child.type == DirectiveType.COMPANY and BASE_CURRENCY_KEY in child.metadata:
                stated = child.metadata[BASE_CURRENCY_KEY]
                measure_in(None if removes_the_key(stated) else stated)

        # Step 1: Create all commodities
        for child in parser.root_directive.children:
            if child.type == DirectiveType.CREATE_COMMODITY:
                try:
                    outcome = importer.create_commodity(child, book)
                    if outcome == 'created':
                        result.commodities_created += 1
                    elif outcome in ('updated', 'updated-in-session'):
                        # Both are reported. Only one is a reason to save:
                        # an ISO currency's fraction is not written to the
                        # file, so saving cannot keep it and the next run
                        # finds the same difference. See `create_commodity`.
                        result.commodities_updated += 1
                        if outcome == 'updated':
                            result.commodities_updated_on_disk += 1
                except Exception as e:
                    # Reported like an account's or a transaction's, not logged
                    # and dropped. "Continue — commodity might already exist"
                    # described a case `create_commodity` handles itself: an
                    # existing commodity is looked up and its fraction updated,
                    # no exception raised. What actually reaches here is a
                    # commodity that could not be made, and swallowing it left
                    # the summary saying `Errors: 0` while every account and
                    # transaction in that commodity failed for a reason stated
                    # nowhere — or, worse, landed in a book that would not
                    # reload.
                    # `props['symbol']`, which is where the parser puts a
                    # commodity directive's name. There is no `'commodity'`
                    # key, and the fallback is reached precisely when
                    # `metadata['mnemonic']` is missing — the same case
                    # `create_commodity` raises `KeyError` on — so the message
                    # would have read "Failed to create commodity ?".
                    mnemonic = (child.metadata.get('mnemonic')
                                or child.props.get('symbol', '?'))
                    error_msg = f"Failed to create commodity {mnemonic}: {e}"
                    logging.warning(error_msg)
                    result.errors.append({'error': error_msg})
                    result.error_count += 1

        # Step 2: Create all accounts
        for child in parser.root_directive.children:
            if child.type == DirectiveType.OPEN_ACCOUNT:
                try:
                    if importer.create_account(child, book):
                        result.accounts_created += 1
                except Exception as e:
                    account_name = child.props.get('account', '?')
                    error_msg = f"Failed to create account {account_name}: {e}"
                    logging.warning(error_msg)
                    result.errors.append({'error': error_msg})
                    result.error_count += 1

        # Prices (Q-041), after the commodities they are prices of and before
        # the business objects and transactions an export writes after them.
        # A refused block is reported like any other failure, and the rest of
        # the file still imports.
        prices = apply_price_blocks(parser.root_directive.children, book)
        result.prices_seen = prices.seen
        result.prices_created = prices.created
        result.prices_updated = prices.updated
        result.prices_unchanged = prices.unchanged
        result.prices_refused = prices.refused
        for message in prices.refusals:
            result.errors.append({'error': message, 'kind': 'price'})
            result.error_count += 1

        # Between the accounts and the transactions: owners and tax tables, so
        # a transaction naming one finds it. Invoices and bills are not here —
        # their `txn_guid:` resolves against a bank transaction this pass is
        # about to create — and the caller applies those after this returns.
        if on_accounts_ready is not None:
            on_accounts_ready(parser, result)

        # Step 3: Import transactions with duplicate detection
        existing_transactions = self.repository.get_all_transactions()
        existing_guid_map = {tx.GetGUID().to_string(): tx for tx in existing_transactions}
        # Which transactions the book held before the run, which is what a
        # block is matched against however many passes it takes.
        self._the_book_before = set(existing_guid_map)
        # The order of the transactions in the file is kept in the book. GnuCash
        # orders a day's transactions by the moment each was entered, to the
        # second, and one run creates many in a second: entered at the clock's
        # time, they tied, and GnuCash ordered them by description, so a fee
        # imported after its deposit came first (Q-053). So each transaction
        # this run creates is entered one second after the one before it, and
        # the last it can create at the moment the import started: the first
        # is one second earlier for each transaction block after it in the
        # file. None is entered after the moment the import started, so the
        # transactions of an import started a second or more later come after
        # them. Runs within the same second order by `num`.
        self._first_entered = (datetime.now().replace(microsecond=0)
                               - timedelta(seconds=max(len(transactions) - 1, 0)))
        self._created = 0

        # UPDATE strategy: validate ALL transactions before applying ANY update.
        # This ensures atomicity: either the whole file is valid and all updates
        # are applied, or we fail before touching the book.
        if resolution_strategy == ResolutionStrategy.UPDATE:
            tx_directives = [
                child for child in parser.root_directive.children
                if child.type == DirectiveType.TRANSACTION
            ]
            for child in tx_directives:
                if 'guid' not in child.metadata:
                    date_str = child.props.get('date', '?')
                    desc = child.props.get('description', '?')
                    raise ValueError(
                        f"--strategy update requires a guid: field on every transaction "
                        f"(transaction on {date_str} \"{desc}\" has none)"
                    )
                # As the book spells it: the map is keyed by the canonical
                # form, and a hyphenated, upper-case or unquoted all-digit
                # guid is the same guid written another way.
                guid = the_guid_a_block_names(child.metadata)
                if guid not in existing_guid_map:
                    raise ValueError(f"Transaction GUID {guid!r} not found in book")
                # In file order, so a position is resolved against the
                # transactions above it, each recorded as it is reached. A
                # position at a line without a `guid:` is found here, before
                # any transaction is edited (Q-050).
                try:
                    resolve_for_an_edit(child, existing_guid_map[guid])
                except Exception as e:
                    raise ValueError(
                        f"transaction on {child.props.get('date', '?')} "
                        f"\"{child.props.get('tx_desc') or '(no description)'}\": {e}") from e

            # A block the book's own export would write, line for line, is
            # the transaction as the book holds it: no new changes, so the
            # transaction is up to date, and it is not edited, not committed
            # and not counted as updated.
            # A file exported whole with a few transactions changed is the
            # ordinary way to correct a book, and editing every other block
            # too cost a commit each, which GnuCash pays in proportion to the
            # size of the accounts: an unchanged export of 5,000 transactions
            # took 58 s, and every block was reported updated
            # (`tests/research/how_long_an_edit_read_as_new_takes_on_a_large_book_probe.py`).
            exporter = ExportTransactionsUseCase(self.repository)
            for child in tx_directives:
                self._apply_an_edit(importer, exporter, child,
                                    existing_guid_map[the_guid_a_block_names(child.metadata)],
                                    result)
            return result

        for child in parser.root_directive.children:
            if child.type == DirectiveType.TRANSACTION:
                self._apply_a_block(importer, child, existing_guid_map,
                                    existing_transactions, result)

        return result

    def apply_again_what_was_refused(self, result: 'ImportResult') -> bool:
        """Apply each transaction block the run refused again, against the book the rest of the file left; whether any was applied.

        `--atomic` checks the book the file leaves, not the book half way
        through it (Q-053). A block can be refused only because of where it
        sits in the file: a fee drawing on an invoice's cost basis is refused
        while the invoice's `payment:` block, applied after the transactions,
        has not collected it yet, and a split is refused a new account while
        the invoice's `payment: none`, applied after them too, has not taken it
        out of the invoice's lot. No order of the blocks suits every file: a
        booking wants the transactions first, and the file that undoes it wants
        the payment blocks first.

        So a refused block is applied again once the rest of the file is in
        the book, through the same path and the same checks, and again after
        that for as long as another pass applies something. A block still
        refused when a pass applies nothing is refused against every other
        block of the file applied, which is the book the file describes.
        """
        refused, result.refused_blocks = result.refused_blocks, []
        # The book as the rest of the file left it, read once a pass. The
        # invoice and bill blocks ran in between, and an invoice unposted and
        # posted again destroys its posting transaction and makes it anew
        # under the same guid: a handle read before them can be to freed
        # memory. So an edit looks its transaction up again by its guid, and a
        # new block is matched against the transactions the book held before
        # the run, as the first pass matched it, each looked up as it stands
        # now. Not against what the run itself made: matched against the
        # blocks this file created, a second fee of one day on the same
        # accounts was skipped as a duplicate of the first, since the match
        # compares no amount, and the payments the invoice and bill blocks
        # made are no more the book's to match against.
        transactions = [tx for tx in self.repository.get_all_transactions()
                        if tx.GetGUID().to_string() in self._the_book_before]
        self._the_book_now = ({tx.GetGUID().to_string(): tx for tx in transactions},
                              transactions)
        applied = False
        for block in refused:
            result.errors.remove(block['error'])
            result.error_count -= 1
            forget_a_transaction_the_run_refused(block['directive'])
            applied = block['apply']() or applied
        return applied

    def _refused(self, result, child, error, said, apply) -> None:
        """Report the block as refused, and keep it for `apply_again_what_was_refused`.

        Logged as an error, but under `--atomic` only at debug level: a block
        a later pass applies was refused only where it sat, and the ones still
        refused at the end are in the run's summary as errors either way.
        """
        (logging.debug if running_atomic() else logging.error)(said)
        note_a_transaction_the_run_refused(child, str(error))
        entry = {'transaction': child.props, 'error': str(error)}
        result.errors.append(entry)
        result.error_count += 1
        result.refused_blocks.append({'directive': child, 'error': entry, 'apply': apply})

    def _apply_an_edit(self, importer, exporter, child, existing_tx, result) -> bool:
        """Apply a `--strategy update` block to the transaction its guid matches; whether it was applied or already up to date."""
        try:
            # Inside the block's own error handling: whatever the export
            # meets in the book is that block's error, as anything else
            # reading it is, not the end of the run.
            if _the_book_would_write(exporter, existing_tx, child):
                result.up_to_date_count += 1
                return True
            importer.update_transaction(existing_tx, child, self.repository.book)
            result.updated_count += 1
            # Which transactions this pass has already reported, so a
            # `payment:` block correcting one of their memos is not counted
            # a second time under the same figure.
            result.updated_transaction_guids.add(existing_tx.GetGUID().to_string())
            return True
        except Exception as e:
            guid = the_guid_a_block_names(child.metadata)
            self._refused(result, child, e, f"Failed to update transaction {guid}: {e}",
                          lambda: self._apply_an_edit(
                              importer, exporter, child, self._the_book_now[0].get(guid), result))
            return False

    def _apply_a_block(self, importer, child, existing_guid_map,
                       existing_transactions, result) -> bool:
        """Import a transaction block that is not an edit; whether it was created or matched one the book holds."""
        book = self.repository.book
        try:
            # Check for match by GUID if present (non-UPDATE strategies)
            if 'guid' in child.metadata:
                # As the book spells it, for the reason the update strategy
                # states above.
                guid = the_guid_a_block_names(child.metadata)
                if guid in existing_guid_map:
                    _date = child.props.get('date', '?')
                    _desc = child.props.get('tx_desc') or '(no description)'
                    _splits = ', '.join(
                        f"{s.props.get('account', '?')} {s.props.get('amount', '?')}"
                        for s in child.children
                        if s.props.get('account')
                    )
                    # If the incoming content actually differs from the
                    # existing tx, the user is editing — but the default
                    # strategy skips it. Count that so the CLI can hint at
                    # --strategy update (it is not a true duplicate).
                    changed = _guid_match_content_differs(
                        child, existing_guid_map[guid])
                    if changed:
                        result.guid_changed_skips += 1
                    record_the_guids_it_states(child, [existing_guid_map[guid]])
                    logging.warning(
                        "Skipping %s (GUID match): %s \"%s\" [%s]\n"
                        "  matched existing transaction by GUID: %s",
                        'EDITED transaction' if changed else 'duplicate',
                        _date, _desc, _splits, guid,
                    )
                    result.skipped_count += 1
                    return True

            # Q-020: route through the matcher so the full signature contract
            # (date, accounts, doc_link, tx_num, owner) is honoured. The prior
            # inline scan compared only date and the set of accounts, silently
            # dropping legitimate second same-day transactions distinguished
            # by any of the other three fields.
            date_str = child.props['date']
            split_accounts = [split.props['account'] for split in child.children]
            incoming_doc_link = child.metadata.get('doc_link')
            incoming_tx_num = child.props.get('tx_num')
            incoming_owner = child.metadata.get('owner')
            incoming_sig = self.matcher.get_signature_for_plaintext(
                date_str, split_accounts,
                doc_link=incoming_doc_link,
                tx_num=incoming_tx_num,
                owner=incoming_owner,
            )

            matched_existing = [] if _a_guid_says_it_is_new(child) else [
                tx for tx in existing_transactions
                if self.matcher.get_signature(tx) == incoming_sig
            ]

            if matched_existing:
                _desc = child.props.get('tx_desc') or '(no description)'
                _splits = ', '.join(
                    f"{s.props.get('account', '?')} {s.props.get('amount', '?')}"
                    for s in child.children
                    if s.props.get('account')
                )
                matched_guids = ', '.join(
                    tx.GetGUID().to_string() for tx in matched_existing
                )
                logging.warning(
                    "Skipping duplicate (signature match): %s \"%s\" [%s]\n"
                    "  signature: date=%s accounts=%s doc_link=%r tx_num=%r owner=%r\n"
                    "  matched existing transaction(s): %s",
                    date_str, _desc, _splits,
                    incoming_sig[0],
                    list(incoming_sig[1]),
                    incoming_sig[2],
                    incoming_sig[3],
                    incoming_sig[4],
                    matched_guids,
                )
                result.skipped_count += 1
                record_the_guids_it_states(child, matched_existing)
                return True

            # Entered one second after the transaction this run created before
            # it, so GnuCash keeps the order they were created in. That is the
            # order of the file, except for a block applied again in a later
            # pass, which can draw on currency a block below it brought in, and
            # so must come after that block.
            tx = importer.create_transaction(
                child, book, self._first_entered + timedelta(seconds=self._created))
            self._created += 1
            result.imported_count += 1
            # Counted here, so a `payment:` block writing a memo onto a
            # transaction this run created is not counted again as one it
            # updated. `create_transaction` returns the transaction or raises;
            # it never answers None.
            result.new_transaction_guids.add(tx.GetGUID().to_string())
            result.new_transactions.append(tx)
            return True

        except Exception as e:
            # Its splits, if any were made, went with it, so a position below
            # pointing at one is refused for that rather than resolved to a guid
            # the book does not hold (Q-050).
            child.split_guids = None
            # And a `payment:` block stating it records no payment of its own
            # for money the file says moved here (Q-051).
            self._refused(result, child, e, f"Failed to import transaction: {e}", lambda: self._apply_a_block(
                importer, child, *self._the_book_now, result))
            return False
