"""
Service for importing plaintext directives to GnuCash.

Converts PlaintextDirective objects from the parser into GnuCash objects
(commodities, accounts, transactions) with all metadata preserved.
"""

import ctypes
import logging
import re
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from fractions import Fraction
from typing import Dict, List, Optional, Set

import gnucash.gnucash_core_c as gc
from gnucash import (
    Account,
    Book,
    GncCommodity,
    GncNumeric,
    GncPrice,
    Split,
    Transaction,
)
from gnucash.gnucash_business import (
    Bill,
    Customer,
    Employee,
    Entry,
    Invoice,
    TaxTable,
    TaxTableEntry,
    Vendor,
)
from gnucash.gnucash_core_c import (
    ACCT_TYPE_ASSET,
    ACCT_TYPE_BANK,
    ACCT_TYPE_CASH,
    ACCT_TYPE_CREDIT,
    ACCT_TYPE_EQUITY,
    ACCT_TYPE_EXPENSE,
    ACCT_TYPE_INCOME,
    ACCT_TYPE_LIABILITY,
    ACCT_TYPE_MUTUAL,
    ACCT_TYPE_PAYABLE,
    ACCT_TYPE_RECEIVABLE,
    ACCT_TYPE_STOCK,
    ACCT_TYPE_TRADING,
    gncTaxTableEntrySetAccount,
    xaccAccountGetTypeStr,
    xaccTransSetIsClosingTxn,
)

from infrastructure.gnucash.entry_fields import (
    DEFAULT_DISCOUNT_HOW,
    DEFAULT_DISCOUNT_TYPE,
    DEFAULT_PAYMENT_TYPE,
    DISCOUNT_HOWS,
    DISCOUNT_TYPES,
    PAYMENT_TYPES,
    billable_to,
    set_billable_to,
)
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
    REMOVE_THE_KEY,
    get_book_custom_metadata,
    get_book_string_option,
    get_custom_metadata,
    held_value,
    merge_book_custom_metadata,
    removes_the_key,
    same_value,
    set_book_string_option,
    set_custom_metadata,
)
from infrastructure.gnucash.utils import (
    FALSE_SPELLINGS,
    OWNER_KINDS,
    TRUE_SPELLINGS,
    employee_credit_card_account,
    encode_value_as_string,
    exact_text,
    find_account,
    get_account_full_name,
    money_text,
    numeric_to_fraction,
    qof_instance,
    qof_pointer,
    to_money,
    transaction_under_construction,
    wrap_invoice_or_bill,
)
from services.foreign_currency import (
    APPLIED_FROM_CREDIT_KEY,
    BUSINESS_GENERATED_KEY,
    COST_BASES_KEY,
    COST_BASIS_BALANCE_KEY,
    COST_BASIS_BROUGHT_IN_KEY,
    COST_BASIS_COST_KEY,
    COST_BASIS_KEYS,
    COST_BASIS_SPLIT_KEY,
    CURRENCY_BALANCES_KEY,
    PENDING,
    TOOK_THE_RESIDUAL_KEY,
    SpendStatingNoCostBasisError,
    a_cost_basis_is_kept_for,
    a_disposal_the_finished_book_cannot_value,
    a_part,
    account_side,
    amounts_by_cost_basis,
    apply_cost_basis_picks,
    as_a_bool,
    balance_came_from_file,
    balance_the_run_found,
    base_currency,
    book_keeps_cost_bases,
    brought_in_by,
    came_out_of_credit,
    clear_every_cost_basis,
    cost_bases_changed,
    cost_basis_balance_of,
    cost_basis_facts,
    cost_basis_guid_of,
    cost_of,
    deferring_edits_in_place,
    disposals_drawing_on,
    drawn_by,
    establishes_cost_basis,
    find_split_by_guid,
    forget_custom_key_changes,
    forget_stated_balance,
    forget_whether_books_keep_cost_bases,
    has_cost_basis_balance,
    is_a_currency,
    is_a_spent_credit,
    is_pending,
    is_the_books_own_currency,
    lower_cost_basis_balance,
    make_pending_what_draws_on_the_records_cost_basis,
    malformed_cost_basis_balance_of,
    mark_as_having_taken_the_residual,
    mark_what_arrives_past_zero,
    move_disposals_to_the_new_basis,
    move_the_cost_to_what_it_bought,
    note_stated_balance,
    note_the_balance_the_run_found,
    open_the_cost_bases_its_own_splits_draw_on,
    open_what_an_edit_made_a_basis,
    parse_stated_cost,
    put_back_on_cost_bases,
    record_borrowed_basis,
    record_cost_bases,
    record_what_an_overpayment_brought_in,
    refuse_a_cost_bases_setting_it_cannot_read,
    refuse_a_cost_basis_key_where_none_is_kept,
    refuse_a_difference_no_split_can_state,
    refuse_a_disposal_of_two_kinds_at_once,
    refuse_a_disposal_that_states_no_cost_basis,
    refuse_a_transfer_sharing_a_transaction,
    refuse_turning_cost_bases_on_in_place,
    running_atomic,
    smallest_unit,
    split_commodity,
    split_guid,
    splits_drawing_on,
    states_the_residual_mark,
    takes_an_exchange_difference,
    the_bases_a_transaction_has,
    total_cost_basis_balance_in,
    transaction_currency,
    transactions_drawing_on,
    what_a_disposal_is,
    what_a_new_import_would_open,
    what_is_left_of_the_cost,
    why_it_consumes_a_cost_basis,
    write_cost_basis_balance,
    write_cost_basis_cost,
)
from services.fx_rates import MissingFxRateError
from services.payment_links import (
    accounts_the_posting_books,
    commodity_of,
    holds_money,
    kind_of,
    may_become_the_settlement,
    payment_slots,
    refuse_a_posting_transaction,
    refuse_a_settlement_read_off_the_wrong_split,
    refuse_an_overpayment_this_cannot_carve,
    refuse_several_splits_this_cannot_divide,
    refuse_to_move_a_split_out_of_its_lot,
    refuse_when_the_amount_cannot_be_read,
    relink_a_parked_split,
    require_every_duplicated_split_to_be_applied,
    the_records_own_account,
    the_settlement_a_block_states,
    the_settlement_amount,
    the_split_on,
)
from services.plaintext_addresses import (
    OWNER_ADDRESS_LINES,
    address_key,
    address_line_index,
    address_lines_beyond,
    address_lines_from,
    is_address_key,
    named_address_lines,
    refuse_an_index_on_a_key_that_has_no_list,
)
from services.plaintext_parser import (
    RESIDUAL_AMOUNT,
    DirectiveType,
    PlaintextDirective,
)
from services.positions_in_the_file import (
    replace_the_positions_with_their_guids,
    the_ways_to_write_it,
)

# Q-028: book-level `company` directive — plaintext key ↔ Business option slot.
# These land at `options → Business → <slot>`, the exact slots GnuCash's own
# File → Properties → Business dialog reads and writes (Company Name, Company
# Contact Person, Company Phone/Fax Number, Company Email Address, Company
# Website URL, Company ID) and that `read_book_company_info` reads for the
# seller block. The directive routes each plaintext key to GnuCash's native
# slot so the whole block round-trips — it does not invent storage for fields
# GnuCash already owns. The ONLY custom additions are `Company GST Number` /
# `Company PST Number`: GnuCash has no GST/PST field, so this tool stores them
# as extra string slots in the same Business frame, alongside `Company ID`.
# Address lines map to the single multi-line `Company Address` slot (joined on
# import, split on export).
COMPANY_FIELD_TO_SLOT = {
    'name':    'Company Name',
    'contact': 'Company Contact Person',
    'id':      'Company ID',
    'gst':     'Company GST Number',
    'pst':     'Company PST Number',
    'phone':   'Company Phone Number',
    'fax':     'Company Fax Number',
    'email':   'Company Email Address',
    'url':     'Company Website URL',
    # How the book's dates are to be written, as an `strftime` format.
    #
    # Nested, unlike its neighbours: GnuCash keeps this one at
    # `options/Business/Fancy Date Format/custom`, which is what
    # `gnc:fancy-date-info` reads — `(gnc:book-get-option-value book
    # "Business" '("Fancy Date Format" "custom"))`. The slot name has the
    # extra level because `set_book_string_option` joins section and name with
    # a slash and `qof_book_set_string_option` splits the whole path, so a
    # name with a slash in it addresses a deeper frame. Measured on 5.10: the
    # saved XML holds the same `Fancy Date Format` → `custom` frames GnuCash's
    # own File → Properties → Business writes.
    #
    # Worth having because the fallback is not a property of the book at all.
    # A book with no format of its own is dated by `qof-date-format-get`, the
    # *application's* preference, which lives in GSettings — so the same
    # invoice printed on two machines came out dated two ways, and no ledger
    # could say otherwise.
    'date_format': 'Fancy Date Format/custom',
}

# The address is written one line per key, indexed — `addr[0]` upwards. See
# `services/plaintext_addresses.py` for why the index is in brackets and what
# the two spellings mean.

# Q-029: any `company` key that is not a known Business field (above) or an
# address line is book-level custom metadata — e.g. `fiscal_year_end`,
# `province`, `entity_type`, `ledger_locale`. GnuCash has no slot for these
# (accounting period is an app preference, not stored in the file), so they are
# kept as our own book metadata under COMPANY_CUSTOM_SECTION/COMPANY_CUSTOM_SLOT
# (one JSON blob; see kvp.py). These keys round-trip but are never rendered on
# an invoice/bill — they are private book data (a customer has no business
# seeing the seller's fiscal year).


def _split_value_fraction(split_directive: 'PlaintextDirective') -> Fraction:
    """A split directive's value in the transaction's currency, as an exact
    Fraction.

    `value:` states it outright and `share_price:` states the rate that
    converts the amount. A split that states neither is worth its amount — the
    split is in the transaction's own currency, or the two are at par, which
    happens: CAD and USD have traded 1:1.
    """
    if 'value' in split_directive.metadata:
        return Fraction(str(split_directive.metadata['value']))
    amount = Fraction(str(split_directive.props['amount']))
    if 'share_price' in split_directive.metadata:
        return amount * Fraction(str(split_directive.metadata['share_price']))
    return amount


def _money_str(value: Fraction, commodity) -> str:
    """`value` written the way its own currency is written.

    The decimals come from the commodity's smallest unit — two for CAD, none
    for JPY — so a message about a yen amount reads 103 JPY rather than the
    103.00 that a hardcoded two-decimal denominator would produce.
    """
    return money_text(value, commodity.get_fraction())


def _account_money_str(value: Fraction, account) -> str:
    """`value` written the way the account holding it is written.

    An account may be kept finer than its currency — a receivable at a tenth of
    a cent, which this tool round-trips as `commodity_scu:` — and a message
    about a figure on that account has to say what it holds. Written at the
    currency's two places instead, a residual of 20.005 is asked for as
    `prepayment: 20.01`, the reader writes that, and the same import refuses it
    for not matching 20.005 — quoting the expected figure through the same
    formatter, so the refusal reads "declared `prepayment: 20.01` does not
    match the computed residual 20.01" and names no figure that would work.

    Used for every figure a message invites the reader to copy into a file.
    `_money_str` remains for amounts a *currency* owns rather than an account.
    """
    commodity = account.GetCommodity() if account is not None else None
    unit = (account.GetCommoditySCU() if account is not None else None)
    if not unit:
        unit = commodity.get_fraction() if commodity is not None else 100
    return money_text(value, unit)


def refuse_an_update_leaving_two_splits_taking_the_residual(
        desired_by_account, pairings, root_account) -> None:
    """Refuse an update that would leave a transaction claiming the residual twice.

    The create path's rule, asked of the transaction as this edit will leave
    it rather than of the file alone. A block that states `took_the_residual`
    decides its own split; a block silent about the key leaves whatever that
    split already holds, which is how a second claim arrives with no file
    ever stating two: export a disposal, whose gain split holds the key, add
    `took_the_residual: #True` to the bank charge beside it, and re-import. No
    figure moves, so the cost-basis refusal has nothing to catch, and the slot
    merge writes the second key beside the first.

    Counted, a sale of 1,000.00 USD that cost 1,300.00 CAD, with proceeds of
    1,400.00 CAD of which 5.00 CAD paid a bank charge, states
    `realized_gains_fx` as 105.00 CAD where the sale made 100.00 CAD.

    **The same claims the create path counts, and no others.** A split a
    difference could not land on claims nothing, so a key on a bank or a
    receivable is passed over here as it is there and as the balance sheet passes over
    it. Counting every account instead meant a file the create path accepted
    was refused when it came back from its own export — the one journey a
    format like this has to survive.

    Asked before `BeginEdit`, with every other refusal this path raises: a file
    that refuses has changed nothing only if every refusal comes first. An
    account the book has not got was refused before that, at the top of the
    update, so every name here resolves.
    """
    claimed = []
    for acct_name, blocks in desired_by_account.items():
        chosen, _ = pairings[acct_name]
        for block, split in zip(blocks, chosen):
            if TOOK_THE_RESIDUAL_KEY in block.metadata:
                stated = block.metadata[TOOK_THE_RESIDUAL_KEY]
            elif split is not None:
                stated = get_custom_metadata(split).get(TOOK_THE_RESIDUAL_KEY, '')
            else:
                stated = ''
            if not states_the_residual_mark(stated):
                continue
            if not takes_an_exchange_difference(
                    find_account(root_account, str(acct_name))):
                continue
            claimed.append(acct_name)
    if len(claimed) > 1:
        accounts = ', '.join(repr(str(name)) for name in claimed)
        raise Exception(
            f'{len(claimed)} splits would take the residual — {accounts} — but '
            f'only one split per transaction can, because a transaction has one '
            f'exchange difference. A split already holding took_the_residual '
            f'keeps it unless its block states took_the_residual: $None$ to '
            f'remove it.')


def refuse_two_splits_taking_the_residual(
        directive: PlaintextDirective, root_account) -> None:
    """Refuse a transaction whose file claims the exchange difference twice.

    A transaction has one, and there are two ways to say which split it is:
    write `$residual$` in place of the amount and let the import work the
    figure out, or work it out yourself, write it, and state
    `took_the_residual: #True` on that split. They produce the same book, so
    one of each — or two of either — claims the difference twice.

    Counted twice it is not a near miss. On a sale of 1,000.00 USD that cost
    1,300.00 CAD, with proceeds of 1,400.00 CAD, marking the bank split beside the gain puts
    1,400.00 into `realized_gains_fx` alongside the 100.00, stating the money
    the bank received as a gain.

    Two `$residual$` splits are refused in `_resolve_residual`, which cannot
    resolve them at all. This is the same rule asked of the other spellings,
    which resolve perfectly well and are simply not both true.

    **Only a split a difference could land on claims anything.** `$residual$`
    is a balancing feature and writes on any account whose commodity is the
    transaction's, so a disposal may balance onto its bank with the token and
    state the gain on an income line beside it. Counting the bank as a claim
    refused that file as two, while the mark and the reader both say a residual
    on a bank is no exchange difference — so the count has to ask the same
    question they ask, or a legitimate file is turned away for claiming twice
    what it only claims once, and the only way through is to work the bank's
    figure out and state it.
    """
    claimed = []
    for child in directive.children:
        # Every child of a transaction block is a split — measured, on all
        # eleven builds: a filter for anything else was never once taken. And
        # nothing else could claim the residual anyway, stating neither
        # `$residual$` for its amount nor the key.
        if not (str(child.props.get('amount', '')) == RESIDUAL_AMOUNT
                or states_the_residual_mark(
                    child.metadata.get(TOOK_THE_RESIDUAL_KEY, ''))):
            continue
        # An account the book has not got is refused as the splits are built,
        # with the message that says which one. Nothing is claimed by a split
        # that cannot be placed at all.
        account = find_account(root_account, str(child.props.get('account', '')))
        if account is None or not takes_an_exchange_difference(account):
            continue
        claimed.append(child)
    if len(claimed) > 1:
        accounts = ', '.join(repr(str(child.props.get('account', '')))
                             for child in claimed)
        raise Exception(
            f'{len(claimed)} splits take the residual — {accounts} — but only '
            f'one split per transaction can, because a transaction has one '
            f'exchange difference. A split takes it by writing '
            f'{RESIDUAL_AMOUNT} in place of its amount, or by stating '
            f'took_the_residual: #True beside a figure the file states.')


def _resolve_residual(directive: PlaintextDirective, tx_currency, root_account) -> str:
    """The amount a `$residual$` split takes: whatever the other splits of the
    transaction leave over, in the transaction's currency.

    This is the arithmetic the transaction already determines — an FX gain or
    loss is the difference between what a currency cost and what it realized —
    so requiring the user to compute it themselves would be inviting a misstated
    tax figure. At most one residual per transaction, since two cannot be
    resolved; asking for one where the splits already balance is an error
    rather than a silent zero.
    """
    residual_children = [
        child for child in directive.children
        if child.type == DirectiveType.SPLIT
        and str(child.props.get('amount', '')) == RESIDUAL_AMOUNT
    ]
    if not residual_children:
        return None
    if len(residual_children) > 1:
        raise Exception(
            f'{len(residual_children)} splits ask for {RESIDUAL_AMOUNT} — only '
            f'one split per transaction can take the residual, because two '
            f'cannot be resolved')

    residual_child = residual_children[0]
    account_name = residual_child.props['account']
    account = find_account(root_account, account_name)
    if account is None:
        raise Exception(f'Account {account_name!r} not found for the '
                        f'{RESIDUAL_AMOUNT} split')
    account_commodity = account.GetCommodity()
    if account_commodity.get_mnemonic() != tx_currency.get_mnemonic():
        raise Exception(
            f'{RESIDUAL_AMOUNT} on {account_name!r} is a '
            f'{account_commodity.get_mnemonic()} account but the transaction is '
            f'in {tx_currency.get_mnemonic()} — the residual is a '
            f'{tx_currency.get_mnemonic()} figure, and writing it as an amount '
            f'in another currency would invent a 1:1 rate')

    # Sum the other splits as the book will hold them, not as the file's
    # arithmetic leaves them. A split's value can have more decimals than its
    # currency has — `amount × share_price` is a multiplication, and 45.00 at
    # 1.405 is 63.225 — but GnuCash rounds that product to the currency's
    # smallest unit when it stores the value. Summing the unrounded products
    # instead hands the residual a half cent that exists nowhere in the book,
    # and the residual is then either refused or booked into an imbalance.
    #
    # Rounded first, the residual is a sum and a difference of figures the
    # currency can hold, so it is exact by construction: addition and
    # subtraction cannot introduce a decimal that neither operand had.
    tx_scu = tx_currency.get_fraction()
    others = Fraction(0)
    for child in directive.children:
        if child is residual_child or child.type != DirectiveType.SPLIT:
            continue
        others += numeric_to_fraction(
            to_money(_split_value_fraction(child), tx_scu))
    if others == 0:
        raise Exception(
            f'{RESIDUAL_AMOUNT} on {account_name!r} has nothing to take — the '
            f'other splits already balance')
    residual = -others
    return f'{residual.numerator}/{residual.denominator}'


def string_to_gnc_numeric_quantity(s):
    """A line's quantity or price exactly as the file states it: `3`, `33.3333333` or `100/3`.

    A quantity or a price is a ratio, not money, so it has no smallest unit to
    be rounded to. Read at six decimals, `price: 33.3333333` was stored as
    33333333/1000000 and exported as `33.333333`, a figure the file never
    stated (measured on 5.10).
    """
    from gnucash import GncNumeric

    exact = Fraction(str(s))
    # GnuCash keeps a figure as a 64-bit numerator over a 64-bit denominator,
    # so a figure needing more cannot be held exactly, and is not rounded to
    # one that can. Passed on, the binding refused it with `in method
    # 'gnc_numeric_create', argument 2 of type 'gint64'`.
    if max(abs(exact.numerator), exact.denominator) > 2 ** 63 - 1:
        raise ValueError(
            f'{s} cannot be held exactly: GnuCash keeps a quantity or a price '
            f'as a whole number over a whole number, each at most '
            f'{2 ** 63 - 1}, and this one needs more digits than that')
    return GncNumeric(exact.numerator, exact.denominator)


_FALSY_STRINGS = FALSE_SPELLINGS


@dataclass
class BusinessObjectImportResult:
    """Per-type create/update/unchanged/skip counts from `import_business_objects`.

    Status semantics (Q-010):
      - created:   directive produced a brand-new object
      - updated:   directive matched an existing object AND mutated it
      - unchanged: directive matched an existing object whose persisted state
                   already equals the directive, so no mutation was applied
      - skipped:   directive matched an immutable existing object (posted
                   invoice/bill, in-use tax table); the directive is honoured
                   only as an idempotent no-op refusal

    Customers and vendors are mutable on hit, so they use all four. Tax
    tables, posted invoices, and posted bills are immutable on hit so they
    skip rather than update; unposted invoices/bills follow the mutable
    model.
    """
    counts: Dict[str, Dict[str, int]] = field(default_factory=lambda: {
        'company':  {'created': 0, 'updated': 0, 'unchanged': 0, 'skipped': 0},
        'customer': {'created': 0, 'updated': 0, 'unchanged': 0, 'skipped': 0},
        'vendor':   {'created': 0, 'updated': 0, 'unchanged': 0, 'skipped': 0},
        'taxtable': {'created': 0, 'updated': 0, 'unchanged': 0, 'skipped': 0},
        'invoice':  {'created': 0, 'updated': 0, 'unchanged': 0, 'skipped': 0},
        'bill':     {'created': 0, 'updated': 0, 'unchanged': 0, 'skipped': 0},
        # Q-060: employees, their expense vouchers, and the bank transactions
        # their `remittance:` blocks link.
        'employee': {'created': 0, 'updated': 0, 'unchanged': 0, 'skipped': 0},
        'expense_voucher': {'created': 0, 'updated': 0, 'unchanged': 0, 'skipped': 0},
        # A link changes the transaction, so it is counted as `updated`, which
        # is what tells the run to save the book.
        'remittance': {'updated': 0, 'unchanged': 0},
    })

    def tally(self, kind: str, status: str) -> None:
        # Every status is one of the four keys: each import function returns
        # only those, and an unknown one would raise `KeyError` here anyway.
        self.counts[kind][status] += 1

    def total(self, kind: str) -> int:
        return sum(self.counts[kind].values())


def _find_transaction_by_guid(book, guid: str):
    """Return the Transaction matching guid, or None.

    Accepts 32-char hex or UUID-with-hyphens; normalises via string_to_guid
    so both forms resolve to the same canonical GUID before lookup.
    Returns None when no transaction has that GUID.

    Every caller hands over a guid that parses: one `_normalise_guid` has
    already read, or a payment block's, which
    `_refuse_a_payment_guid_nothing_can_parse` reads before any payment is
    applied.
    """
    from gnucash import Transaction
    from gnucash.gnucash_core_c import GncGUID, string_to_guid, xaccTransLookup
    gnc_guid = GncGUID()
    string_to_guid(guid, gnc_guid)
    raw = xaccTransLookup(gnc_guid, book.instance)
    if raw is None:
        return None
    return Transaction(instance=raw)


def the_guid_a_block_names(metadata, key: str = 'guid') -> Optional[str]:
    """A block's guid as the book spells it, or None where it names none.

    The one way to ask outside this module. A guid is compared against
    what the book holds, and the book holds the canonical 32 lowercase hex
    characters — so a hyphenated one, an upper-case one, and an unquoted
    all-digit one (a number by the time it is read) are all the same guid
    and none of them matches a raw comparison. Measured: `--strategy
    update` refused a transaction the book was holding, saying `Transaction
    GUID 22 not found in book` to someone who wrote thirty-two characters.

    Raises on a guid nothing can parse, as every reader of one here does.
    """
    declared = metadata.get(key)
    if not _states_a_guid(declared):
        return None
    return _normalise_guid(declared)


def _states_a_guid(declared) -> bool:
    """Does a block state a guid at all — as against naming none, or
    naming one empty?

    Not truthiness, which is what every reader used to ask. An unquoted
    all-digit value decodes to a number (`NumberAsWritten`), and a number
    of zero is falsy, so `guid: 0` and `guid: 000` read as blocks naming
    no guid: they fell through to positional pairing, and a block creating
    an object got one GnuCash minted. Quoted, `guid: "0"` is refused —
    the same value answered two ways by its quotes, in a release whose
    rule is that a guid nothing can parse is refused wherever it appears.

    An absent key states nothing, and `guid: ""` clears it, which is what
    an empty value means everywhere in this format. Both are "no guid".
    Everything else is a guid to be read, and `_normalise_guid` says
    whether it is one: 32 zeros is, and `0` is not.
    """
    return declared is not None and declared != ''


def _normalise_guid(guid) -> str:
    """Normalise a user-supplied GUID to GnuCash's canonical 32-char lowercase hex.

    Accepts:
      - quoted hex string ("b2b3…b4")
      - unquoted mixed hex (b2b3…b4) — the parser keeps it as a string
      - unquoted all-digit (22222222222222222222222222222222) — the parser
        makes a number of it, and the number keeps the digits it was
        written with; see `NumberAsWritten`. All-digit hex is as
        unambiguous as mixed hex, and the only thing that ever stood in
        its way was `int` throwing the digits away.
      - UUID-with-hyphens
    Rejects:
      - a number with no digits of its own — one built in code rather
        than read from a file, and a float or a bool however it arrived.
        There is nothing to read as a guid and nothing to quote back.
      - malformed strings ("hello") via `string_to_guid`
    """
    written = getattr(guid, 'source', None)
    if written is not None:
        guid = written

    if isinstance(guid, (int, float, bool)):
        # No remedy is offered, because none can be: every guid this could
        # name would be one nobody wrote. Padding the number back to 32
        # characters guesses that 32 is how many were written — `guid: 22`
        # is two — and rendering it in hex, of a value read as decimal,
        # prints a different guid again: a file holding 2222…22 was told
        # to quote 000001187bdf63db7309fc558e38e38e.
        raise ValueError(
            f"guid must be a quoted string (got {type(guid).__name__} "
            f"{guid!r}), and this one reached here without the characters "
            f"it was written with. Quote the value as it stands in the file")

    from gnucash.gnucash_core_c import GncGUID, string_to_guid
    if not string_to_guid(guid, GncGUID()):
        raise ValueError(f"Invalid GUID format: {guid!r}")
    normalised = guid.replace('-', '').lower()
    # Thirty-two zeros parse, and are not a guid: that is GnuCash's null
    # guid, which the engine uses to mean *no* guid at all. Every writer
    # here already treats it as absent — the export drops a `lot_owner:`
    # guid and a `lot_guid:` that reads that way — so reading it as a real
    # one handed the format a value it could take and could not write back:
    # a lot stamped with it exported without its `lot_guid:` line, and the
    # re-import fell back to the oldest open credit, which is the whole
    # thing that key was added to stop.
    if normalised == '0' * 32:
        raise ValueError(
            f"Invalid GUID format: {guid!r} — that is GnuCash's null guid, "
            f"which means no guid at all. Name the object's own guid, or "
            f"leave the line out to let GnuCash assign one")
    return normalised


def _find_customers_by_id(book, id_: str):
    """Return all Customer records whose user-facing id is `id_`."""
    from gnucash import Query
    from gnucash.gnucash_business import Customer
    q = Query()
    q.search_for('gncCustomer')
    q.set_book(book)
    out = [Customer(instance=r) for r in q.run() if Customer(instance=r).GetID() == id_]
    q.destroy()
    return out


def _find_vendors_by_id(book, id_: str):
    from gnucash import Query
    from gnucash.gnucash_business import Vendor
    q = Query()
    q.search_for('gncVendor')
    q.set_book(book)
    out = [Vendor(instance=r) for r in q.run() if Vendor(instance=r).GetID() == id_]
    q.destroy()
    return out


def _find_employees_by_id(book, id_: str):
    """All employees whose id is `id_` (Q-060)."""
    from gnucash import Query
    from gnucash.gnucash_business import Employee
    q = Query()
    q.search_for('gncEmployee')
    q.set_book(book)
    out = [Employee(instance=r) for r in q.run() if Employee(instance=r).GetID() == id_]
    q.destroy()
    return out


def _find_employee_by_guid(book, guid_norm: str):
    """The employee whose guid is `guid_norm`, or None (Q-060)."""
    from gnucash import Query
    from gnucash.gnucash_business import Employee
    q = Query()
    q.search_for('gncEmployee')
    q.set_book(book)
    found = None
    for r in q.run():
        e = Employee(instance=r)
        if e.GetGUID().to_string() == guid_norm:
            found = e
            break
    q.destroy()
    return found


def _find_customer_by_guid(book, guid_norm: str):
    from gnucash import Query
    from gnucash.gnucash_business import Customer
    q = Query()
    q.search_for('gncCustomer')
    q.set_book(book)
    found = None
    for r in q.run():
        c = Customer(instance=r)
        if c.GetGUID().to_string() == guid_norm:
            found = c
            break
    q.destroy()
    return found


def _find_vendor_by_guid(book, guid_norm: str):
    from gnucash import Query
    from gnucash.gnucash_business import Vendor
    q = Query()
    q.search_for('gncVendor')
    q.set_book(book)
    found = None
    for r in q.run():
        v = Vendor(instance=r)
        if v.GetGUID().to_string() == guid_norm:
            found = v
            break
    q.destroy()
    return found


# GnuCash's owner-type constants for gncInvoice. Customer invoices, vendor
# bills and employees' expense vouchers all live in the gncInvoice
# collection, distinguished by the owner type — 2 = Customer, 4 = Vendor,
# 5 = Employee.
_GNC_OWNER_CUSTOMER = 2
_GNC_OWNER_VENDOR = 4
_GNC_OWNER_EMPLOYEE = 5

#: The owners whose records post to a payable: a vendor's bill and an
#: employee's expense voucher (Q-060). Both are handled as a bill.
_PAYABLE_OWNERS = (_GNC_OWNER_VENDOR, _GNC_OWNER_EMPLOYEE)


def _owner_type_of(directive) -> int:
    """The owner type a `bill` or `expense_voucher` block's record has."""
    return (_GNC_OWNER_EMPLOYEE if directive.props.get('owner') == 'employee'
            else _GNC_OWNER_VENDOR)


def _is_a_voucher(directive) -> bool:
    """Whether a block is an `expense_voucher`, read as a bill owned by an employee."""
    return directive.props.get('owner') == 'employee'


def _record_word(directive) -> str:
    """`expense voucher` or `bill`, for a sentence about the block's record."""
    return 'expense voucher' if _is_a_voucher(directive) else 'bill'


def _known_bill_keys(directive) -> frozenset:
    """The keys a `bill` or `expense_voucher` block holds as fields, not custom metadata."""
    return (KNOWN_EXPENSE_VOUCHER_METADATA_KEYS if _is_a_voucher(directive)
            else KNOWN_BILL_METADATA_KEYS)


def _find_invoices_by_id(book, id_: str):
    """All customer invoices whose id is `id_`.

    `book.InvoiceLookupByID` is unsuitable: it returns at most one record
    and (per Q-007 testing) does not return vendor bills at all. We use
    Query so we can detect legacy duplicates and so the bill side has the
    same lookup shape.
    """
    from gnucash import Query
    q = Query()
    q.search_for('gncInvoice')
    q.set_book(book)
    out = []
    for r in q.run():
        inv = wrap_invoice_or_bill(r)
        if inv.GetOwnerType() == _GNC_OWNER_CUSTOMER and inv.GetID() == id_:
            out.append(inv)
    q.destroy()
    return out


def _find_bills_by_id(book, id_: str, owner_type: int = _GNC_OWNER_VENDOR):
    """All vendor bills whose id is `id_`, or employees' vouchers with `owner_type` 5.

    A bill and a voucher may have the same id: GnuCash numbers them from
    counters of their own.
    """
    from gnucash import Query
    q = Query()
    q.search_for('gncInvoice')
    q.set_book(book)
    out = []
    for r in q.run():
        inv = wrap_invoice_or_bill(r)
        if inv.GetOwnerType() == owner_type and inv.GetID() == id_:
            out.append(inv)
    q.destroy()
    return out


def _find_invoice_by_guid(book, guid_norm: str):
    """Customer invoice whose GUID is `guid_norm`, or None.

    SWIG `Invoice.GetGUID()` is missing on some platforms; use ctypes via
    qof_instance_get_guid + guid_to_string_buff (same pattern as the
    exporter's _guid_for_ptr_factory).
    """
    import ctypes

    from gnucash import Query

    from infrastructure.gnucash.engine import load_gnc_engine

    # The shared handle, which declares both functions and opens the library
    # the bindings hold the book in (CLAUDE.md finding 2).
    lib = load_gnc_engine()
    buf = ctypes.create_string_buffer(40)

    q = Query()
    q.search_for('gncInvoice')
    q.set_book(book)
    found = None
    for r in q.run():
        inv = wrap_invoice_or_bill(r)
        if inv.GetOwnerType() != _GNC_OWNER_CUSTOMER:
            continue
        # A record the query returns is an entity, so it always has a guid.
        guid_ptr = lib.qof_instance_get_guid(int(inv.instance))
        lib.guid_to_string_buff(guid_ptr, buf)
        if buf.value.decode('ascii') == guid_norm:
            found = inv
            break
    q.destroy()
    return found


def _find_bill_by_guid(book, guid_norm: str, owner_type: int = _GNC_OWNER_VENDOR):
    """Vendor bill whose GUID is `guid_norm`, or None; an employee's voucher with `owner_type` 5."""
    import ctypes

    from gnucash import Query

    from infrastructure.gnucash.engine import load_gnc_engine

    lib = load_gnc_engine()
    buf = ctypes.create_string_buffer(40)

    q = Query()
    q.search_for('gncInvoice')
    q.set_book(book)
    found = None
    for r in q.run():
        inv = wrap_invoice_or_bill(r)
        if inv.GetOwnerType() != owner_type:
            continue
        # A record the query returns is an entity, so it always has a guid.
        guid_ptr = lib.qof_instance_get_guid(int(inv.instance))
        lib.guid_to_string_buff(guid_ptr, buf)
        if buf.value.decode('ascii') == guid_norm:
            found = inv
            break
    q.destroy()
    return found


def _iter_taxtables(book):
    """Yield raw ctypes pointers to all tax tables in `book`.

    Tax tables are stored in a per-book hash via `qof_book_get_data` and are
    *not* enumerable through QofQuery — `gncTaxTableGetTables` (ctypes) is
    the only way to list them. Once a pointer enters this codepath it stays
    in ctypes (per the "once ctypes, stay ctypes" rule in CLAUDE.md).
    """
    from infrastructure.gnucash.engine import iterate_glist, load_gnc_engine
    lib = load_gnc_engine()
    glist_ptr = lib.gncTaxTableGetTables(int(book.instance))
    return iterate_glist(lib, glist_ptr, lambda lib, ptr: ptr)


def _taxtable_guid_str(tt_ptr) -> str:
    """Read a tax-table's GUID via ctypes from its raw pointer."""
    import ctypes

    from infrastructure.gnucash.engine import load_gnc_engine
    lib = load_gnc_engine()
    buf = ctypes.create_string_buffer(40)
    # A tax table the book lists is an entity, so it always has a guid.
    guid_ptr = lib.qof_instance_get_guid(tt_ptr)
    lib.guid_to_string_buff(guid_ptr, buf)
    return buf.value.decode('ascii')


def _taxtable_name_str(tt_ptr) -> str:
    """Read a tax-table's name via ctypes from its raw pointer."""
    from infrastructure.gnucash.engine import load_gnc_engine, safe_ctypes_string
    lib = load_gnc_engine()
    return safe_ctypes_string(lib.gncTaxTableGetName, tt_ptr)


def _find_taxtables_by_name(book, name: str):
    """Return list of tax-table ctypes pointers whose name == `name`.

    Returns a list (rather than a single pointer) so the resolver can detect
    pre-existing duplicates that would otherwise silently misroute tax onto
    whichever rate the lookup happened to pick first.
    """
    return [ptr for ptr in _iter_taxtables(book)
            if _taxtable_name_str(ptr) == name]


def _find_taxtable_by_guid(book, guid_norm: str):
    """Return the tax-table ctypes pointer whose GUID matches `guid_norm`,
    or None."""
    for ptr in _iter_taxtables(book):
        if _taxtable_guid_str(ptr) == guid_norm:
            return ptr
    return None


def _guid_of_a_qof_instance(obj) -> str:
    """The guid of anything the engine holds, read through ctypes.

    Takes a wrapped object or the raw pointer some getters hand back, through
    `qof_pointer` — a lot comes out of `xaccAccountGetLotList` with no
    `.instance` on it, and reading `.instance` unconditionally raised an
    `AttributeError` inside an export block that catches one, so a credit
    exported with no `lot_owner:` line at all.
    """
    import ctypes

    from infrastructure.gnucash.engine import load_gnc_engine

    # The shared loader, not a `CDLL(None)` of its own: this is asked of
    # every line of every invoice and bill on the way in and out, and each call was
    # opening the library again. `load_gnc_engine` is cached, declares both
    # signatures, and does the RTLD_GLOBAL promotion CLAUDE.md §2 requires.
    lib = load_gnc_engine()
    buf = ctypes.create_string_buffer(40)
    # Anything the engine holds is an entity, so it always has a guid.
    guid_ptr = lib.qof_instance_get_guid(qof_pointer(obj))
    lib.guid_to_string_buff(guid_ptr, buf)
    return buf.value.decode('ascii')


def _swig_invoice_guid_str(invoice) -> str:
    """Read an Invoice's GUID via ctypes (qof_instance_get_guid + guid_to_string_buff).
    SWIG `Invoice.GetGUID()` is missing on every supported build (CLAUDE.md
    §13); this works everywhere the invoice has been committed to the book."""
    return _guid_of_a_qof_instance(invoice)


def _resolve_existing_or_none(kind: str, id_: str, guid_str: Optional[str],
                              find_by_id, find_by_guid,
                              get_guid_str=lambda r: r.GetGUID().to_string(),
                              get_id_str=lambda r: r.GetID()):
    """Apply Q-006 §2 resolution rules. Returns (existing, must_set_guid_str).

    `kind` is 'customer'/'vendor'/'invoice'/'bill'/'taxtable' for error messages.
    `existing` is the matched record or None (caller creates new).
    `must_set_guid_str` is the normalised guid to assign to a freshly-created
    record (for round-trip into a fresh book), or None.
    `get_guid_str(record) -> str` reads the guid from a matched record for
    error reporting. Defaults to SWIG `record.GetGUID().to_string()`, which
    works for Customer/Vendor; pass a ctypes-based callback for Invoice/Bill
    or for tax-table pointers where SWIG access is unavailable.
    `get_id_str(record) -> str` reads the user-facing id (or name, for tax
    tables) from a matched record. Defaults to SWIG `record.GetID()`.

    Raises ValueError on any contradiction the user must resolve manually.
    """
    matches_by_id = find_by_id(id_)
    if len(matches_by_id) > 1:
        raise ValueError(
            f'{kind} "{id_}": book already has {len(matches_by_id)} records '
            f'with this id; resolve in GnuCash GUI before re-importing'
        )

    if guid_str is None:
        # No guid in the directive — match by id alone, update or create.
        return (matches_by_id[0] if matches_by_id else None), None

    guid_norm = _normalise_guid(guid_str)
    by_guid = find_by_guid(guid_norm)

    if by_guid is None and matches_by_id:
        # GUID is unknown but id is taken — refuse to rebuild because we
        # cannot assign that guid without overwriting the existing record.
        existing = matches_by_id[0]
        raise ValueError(
            f'{kind} "{id_}": directive guid {guid_str!r} does not exist in '
            f'the book, but a {kind} with this id already exists '
            f'(guid {get_guid_str(existing)}). Refusing to rebuild — '
            f'either remove the guid: line to update the existing record, or '
            f'change the id to create a new {kind}.'
        )

    if by_guid is not None:
        existing_id = get_id_str(by_guid)
        if existing_id != id_:
            raise ValueError(
                f'{kind} "{id_}": directive guid {guid_str!r} resolves to a '
                f'{kind} with id {existing_id!r} — refusing to rename. '
                f'{kind} ids are immutable; fix the directive to match.'
            )
        return by_guid, None

    # No id match, no guid match → fresh create with the requested guid.
    return None, guid_norm


def _resolve_cross_reference(kind: str, id_val: Optional[str], guid_val: Optional[str],
                             find_by_id, find_by_guid):
    """Resolve an invoice→customer or bill→vendor reference.

    Q-006 §4 rules: id and guid (when both present) must resolve to the same
    record. Single-field lookups are allowed for a file stating only one of them.

    Returns the resolved record. Raises ValueError on contradiction.
    """
    if id_val is None and guid_val is None:
        raise ValueError(f"missing {kind} reference (need _id or _guid)")

    by_guid = None
    if guid_val is not None:
        by_guid = find_by_guid(_normalise_guid(guid_val))
        if by_guid is None:
            raise ValueError(
                f"{kind}_guid {guid_val!r} does not resolve to any record"
            )
        if id_val is not None and by_guid.GetID() != id_val:
            raise ValueError(
                f"{kind}_guid {guid_val!r} resolves to {kind} with id "
                f"{by_guid.GetID()!r}, but {kind}_id says {id_val!r}"
            )
        return by_guid

    matches = find_by_id(id_val)
    if not matches:
        raise ValueError(f"{kind}_id {id_val!r} not found")
    if len(matches) > 1:
        raise ValueError(
            f"{kind}_id {id_val!r} matches {len(matches)} records — "
            f"specify {kind}_guid to disambiguate, or fix duplicates in GnuCash GUI"
        )
    return matches[0]


#: The collections a lookup function of its own does not cover, and the name
#: each goes by in a refusal. A split, an invoice or bill and a line are as much a
#: `qof_instance` as an account is, and a guid is unique across all of them.
_COLLECTIONS_WITHOUT_A_LOOKUP = (
    (b'Split', 'split'),
    (b'Lot', 'lot'),
    (b'gncInvoice', 'invoice or bill'),
    (b'gncEntry', 'invoice or bill line'),
    (b'gncEmployee', 'employee'),
)


def _entity_in_collection(book, type_name: bytes, guid_norm: str):
    """The entity of `type_name` this guid names, or None.

    `gncEntryLookup` and its siblings are macros in GnuCash's headers, so no
    library exports one and ctypes cannot call them. What they expand to is a
    pair of real functions taking the QOF type as a string — measured present,
    finding the entry, and finding nothing in the collections it does not
    belong to, on GnuCash 3.8, 4.4, 5.10 and 5.15
    (`tests/research/entry_lookup_by_guid_probe.py`).
    """
    import ctypes

    from infrastructure.gnucash.engine import guid_from_hex, load_gnc_engine

    lib = load_gnc_engine()
    # `qof_book_get_collection` makes the collection where the book has none
    # yet, so it always answers with one.
    collection = lib.qof_book_get_collection(int(book.instance), type_name)
    wanted = guid_from_hex(guid_norm)
    return lib.qof_collection_lookup_entity(
        collection, ctypes.byref(wanted)) or None


def _guid_in_use_anywhere(book, guid_norm: str) -> Optional[str]:
    """Return the kind of entity that already uses guid_norm, or None if free.

    GnuCash GUIDs are unique book-wide across every entity type. Before
    forcing a freshly-created object's GUID via qof_instance_set_guid, callers
    must ensure the target GUID is not already taken by another entity, or
    the book becomes corrupted.

    Asked in order of cost, because this runs once per guid a file forces —
    which, since a line states one, is once per line of every invoice and
    bill restored. The lookups are all hash lookups; the three owner searches at
    the end are not, each walking a collection and wrapping every object in
    it, so nothing reaches them that an earlier answer settles.
    """
    import ctypes

    from gnucash.gnucash_core_c import GncGUID, string_to_guid, xaccTransLookup

    from infrastructure.gnucash.engine import guid_from_hex, load_gnc_engine

    g = GncGUID()
    # Every caller hands over a guid `_normalise_guid` has already read, so it
    # parses.
    string_to_guid(guid_norm, g)
    if xaccTransLookup(g, book.instance) is not None:
        return 'transaction'

    lib = load_gnc_engine()
    if lib.xaccAccountLookup(ctypes.byref(guid_from_hex(guid_norm)),
                             int(book.instance)):
        return 'account'
    if lib.gnc_price_lookup(ctypes.byref(guid_from_hex(guid_norm)),
                            int(book.instance)):
        return 'price'

    for type_name, called in _COLLECTIONS_WITHOUT_A_LOOKUP:
        if _entity_in_collection(book, type_name, guid_norm) is not None:
            return called

    if _find_customer_by_guid(book, guid_norm) is not None:
        return 'customer'
    if _find_vendor_by_guid(book, guid_norm) is not None:
        return 'vendor'
    if _find_taxtable_by_guid(book, guid_norm) is not None:
        return 'taxtable'
    return None


def _set_object_guid(book, obj, kind: str, id_: str, guid_norm: str) -> None:
    """Force a freshly-created business object's GUID to a specific value.

    Errors if the requested GUID is already used by any other entity in the
    book — GnuCash GUIDs are unique across all object types, and a collision
    would corrupt the book.
    """
    in_use = _guid_in_use_anywhere(book, guid_norm)
    if in_use is not None:
        raise ValueError(
            f'{kind} "{id_}": guid {guid_norm} is already used by an existing '
            f'{in_use} in this book; pick a different guid or remove the guid: '
            f'line to let GnuCash assign one'
        )

    from infrastructure.gnucash.engine import guid_from_hex, load_gnc_engine

    lib = load_gnc_engine()
    lib.qof_instance_set_guid(qof_pointer(obj),
                              ctypes.byref(guid_from_hex(guid_norm)))


def _retarget_counter_split_to_lot(lib, existing_tx, counter_split,
                                   ar_ap_account, lot) -> None:
    """
    Modify existing_tx in-place: retarget `counter_split` — the split whose
    account is not the bank account — to ar_ap_account, and link it to the
    invoice/bill lot.

    This closes the lot without calling ApplyPayment(), preserving all
    original transaction metadata (notes, description, split memos, KVP).

    xaccSplitSetAccount has a SWIG const-type mismatch — ctypes is required.
    See docs/DEBUGGING_GNUCASH_BINDINGS.md.

    Q-040: this can take the last CAD figure out of the transaction, and that
    figure is what said what any foreign currency in it cost. `counter_split`
    is the split that is not the bank split, which is to say the other side of
    the payment. Once it is on the receivable or the payable, every split in
    the transaction is in the record's own currency and nothing is left to
    price the money the transaction brought in.

    The same happens where that split is in a different currency: the branch
    above this one restates it instead of moving it, and ends up the same way.
    So the question is asked once, at the call site, by
    `_keep_or_discard_a_cost_basis`.
    """
    existing_tx.BeginEdit()
    lib.xaccSplitSetAccount(int(counter_split.instance),
                            int(ar_ap_account.instance))
    _attach_split_to_lot(counter_split, lot)
    existing_tx.CommitEdit()


def _the_guids_a_payment_block_states(pay_dir) -> Set[str]:
    """Every transaction and split guid a `payment:` block states, normalised.

    `txn_guid:` and `txn_split_guid:`, and the `Transaction "…"` child block
    with its `PaymentSplit "…"` children, which is how one payment made of
    several settling splits is written.

    Empty where the block states none, which is a payment the run is making
    rather than one it is being pointed at.
    """
    stated = set()
    for key in ('txn_guid', 'txn_split_guid'):
        wrote = _the_characters_a_block_wrote(pay_dir.metadata, key)
        if wrote:
            stated.add(_normalise_guid(wrote))
    block_txn, block_splits = the_settlement_a_block_states(pay_dir)
    if block_txn:
        stated.add(_normalise_guid(block_txn))
    # Every `PaymentSplit` states a guid that parses: an empty or misspelt one
    # is refused by `_refuse_a_payment_guid_nothing_can_parse` before any
    # payment is applied.
    stated.update(_normalise_guid(guid) for guid in block_splits)
    return stated


def _transactions_a_payment_block_edits(book, stated: Set[str]) -> list:
    """The transactions those guids reach.

    A guid matches either a transaction or one of its splits, and both answer
    the same question: which transaction is this block about to edit.

    Looked up rather than searched for. The engine indexes both — a walk of
    the book per payment block would make a rebuild from a ledger cost the
    blocks times the splits, and the export writes `txn_guid:` on every
    payment block there is.
    """
    found = {}
    for guid in stated:
        # Every guid here has been through `_normalise_guid`, so it parses.
        transaction = _find_transaction_by_guid(book, guid)
        if transaction is None:
            split = _the_split_this_book_holds(book, guid)
            transaction = split.GetParent() if split is not None else None
        if transaction is None:
            continue
        found[_normalise_guid(transaction.GetGUID().to_string())] = transaction
    return list(found.values())


def _priced_bases_in(transactions) -> Dict[str, Fraction]:
    """Every split these transactions price as a cost basis, and at what.

    Every priced cost basis, whether or not a balance is written on it. A cost basis with
    none is one this tool never wrote a balance for — made in the GnuCash GUI,
    or older than the feature — and `fx-balances` lists it reading `none
    recorded`: the currency is there and the transaction says what it cost, and
    only how much of it is still unsold is unknown. Read off the balances
    alone, that split was never looked at when a link took its price away, so
    no cost was written and it stopped being a cost basis: the row left the listing
    altogether, with 2,720.00 USD the book holds and owes said nowhere, and no
    stranded balance and no disposal for `--verify-costs` to report either.

    These transactions and not the book, because a payment block leaves a
    split unable to price a cost basis by editing the transaction that split is
    in, and the only transaction it edits is the one it links. Read of the
    whole ledger this cost a walk per payment block to learn nothing about
    every other split in the book: a full re-import of a 20,000-split book
    with 500 payment blocks walked four million splits and read a KVP off
    each, all but a handful of them untouchable by the block being applied.
    """
    priced = {}
    for transaction in transactions:
        for split in transaction.GetSplitList():
            try:
                if not establishes_cost_basis(split):
                    continue
                cost = cost_of(split)
            except Exception:
                # A cost basis whose own figures will not read is
                # `--verify-costs`'s to report. Nothing here can price it, so
                # nothing here can tell whether a link changed that.
                continue
            # Never None: `establishes_cost_basis` answers True only where
            # `cost_of` returns a figure.
            priced[split_guid(split)] = cost
    return priced


def _what_the_link_made_the_records(book, record, linked) -> None:
    """Take off the cost bases a link makes the record's, in the transactions it links.

    A wire read before the payment block linking it was applied collects no
    invoice. 200.00 USD into a US dollar bank beside two receivable splits
    of 100.00 takes the empty receivable to −200.00: each receivable split
    opens 100.00 owed, and the bank's split opens 200.00 held. The block
    links the first receivable split to INV-USD-WIRE: it is that invoice's
    collection now, and the bank's split collects 100.00 of the invoice,
    whose own cost basis stands for it, and brings in the other 100.00
    (Q-054). Left as they were, the cost bases held 300.00 USD against the
    200.00 the bank held.

    So a split the link put in the record's lot keeps no balance, as a
    settlement holds none, and a split beside it keeps no more than it
    brings in less what disposals drew on it, the most a balance can be. A
    balance a file stated lower than that is kept. A disposal drawing on a
    balance this takes off is refused, as `_keep_or_discard_a_cost_basis`
    refuses one: it was measured at the cost this payment was entered at.
    """
    lot = record.GetPostedLot()
    in_the_lot = ({split_guid(Split(instance=raw)) for raw in lot.get_split_list()}
                  if lot is not None else set())
    for transaction in linked:
        for split in transaction.GetSplitList():
            balance = cost_basis_balance_of(split)
            if balance is None:
                continue
            guid = split_guid(split)
            try:
                a_cost_basis = establishes_cost_basis(split)
            except Exception:
                # A cost that will not read is `--verify-costs`'s to report,
                # and nothing here can say what the split brings in.
                continue
            # A balance on a split that is no cost basis is stranded, and
            # nothing clears it but the user stating `$None$`: it is left.
            left = (None if guid in in_the_lot
                    else brought_in_by(split) - sum(
                        (drawn_by(each) for each in splits_drawing_on(book, guid)),
                        Fraction(0)) if a_cost_basis
                    else balance)
            if left is not None and balance <= left:
                continue
            drawing = disposals_drawing_on(book, split)
            if drawing and (left is None or left < 0):
                kind = kind_of(record)
                unit = smallest_unit(split)
                currency = split_commodity(split)
                brought = brought_in_by(split)
                what = (f'linking this payment makes split {guid} the {kind}\'s '
                        f'settlement, which holds no cost basis, and'
                        if left is None else
                        f'linking this payment makes part of what split {guid} '
                        f'brought in the {kind}\'s, whose own cost basis stands '
                        f'for it, so the split\'s cost basis covers the '
                        f'{money_text(brought, unit)} {currency} it brought in '
                        f'past the {kind}, and the disposals drawing on it '
                        f'consume {money_text(brought - (left or 0), unit)} {currency};')
                raise Exception(
                    f'{kind} {record.GetID()}: {what} {len(drawing)} disposal(s) '
                    f'are measured against that cost basis: '
                    f'{"; ".join(sorted(drawing))}. They were valued at the rate '
                    f'this payment was entered at, so they cannot simply be '
                    f'pointed at the {kind}\'s cost basis. Delete them, link the '
                    f'payment, and import them again measured against the cost '
                    f'basis each draws on.')
            if left is None:
                _strip_a_settlements_basis(split)
            else:
                write_cost_basis_balance(split, max(left, Fraction(0)))
            cost_bases_changed()


def _the_record_prices_this_currency(record, split) -> bool:
    """Does this record's own posting hold a cost basis for the split's
    currency?

    Discarding a link's cost basis rests on the answer being yes: the invoice
    was posted at a rate, so its receivable has priced that currency since the
    day it was posted, and keeping the deposit's cost basis as well would put
    two cost bases on one lot of money.

    It is not always yes. An invoice in a foreign currency booked to an income
    account kept in that same currency posts foreign against foreign, so
    nothing in the posting transaction says what the currency cost and
    `_attach_posting_rate` stores no rate either — the posting split is no cost
    basis at all. There is then nothing to take the deposit's place.
    """
    # The posted record a payment block was just applied to, so it has a posting.
    posting = record.GetPostedTxn()
    currency = split_commodity(split)
    for each in posting.GetSplitList():
        # One question of each split, in whatever order the posting lists
        # them: its own currency and a cost basis in it.
        try:
            if split_commodity(each) == currency and establishes_cost_basis(each):
                return True
        except Exception:
            continue
    return False


def _keep_or_discard_a_cost_basis(book, priced_before, is_bill, record=None,
                                  transactions=()) -> None:
    """Keep or discard every cost basis the payment block has left with
    nothing to say what its currency cost.

    USD arriving in an asset account, against CAD going out of an asset or
    onto a liability, is the shape of buying or borrowing USD, so importing
    such a transaction opens a cost basis on the split that received the USD.
    A payment block that links that transaction moves the base-currency split
    onto the record's own account and restates it in the record's currency, so
    the transaction is left in one currency and can no longer price anything.
    Whether that matters depends on what the transaction has turned out to be.

    **A part payment discards it too**, and what that costs is worth stating.
    The receivable prices the whole invoice from the day it was posted, so
    keeping the deposit's cost basis beside it counts the same money twice — and
    the two are not both refused for long: once the rest of the invoice is
    paid, its lot closes, the receivable's cost basis becomes sellable, and the
    book offers 7,720.00 USD where it holds 5,000.00. Measured on a 2,720.00
    USD deposit linked to a 5,000.00 USD invoice and the balance paid after.
    So the currency is the receivable's from the link on, and a sale of it
    waits for the invoice to be collected — or states `cost_basis_force: #True`,
    which is what that key is for.

    **Paying an invoice in full**, it is neither a purchase nor a borrowing
    any more: it is that invoice being paid, and the invoice's own posting
    split has had a cost basis for the same USD since it was posted. So
    the cost basis the import opened is discarded, or the same USD has two — which
    is the state a `payment:` block already avoids when it pays a foreign
    invoice from an account kept in that currency, where the receivable keeps
    the cost basis and the bank split gets none.

    **Paying a bill**, it is still a borrowing. USD drawn on a credit line to
    pay a supplier is still owed once the payable is paid, so the cost basis
    stands — kept by writing the price onto the split, since the transaction
    itself can no longer supply one (`record_borrowed_basis` does the same for
    an overpayment's residue).

    Left alone either way, the balance stays on a split that is no cost basis:
    absent from `fx-balances`, absent from `--verify-costs`, and still written
    out by the export, so the ledger no longer rebuilds its own book.

    The invoice side is refused where a disposal has already drawn on the
    cost basis being discarded. The `share_price:` on the split and the record's
    own rate need not agree — the record was posted on one day and the money
    entered at whatever rate its author used — so moving that disposal onto the
    record's cost basis would silently re-price it, and `_require_stated_cost`
    would reject the same disposal on the next import of the same ledger.
    Deleting the disposal, linking, and importing it again against the
    record's cost basis keeps every figure checked, and that is what the message
    asks for.

    Asked after the block has been applied rather than before, because whether
    a split is still priced is only knowable once the splits are where the
    link puts them. Nothing reaches disk from a refusal here: the exception
    aborts the import before it saves.
    """
    # The same transactions the pre-image was read from, so this walks what
    # the block could have changed rather than the ledger. `find_split_by_guid`
    # per cost basis would make the cost of a payment block the product of the
    # bases and the splits; a walk of the book would make it the product of
    # the blocks and the splits.
    if not priced_before:
        return
    wanted = set(priced_before)
    splits = {guid: split for guid, split in
              ((split_guid(split), split)
               for transaction in transactions
               for split in transaction.GetSplitList())
              if guid in wanted}

    for guid, cost in priced_before.items():
        split = splits.get(guid)
        if split is None or establishes_cost_basis(split):
            continue            # gone, or still priced
        if not has_cost_basis_balance(split) and is_a_spent_credit(split):
            # The block has already answered for this one. Applying a
            # customer's credit takes the cost basis keys off the part that was
            # spent and moves the balance onto the remainder, so the split
            # stops being a cost basis with nothing left on it — which is the state
            # this function exists to reach, arrived at by the path that knows
            # how much of the credit was left. Nothing is stranded, so there is
            # nothing here to refuse over: the check fired on a credit
            # part-sold before it was applied and refused the application.
            #
            # Asked of the spent credit and not of the missing balance. A
            # basis reading `none recorded` — one the GnuCash GUI made, or one
            # older than the feature — has a price to keep like any other, and
            # skipping it on the balance alone dropped it out of the listing
            # the moment a bill was linked to it.
            continue
        if is_bill or not _the_record_prices_this_currency(record, split):
            # The bill side always, because USD drawn on a credit line is still
            # owed once the payable is paid.
            #
            # And the invoice side too wherever the record does not price the
            # currency itself, because the whole reason to discard is that the
            # invoice's own posting split has held a cost basis for the same
            # money since it was posted. Where that is not so, discarding takes
            # away the only cost the book had. Measured: a USD invoice booked
            # to a USD income account posts USD against USD, so nothing in that
            # transaction says what the USD cost and its posting split is no
            # basis — link a 2,720.00 USD deposit to pay it and `fx-balances`
            # went from one cost basis to "No foreign-currency cost bases found",
            # with `--verify-costs` reporting nothing. The currency is still
            # there and still sellable, so the price is kept the way the bill
            # side keeps it.
            write_cost_basis_cost(split, cost)
            continue
        # Under `--atomic`, of the book the file leaves: a fee the same file
        # restates onto the record's cost basis no longer draws on this one
        # (Q-053). The file's version is applied once the link has collected
        # the record.
        drawn = disposals_drawing_on(
            book, split,
            lambda each, basis=guid: _still_draws_once_the_file_is_applied(each, basis))
        if drawn:
            listed = '; '.join(sorted(drawn))
            raise Exception(
                f'linking this payment discards the cost basis on split '
                f'{guid} — this transaction is paying the record rather than '
                f'borrowing, so the record\'s own posting split values that '
                f'currency from now on — but {len(drawn)} '
                f'disposal(s) are measured against that cost basis: {listed}. They '
                f'were valued at the rate this payment was entered at, which '
                f'the record need not share, so they cannot simply be pointed '
                f'at the record\'s cost basis. With --atomic, restate them in '
                f'this file, drawing on the record\'s cost basis and valued at '
                f'its cost, beside this block. Or delete them, link the '
                f'payment, and import them again measured against the record\'s '
                f'cost basis.')
        # What each drew, which is not its whole amount where it crossed zero.
        drawn_elsewhere = sum(
            (drawn_by(each)
             for each in splits_drawing_on(book, guid)
             if not _still_draws_once_the_file_is_applied(each, guid)),
            Fraction(0))
        _refuse_to_discard_a_part_sold_balance(split, guid, drawn_elsewhere)
        _strip_a_settlements_basis(split)


def _lot_guid_str(lot) -> str:
    """A lot's guid, normalised.

    Takes the raw pointer `xaccAccountGetLotList` and `xaccSplitGetLot` hand
    back as readily as anything with an `.instance`: a lot has no wrapper
    with its own accessors here.
    """
    return _guid_of_a_qof_instance(lot).replace('-', '').lower()


def _the_lot_guid_stated(metadata) -> Optional[str]:
    """`lot_guid:` on a split block, normalised, or None where it names none.

    Malformed refuses here rather than being read as "no lot named": a file
    saying which credit to take, in a spelling nothing can resolve, must not
    quietly fall back to whichever credit is oldest.

    So does a `lot_guid:` with no `lot_owner:` beside it. The two say
    different things — `lot_owner:` that this split is an owner's credit,
    `lot_guid:` which of their credits — and only the first puts the split
    in a lot at all. Alone, the line would be read by nothing: not stored,
    not acted on, and `unchanged` on every later run, which is a file asking
    for something and a book that never heard the question.
    """
    declared = metadata.get('lot_guid')
    if not _states_a_guid(declared):
        return None
    if not metadata.get('lot_owner'):
        # The characters the file wrote, not the value: an unquoted
        # all-digit guid is a number by the time it reaches here, and a
        # refusal quoting `22` at a reader who wrote thirty-two of them
        # names something they cannot find in their file.
        raise Exception(
            f'lot_guid {_the_characters_a_block_wrote(metadata, "lot_guid")} '
            f'is a credit, and nothing on this split '
            f'says it is one. Add `lot_owner: customer:<id>` (or `vendor:`, '
            f'or `employee:`) '
            f'beside it, or drop the lot_guid: line')
    return _normalise_guid(declared)


def _refuse_to_destroy_a_split_in_a_lot(split) -> None:
    """A split no block named may not be destroyed while it is in a lot.

    The same money as `_splits_and_the_accounts_their_blocks_state` refuses to
    move, lost the same way with none of the protection: a split in a lot
    is settling an invoice or a bill or standing as an owner's credit, and
    taking it out leaves that record unpaid and the settlement loose. The account's
    balance does not move, so nothing on the balance sheet looks wrong.

    A block whose `guid:` names nothing in the book is a split being
    created — which is what a mistyped hex digit looks like, and then the
    split the block meant is named by nobody and falls in here.

    Through `_lot_is_still_on_its_account`, as every reader of a split's
    lot pointer here goes: a split can hold a pointer the book has let go
    of, and asking that pointer its guid to write this message is a
    question about freed memory.
    """
    lot = split.GetLot()
    if lot is None or not _lot_is_still_on_its_account(split, lot):
        return
    raise ValueError(
        f'the split {split_guid(split)} is in lot {_lot_guid_str(lot)} and '
        f'no block of this transaction accounts for it. A split in a lot is '
        f'settling an invoice or a bill or standing as an owner\'s credit, '
        f'so dropping it here would leave that invoice or bill unpaid with '
        f'nothing saying so — check the guid: lines against the export, or '
        f'take it out of the lot first (`unapply-payment`, or its own '
        f'`payment:` block)')


def _the_owner_with_id(book, kind: str, owner_id: str):
    """The customer, vendor or employee with this id, or None.

    `kind` is `customer`, `vendor` or `employee`: a caller asks only for one
    of the three.
    """
    if kind == 'customer':
        return book.CustomerLookupByID(owner_id)
    if kind == 'vendor':
        return book.VendorLookupByID(owner_id)
    employees = _find_employees_by_id(book, owner_id)
    return employees[0] if employees else None


def _init_owner(lib, owner_p, kind: str, owner) -> None:
    """Fill a `GncOwner` buffer with a customer, vendor or employee."""
    initialise = {'customer': lib.gncOwnerInitCustomer,
                  'vendor': lib.gncOwnerInitVendor,
                  'employee': lib.gncOwnerInitEmployee}[kind]
    initialise(owner_p, int(owner.instance))


def _the_owner_a_lot_owner_line_states(book, kind: str, owner_id: str, owner_guid):
    """The customer, vendor or employee a `lot_owner:` line states.

    Refused where the book has no such owner, or where the line's guid is
    another one's: the guid is authoritative.
    """
    owner = _the_owner_with_id(book, kind, owner_id) if owner_id else None
    if owner is None or not owner.GetID():
        raise Exception(
            f'lot_owner states {kind} {owner_id!r}, and this book has no {kind} '
            f'with that id')
    if owner_guid and owner.GetGUID().to_string() != owner_guid:
        raise Exception(
            f'lot_owner {kind} id {owner_id!r} and guid {owner_guid!r} resolve to '
            f'different {kind}s — refusing (the guid is authoritative)')
    return owner


def _the_live_lot_and_its_owner(split):
    """The split's lot, and whose that lot is as `(kind, id)`.

    `(None, None)` for a split in no lot, or holding a lot its account no
    longer lists (`_lot_is_still_on_its_account`); `(lot, None)` for a lot with
    no owner, which GnuCash's View → Lots makes.

    A posted invoice's or bill's lot is its record's owner's, read off the
    record: GnuCash keeps no owner on that lot. Measured on 5.10,
    `gncOwnerGetOwnerFromLot` fails for it, and only an unpost attaches one
    (CLAUDE.md finding 10). Read off the lot, a `lot_owner:` stating C002 on the
    settlement of C001's invoice met a lot with no owner, was not refused, and
    would have made C002 the owner of the invoice's lot.
    """
    from infrastructure.gnucash.engine import load_gnc_engine

    lot = split.GetLot()
    lot = lot if lot is not None and _lot_is_still_on_its_account(split, lot) else None
    lib = load_gnc_engine()
    buffer = ctypes.create_string_buffer(256)
    owner_p = ctypes.cast(buffer, ctypes.c_void_p)
    record = lib.gncInvoiceGetInvoiceFromLot(qof_pointer(lot)) if lot is not None else None
    if record:
        # The customer or vendor, where the record is a job's.
        owner_p = lib.gncOwnerGetEndOwner(lib.gncInvoiceGetOwner(record))
    elif lot is None or lib.gncOwnerGetOwnerFromLot(qof_pointer(lot), owner_p) != 1:
        return lot, None
    raw_id = lib.gncOwnerGetID(owner_p)
    return lot, (OWNER_KINDS.get(lib.gncOwnerGetType(owner_p)),
                 raw_id.decode('utf-8', errors='replace') if raw_id else '')


def _refuse_to_move_a_split_to_another_owner(book, split, metadata) -> None:
    """A split in one owner's lot may not be moved to another owner by a `lot_owner:` edit.

    Whose money a split is does not change by re-importing it, for the reason
    a `lot_guid:` does not move it (`_refuse_to_move_a_split_between_lots`).
    The update path reads `lot_owner:` to put a split in no lot in its owner's
    lot, and to attach the owner the line states to a lot with no owner. So a
    line moving C001's credit, or the settlement of C001's invoice, to C002 was
    otherwise read by nothing: the run said the transaction was updated and
    the book still said C001.
    """
    stated = str(metadata.get('lot_owner') or '').strip()
    if not stated:
        return
    lot, held = _the_live_lot_and_its_owner(split)
    if held is None:
        return
    kind, owner_id, owner_guid = _parse_lot_owner(stated)
    owner = _the_owner_a_lot_owner_line_states(book, kind, owner_id, owner_guid)
    if held == (kind, owner.GetID()):
        return
    if gc.gncInvoiceGetInvoiceFromLot(qof_instance(lot)):
        remedy = ('take it off that invoice or bill first, with `unapply-payment` '
                  'or `unlink`')
    else:
        remedy = ("spend it on an invoice or a bill of its owner's, or take it off "
                  "with that owner's own records")
    raise Exception(
        f'this split is in {held[0]} {held[1]!r}\'s lot and the file states '
        f'`lot_owner: {stated}`. Whose money a split is does not change by '
        f'being re-imported: {remedy}')


def _attach_the_owner_to_a_lot_with_none(book, split, stated: str) -> None:
    """Attach the owner `lot_owner:` states to the lot a split is in, where that lot has none.

    GnuCash's View → Lots makes such a lot: "New Lot" attaches no owner. A
    credit in it can be spent by no invoice or bill, and `find-prepayments`
    says so and sends the reader here. Read only for a split in no lot, the
    line did nothing at all.
    """
    lot, held = _the_live_lot_and_its_owner(split)
    if lot is None or held is not None:
        return
    from infrastructure.gnucash.engine import load_gnc_engine

    lib = load_gnc_engine()
    kind, owner_id, owner_guid = _parse_lot_owner(stated)
    owner = _the_owner_a_lot_owner_line_states(book, kind, owner_id, owner_guid)
    buffer = ctypes.create_string_buffer(256)
    owner_p = ctypes.cast(buffer, ctypes.c_void_p)
    _init_owner(lib, owner_p, kind, owner)
    lib.gncOwnerAttachToLot(owner_p, qof_pointer(lot))


def _refuse_to_move_a_split_between_lots(split, metadata) -> None:
    """A split in a lot may not be moved to another by a `lot_guid:` edit.

    Which lot a split is in is not something a re-import changes: a split
    already in one is left alone, because an exported credit states
    `lot_owner:` and is in its owner's lot, and re-importing it over itself
    must not open a second. So an edited `lot_guid:` would do nothing at all
    while the run reported the transaction updated — the file saying one
    thing and the book another.

    Moving money between credits is what an invoice's or a bill's `payment:` block does,
    with the split's guid in `txn_split_guid:`.
    """
    wanted = _the_lot_guid_stated(metadata)
    if not wanted:
        return
    # Through `_lot_is_still_on_its_account`: a split can hold a pointer
    # the book has let go of, and asking it its guid is a question about
    # freed memory.
    lot = split.GetLot()
    held = (_lot_guid_str(lot)
            if lot is not None and _lot_is_still_on_its_account(split, lot)
            else '')
    if held and held != wanted:
        raise Exception(
            f'this split is in lot {held} and the file states lot {wanted}. '
            f'A split does not change lots by being re-imported: settle '
            f'the credit you mean through an invoice\'s or a bill\'s `payment:` block, '
            f'with this split\'s guid in `txn_split_guid:`')


def _the_lot_named(book, guid_norm: str):
    """The lot this guid names, as a pointer, or None.

    `GNC_ID_LOT` is `"Lot"` and the collection answers by guid — measured in
    `tests/research/a_lot_can_be_named_probe.py`.
    """
    return _entity_in_collection(book, b'Lot', guid_norm)


def _force_the_lot_guid(lot_ptr, guid_norm: str) -> None:
    """Set on a lot the import has just created the guid its file states.

    Bracketed in `gnc_lot_begin_edit` / `gnc_lot_commit_edit` as every write
    to the book is. **A forced guid marks nothing dirty**, so a session whose
    only change was one would save nothing at all and report that it had —
    measured on 5.10. Here the lot is new and holds a split, so the book is
    dirty either way; the bracket is what says so at the call site.

    Whether the guid is free is settled before this, where the block is
    read: a guid the book has on something else is refused there whichever
    way the split then goes.
    """
    from infrastructure.gnucash.engine import guid_from_hex, load_gnc_engine

    lib = load_gnc_engine()
    lib.gnc_lot_begin_edit(lot_ptr)
    lib.qof_instance_set_guid(lot_ptr,
                              ctypes.byref(guid_from_hex(guid_norm)))
    lib.gnc_lot_commit_edit(lot_ptr)


def _parse_lot_owner(value: str):
    """Parse a `lot_owner:` value into (kind, owner_id, owner_guid).

    Forms (the trailing guid is authoritative and optional in a file; always
    emitted on export):
      - `customer:C001`                       -> ('customer', 'C001', None)
      - `customer:C001:9f14a498…(32 hex)`     -> ('customer', 'C001', '9f14…')

    The guid is recognised only when the final colon-segment is a valid GUID,
    so an owner id containing colons is preserved as the middle segment(s).
    """
    if ':' not in value:
        return None, None, None
    kind, _, rest = value.partition(':')
    kind = kind.strip()
    guid = None
    if ':' in rest:
        head, _, tail = rest.rpartition(':')
        try:
            guid = _normalise_guid(tail.strip())
            rest = head
        except Exception:
            guid = None
    return kind, rest.strip(), guid


def _refuse_a_lot_that_is_not_this_owners_credit(
        lib, lot_ptr, split_account, owner_p, resolved_id, lot_guid,
        where) -> None:
    """Refuse a `lot_guid:` that names a lot this split may not join.

    Four ways it can be the wrong lot, and each of them is a settlement
    landing on money that is not the one the file meant:

    - on another account — a receivable is not the payable beside it;
    - a posted invoice's or bill's lot, where a bare split would settle it
      without its own block saying so;
    - somebody else's, which is one owner's credit paying another's debt;
    - closed, which is a credit that has already been spent.
    """
    from infrastructure.gnucash.engine import iterate_glist

    on_this_account = [
        ptr for ptr in iterate_glist(
            lib, lib.xaccAccountGetLotList(int(split_account.instance)),
            lambda lib, p: p) if ptr]
    if lot_ptr not in on_this_account:
        raise Exception(
            f'{where}: lot_guid {lot_guid} is a lot that is not on '
            f'{split_account.GetName()!r}')
    if lib.gncInvoiceGetInvoiceFromLot(lot_ptr):
        raise Exception(
            f'{where}: lot_guid {lot_guid} is a posted invoice\'s or '
            f'bill\'s lot, not a credit. Settle it through its own '
            f'`payment:` block')
    if not lib.gncOwnerGetOwnerFromLot(lot_ptr, owner_p):
        raise Exception(
            f'{where}: lot_guid {lot_guid} is a lot belonging to nobody')
    named_id = lib.gncOwnerGetID(owner_p)
    named_id = named_id.decode('utf-8', errors='replace') if named_id else ''
    if named_id != resolved_id:
        raise Exception(
            f'{where}: lot_guid {lot_guid} is another owner\'s credit '
            f'({named_id!r})')
    if lib.gnc_lot_is_closed(lot_ptr):
        raise Exception(
            f'{where}: lot_guid {lot_guid} is a credit that is already '
            f'spent (its lot is closed)')


def _attach_lot_owner_split(book, split, split_account, kind, owner_id,
                            owner_guid, lot_guid=None):
    """Attach an AR/AP split to its owner's business lot — the import side of
    the per-split `lot_owner:` KVP.

    Join-or-create: if the owner has an open non-invoice lot on this account
    that this split *reduces* (opposite sign), join it — that settles a credit
    (refund / vendor bad debt / customer forfeit, decided by the counter split's
    account). Otherwise create a new lot and attach the owner — an orphan
    payment being reconstructed (Q-014) or a fresh credit origin.

    **`lot_guid` says which credit**, where the block names one. An owner may
    hold several, and without it the search above decides: the oldest open lot
    the split would reduce. So a refund written against February's deposit
    came off January's, and the export then described two credits the ledger
    just imported did not. A named lot is checked for being this owner's, on
    this account, open and not a posted record's, and joined; a guid the book has
    no lot for names the lot a *credit* is creating, so the identity survives
    a rebuild into a fresh book.

    Done with primitive engine calls, NOT `gncOwnerApplyPaymentSecs(auto_pay=)`,
    whose lot-balancer segfaults on GnuCash 4.4/4.8.

    `lot_owner:` is authoritative, not informational: if `owner_guid` is stated it
    MUST resolve to the same owner as `owner_id`, otherwise we raise — a guid
    mismatch is a hard error, never a warning.
    """
    import gnucash.gnucash_core_c as _gc

    from infrastructure.gnucash.engine import (
        iterate_glist,
        load_gnc_engine,
    )

    # ACCT_TYPE_RECEIVABLE = 11 (customer), ACCT_TYPE_PAYABLE = 12 (vendor,
    # and an employee, whose expense vouchers post to a payable).
    want_type, side = ((11, 'Accounts Receivable (customer)') if kind == 'customer'
                       else (12, f'Accounts Payable ({kind})'))
    ref = _the_owner_a_lot_owner_line_states(book, kind, owner_id, owner_guid)
    if split_account.GetType() != want_type:
        raise Exception(
            f"a `{kind}` lot_owner split must be on an {side} account; "
            f"{split_account.GetName()!r} is not")

    resolved_id = ref.GetID()

    lib = load_gnc_engine()
    sa = lib.xaccSplitGetAmount(int(split.instance))
    split_positive = (sa.num > 0)

    owner_buf = ctypes.create_string_buffer(256)
    owner_p = ctypes.cast(owner_buf, ctypes.c_void_p)

    where = f'{kind} {resolved_id!r}'
    named_lot = None
    if lot_guid:
        named_lot = _the_lot_named(book, lot_guid)
        if named_lot is None:
            # Not a lot at all, where the book has the guid on something
            # else: a customer's own guid is the shape this takes, since
            # `lot_owner:` states one two lines above.
            in_use = _guid_in_use_anywhere(book, lot_guid)
            if in_use is not None:
                raise Exception(
                    f'{where}: lot_guid {lot_guid} is an existing {in_use} '
                    f'in this book, not a lot')
        else:
            _refuse_a_lot_that_is_not_this_owners_credit(
                lib, named_lot, split_account, owner_p, resolved_id,
                lot_guid, where)

    # Find the owner's oldest open non-invoice lot this split would REDUCE
    # (opposite sign). Same-sign or none -> a new lot (origin/orphan).
    best_lot, best_date = None, None
    glist = lib.xaccAccountGetLotList(int(split_account.instance))
    for lot_ptr in iterate_glist(lib, glist, lambda lib, p: p):
        if not lot_ptr or lib.gnc_lot_is_closed(lot_ptr):
            continue
        bal = lib.gnc_lot_get_balance(lot_ptr)
        # Exact: a lot balance is a rational, so "empty" is zero and the sign
        # is the sign — not a float that has to be tested against an epsilon.
        bal_v = numeric_to_fraction(bal) if bal.denom else Fraction(0)
        if bal_v == 0 or (bal_v > 0) == split_positive:
            continue  # closed/zero, or same sign (this split wouldn't reduce it)
        if lib.gncInvoiceGetInvoiceFromLot(lot_ptr):
            continue  # a posted invoice's or bill's lot, not a credit
        if not lib.gncOwnerGetOwnerFromLot(lot_ptr, owner_p):
            continue
        oid_raw = lib.gncOwnerGetID(owner_p)
        if (oid_raw.decode('utf-8', errors='replace') if oid_raw else '') != resolved_id:
            continue
        es = lib.gnc_lot_get_earliest_split(lot_ptr)
        when = lib.xaccTransGetDate(lib.xaccSplitGetParent(es)) if es else 0
        if best_lot is None or when < best_date:
            best_lot, best_date = lot_ptr, when

    if lot_guid:
        # The block named one, so nothing else is a candidate: the named lot
        # where the book has it, and the create branch below where it has
        # not — which is a new credit taking that guid, or, for a clearing
        # split, a guid naming nothing and a refusal. Falling back to the
        # search would settle against a credit the file did not name, which
        # is the whole of what naming one is for.
        best_lot = named_lot

    if best_lot is not None:
        # JOIN: settle (part of) an existing credit.
        #
        # Nothing to check afterwards. `gnc_lot_add_split` leaves out a split
        # from another account, and says nothing, but this split is on
        # `split_account` — both callers put it there first — and the lot is on
        # that account too: a named one was refused otherwise, and a searched
        # one came off that account's own lot list. The join used to be judged
        # by whether the lot's balance moved, which a split of nothing never
        # does: a 0.00 split View → Lots had put in a credit lot, exported and
        # read into a fresh book, was refused as "GnuCash refused the lot
        # membership" (measured on 5.10).
        lib.gnc_lot_add_split(best_lot, int(split.instance))
        # Classify as a payment so GnuCash's register/reports treat it like an
        # ApplyPayment-created settlement (cosmetic; lot acceptance unaffected).
        _gc.xaccTransSetTxnType(split.GetParent().instance, _gc.TXN_TYPE_PAYMENT)
    else:
        # No open lot for this split to reduce. Create a new lot ONLY if the
        # split is itself a credit/payment origin — its sign matches the
        # account's credit direction (AR credits are negative, AP credits
        # positive). That covers an orphan payment being reconstructed (Q-014)
        # and a fresh credit origin. A clearing-shaped split (opposite sign)
        # with nothing to reduce is an error: we will not mint a phantom lot
        # for a refund/write-off that has no credit to apply against.
        #
        # A `lot_guid:` naming no lot in the book does not change that. On a
        # credit it is the guid the new lot takes, so a book rebuilt from an
        # export holds the credits it came from. On a clearing it is a guid
        # that names nothing, and creating the lot would be inventing the
        # credit out of a typo — the refusal below says so.
        origin_positive = (kind != 'customer')
        if split_positive != origin_positive:
            named = (f' (lot_guid {lot_guid} matches no lot in this book)'
                     if lot_guid else '')
            raise Exception(
                f"{kind} {resolved_id!r} has no open credit for this split to "
                f"settle on {split_account.GetName()!r}; a clearing must target "
                f"an existing open credit (none found){named}")
        new_lot = lib.gnc_lot_new(int(book.instance))
        lib.xaccAccountInsertLot(int(split_account.instance), new_lot)
        if lot_guid:
            _force_the_lot_guid(new_lot, lot_guid)
        lib.gnc_lot_add_split(new_lot, int(split.instance))
        attach_buf = ctypes.create_string_buffer(256)
        attach_p = ctypes.cast(attach_buf, ctypes.c_void_p)
        _init_owner(lib, attach_p, kind, ref)
        lib.gncOwnerAttachToLot(attach_p, new_lot)


def _attach_record_owner_to_lot(lib, record, lot_ptr):
    """Attach an invoice/bill record's owner (customer/vendor) to `lot_ptr`.

    A residual pre-payment credit lot MUST be owner-attached: otherwise
    gncOwnerGetOwnerFromLot can't resolve it and the `open_prepayment:` summary
    / find-prepayments lot-walk silently omit the credit, and the owner can
    never apply or be refunded it. An ownerless credit lot is not a valid state.

    `record.GetOwner()` returns the Customer/Vendor instance (the python-gnucash
    decorator unwraps the GncOwner), so a GncOwner is built from it via
    gncOwnerInit* before attaching — passing the raw Customer pointer straight to
    gncOwnerAttachToLot is a silent no-op. Mirrors the attach in
    `_attach_lot_owner_split`.
    """
    ref = record.GetOwner()
    buf = ctypes.create_string_buffer(256)
    owner_p = ctypes.cast(buf, ctypes.c_void_p)
    init = {_GNC_OWNER_VENDOR: lib.gncOwnerInitVendor,
            _GNC_OWNER_EMPLOYEE: lib.gncOwnerInitEmployee}.get(
                record.GetOwnerType(), lib.gncOwnerInitCustomer)
    init(owner_p, int(ref.instance))
    lib.gncOwnerAttachToLot(owner_p, lot_ptr)


# Written on a split left behind by an unpost. Unposting detaches the invoice
# or bill but leaves the lot on the account holding whatever settled it, so
# nothing about the lot afterwards distinguishes it from an owner's parked
# credit — both are live, owner-attached, and hold no record of their own
# (CLAUDE.md finding 10).
#
# On the split and not in memory, because the state it describes is in the
# file: the book is saved with the orphan still sitting in the abandoned lot,
# and the import that re-attaches it may be days later in another process. A
# note that lasted one import would have every later one read the orphan as a
# credit and strip the cost basis off a settlement the bank really paid.
#
# The value is the guid of the invoice or bill that was unposted, not just
# `true`, so a rebuild can find the split that used to be its own. On a
# transaction holding several — a deposit whose portions settled two invoices,
# both since unposted — "which of these was mine" is answerable, and only that one is
# taken without the file naming it.
ORPHANED_BY_UNPOST_KEY = 'orphaned_by_unpost'


def begin_lot_attachments() -> None:
    """Forget what the previous import left in this module's run state.

    Called from `ImportTransactionsUseCase.import_from_file`, at the top —
    before the commodity step, which is what records the fraction below, and
    before the hook that imports owners. `execute` does not reset anything.
    The coupling is worth knowing about because it is not visible from either
    side, and the *position* is load-bearing rather than incidental: moved
    after the commodity step, this would clear the pre-restatement fraction
    the moment it was recorded, and a file could widen its way past the amount
    rule again.

    **Anything that creates commodities or applies payments has to come
    through here or through `begin_currency_declarations`.** What is cleared
    below is process-wide, and one of it is load-bearing: `holdable_unit`
    reads `_PERSISTED_CURRENCY_FRACTION` to decide what figures a book can
    hold, so a reader that reaches `create_commodity` without a reset judges
    this file's amounts against the *previous* file's restated currency. The
    two entry points are the plaintext import (through this) and the beancount
    import (through the other); a third would have to say which it uses.

    Not a defensive check, because there is nowhere honest to put one — the
    state is legitimately empty on a first run and legitimately full a moment
    later. What keeps it true is that both readers are named here.
    """
    _PAYMENTS_THIS_RUN_MADE.clear()
    TRANSACTIONS_A_MEMO_CORRECTED.clear()
    _MEMOS_THE_TRANSACTIONS_STATE.clear()
    _BLOCKS_SETTLING_FROM_A_TRANSACTION.clear()
    _SPLITS_THE_FILES_PAYMENTS_APPLY.clear()
    _POSTINGS_THE_FILE_STATES.clear()
    _TRANSACTIONS_THE_RUN_REFUSED.clear()
    _PERSISTED_CURRENCY_FRACTION.clear()


def begin_currency_declarations() -> None:
    """Forget what the previous run's file restated a currency from.

    For readers that create commodities without going through
    `import_from_file` — the beancount import is one — since that is where the
    plaintext path clears it.
    """
    _PERSISTED_CURRENCY_FRACTION.clear()


#: What GnuCash held for an ISO currency before this run's file restated it.
#:
#: A declared `fraction:` is applied so a book moved between two GnuCash
#: versions stays the book it was — the yen and the won are shipped differently
#: across supported distros — but GnuCash writes an ISO currency by code and
#: looks its fraction up again when reading the book back, so a finer one never
#: survives the save. What the *book* will hold is this, and it is what a
#: booked amount has to fit: judged against the restated commodity instead, a
#: file could widen the rule and then write figures the reopened book could not
#: hold, which `export` then refuses with no way back out.
_PERSISTED_CURRENCY_FRACTION: dict = {}


#: Guids of payment transactions this import created. The duplicate-payment
#: refusal asks whether the book *already* holds the movement a block
#: describes, and "already" means before this run: a payment recorded moments
#: ago from an earlier block in the same file is not money the book had, it is
#: money this file is entering. Two installments of one invoice, same day and
#: same size and same memo, had the second refused against the first — naming
#: a transaction created seconds earlier that appears in no file, and telling
#: the reader to correct a guid to it.
_PAYMENTS_THIS_RUN_MADE: set = set()

#: What this file's **transaction** section states as the memo of each split
#: it writes with a `guid:`. Read once from the file, because whether a
#: transaction is imported at all depends on the strategy — under the
#: default one the book already holds is skipped by guid.
_MEMOS_THE_TRANSACTIONS_STATE: dict = {}

#: How many of this file's `payment:` blocks settle from each transaction.
#: The book cannot answer it while the run is still building: on the run
#: that establishes a shared payment, the second invoice is not posted when
#: the first one's block is read.
_BLOCKS_SETTLING_FROM_A_TRANSACTION: dict = {}

#: The split each of this file's `payment:` blocks applies by
#: `txn_split_guid:`, and the invoice or bill whose block it is, as
#: `(kind, id)`. A transaction is imported before the blocks, so a deposit
#: booked as an invoice's collection, its fee drawing on that invoice, is
#: read while the invoice's lot does not hold the split yet: this is how the
#: fee's check knows the same transaction collects it (Q-051).
_SPLITS_THE_FILES_PAYMENTS_APPLY: dict = {}

#: The posting transaction each of this file's invoices states by
#: `posted_txn_guid:`, as `(kind, id)` to the guid. A book built from a
#: ledger holds the posting, imported with the transactions, before the
#: invoice itself, which comes with the business objects. So a deposit
#: settling an invoice the same file creates is read while no invoice of
#: that id is in the book, and this is where its posting is found (Q-051).
_POSTINGS_THE_FILE_STATES: dict = {}

#: The transactions this file states that have a `guid:`, and each of their
#: splits that does, by its guid, as its block and its transaction's guid.
#: Read where `--atomic` checks the book the file leaves rather than the book
#: half way through it (Q-053).
_TRANSACTIONS_THE_FILE_RESTATES: set = set()
_DRAWS_THE_FILE_STATES: dict = {}
#: Each transaction's guid to the guids of its splits the file states, and,
#: built on first use, each split the file's blocks draw on to the
#: transactions drawing on it (`_what_the_file_draws_on_each_split`).
_SPLITS_THE_FILE_STATES_OF_EACH_TRANSACTION: dict = {}
_WHAT_THE_FILE_DRAWS_ON: Optional[dict] = None

#: Each invoice and bill this file states, as `(kind, id)`, to the
#: transactions its `payment:` blocks state. Kept only where the run applies
#: the blocks: a record the file states and whose blocks state no transaction
#: is one the file states unpaid by any transaction the book holds (Q-053).
_RECORDS_THE_FILE_STATES: dict = {}

#: The payments this run took off an invoice or bill the file states unpaid
#: by them, a sentence each (Q-053).
_PAYMENTS_THE_RUN_TOOK_OFF: list = []

#: The transactions this file states that the run could not import, by guid,
#: with why. A `payment:` block stating one of them finds no transaction in the
#: book, and would otherwise record a payment of its own for money the file
#: says moved in that transaction (Q-051).
_TRANSACTIONS_THE_RUN_REFUSED: dict = {}


def note_a_transaction_the_run_refused(directive, reason: str) -> None:
    """Record that this file's transaction was not imported, so no `payment:` block stands in for it."""
    stated = directive.metadata.get('guid')
    if not _states_a_guid(stated):
        return
    try:
        _TRANSACTIONS_THE_RUN_REFUSED[_normalise_guid(stated)] = reason
    except Exception:
        return


def forget_a_transaction_the_run_refused(directive) -> None:
    """Forget that the run refused this file's transaction, before `--atomic` applies it again (Q-053)."""
    # A guid nothing can parse was never noted, and is the block's own
    # refusal again when it is applied.
    stated = directive.metadata.get('guid')
    if not _states_a_guid(stated):
        return
    try:
        _TRANSACTIONS_THE_RUN_REFUSED.pop(_normalise_guid(stated), None)
    except ValueError:
        return


#: Payment transactions whose memo a `payment:` block corrected this run.
#:
#: A memo is the transaction's, so correcting one leaves the invoice or bill
#: unchanged — and a run whose only change is one of these has to save all
#: the same, and has to say a transaction was updated rather than a record.
#: Counted here because the invoice and bill paths report one line each and
#: this is not news about either.
TRANSACTIONS_A_MEMO_CORRECTED: set = set()


def _sits_in_the_lot(split, wanted) -> bool:
    """True when the split is in the lot `wanted` points at.

    Asked of the split: the lot it says it is in.

    `wanted` is a `qof_pointer`, not a lot, because that is what the caller
    already has and because `GetLotList` yields raw pointers on some builds
    and `GncLot` wrappers on others (finding 17) — comparing pointers is the
    one comparison that means the same thing everywhere.
    """
    split_lot = split.GetLot()
    return split_lot is not None and qof_pointer(split_lot) == wanted


def _everything_the_lot_holds(lot):
    """Every split the lot holds, including any this import put there.

    The lot's own list, which is complete: `_attach_split_to_lot` puts a split
    in a lot with `gnc_lot_add_split`, which lists it there. A receivable
    holds the whole history of the business, so the list is asked rather
    than the account walked.
    """
    return [Split(instance=raw) for raw in lot.get_split_list()]


def mark_splits_orphaned_by_unpost(record) -> None:
    """Note, on each split about to be orphaned, that an unpost orphaned it.

    Call immediately *before* `record.Unpost(False)`, while the lot still
    names the invoice or bill and still lists what settled it. Afterwards
    neither is true: the lot names nothing, and a lot naming nothing is what
    an owner's credit looks like.

    What turns on telling them apart is whether moving a split out spends the
    owner's money. Spending a credit takes the cost basis off the split, since
    the currency went with it; doing that to an orphaned settlement takes a
    cost basis off currency the bank really paid and the book still holds, and the
    export then writes that bank payment as `from_credit:` with no account and
    no date — the money's origin gone from the file.

    The value is this record's guid, so the rebuild that re-imports it can
    pick out the split that was settling *it* rather than one abandoned by
    the unpost of some other invoice or bill.
    """
    # Asked only of a posted record, immediately before it is unposted:
    # `_execute_unpost` reports an unposted one as not posted first, and the
    # importer unposts only a record the book has posted. A posted record has
    # its lot and its posting, and a record the book holds has a guid.
    lot = record.GetPostedLot()
    guid = _swig_invoice_guid_str(record)
    posting_ptr = int(record.GetPostedTxn().instance)
    # Not the lot's own list: a settlement this same import attached is not on
    # it (finding 9), and that is the one most likely to be orphaned — the file
    # settled the invoice and then something else about it forced the rebuild.
    for split in _everything_the_lot_holds(lot):
        parent = split.GetParent()
        # The posting's own split goes with the posting, which unposting
        # deletes. Marking it would write to a split about to cease to exist.
        if parent is None or int(parent.instance) == posting_ptr:
            continue
        metadata = dict(get_custom_metadata(split))
        metadata[ORPHANED_BY_UNPOST_KEY] = guid
        parent.BeginEdit()
        set_custom_metadata(split, metadata)
        parent.CommitEdit()


def is_a_bank_paid_orphan(split) -> bool:
    """Whether an unpost left this split loose and no credit ever paid it.

    The one predicate the whole of Q-035's orphan handling turns on, exported
    so that every reader asks it the same way: the three settlement spellings
    here, and in `use_cases/` the two credit listings and
    `find-orphan-payments`. Spelled out separately in each, the copies drifted
    — one read the mark off a neighbouring transaction's splits and reported a
    bank payment's date and account against a credit's balance.

    Marked, and never `applied_from_credit`: a bank paid it, so it is a
    settlement waiting to be put back rather than the owner's money. A marked
    split that *did* come out of credit is credit still, loose again.
    """
    meta = get_custom_metadata(split)
    if not str(meta.get(ORPHANED_BY_UNPOST_KEY, '')).strip():
        return False
    return as_a_bool(meta.get(APPLIED_FROM_CREDIT_KEY)) is not True


def still_orphaned_by_an_unpost(book, txn_guid: str) -> bool:
    """Whether a transaction still holds a split an unpost left loose.

    `import` hears of an orphan at the unpost that makes it, and a later step
    of the same run can put that settlement back, which takes the mark off
    (`_attach_split_to_lot`). So the warning is printed for the transactions
    still marked once the book is saved. Printed at the unpost, it said a
    payment was orphaned in a run that put the payment back, and in a run that
    was refused and saved nothing.

    **Any split of the transaction, not this record's.** One transaction can
    hold marks from two records — one deposit settling two invoices, each
    unposted — so the blunt question looks wrong beside `_retarget_choices`,
    which reads the guid to find the settlement that was its own. It is not,
    and the reason is worth writing down because the shape that would make it
    wrong cannot arise: a run that unposts a record never also restores that
    record's settlement.

    Only two things reach an importer-side unpost. A file saying `posted:
    none` asks for one out loud, and such a file states no `payment:` block
    at all. Or a `payment:` block fails to pair with what the lot holds — and
    a block that states `txn_guid:`/`txn_split_guid:` is paired on those guids
    alone (`_pair_off_payments`, `_single_payment_matches`: for a retarget
    block "date/amount/memo on the directive aren't authoritative"), so the
    only edit that makes such a block fail to pair is changing the guids,
    which stops it describing the settlement it would have restored. A
    guid-less block pairs on date, amount and memo, and one that no longer
    matches them is a block describing other money, which is why the payment
    it displaces is left orphaned on purpose
    (`inv_001_paid_60_on_the_16th_and_40_on_the_20th.txt`).

    Measured on 5.10: one deposit settling INV-SHARE-A and INV-SHARE-B, B
    unposted so its mark sits on the shared transaction, then A re-imported
    with its payment dated a day later — A reads back `unchanged`, because the
    block states its guids. Scoping this to the record would therefore change
    no run's output, while costing the warning the one thing it is for.
    """
    transaction = _find_transaction_by_guid(book, _normalise_guid(txn_guid))
    return transaction is not None and any(
        _orphaned_from(split) for split in transaction.GetSplitList())


def _orphaned_from(split) -> str:
    """The guid of the invoice or bill whose unpost left this split, or ''.

    The guid is what a rebuild matches on to find the settlement that was its
    own (`_retarget_choices`). Everything else asks only whether the key is
    there at all: whether the money is anybody's *credit* turns on how it was
    paid — `_split_came_from_credit` — and not on whose unpost loosened it. A
    bank-paid orphan is a settlement waiting to be put back for any record at
    all, not only the one it used to settle.
    """
    return str(get_custom_metadata(split).get(ORPHANED_BY_UNPOST_KEY, '')).strip()


def refuse_a_stated_orphan_mark(metadata, where: str) -> None:
    """Refuse a file stating the note an unpost writes for itself.

    The symmetric half of keeping it out of exports. Nothing this tool writes
    puts the key in a file, so a file stating one was either written with it
    by the user or exported from a book edited elsewhere — and either way it asserts something only the
    book can know: that *this* record's unpost left *this* split loose.

    Asked of a transaction's own metadata as well as its splits'. Everything
    that reads the note reads it off a split, so a copy on the transaction
    changes no figure — but it is stored as ordinary metadata and written back
    out, so refusing it on the split alone let the key into a book from a file
    and made the next export produce a file this tool says no file may write.

    Believed, it does the damage the note exists to prevent, twice over. A
    split so marked reads as not an owner's credit, so a settlement genuinely
    spent from a credit keeps a cost basis for currency it no longer holds. Worse,
    a mark naming the invoice or bill is preferred over everything else
    placeable — which is how a rebuild finds its own orphan — so a file could
    pick which of an owner's two credits a record spends, past the guard that
    exists to stop split order deciding that. On a foreign book the two have different
    costs, so it would pick the gain as well.

    Those two blocks and no others, which is what the message says. Stated in
    an account, customer, vendor or invoice block the key is kept as ordinary
    metadata and written back out, and that is consistent rather than broken:
    nothing looks for it there, so it round-trips as the arbitrary text it is.
    A message promising more would send a reader hunting for a refusal they
    are never going to get.
    """
    if ORPHANED_BY_UNPOST_KEY in metadata:
        raise Exception(
            f'{where}: `{ORPHANED_BY_UNPOST_KEY}:` is not a key a file may '
            f'state on a transaction or a split. It is how unposting records '
            f'which invoice or bill it detached a split from, true of one '
            f'book and only until that record is rebuilt, and no export writes it. '
            f'Remove the line; to say a split is an owner\'s money, name the '
            f'owner with `lot_owner:`.')


def refuse_a_stated_brought_in(metadata, where: str) -> None:
    """Refuse a file stating what a split brought in across zero.

    The import reads it from the account's balance on the transaction's date
    and records it itself (Q-047), and the export never writes it. Stated on a
    split the import passes over — a receivable, a payable, a split in the
    book's own currency — it stayed in the book and was believed: a
    receivable's 100.00 USD stating `cost_basis_brought_in: "1.00"` opened a
    cost basis of 1.00, and `--verify-costs` checked it against that 1.00.
    Refused on a transaction as on a split, for the reason
    `refuse_a_stated_orphan_mark` states.
    """
    if COST_BASIS_BROUGHT_IN_KEY in metadata:
        raise Exception(
            f'{where}: `{COST_BASIS_BROUGHT_IN_KEY}:` is not a key a file may '
            f'state. The import reads what a split brought in across zero from '
            f'its account\'s balance on the transaction\'s date, and no export '
            f'writes it. Remove the line.')


def _refuse_to_discard_a_part_sold_balance(split, guid: str,
                                           drawn_elsewhere: Fraction = Fraction(0)) -> None:
    """Refuse to discard a cost basis balance that is below what it brought in.

    `drawn_elsewhere` is what the disposals the file moves onto another cost
    basis drew on this one, under `--atomic` (Q-053): the balance is short by
    it only until their version in the file is applied, so it is no currency
    sold outside the book.

    The difference is currency sold outside this book. A balance a file states
    is authoritative — README says so, and it is how a book holding sales
    this tool never saw gets one — so a deposit that brought in 2,720.00 USD
    and reads 2,000.00 has had 720.00 sold somewhere the book does not record.
    Sales it *does* record are refused a few lines above, by their disposals.

    Discarding such a balance loses the only statement of that 720.00 there
    is, and nothing afterwards can recover it: the split becomes a settlement,
    which is no cost basis, and taking the payment off later opens it at the
    whole 2,720.00 — the book then offering currency that is gone, with every
    check passing, because 2,720.00 is exactly what the split brought in.

    So the link stops, and says what to write if the difference is not
    currency this book should account for.

    A figure that will not parse stops it too, and for the same loss. It is a
    balance somebody wrote, and `cost_basis_balance_of` answers None for it
    exactly as it does for a split that has none — so read alone, that check
    would let the strip delete the text `--verify-costs` is reporting, and a
    later unapply would open the split at its full amount over currency that
    may be sold. `malformed_cost_basis_balance_of` is what tells the two
    apart, and every other reader of a balance in this module asks it.
    """
    unreadable = malformed_cost_basis_balance_of(split)
    if unreadable:
        raise Exception(
            f'linking this payment discards the cost basis on split {guid}, '
            f'and its balance reads {unreadable!r}, which is not a figure. '
            f'How much of that currency is unsold cannot be read, so whether '
            f'discarding the balance loses anything cannot be answered. '
            f'Correct it with `{COST_BASIS_BALANCE_KEY}: "<amount>"` on that '
            f'split, or remove it with `{COST_BASIS_BALANCE_KEY}: $None$`, and '
            f'link the payment again.')
    balance = cost_basis_balance_of(split)
    if balance is None:
        return
    brought_in = abs(numeric_to_fraction(split.GetAmount()))
    if balance + drawn_elsewhere >= brought_in:
        return
    unit = smallest_unit(split)
    currency = split_commodity(split)
    raise Exception(
        f'linking this payment discards the cost basis on split {guid}, and '
        f'its balance is {money_text(balance, unit)} {currency} of the '
        f'{money_text(brought_in, unit)} {currency} it brought in. The '
        f'{money_text(brought_in - balance, unit)} {currency} difference is '
        f'currency sold outside this book, and discarding the balance is the '
        f'only record of it going. State `{COST_BASIS_BALANCE_KEY}: $None$` on '
        f'that split first if that difference is not currency this book '
        f'should account for.')


def _strip_a_settlements_basis(split) -> None:
    """Take the cost-basis keys off a split that is settling an invoice or bill.

    A settlement holds no cost basis: the currency was spent on the invoice, and
    what that record is owed in is its own posting split's business. The same
    rule `_mark_spent_credit` states for a credit that was applied.
    """
    metadata = dict(get_custom_metadata(split))
    if not (COST_BASIS_BALANCE_KEY in metadata
            or COST_BASIS_COST_KEY in metadata):
        return
    remaining = {key: val for key, val in metadata.items()
                 if key not in (COST_BASIS_BALANCE_KEY, COST_BASIS_COST_KEY)}
    # A split is always in a transaction.
    transaction = split.GetParent()
    transaction.BeginEdit()
    set_custom_metadata(split, remaining)
    transaction.CommitEdit()


def _copy_the_orphan_mark(guid: str, residue) -> None:
    """Write on the residue of a divided orphan the mark its source held.

    What the source was, the part left over still is: money a bank paid,
    waiting to be put back. The engine's own carve is handled in
    `_move_basis_across_applied_credit`; this is the division this tool makes
    itself, and the two have to answer alike or the same split gets two
    readings depending on which of them did the dividing.

    Takes the guid rather than the source split, because by the time the
    residue exists the source is in the settled record's lot and the mark has come
    off it — the caller reads it before dividing.
    """
    # Never empty: the one caller passes the mark of a split it has just found
    # to be a bank-paid orphan, and a split is always in a transaction.
    metadata = dict(get_custom_metadata(residue))
    metadata[ORPHANED_BY_UNPOST_KEY] = guid
    transaction = residue.GetParent()
    transaction.BeginEdit()
    set_custom_metadata(residue, metadata)
    transaction.CommitEdit()


def _forget_orphaned_by_unpost(split) -> None:
    """Take the note off a split that is in a lot again.

    Being in a lot is the whole of what makes it no longer an orphan: it is
    settling an invoice or a bill, or it is parked as somebody's credit, and either way
    the unpost that left it loose is answered. Left on, the key would outlive
    what it describes — and a stored key contradicting the book is what half
    this issue is about.
    """
    metadata = get_custom_metadata(split)
    if ORPHANED_BY_UNPOST_KEY not in metadata:
        return
    remaining = {key: val for key, val in metadata.items()
                 if key != ORPHANED_BY_UNPOST_KEY}
    # A split is always in a transaction.
    transaction = split.GetParent()
    transaction.BeginEdit()
    set_custom_metadata(split, remaining)
    transaction.CommitEdit()


def _attach_split_to_lot(split, lot) -> None:
    """Put a split in a lot, listed in the lot's own split list as well.

    The one way this module attaches a split to an existing lot, and it uses
    `gnc_lot_add_split`, never `xaccSplitSetLot`. `xaccSplitSetLot` sets the
    split's lot without adding the split to the lot's list (CLAUDE.md finding
    9), so every reader of "what does this lot hold" misses that split,
    and a book holding one segfaults when it is destroyed, which kept
    `GnuCashRepository.close` from freeing any book.
    `test_c_bindings_are_declared_once.py` refuses a call to it anywhere.

    The split must already be on the lot's account. `gnc_lot_add_split` does
    not attach a split from another account, and says nothing: the split is
    left in no lot (measured by
    `tests/research/whether_a_split_put_in_a_lot_survives_destroying_the_book_probe.py`).
    Every caller first puts the split on the invoice's or bill's posted
    account, or refuses a split that is not on it.

    It is also where an unpost's note comes off: being in a lot is exactly what
    stops a split being an orphan, so every path that ends one ends here.
    Clearing it at the four call sites instead left two of them —
    `txn_split_guid:` and the credit block — holding a key that outlived what
    it described.
    """
    from infrastructure.gnucash.engine import load_gnc_engine
    load_gnc_engine().gnc_lot_add_split(qof_pointer(lot), qof_pointer(split))
    _forget_orphaned_by_unpost(split)


def _refuse_if_nothing_owed(owed: Fraction, kind: str, doc_id: str) -> None:
    """Refuse a payment on an invoice or bill with nothing left to settle.

    Less than nothing counts as nothing: a lot can be past zero already —
    `txn_split_guid:` states a split outright and attaches it without comparing
    it to what is owed — and there is no more for a payment to take there than
    on one settled exactly. Asked before any figure is derived from what is
    owed, because a negative reads as less than nothing everywhere downstream:
    flooring it moves it *up* (`int()` truncates toward zero), so a residual
    computed from it comes out larger than the payment that produced it.
    """
    if owed > 0:
        return
    raise Exception(
        f'{kind} {doc_id}: owes nothing for this payment to settle — what '
        f'is already on it covers it in full. Applying it anyway would '
        f'take its lot past zero, leaving the {kind.lower()} neither '
        f'settled nor open and the money inside its lot where nothing can '
        f'spend it again.')


def _refuse_if_below_the_accounts_unit(owed: Fraction, post_account,
                                       kind: str, doc_id: str) -> Fraction:
    """What a payment can take, refusing when that is nothing. Returns it.

    Asked by both paths that divide a payment, so neither can offer a remedy
    the other then rejects: the bank path used to compute a residual from a
    figure that had floored to nothing, tell the reader to declare the whole
    payment as `prepayment:`, accept that — and then refuse for the sub-unit
    residue at the point of applying it. The two answers now come from one
    place, and the reader is told the real obstacle first.

    Reachable only for a book whose splits are finer than the account they are
    on. A posting and every payment this tool writes are held at the account's
    unit, so what is left between them is a whole number of those units; what
    leaves a finer split behind is a `commodity_scu:` tightened after the fact,
    or a book written by something other than this tool.
    """
    takeable = _takeable_from(owed, post_account)
    if takeable > 0:
        return takeable
    raise Exception(
        f'{kind} {doc_id}: '
        f'{_account_money_str(owed, post_account)} is still owed, '
        f'which is less than the unit this account is kept to, so a '
        f'payment can take nothing from it — settle the last of it '
        f'another way, or set a finer `commodity_scu:` on the account')


def _takeable_from(owed: Fraction, post_account) -> Fraction:
    """How much of `owed` a payment can actually take on `post_account`.

    Floored to the unit the account is kept to, never rounded up: rounding up
    settles more than is owed and takes the lot past zero, where the invoice
    reads neither settled nor open and the owner's money is inside a lot they
    cannot spend from. What the account cannot hold stays owed.

    One function because two places need the same answer and a difference
    between them is invisible: what a payment applies, and what a `prepayment:`
    on that payment is checked against. Measured with them apart, on a
    receivable kept to the tenth — an invoice owed 30.05 and a 50.00
    transaction retargeted onto it — the file was made to declare a residual
    of 19.95, passed, and 20.00 was parked. The figure the file asserts and the
    figure the book holds differed by exactly the rounding the assertion exists
    to catch.
    """
    unit = post_account.GetCommoditySCU() or post_account.GetCommodity().get_fraction()
    return Fraction(int(owed * unit), unit)


def _settle_from_one_split(lib, book, record, existing_tx, counter_split,
                           post_account, lot, owed: Fraction, covering: Fraction,
                           kind: str, doc_id: str, from_credit: bool = False,
                           overpaid_at: Optional[Fraction] = None) -> None:
    """One split covering more than the record owes: settle, park the rest.

    The shape a payment takes whenever more money arrives than an invoice or
    bill is owed — a bank transfer that overpays an invoice, and a credit spent
    on one smaller than itself. Both settle the record with exactly what it owes
    and leave the remainder as the owner's credit, in a lot of their own; each
    caller has already found the split that covers it, and hands it over.

    What is owed is floored to the unit the account is kept to,
    never rounded up: rounding up settles more than is owed and takes the lot
    past zero, where the record reads neither settled nor open and the
    owner's money is inside a lot they cannot spend from. Where less than one
    unit is owed there is nothing to take, and that is said rather than
    written as a split of nothing.

    The credit left behind is currency the book holds and owes back, so it
    opens a cost basis — and where the money came from decides at what cost. A bank
    transfer states none, so the record's own recorded cost prices it; a credit
    already held one of its own, and what is left of it moves across.
    """
    # Nothing owed and something owed but less than a unit both floor to zero,
    # and they are not the same fault. A finer `commodity_scu:` is the remedy
    # for the second and no remedy at all for the first — told to change the
    # account, a reader whose invoice is simply paid would be changing it for
    # a reason that has nothing to do with what is wrong.
    _refuse_if_nothing_owed(owed, kind, doc_id)
    applied = _refuse_if_below_the_accounts_unit(owed, post_account, kind, doc_id)

    # Both halves land on the posted account, so both have to be figures it
    # holds — and what is left is a subtraction from `covering`, which is the
    # split's own amount and need not be a whole number of that account's
    # units. Off a bank feed the split being divided is an Imbalance one, so
    # 50.05 can meet a receivable kept to the tenth: 30.10 settles the
    # receivable and 19.95 is left, which `SetAmount` rounds to 20.00 on its way
    # in. The two halves then sum to 50.10 against the 50.05 that was there,
    # GnuCash answers the difference with an Imbalance split, and the credit
    # parked is not the figure the file asserted.
    #
    # There is no division of such a split that this account can express, so
    # it is refused rather than rounded into one. Moving it whole is
    # untouched: that changes no amount, and a split finer than its account is
    # a state the book already allows.
    unit = post_account.GetCommoditySCU() or post_account.GetCommodity().get_fraction()
    if (covering * unit).denominator != 1:
        raise Exception(
            f'{kind} {doc_id}: the transaction holds '
            f'{_account_money_str(covering, post_account)}, which '
            f'{get_account_full_name(post_account)} cannot hold — its smallest '
            f'unit is {_account_money_str(Fraction(1, unit), post_account)}. '
            f'Dividing it would leave a part this account rounds, so the two '
            f'halves would no longer sum to what the transaction holds. State '
            f'the split\'s guid in `txn_split_guid:` to attach it whole, or set '
            f'a finer `commodity_scu:` on the account.')

    # Read before the division halves the split it is written on.
    basis_keys = ({key: val for key, val in get_custom_metadata(counter_split).items()
                   if key in (COST_BASIS_BALANCE_KEY, COST_BASIS_COST_KEY)}
                  if from_credit else None)

    # Read before the division too, and for the same reason as the cost basis keys
    # above: dividing puts the split into the record's lot, and being in a
    # lot is exactly what stops it being an orphan — `_attach_split_to_lot`
    # takes the mark off on the way. Asked afterwards, the answer is always no
    # and the branch below is unreachable.
    orphan_guid = _orphaned_from(counter_split) if not from_credit else ''
    was_a_bank_paid_orphan = (not from_credit
                              and is_a_bank_paid_orphan(counter_split))

    residue = _retarget_with_prepayment_split(
        lib, book, record, existing_tx, counter_split, post_account, lot,
        applied)

    if from_credit:
        _move_basis_to_residue(residue, basis_keys, covering - applied,
                                book, split_guid(counter_split))
        _mark_spent_credit(counter_split)
    elif was_a_bank_paid_orphan:
        # Dividing a settlement an unpost loosened leaves the rest of that
        # settlement, not a credit. The same rule the engine's own carve
        # follows: the mark goes forward, and no cost basis opens, because a
        # bank-paid orphan holds none — the record it settled holds that on
        # its posting split.
        #
        # Left to the branch below, the residue landed in a fresh owner lot
        # with no mark — listed as a credit, spendable by a `from_credit:`
        # block, exportable as a credit applied with no account and no date —
        # and priced at *this* record's posting rate rather than the rate the
        # money arrived at, which is a gain the customer's money never made.
        _copy_the_orphan_mark(orphan_guid, residue)
    else:
        # The residue is money the book holds and owes back, so it opens a
        # liability cost basis, and the dollars that arrived with it open an
        # asset cost basis on the bank's split — both at the payment's rate,
        # `overpaid_at`, as a payment GnuCash writes is (Q-054). A payment
        # made in the record's own currency states no base-currency figure,
        # so without a rates file the cost is the one the record was recorded
        # at.
        #
        # Written onto the split this returned rather than found by walking
        # the record's lot, which is how the ApplyPayment path finds the
        # splits the engine made. Measured, when a retargeted payment was
        # attached with `xaccSplitSetLot`: that call does not add the split to
        # the lot's split list, so walking the lot never found it, and a
        # foreign-currency invoice overpaid by retarget left its residue with
        # no cost basis at all — the book offering 100.00 USD while its bank
        # held 200.00, and a sale of the rest refused. The split in hand needs
        # no search, however it was attached.
        cost = overpaid_at if overpaid_at is not None else _recorded_cost_of(record)
        if cost is not None:
            record_borrowed_basis(residue, cost)
            _open_the_bank_split_an_overpayment_brought_in(existing_tx, record, cost)


def _move_basis_to_residue(residue, basis_keys, remainder: Fraction,
                            book, spent_guid: str) -> None:
    """Move a divided credit's cost basis onto the part of it that is left, and the
    disposals already drawing on it with the cost basis.

    A credit whose cost basis has no `cost_basis_balance` written on it keeps none:
    reading the residue's amount as its balance would re-open currency that may
    be long gone, and nothing recorded what was already sold from it.

    What is left of the *balance*, not the size of what is left of the split.
    A credit of 50.00 with 40.00 of it already sold has 10.00 available;
    writing the residue its own 20.00 would re-open 10.00 of basis for
    currency the book no longer holds, and every later sale would be measured
    against it.

    A balance that will not parse moves across as it reads. The key is present
    or this branch would not run, so a figure that does not parse is a broken
    one rather than a missing one, and writing the remainder over it would put
    the largest figure the division could produce onto a cost basis nobody can
    vouch for, while destroying the very text `--verify-costs` reports.
    `20,00` for `20.00` would come back as a clean bill of health.
    """
    if not basis_keys:
        # Nothing to move onto the residue, but a sale may still be measured
        # against the split being divided — an older book can hold one whose
        # credit holds neither key — and where the pool continues in the
        # residue that is where the sale draws from. Answered before the
        # return, which is about the keys and not about the sale.
        move_disposals_to_the_new_basis(book, spent_guid, residue)
        return
    metadata = dict(get_custom_metadata(residue))
    metadata.update(basis_keys)
    # Opened and committed outright: the division commits before this runs, so
    # the transaction is always closed here and a guard on whether it is open
    # could only ever take one of its two paths.
    transaction = residue.GetParent()
    transaction.BeginEdit()
    set_custom_metadata(residue, metadata)
    transaction.CommitEdit()
    if COST_BASIS_BALANCE_KEY in basis_keys:
        # Asked of the balance itself, not of whether it is malformed: an
        # empty string satisfies "the key is there" and "it is not
        # malformed" both, while reading back as no balance at all — and
        # `min(None, remainder)` raises part-way through an import. Nothing
        # this tool writes leaves one, but a book another program wrote can.
        was = cost_basis_balance_of(residue)
        if was is not None:
            write_cost_basis_balance(residue, min(was, remainder))
    # The pool moved to the residue, so what was measured against it is
    # measured against the residue. The split the disposals used to state
    # is the record's settlement now, and no cost basis.
    move_disposals_to_the_new_basis(book, spent_guid, residue)


def _mark_spent_credit(split) -> None:
    """Note that this split settled an invoice or bill out of the owner's credit.

    Written down for the same reason the application that produced the block
    wrote it down: nothing about the split afterwards says it came out of
    credit rather than out of a bank.

    What it held as a credit comes off. Its cost basis is gone — the currency
    was spent, and what survived the division took the balance with it — and
    `lot_owner` says a split belongs to an owner's lot, which this one no
    longer does. The export re-derives that line from live lot state, so a
    stale copy is invisible today; a stored key contradicting the book is what
    half this issue is about.

    A sale already measured against the credit is left drawing on this split,
    and that is not a fault to refuse over. Spending a credit is ordinary
    bookkeeping — the credit is money owed back to the owner, not a particular
    pile of currency, so a customer's overpayment settling their next invoice
    in full is the commonest thing a book does, and whether the company
    converted some of that currency in the meantime has no bearing on it.
    Where part of the credit is left the sale goes to the remainder, because
    the pool it drew on continues there. Where none is, the pool ends, and the
    sale's guid matches a cost basis that was consumed rather than one that never
    was: `establishes_cost_basis` says no to both, and `applied_from_credit`
    is what tells them apart.
    """
    # The balance goes and the cost stays. What the currency is worth to sell
    # is the balance, and spending the credit ends that; what it cost is a
    # fact about how it was acquired, which spending it does not change.
    #
    # Keeping the cost is what lets the split be priced again if the record it
    # settles is ever unposted. A credit paid in the record's own currency has
    # no base-currency figure anywhere in its transaction, so a stored cost is
    # the only thing that prices it — stripped here, an unpost handed back a
    # split that was neither a cost basis nor a spent credit, and the sale
    # that drew on it was then reported by `--verify-costs` and written into
    # an export the import refuses, with nothing on the sale a person could
    # correct. A credit priced by its own transaction was unaffected, which is
    # why only the base-currency-paid shape showed it.
    #
    # It does not make this split a cost basis in the meantime: settling a record
    # puts it in that record's lot, and `_is_prepayment` says no to a lot an
    # invoice or a bill owns.
    metadata = {key: val for key, val in get_custom_metadata(split).items()
                if key not in (COST_BASIS_BALANCE_KEY, 'lot_owner')}
    metadata[APPLIED_FROM_CREDIT_KEY] = True
    # As above: both callers reach here with the transaction committed — after
    # a division, or after the whole split was moved into the record's lot.
    transaction = split.GetParent()
    transaction.BeginEdit()
    set_custom_metadata(split, metadata)
    transaction.CommitEdit()


def _retarget_with_prepayment_split(lib, book, record, existing_tx,
                                    counter_split,
                                    post_account, invoice_lot,
                                    invoice_portion: Fraction):
    """Q-015 overpayment-retarget mechanic.

    `counter_split` is for more money than the invoice/bill's remaining
    balance — a bank-side tx that already exists (e.g. imported from QFX) and
    overpays, or a credit named by a `from_credit:` block that is bigger than
    the invoice or bill. We split it into two:

      * the invoice-portion split: re-account to AR/AP, attach to the
        record's posted lot — closes the lot,
      * the prepayment-portion split (new): account = same AR/AP, attach
        to a freshly created lot on the same account — that lot stays
        open as a customer/vendor credit.

    Only the invoice portion is taken as an argument. What is left is the
    split's own amount less that, derived here rather than passed in: two
    figures for one subtraction is one too many in a money path, and a reader
    would fairly assume the caller's was what got parked.

    Which split covers the invoice or bill is the caller's to know — the bank path
    finds it as the side that is not the bank, and a `from_credit:` block
    names it by guid — so there is nothing to search for and no way to fail
    to find it.

    Returns the prepayment split it parked. Handing it back saves the caller
    searching the account for it: whatever cost basis the money had belongs on
    that split, and it is the one split in the book nothing else can name yet.

    Sign handling: the new prepayment split must match the counter-split's
    sign (same direction on AR/AP). For an invoice overpayment the
    counter-split is negative (e.g. -150 on AR); we split into -100 +
    -50. For a bill the counter-split is positive (+150 on AP) → +100 +
    +50.
    """
    from gnucash import Split

    existing_tx.BeginEdit()

    # Reduce the existing counter-split to the invoice-portion (preserving
    # its sign), retarget it to AR/AP, link it to the invoice lot.
    #
    # The part that settles the receivable reaches the smallest unit of the
    # account it lands on — hundredths for CAD, whole units for JPY — through
    # GnuCash's own rounding, which sends a half away from zero. Going through
    # a float and Python's `round` instead lands an exact half-cent on the
    # nearest *even* cent and puts the difference into the prepayment credit,
    # where nothing later reconciles it.
    #
    # What is left is the exact difference, not that figure rounded again, so
    # the two halves sum to what was there whatever denominator the split was
    # stored at — an SCU tightened after the fact, or a value written at
    # thousandths. A split whose amount this account cannot express at all is
    # refused before reaching here, by `_settle_from_one_split`.
    post_scu = post_account.GetCommoditySCU() or post_account.GetCommodity().get_fraction()
    whole_amount = abs(numeric_to_fraction(counter_split.GetAmount()))
    invoice_signed = to_money(invoice_portion, post_scu)
    remainder = whole_amount - numeric_to_fraction(invoice_signed)
    prepay_signed = GncNumeric(int(remainder.numerator), int(remainder.denominator))
    if counter_split.GetAmount().negative_p():
        invoice_signed = invoice_signed.neg()
        prepay_signed  = prepay_signed.neg()

    # A value is not an amount wherever the split's commodity is not the
    # transaction's currency: 100.00 USD settled into a CAD book is worth
    # 137.00 CAD, and dividing 40/60 has to divide the value 54.80/82.20 or
    # the transaction stops balancing. The share the amounts take decides it,
    # and what is left takes the difference exactly, so the two halves always
    # sum to what was there.
    whole_value = abs(numeric_to_fraction(counter_split.GetValue()))
    if whole_amount and whole_value != whole_amount:
        currency = existing_tx.GetCurrency()
        value_unit = currency.get_fraction() if currency is not None else post_scu
        taken = numeric_to_fraction(to_money(
            whole_value * abs(numeric_to_fraction(invoice_signed)) / whole_amount,
            value_unit))
        left = whole_value - taken
        invoice_value = to_money(taken, value_unit)
        prepay_value = to_money(left, value_unit)
        if counter_split.GetAmount().negative_p():
            invoice_value = invoice_value.neg()
            prepay_value = prepay_value.neg()
    else:
        invoice_value, prepay_value = invoice_signed, prepay_signed

    counter_split.SetAmount(invoice_signed)
    counter_split.SetValue(invoice_value)
    lib.xaccSplitSetAccount(int(counter_split.instance), int(post_account.instance))
    _attach_split_to_lot(counter_split, invoice_lot)

    # Create the prepayment split on the same tx, on the same AR/AP account,
    # in a brand-new lot on that account.
    new_split = Split(book)
    new_split.SetParent(existing_tx)
    new_split.SetAccount(post_account)
    new_split.SetAmount(prepay_signed)
    new_split.SetValue(prepay_value)
    new_split.SetMemo(counter_split.GetMemo() or '')

    new_lot_ptr = lib.gnc_lot_new(int(book.instance))
    lib.xaccAccountInsertLot(int(post_account.instance), new_lot_ptr)
    lib.gnc_lot_add_split(new_lot_ptr, int(new_split.instance))

    # The residual is the record owner's credit; attach the owner so the lot is
    # owner-attached and visible to the open_prepayment summary / find-prepayments.
    _attach_record_owner_to_lot(lib, record, new_lot_ptr)

    existing_tx.CommitEdit()
    return new_split


_BUSINESS_GENERATED_META = {BUSINESS_GENERATED_KEY: True}


def _attach_existing_tx_as_posted(invoice_or_bill, existing_tx, ar_ap_account,
                                   post_date, due_date, memo, accumulate,
                                   book, kind: str, id_: str) -> None:
    """Wire an already-imported transaction as the invoice/bill's posted tx,
    bypassing `PostToAccount`. Mirrors what `gncInvoicePostToAccount` does
    internally so the result is indistinguishable to the rest of GnuCash:

      1. Create a fresh GncLot on the AR/AP account.
      2. Override the tx description to the declared memo (matches what
         the existing PostToAccount path does immediately after posting)
         and mark the tx as business-generated in custom KVP.
      3. Attach the tx's single AR/AP-side split to the lot.
      4. gncInvoiceAttachToTxn / AttachToLot — bidirectional wiring of
         tx ↔ invoice and lot ↔ invoice KVP backrefs PLUS the invoice's
         posted_txn / posted_lot pointers (so explicit SetPostedTxn /
         SetPostedLot would trip `'invoice->posted_txn == NULL'` /
         `posted_lot == NULL` assertions and must NOT be called).
      5. gncInvoiceSetPostedAcc, `Invoice.SetDatePosted` and
         `Transaction.SetDateDue` populate the remaining posting fields. The
         two dates go through the wrapper classes with a `datetime`, because
         the raw `gnucash_core_c` calls take a time64 that only GnuCash 4 and
         later read as one (CLAUDE.md finding 20).
         `gncInvoice` has no public date_due setter — `gncInvoiceGetDateDue`
         reads through to `xaccTransRetDateDue(posting_txn)`, so we set
         due-date on the *transaction* the same way
         `gncInvoicePostToAccount` does internally.

    Invariants:
      * Posting txs always have exactly ONE AR/AP-side split — GnuCash's
        `PostToAccount` collapses AR/AP into a single split regardless of
        the `accumulate` flag (`accumulate` only affects the income/expense
        side: True = one income split per income/expense account, False =
        one per entry). We assert this on the linked tx and refuse to
        attach a malformed one rather than silently leaving extra AR/AP
        splits orphan.
      * `accumulate` is accepted for API parity with PostToAccount but is
        not used here — the splits are already in the existing tx as
        authored by the user.
    """
    import gnucash.gnucash_core_c as _gc
    from gnucash import GncLot

    # Both callers found `existing_tx` before calling this, and call it only
    # where they did.
    ar_ap_acct_inst = int(ar_ap_account.instance)
    ar_ap_splits = []
    for sp in existing_tx.GetSplitList():
        account = sp.GetAccount()
        if account is not None and int(account.instance) == ar_ap_acct_inst:
            ar_ap_splits.append(sp)
    if not ar_ap_splits:
        raise ValueError(
            f'{kind} "{id_}": linked posted tx '
            f'{existing_tx.GetGUID().to_string()} has no split for the '
            f'declared posting account {get_account_full_name(ar_ap_account)!r}'
        )
    if len(ar_ap_splits) > 1:
        raise ValueError(
            f'{kind} "{id_}": linked posted tx '
            f'{existing_tx.GetGUID().to_string()} has '
            f'{len(ar_ap_splits)} splits in {get_account_full_name(ar_ap_account)!r} '
            f'but a posting tx must have exactly one AR/AP-side split '
            f'(GnuCash collapses AR/AP into a single split regardless of '
            f'the `accumulate` flag). Author the tx with one AR/AP split '
            f'totalling the invoice/bill amount.'
        )
    ar_ap_split = ar_ap_splits[0]

    # Step 1: fresh lot in the AR/AP account (pure SWIG — keeps ctypes
    # ↔ SWIG bridging out of the lot lifecycle, which is sensitive on
    # Ubuntu per docs/DEBUGGING_GNUCASH_BINDINGS.md).
    lot = GncLot(book)
    _gc.xaccAccountInsertLot(ar_ap_account.instance, lot.instance)

    # Step 2-3: override description, plant the business_generated KVP in
    # custom KVP (not Notes — Notes is a user-visible field), set
    # due-date on the posting tx (where gncInvoiceGetDateDue reads it
    # from), attach AR/AP split to lot. Merge — don't replace — the KVP
    # so any user-authored custom keys on the standalone-imported tx
    # survive: set_custom_metadata overwrites the whole `plaintext_meta`
    # slot.
    existing_tx.BeginEdit()
    existing_tx.SetDescription(memo)
    existing_custom = get_custom_metadata(existing_tx) or {}
    existing_custom.update(_BUSINESS_GENERATED_META)
    set_custom_metadata(existing_tx, existing_custom)
    existing_tx.SetDateDue(due_date)
    _attach_split_to_lot(ar_ap_split, lot)
    existing_tx.CommitEdit()

    # Step 4-5: wire invoice's posted_* properties and KVP backrefs.
    inv_inst = invoice_or_bill.instance
    invoice_or_bill.BeginEdit()
    _gc.gncInvoiceAttachToLot(inv_inst, lot.instance)
    _gc.gncInvoiceAttachToTxn(inv_inst, existing_tx.instance)
    _gc.gncInvoiceSetPostedAcc(inv_inst, ar_ap_account.instance)
    invoice_or_bill.SetDatePosted(post_date)
    invoice_or_bill.CommitEdit()


ACCT_TYPE_MAP = {
    "Asset": ACCT_TYPE_ASSET,
    "Other Assets": ACCT_TYPE_ASSET,         # README wording for a plain asset
    "Bank": ACCT_TYPE_BANK,
    "Expense": ACCT_TYPE_EXPENSE,
    "Expenses": ACCT_TYPE_EXPENSE,           # natural plural
    "Income": ACCT_TYPE_INCOME,
    "Equity": ACCT_TYPE_EQUITY,
    "Credit Card": ACCT_TYPE_CREDIT,
    "Liability": ACCT_TYPE_LIABILITY,
    "Mutual Fund": ACCT_TYPE_MUTUAL,
    "Accounts Payable": ACCT_TYPE_PAYABLE,
    "A/Payable": ACCT_TYPE_PAYABLE,          # GnuCash internal short form
    "Payable": ACCT_TYPE_PAYABLE,            # natural form
    "Accounts Receivable": ACCT_TYPE_RECEIVABLE,
    "A/Receivable": ACCT_TYPE_RECEIVABLE,    # GnuCash internal short form
    "Receivable": ACCT_TYPE_RECEIVABLE,      # natural form
    "Stock": ACCT_TYPE_STOCK,
    "Cash": ACCT_TYPE_CASH,
    # GnuCash's own, for a book with "Use Trading Accounts" on: the export
    # writes these accounts under this type, and refused, a trading-accounts
    # book's own export would not import back into it.
    "Trading": ACCT_TYPE_TRADING,
}


def create_tax_table_entry(book, account, amount_percent):
    from gnucash.gnucash_core_c import (
        GNC_AMT_TYPE_PERCENT,
        gncTaxTableEntryCreate,
        gncTaxTableEntrySetAmount,
        gncTaxTableEntrySetType,
    )
    raw = gncTaxTableEntryCreate()
    gncTaxTableEntrySetType(raw, GNC_AMT_TYPE_PERCENT)
    # A rate reaches five decimal places through GnuCash's own rounding: `5.375`
    # is 43/8, stored as 537500/100000 rather than whatever the nearest binary
    # float happens to be.
    amount = to_money(Fraction(str(amount_percent)), 100000)
    gncTaxTableEntrySetAmount(raw, amount.instance)
    gncTaxTableEntrySetAccount(raw, account.instance)
    return TaxTableEntry(instance=raw)


def _write_named_address(owner, md: dict) -> None:
    """The address lines the block names, and only those.

    An absent key is not an instruction. This is the convention the
    transaction and split paths have always kept — `if 'notes' in metadata`
    before writing notes — and the owner paths did not: they wrote
    `SetAddr1(md.get('addr1', ''))`, so a block naming only what it was
    correcting emptied everything it did not name. Which is most blocks: a
    person editing a name writes the name, a printed invoice states a partial
    owner block, an export taken before a field existed has none at all.

    Clearing is still possible and is said rather than implied: `addr[0]: ""`
    is present, and empties.

    A line past the fourth is refused. A `GncAddress` has four fields and no
    fifth, so there is nothing to set it on — and the alternative, which is
    what used to happen to any key the address did not claim, is that it
    becomes custom metadata: round-tripping through the ledger perfectly while
    never reaching the address, so the file says five lines and the printed
    invoice shows four. Only the book's own `company` address is free of the
    limit, its lines being one string rather than four fields.
    """
    addr = owner.GetAddr()
    setters = (addr.SetAddr1, addr.SetAddr2, addr.SetAddr3, addr.SetAddr4)
    for index, value in named_address_lines(md).items():
        if index >= OWNER_ADDRESS_LINES:
            raise ValueError(
                f'{address_key(index)!r} is beyond the address — a customer '
                f'or vendor address holds four lines, {address_key(0)!r} to '
                f'{address_key(OWNER_ADDRESS_LINES - 1)!r}. Only the book\'s '
                f'own `company` address takes more')
        setters[index](value)
    if 'email' in md:
        addr.SetEmail(md['email'] or '')


def _named_address_matches(owner, md: dict) -> bool:
    """Whether the address lines the block names are what the owner holds.

    Only the named ones, for the reason `_write_named_address` states: what a
    block does not mention, it is not asking to change, so it cannot be a
    reason to call the owner out of date either.
    """
    addr = owner.GetAddr()
    getters = (addr.GetAddr1, addr.GetAddr2, addr.GetAddr3, addr.GetAddr4)
    for index, value in named_address_lines(md).items():
        if index >= OWNER_ADDRESS_LINES or value != getters[index]():
            return False
    return not ('email' in md and (md['email'] or '') != addr.GetEmail())


def _refuse_bracketed_keys(md: dict, known) -> None:
    """No block mints a bracketed key of its own.

    Every path that turns a block's keys into custom metadata passes through
    here, because the rule is the format's rather than any one block's: an
    index in brackets names a line of a list, the address is the only list,
    and a key outside it that wears one would take a name the next
    list-valued key needs. See `refuse_an_index_on_a_key_that_has_no_list`.
    """
    for key in md:
        if key not in known:
            refuse_an_index_on_a_key_that_has_no_list(key)


def _custom_keys_to_store(md: dict, known: frozenset) -> dict:
    """The custom keys a block names, ready to store on a new object.

    Only `$None$` removes a key, and on a create there is nothing to remove,
    so a key stated `$None$` does not appear. `key: ""` is stored as the empty
    text, on a create as on an update, so the same line builds the same book
    whichever book it meets.

    `_merge_custom_metadata` is the same rule where there is something to
    remove.
    """
    _refuse_bracketed_keys(md, known)
    return {k: v for k, v in md.items()
            if k not in known and not removes_the_key(v)}


def _merge_slot_keys_named(obj, md: dict, known: frozenset) -> None:
    """Merge the custom keys a block names onto what `obj` already holds.

    As `_merge_custom_metadata` does for an owner, an invoice or a bill, without the
    `BeginEdit`/`CommitEdit` bracket: a split has neither, and is edited
    through the transaction that owns it — which the caller has open.
    """
    _refuse_bracketed_keys(md, known)
    named = {k: v for k, v in md.items() if k not in known}
    if not named:
        return
    held = get_custom_metadata(obj) or {}
    for key, value in named.items():
        if removes_the_key(value):
            held.pop(key, None)
        else:
            held[key] = value
    set_custom_metadata(obj, held)


def _merge_custom_metadata(obj, md: dict, known: frozenset) -> None:
    """The custom keys the block names, merged onto what the object holds.

    Same rule as the address, and for the same reason: a block that names no
    custom key is not asking for the slot to be emptied — a printed invoice
    states one, and so does a person correcting a name. Replacing the slot
    wholesale made every partial block a delete.

    A key is removed only by stating it `$None$`, as a company block removes
    one. A key stated `""` holds the empty text, and `#None` is the null
    value; both are stored. Removing it by leaving the line out cannot be told
    from never having mentioned it.
    """
    _refuse_bracketed_keys(md, known)
    named = {k: v for k, v in md.items() if k not in known}
    held = get_custom_metadata(obj) or {}
    # Only for the objects that *have* an address. This helper serves
    # transactions, invoices and bills too, and none of those owns an address
    # — their known-key sets name none — so on one of them `addr1` is an
    # ordinary custom key the reader chose, and reading it as a line of an
    # address deleted it when a block happened to name `addr[0]`, for an
    # object with no address at all. Parsing it at all was wrong there too: a
    # transaction key spelled with a wild index was refused for asking too
    # much of an address the transaction does not have.
    has_address = any(is_address_key(k) for k in known)
    named_lines = named_address_lines(md) if has_address else {}
    # A key that has since become a field of its own leaves the slot — but
    # only once the block has stated it, because until then the slot is the
    # only copy the book has. A book written before vendors had address
    # setters keeps `addr1` there and has nothing on the field; dropping it
    # unasked would lose the address outright, and writing the field from it
    # unasked would put back a line the reader had just deleted. Stated, the
    # writer above has set the field, so the slot copy is the stale one — and
    # it is the one the parser keeps when both are written, which is what
    # reverted an address changed in GnuCash.
    #
    # An address line is matched by the line it names rather than by the key,
    # because the two spellings name the same line: a block saying `addr[0]`
    # supersedes a slot still holding `addr1`, and matching the key alone left
    # the stale copy behind for every block written since the index moved into
    # brackets — which is every block this tool writes.
    def _superseded(key):
        if has_address and is_address_key(key):
            return address_line_index(key) in named_lines
        return key in known and key in md

    kept = {k: v for k, v in held.items() if not _superseded(k)}
    if not named and kept == held:
        return
    for key, value in named.items():
        if removes_the_key(value):
            kept.pop(key, None)
        else:
            kept[key] = value
    obj.BeginEdit()
    set_custom_metadata(obj, kept)
    obj.CommitEdit()


def _move_slot_keys_that_became_fields(obj, known: frozenset) -> bool:
    """Put a key the slot still holds onto the field it has since become.

    The shipped release filed a bill's `notes:` and `billing_id:` beside the
    object, because they had no setter then. They have one now, so every book
    written by it holds a stale copy — and a comparison that reads the field
    answers "different" on every run, whatever the file says.

    Migrated here rather than by rebuilding the record, which is what
    reporting the difference used to mean. A posted invoice or bill judged
    different is unposted and built again, and unposting one whose settlement drew a cost
    basis down is refused outright: measured, `bill 'BILL-USD-FROM-HKD' cannot
    be unposted`, on the very ledger the book was built from — a file that
    could not be imported at all, with the only way out being to delete a line
    from it.

    Moving it is not a change to the record: the value is the one the book
    already held, put where this version keeps it. What the file says is
    compared afterwards, against the field, exactly as for a book this version
    wrote.
    """
    # Only the keys there is somewhere to move to. Taking every known key out
    # of the slot would delete one this has no setter for — the value gone
    # from where it was and never written where it belongs. `notes` and
    # `billing_id` are the two that became fields; a known key with no setter
    # is left exactly where it is, which is at worst the state before this
    # function existed.
    setters = {'notes': 'SetNotes', 'billing_id': 'SetBillingID'}
    held = get_custom_metadata(obj) or {}
    movable = {key: value for key, value in held.items()
               if key in known and key in setters and value}
    if not movable:
        return False
    obj.BeginEdit()
    for key, value in movable.items():
        getattr(obj, setters[key])(value)
    set_custom_metadata(obj, {k: v for k, v in held.items()
                              if k not in movable})
    obj.CommitEdit()
    # Said so, because it is a change to the book and the run has to save for
    # it. Reported as `unchanged` — which the record is, against its file —
    # the move happened in memory and was dropped on session end, so the next
    # run did it again and the migration never finished.
    return True


def _named_custom_metadata_matches(obj, md: dict, known: frozenset) -> bool:
    """Whether the custom keys the block names are what the object holds.

    `$None$` and `""` both say the key is gone, so a key either states is
    unchanged where the object holds none. `#None` is the null value, which
    the object holds only where the key is there holding null.
    """
    named = {k: v for k, v in md.items() if k not in known}
    held = get_custom_metadata(obj) or {}
    # A slot still holding a key that has since become a field of its own is
    # out of date whatever the file says. `_move_slot_keys_that_became_fields`
    # puts it where it belongs before this is asked, so anything left here is
    # a key with no field to move to.
    if any(key in known and key in md for key in held):
        return False
    for key, value in named.items():
        if removes_the_key(value):
            if key in held:
                return False
        elif key not in held or not same_value(held[key], value):
            return False
    return True


def _refuse_a_record_that_would_lose_its_lines(
        existing, directive: 'PlaintextDirective', entry_type, kind: str,
        oid: str) -> None:
    """A block with no lines, against an invoice or bill that has some.

    An invoice or bill is rebuilt from its block — the file is the source of
    truth for the lines, which is what lets a person correct one by editing it.
    What was missing is any way to tell "the writer restated one line" from
    "the writer's file stops here": a block truncated after the three fields
    read unconditionally still parses, and rebuilding from it unposted the
    record — destroying the posting transaction and orphaning its payments —
    and left it with no lines at all.

    Only when there is something to lose. Creating one with no lines is
    still allowed, because nothing is destroyed by it, and a tax table has
    refused the same shape all along.
    """
    if existing is None:
        return
    if any(c.type == entry_type for c in directive.children):
        return
    held = list(existing.GetEntries())
    if not held:
        return
    raise Exception(
        f'{kind} {oid!r} has no lines in this file and {len(held)} '
        f'in the book. A {kind} is rebuilt from its block, so importing this '
        f'would unpost it and leave it empty — which is what a file cut short '
        f'looks like. State the lines, or remove the block to leave the '
        f'{kind} alone.')


def _refuse_a_changed_currency(existing, directive: 'PlaintextDirective',
                               kind: str, oid: str) -> None:
    """A `currency:` that is not the one the book has for this object.

    The key is required on every one of these blocks and written back by every
    export, so it reads as a field like any other — and it was neither
    compared nor applied on an object the book already held. The edit reported
    `unchanged`, the book kept the currency the object was created with, and
    the next export wrote that currency back over it: the ledger and the book
    disagreeing for good, with the ledger losing and nothing said.

    Refused rather than applied, because it is not a field. An owner's
    currency is the one their invoices and bills are created in, and a posted
    invoice's is what its receivable splits are denominated in, so changing one
    means creating them again — a decision, and one this tool will not take
    from a one-word edit. Those are two different sentences, and the refusal
    picks the one that fits `kind` rather than blurring them into a third
    that fits neither.
    """
    if existing is None:
        return
    held = existing.GetCurrency()
    stated = (directive.metadata.get('currency') or '').strip()
    if held is None or not stated or held.get_mnemonic() == stated:
        return
    # An owner's currency and a record's are the same field and mean two
    # different things, so one sentence cannot say both: an owner is not
    # created in a currency, its invoices and bills are, and telling a reader
    # to "create the new ones under an invoice" is no instruction at all.
    if kind in ('customer', 'vendor'):
        what = (f'what a {kind}\'s invoices and bills are created in')
        remedy = f'create the new ones under a {kind} in {stated}'
    elif kind == 'employee':
        what = 'what an employee\'s expense vouchers are created in'
        remedy = f'create the new ones under an employee in {stated}'
    else:
        what = f'what this {kind}\'s lines and its posting are denominated in'
        remedy = f'create a new {kind} in {stated}'
    raise Exception(
        f'{kind} {oid!r} is in {held.get_mnemonic()} in this book and the '
        f'file says {stated}. A currency is {what}, so it is not changed by '
        f'editing the word: {remedy}, or put {held.get_mnemonic()} back.')


def _record_text_matches(record, md: dict) -> bool:
    """Whether a record's `billing_id:` and `notes:` are what the block says.

    One function, because it is asked in three places — the invoice
    comparison, the bill comparison, and the unpost fast path — and written
    three times they disagreed: two read an absent key as the empty string
    while the writers set the field only when the block names it, so a block
    that omits `notes:` could never match an invoice that has them and never
    converge either. Every re-import then unposted the invoice, destroyed its
    posting, orphaned the payments, and built it again.

    `services/plaintext_blocks.record_text_lines` is the writing half of the
    same pair.

    Through `held_value`, which reads the field and falls back to the slot
    beside the object. The shipped release filed a *bill's* `notes:` and
    `billing_id:` there — they were not known bill keys, so `GetNotes()` on
    such a bill is empty — and reading the field alone answered "different" on
    every run for every book written by it. A posted bill judged different is
    rebuilt, rebuilding unposts it, and unposting one whose settlement drew a
    cost basis down is refused: measured, `bill 'BILL-USD-FROM-HKD' cannot be
    unposted`, on the ledger the book was built from. The way out was deleting
    a line from a file this tool wrote, and the message did not say so.

    The migration still happens — the writers set the field, so the first
    import that touches the record moves it — this only stops the move
    needing an unpost to get there. The address keys took this fallback first;
    an invoice's own text is twenty lines away in the same file and did not.
    """
    if 'billing_id' in md and held_value(
            record, record.GetBillingID(), 'billing_id') != md['billing_id']:
        return False
    return not ('notes' in md and held_value(
        record, record.GetNotes(), 'notes') != md['notes'])


def _customer_matches_directive(customer, directive: 'PlaintextDirective') -> bool:
    """Return True if the customer's persisted state equals the directive.

    Used by Q-010 to distinguish 'unchanged' (no-diff re-import) from
    'updated' (a real mutation passed through). Compares only persisted
    fields — the same set that `import_customer` writes — so two views of
    the *same* on-disk customer (after a save+reload cycle) compare equal.
    """
    md = directive.metadata
    if customer.GetName() != md['name']:
        return False
    # Only what the block names, matching what `import_customer` writes: a
    # field the file does not mention is not a reason to call the customer out
    # of date, because nothing would be done about it.
    if not _named_address_matches(customer, md):
        return False
    if 'active' in md and bool(customer.GetActive()) != _is_active(
            md, 'a customer block'):
        return False
    return _named_custom_metadata_matches(
        customer, md, KNOWN_CUSTOMER_METADATA_KEYS)


def _vendor_matches_directive(vendor, directive: 'PlaintextDirective') -> bool:
    """Return True if the vendor's persisted state equals the directive (Q-010).

    The address included, as the customer comparison has always done: read
    without it, a vendor whose address the ledger had changed answered
    "already matches", so the run reported `unchanged` and the move was
    dropped.
    """
    md = directive.metadata
    if vendor.GetName() != md['name']:
        return False
    if not _named_address_matches(vendor, md):
        return False
    if 'active' in md and bool(vendor.GetActive()) != _is_active(
            md, 'a vendor block'):
        return False
    return _named_custom_metadata_matches(
        vendor, md, KNOWN_VENDOR_METADATA_KEYS)


def _employee_matches_directive(employee, directive: 'PlaintextDirective') -> bool:
    """Whether the employee already holds every field the block states (Q-060)."""
    md = directive.metadata
    if employee.GetName() != md['name']:
        return False
    if 'username' in md and (employee.GetUsername() or '') != str(md['username']):
        return False
    for key, getter in (('rate', employee.GetRate), ('workday', employee.GetWorkday)):
        if key in md and numeric_to_fraction(getter()) != Fraction(str(md[key])):
            return False
    if 'credit_card_account' in md:
        card = employee_credit_card_account(employee)
        if card is None or get_account_full_name(card) != md['credit_card_account']:
            return False
    if not _named_address_matches(employee, md):
        return False
    if 'active' in md and bool(employee.GetActive()) != _is_active(
            md, 'an employee block'):
        return False
    return _named_custom_metadata_matches(
        employee, md, KNOWN_EMPLOYEE_METADATA_KEYS)


def _a_word_gnucash_knows(table: dict, word, key: str, where: str) -> int:
    """The engine value for `word`, or a refusal naming what is allowed.

    Refused rather than passed through: the setters take any integer, and a
    value GnuCash has no name for is warned about on every read
    (`asked to translate unknown amount type 0`) and silently rewritten on
    save — an entry written with 0 came back as 2. A file naming a word this
    project does not know would therefore import as a *different* discount
    from the one it asked for, which is worse than not importing at all.

    `str(word)` because a bare number in a file arrives as an `int`:
    `decode_value_from_string` reads `payment_type: 1` as the integer 1, and
    the same refusal has to answer it. Left as it came, the lookup raised
    `'int' object has no attribute 'strip'` and the run reported that instead
    of the two words the key takes.
    """
    known = table.get(str(word).strip().lower())
    if known is None:
        raise ValueError(
            f'{key}: "{word}" is not one of {", ".join(sorted(table))} '
            f'on {where}')
    return known


_TRUTHY_STRINGS = TRUE_SPELLINGS


def _a_yes_or_no(value, key: str, where: str) -> bool:
    """True or false, or a refusal naming the key and both spellings.

    Every boolean this format has is read here, so a typo gets one
    answer wherever it lands. Read as "not one of the falsy words" — which is
    how most of them were read — a typo went through as **true**, the costly
    direction on every key that has one: `billable: "maybe"` re-billed a line
    to a customer, and `auto_apply_credit: "maybe"` spent the owner's credit
    against an invoice the file never asked to settle that way. Beside them
    `taxable: "maybe"` compared against the string `true` and read as false, and
    `payment_type: "maybe"` was refused by name, so one word had three answers
    depending on which key it landed in.
    """
    word = str(value).strip().lower()
    if word in _TRUTHY_STRINGS:
        return True
    if word in _FALSY_STRINGS:
        return False
    raise ValueError(
        f'{key}: "{value}" is neither true nor false on {where}. '
        f'It takes {", ".join(sorted(_TRUTHY_STRINGS))} or '
        f'{", ".join(sorted(_FALSY_STRINGS))}')


def _correct_payment_memos(record, directive, book) -> None:
    """Write a payment block's `memo:` onto the transaction it states.

    **The memo is not the invoice's or the bill's.** `ApplyPayment` puts it on the payment
    transaction's splits, so changing it changes that transaction and nothing
    about the invoice or bill has moved.

    **This writes to the book before the record's own refusals run**, and
    what makes that safe is not local: `import_business_objects` re-raises
    every per-directive failure and `cli/import_cmd.py` re-raises past
    `repo.save()`, so a file refused for editing a posted invoice saves
    nothing at all, this memo included. The transaction path earns the same
    guarantee itself — every refusal before `BeginEdit` — because its errors
    *are* collected and the run saves around them. If an invoice's or bill's errors
    ever become collectable too, this has to move behind the refusals rather
    than in front of them.

    Nothing wrote it at all before. A block naming `txn_guid:` matches the
    payment on that guid alone — `_single_payment_matches` returns True there
    and reads no further — so a corrected memo made the record match, the
    run reported `unchanged`, and the correction was dropped without a word.
    Measured: `Updated: 0`, "Nothing to import", and the book still holding
    the old wording.

    Only for a block stating its transaction. A memo is otherwise part of what
    says *which* payment a block describes — two customers paying 100.00 into
    one account on one day are told apart by it — so a block whose memo has
    changed matches no payment at all. One stating its transaction matches
    exactly that one, whatever the memo says.

    **A `Transaction` directive names it as surely as `txn_guid:` does**, and
    is read here for that reason. Selecting on the key alone, a grouped block
    was skipped entirely: it writes `Transaction`/`PaymentSplit` *instead of*
    `txn_guid:` + `txn_split_guid:`, so `metadata.get('txn_guid')` is None and
    the loop `continue`d past it. Its slots are then paired by split guid
    alone, so `_single_payment_matches` — the comparison that would otherwise
    report the record changed and rebuild it — never ran either. A corrected
    memo on a two-split payment therefore read back `unchanged`, with the book
    keeping the old wording: the same failure this function exists to end,
    for the one shape it did not select.

    **One payment, one memo, every split it names.** A grouped block is one
    payment made of several settlements, and its `memo:` is the payment's, so
    it goes on all of them. The bank split follows only where one split is
    named: shared between two settlements, it is neither's to reword, which is
    the rule a payment settling several records already follows.
    """
    for child in directive.children:
        if child.type != DirectiveType.PAYMENT:
            continue
        block_txn, block_splits = the_settlement_a_block_states(child)
        named = block_txn or child.metadata.get('txn_guid')
        stated = child.metadata.get('memo')
        if not named or stated is None:
            continue
        transaction = _find_transaction_by_guid(book, _normalise_guid(named))
        if transaction is None:
            continue
        # Only a payment of this record's, so a file cannot rename a
        # transaction it merely names.
        if not _settles_this_record(record, transaction):
            continue
        if len(block_splits) > 1:
            claimed = []
            for guid in block_splits:
                wanted = _normalise_guid(guid)
                found = next(
                    (split for split in transaction.GetSplitList()
                     if split_guid(split) == wanted), None)
                if found is not None:
                    claimed.append(found)
            # The payment's memo, on every settlement it is made of — but only
            # where they already agree. A block states one `memo:` and cannot
            # state two wordings, so where the splits it applies word themselves
            # differently that line is the export's view of the first rather
            # than a correction to all of them: written to every one it
            # flattened the rest away, and the next export converged on the
            # flattened shape. The block wins over the transaction section
            # where the two disagree, so the section's copy does not save
            # them. Said rather than done in silence, as the bank split's own
            # wording is a few lines below.
            worded = {split.GetMemo() or '' for split in claimed}
            if len(worded) > 1:
                _echo_note(
                    f'note: the payment block stating {stated!r} applies '
                    f'{len(claimed)} splits that word themselves differently '
                    f'({", ".join(sorted(repr(one) for one in worded))}) — '
                    f'one block states one memo, so none was written. '
                    f'Correct them on the transaction\'s own splits.')
                continue
            # No counterpart: the bank split is shared between them, so it is
            # neither one's to reword.
            for split in claimed:
                _write_the_payment_memo(transaction, split, stated, None)
            continue
        target = _the_split_a_block_states(transaction, child.metadata,
                                           record, block_splits[0]
                                           if block_splits else None)
        if target is None:
            continue
        if _the_block_is_stating_the_bank_splits_memo(
                transaction, target, child.metadata, stated):
            # Said, not dropped in silence. This is the one wording a
            # person cannot write on a settling split — it is how a ledger an
            # earlier release wrote is recognised — so a reader who means
            # it gets `unchanged` and no memo written, which is the very
            # thing the rest of this reading exists to end. README says
            # the same under the `memo:` key.
            _echo_note(
                f'note: the payment block stating {stated!r} says what the '
                f'file already states on the bank split, which is how a ledger '
                f'an earlier release wrote is recognised — so no memo was '
                f'written. State it on the transaction\'s own split to say '
                f'it of the settlement.')
            continue
        _write_the_payment_memo(
            transaction, target, stated,
            _its_counterpart(transaction, target, child.metadata))


def _settles_this_record(record, transaction) -> bool:
    """Does a split of this transaction sit in the record's posted lot?

    Asked of the **splits**, not of the lot. `_attach_split_to_lot` sets a
    split's lot without appending to the lot's own list — that list is
    rebuilt from the account when the book is saved and read back
    (CLAUDE.md §9) — so a lot walked in the session that attached a split
    does not name it, and the memo of a payment *this run* attached went
    unwritten. The next import of the same file then wrote it and saved,
    which is an unchanged ledger changing the book on its second run.
    """
    lot = record.GetPostedLot()
    if lot is None:
        return False
    wanted = qof_pointer(lot)
    for split in transaction.GetSplitList():
        in_lot = split.GetLot()
        if in_lot is not None and qof_pointer(in_lot) == wanted:
            return True
    return False


def _the_split_a_block_states(transaction, metadata, record=None,
                              named_split=None):
    """The split a `payment:` block states the memo of.

    **The split that settles the invoice or bill** — the one `txn_split_guid:`
    names, which is the receivable or payable split in that record's lot,
    and which both writers read the memo back from. One block, one
    settlement, one split: nothing has to be worked out about how many
    invoices the payment covers, which is what the earlier answers to this
    kept getting wrong. A payment settling two invoices holds a split for
    each, and each block states one of them; the bank split they share is
    neither block's, and the wording that came from a feed stays.

    A block stating no split, which a file is free to write, states the memo
    of the split that settles `record` all the same, where that record is
    in hand and one of this transaction's splits is in its lot. Taking the
    bank split there instead put the memo where no writer reads it: on the
    retarget path, which is the bank-feed workflow this whole write exists
    for, the two sides have different wordings, so a stated memo landed on
    the bank side and the next export went on printing the other one.

    `named_split` is the one guid a `Transaction` block named, where a grouped
    block stated exactly one. That spelling has no `txn_split_guid:` key,
    so without it the lookup fell through to the settlement in the record's
    lot — the same split, on the ordinary path, but by a route that says
    nothing about what the file asked for.
    """
    named = named_split or metadata.get('txn_split_guid')
    if _states_a_guid(named):
        # Malformed raises, as it does wherever this format reads a guid.
        # Swallowed here it fell back to the settling split and said
        # nothing, so a file naming which split settles its invoice, in a
        # spelling nothing can resolve, was answered as if it had named
        # none. `_refuse_a_payment_guid_nothing_can_parse` reaches it
        # first on every invoice and bill the book already has; this is the
        # same answer for the paths that do not go through there.
        wanted = _normalise_guid(named)
        return next((split for split in transaction.GetSplitList()
                     if split_guid(split) == wanted), None)
    # Only `_correct_payment_memos` gets here, with the record in hand and
    # after `_settles_this_record` found one of this transaction's splits in
    # its lot. `_single_payment_matches` passes no record, and only where the
    # block states its split, which answers above.
    return _the_settlement_in_this_records_lot(record, transaction)


def _the_settlement_in_this_records_lot(record, transaction):
    """The split of this transaction sitting in the record's posted lot.

    Asked of the splits rather than of the lot, for the reason
    `_settles_this_record` states: a lot does not list a split attached in
    the session that attached it (CLAUDE.md §9).
    """
    # Asked only once `_settles_this_record` has found such a split in the
    # same lot, with nothing changed in between, so there is one.
    wanted = qof_pointer(record.GetPostedLot())
    return next(split for split in transaction.GetSplitList()
                if split.GetLot() is not None
                and qof_pointer(split.GetLot()) == wanted)


def _the_bank_split_named(transaction, metadata):
    """The split on the account a `payment:` block names, or None.

    Read straight from the block rather than through
    `_payment_xfer_account_name`, which refuses a block naming no account —
    a `from_credit:` block names none, because no bank moved anything.

    By account, not "the first that is not a receivable", because a payment
    holding a fee has two splits that are neither and the block declares
    which one it means.
    """
    from gnucash import gnucash_core_c as gc

    wanted = metadata.get('account') or metadata.get('bank_account')
    if wanted:
        # There is one. Nothing reads a memo before the refusals at the top of
        # `import_invoice` and `import_bill` have run:
        # `_refuse_a_payment_account_its_transaction_did_not_use` refuses a
        # block whose transaction has no split on its account, and
        # `_refuse_a_credit_block_stating_an_account_or_a_date` a credit block
        # stating an account at all. A split always has an account (CLAUDE.md
        # finding 12).
        return next(split for split in transaction.GetSplitList()
                    if get_account_full_name(split.GetAccount()) == wanted)
    # A block naming no account either: the first split that is not a
    # receivable or a payable, which is what such a block described before
    # `bank_account:` was written on every one of them.
    for split in transaction.GetSplitList():
        if gc.xaccAccountGetType(split.GetAccount().instance) not in (
                gc.ACCT_TYPE_RECEIVABLE, gc.ACCT_TYPE_PAYABLE):
            return split
    return None


def _its_counterpart(transaction, target, metadata):
    """The split that follows the target where it still reads alike.

    `ApplyPayment` writes one memo on both sides of a payment, so
    correcting the settling split's and leaving the bank's would break in
    half what GnuCash wrote whole — and the half no file ever shows is the
    stale one. The counterpart of the settling split is the bank split the
    block states.

    **Whatever type the record's account is.** Both callers pass a split that
    settles the record, in its lot: the settlement a block states, or the one
    the record's unpost marked. A bill posted to a plain liability is settled
    there as a bill posted to a payable is, and `ApplyPayment` writes its one
    memo on both sides of it the same way. Asked of the account's type, a
    corrected memo reached only the settlement on such a bill, and the bank
    split kept the old one.

    Everything else on the transaction is somebody else's: another
    invoice's portion of a shared wire, a fee, the residue of an
    overpayment. None of them is this block's to rewrite, whatever memo
    they happen to hold.

    **And nothing follows on a payment settling several of them**, whose
    bank split is shared: there is one of it and one memo on
    it, no single block owns it, and the wording a bank feed wrote for the
    wire is what it keeps. Being wrong about that in this direction costs
    a bank split left saying what it said; in the other it costs one
    invoice's wording written over the wire itself.

    Asked of the file as well as of the book, because the book cannot
    answer it while the run is still building: on the run that establishes
    such a payment the second invoice is not posted when the first
    one's block is read, so the wire looked like an ordinary one and
    the first block took its wording.
    """
    from services.plaintext_blocks import settles_more_than_one_record

    # A credit block has no counterpart at all. The transaction it states is
    # the **deposit** that opened the credit, whose bank split is that
    # deposit's own — it was written before this invoice existed, and is
    # the same category as the residue of an overpayment: on the
    # transaction, and nobody's block to rewrite. `ApplyPayment` writing
    # both sides of a payment alike, which is what the following is for,
    # says nothing about it.
    if _paid_from_credit(metadata):
        return None
    if (_BLOCKS_SETTLING_FROM_A_TRANSACTION.get(
            _normalise_guid(transaction.GetGUID().to_string()), 0) > 1
            or settles_more_than_one_record(transaction)):
        return None
    # Never the target itself: the target is on the account the record posts
    # to, and a block stating that account as the one the money moved through
    # is refused before anything is compared
    # (`_refuse_a_payment_block_that_cannot_settle_its_record`).
    return _the_bank_split_named(transaction, metadata)


def note_what_the_file_states(directives, applies_payments: bool = False) -> None:
    """Read the two things about a payment only the whole file can say.

    **What each split's memo is**, from the transaction section. Read from
    the file rather than as the transactions are imported, because whether
    one is imported at all depends on the strategy: under the default a
    transaction the book already holds is skipped by guid, and nothing was
    written down — so a `payment:` block stating one of its splits met an
    empty record and wrote whatever it liked over it.

    **How many invoices and bills settle from each transaction**, from the
    blocks that name one. The book cannot answer that on the run that establishes
    a shared payment: when the first block is read the second invoice
    is not posted, nothing of its is in a lot, and the payment looks like
    an ordinary one settling a single record — so the bank split they
    share was offered as that block's counterpart and took its wording,
    which is the thing a shared split is not anybody's block to do.

    **Which split each block applies to its record**, and only where
    `applies_payments` says the run applies the blocks. A transaction is
    read before any block, and a receivable split the block will apply is
    read as collecting that invoice (Q-051). A run without
    `--include-business-objects` applies no block, so the split never
    settles the invoice. Read as collected anyway, the run saved a fee
    drawn on an invoice nobody had paid.
    """
    _MEMOS_THE_TRANSACTIONS_STATE.clear()
    _BLOCKS_SETTLING_FROM_A_TRANSACTION.clear()
    _SPLITS_THE_FILES_PAYMENTS_APPLY.clear()
    _POSTINGS_THE_FILE_STATES.clear()
    _TRANSACTIONS_THE_RUN_REFUSED.clear()
    _TRANSACTIONS_THE_FILE_RESTATES.clear()
    _DRAWS_THE_FILE_STATES.clear()
    _SPLITS_THE_FILE_STATES_OF_EACH_TRANSACTION.clear()
    global _WHAT_THE_FILE_DRAWS_ON
    _WHAT_THE_FILE_DRAWS_ON = None
    _RECORDS_THE_FILE_STATES.clear()
    _PAYMENTS_THE_RUN_TOOK_OFF.clear()
    for directive in directives:
        if directive.type == DirectiveType.TRANSACTION:
            _note_what_the_transaction_draws_on(directive)
            for split in directive.children:
                declared = split.metadata.get('guid')
                memo = split.metadata.get('memo')
                if not _states_a_guid(declared) or memo is None:
                    continue
                try:
                    _MEMOS_THE_TRANSACTIONS_STATE[
                        _normalise_guid(declared)] = str(memo)
                except Exception:
                    continue
        elif directive.type in (DirectiveType.INVOICE, DirectiveType.BILL):
            kind = 'invoice' if directive.type == DirectiveType.INVOICE else 'bill'
            paid_by = set()
            if applies_payments:
                _RECORDS_THE_FILE_STATES[(kind, str(directive.props.get('id', '')))] = paid_by
            for child in directive.children:
                if child.type == DirectiveType.PAYMENT:
                    paid_by.update(_the_transactions_a_payment_block_states(child))
                if child.type == DirectiveType.POSTED:
                    posting = child.metadata.get('posted_txn_guid')
                    if applies_payments and _states_a_guid(posting):
                        _POSTINGS_THE_FILE_STATES[
                            (kind, str(directive.props.get('id', '')))] = str(posting)
                    continue
                if child.type != DirectiveType.PAYMENT:
                    continue
                named = child.metadata.get('txn_guid')
                if not named:
                    continue
                try:
                    wanted = _normalise_guid(named)
                except Exception:
                    continue
                _BLOCKS_SETTLING_FROM_A_TRANSACTION[wanted] = (
                    _BLOCKS_SETTLING_FROM_A_TRANSACTION.get(wanted, 0) + 1)
                applied = child.metadata.get('txn_split_guid')
                if not applies_payments or not _states_a_guid(applied):
                    continue
                # The whole split: a block stating `txn_split_guid:` applies
                # all of it to its record, whatever `amount:` it states.
                try:
                    _SPLITS_THE_FILES_PAYMENTS_APPLY[_normalise_guid(applied)] = (
                        kind, str(directive.props.get('id', '')))
                except Exception:
                    continue


def _note_what_the_transaction_draws_on(directive) -> None:
    """Record the transaction block's guid, and what each of its splits draws on, for `--atomic` (Q-053).

    A guid nothing can parse is the block's own refusal when the block is
    reached, and a transaction stating one is left out here.
    """
    try:
        restated = the_guid_a_block_names(directive.metadata)
        splits = [(the_guid_a_block_names(split.metadata), split)
                  for split in directive.children]
    except ValueError:
        return
    if restated is None:
        return
    _TRANSACTIONS_THE_FILE_RESTATES.add(restated)
    for declared, split in splits:
        if declared is not None:
            _DRAWS_THE_FILE_STATES[declared] = (split, restated)
            _SPLITS_THE_FILE_STATES_OF_EACH_TRANSACTION.setdefault(restated, set()).add(declared)


def _the_draw_a_split_block_states(split) -> Optional[str]:
    """The cost basis a split block draws on, as the book writes a guid; None where it draws on none.

    Read when it is asked, not when the file is read: under `--strategy
    update` a position is replaced with the guid it points at before any
    transaction is edited (`resolve_for_an_edit`). A guid nothing can parse
    matches no split, and is the block's own refusal when it is reached.
    """
    stated = _the_pick_a_block_states(split)
    if not _states_a_guid(stated):
        return None
    return str(stated).replace('-', '').lower()


def _the_block_stating(directive, transaction, split):
    """The split block of `directive` that states `split`, or None.

    By its `guid:`, and where no block states one, by its account, where the
    transaction has one split on that account.
    """
    blocks = [child for child in directive.children if child.type == DirectiveType.SPLIT]
    here = split_guid(split)
    for block in blocks:
        if str(block.metadata.get('guid', '')).replace('-', '').lower() == here:
            return block
    account = get_account_full_name(split.GetAccount())
    on_it = [other for other in transaction.GetSplitList()
             if get_account_full_name(other.GetAccount()) == account]
    unnamed = [block for block in blocks
               if not block.metadata.get('guid') and str(block.props.get('account')) == account]
    return unnamed[0] if len(on_it) == 1 and len(unnamed) == 1 else None


def _the_pick_a_block_states(child):
    """The `cost_basis_split_guid:` a split block states, or None where it states none.

    `$None$` removes the pick, so it states none.
    """
    stated = child.metadata.get(COST_BASIS_SPLIT_KEY)
    return None if removes_the_key(stated) else stated


def _the_transactions_a_payment_block_states(pay_dir) -> set:
    """The guids of the transactions a `payment:` block states, by `txn_guid:` or by a `Transaction` under it.

    A guid nothing can parse is left out here; the block refuses it when the
    invoice or bill is imported.
    """
    stated = [pay_dir.metadata.get('txn_guid')] + [
        child.props.get('guid') for child in pay_dir.children
        if child.type == DirectiveType.PAYMENT_TRANSACTION]
    guids = set()
    for guid in stated:
        if not _states_a_guid(guid):
            continue
        try:
            guids.add(_normalise_guid(guid))
        except ValueError:
            continue
    return guids


def _take_off_the_records_the_file_no_longer_pays_with_it(book, existing_tx, directive) -> None:
    """Under `--atomic`, take this transaction off an invoice or bill the file states unpaid by it, before the edit moves its split to another account (Q-053).

    A split settling an invoice or a bill is in the record's lot, and an edit
    moving it to another account is refused: moving it is the record's business.
    But the file states the record, and none of its `payment:` blocks states
    this transaction, so in the book the file leaves, this transaction does
    not pay it. That is what an owner imports to go back to the book as it
    was before a statement line was booked as the invoice it collected: the
    line on the suspense account again, and the invoice with `payment: none`.
    The record's block is applied after the transactions, so read one block
    at a time, the transaction cannot move while it pays the record, and the
    record cannot be left unpaid while its settlement draws on it.

    So the payment is taken off as `unapply-payment` takes it off, onto the
    account the file states for the split. Only under `--atomic`, where the book
    is checked once the file is applied and nothing is saved otherwise; and
    only where the run applies the file's invoice and bill blocks.
    """
    from use_cases.unapply_payment import unapply_payments

    here = _normalise_guid(existing_tx.GetGUID().to_string())
    by_guid = {split_guid(split): split for split in existing_tx.GetSplitList()}
    root = book.get_root_account()
    for child in directive.children:
        split = by_guid.get(the_guid_a_block_names(child.metadata) or '')
        if split is None or get_account_full_name(split.GetAccount()) == child.props['account']:
            continue
        lot = split.GetLot()
        if lot is None or not _lot_is_still_on_its_account(split, lot):
            continue
        raw = gc.gncInvoiceGetInvoiceFromLot(qof_instance(lot))
        if not raw:
            continue
        record = wrap_invoice_or_bill(raw)
        paid_by = _RECORDS_THE_FILE_STATES.get((kind_of(record), record.GetID()))
        # Not a record the file leaves out, which says nothing about it; nor
        # one it still pays with this transaction; nor the record's own
        # posting, which is no payment. The split stays in the lot, and the
        # edit refuses to move it.
        if (paid_by is None or here in paid_by
                or record.GetPostedTxn().GetGUID().to_string() == here):
            continue
        taken = unapply_payments(book, record, find_account(root, child.props['account']),
                                 kind=kind_of(record), txn_guids=[here])
        # Said, as `unapply-payment` says it: the record owes again, and
        # nothing else the run prints states the id of the record that changed.
        # Once the book is saved, by `cli/import_cmd.py`: a run that rolls
        # back took nothing off.
        for _guid, amount, currency in taken.unapplied:
            _PAYMENTS_THE_RUN_TOOK_OFF.append(
                f'{kind_of(record)} "{record.GetID()}": took off the payment '
                f'of {amount} {currency} by transaction {here}, onto '
                f'{taken.to_account}, as this file states the '
                f'{kind_of(record)} unpaid by it')


def payments_the_run_took_off() -> list:
    """What `_take_off_the_records_the_file_no_longer_pays_with_it` took off this run, a sentence each, for the import to print once it saves.

    Handed over once and forgotten, so no later run in the same process
    prints them again.
    """
    taken = list(_PAYMENTS_THE_RUN_TOOK_OFF)
    _PAYMENTS_THE_RUN_TOOK_OFF.clear()
    return taken


def _the_block_is_stating_the_bank_splits_memo(
        transaction, target, metadata, stated: str) -> bool:
    """Is this block one an earlier release wrote?

    Such a block's `memo:` is the **bank** split's — that is what the
    export read for it until this release — while its `txn_split_guid:`
    names the receivable split that settled the invoice, which is what
    the memo is read from now. A retarget keeps two different memos on
    those two splits deliberately, so an old ledger of a bank-fed payment
    says one thing in its transaction section and another in its payment
    block, and reading the block's as the settling split's made every one
    of them a file contradicting itself: measured, such a ledger could not
    be read into a fresh book at all.

    It is told apart by what the file itself says: a block whose memo is
    the memo the file states on the bank split is describing that split, and
    the file already states it, so there is nothing here to write.

    Where the two halves disagree in any other way the block wins — it is
    the invoice's own statement about its own settlement, and the
    transaction section is the same thing written out again. Deciding it
    the other way, or refusing, made the ordinary edit impossible: the
    memo a reader corrects is the one in the invoice's block, forty lines
    from the transaction's own.
    """
    if _MEMOS_THE_TRANSACTIONS_STATE.get(split_guid(target), stated) == stated:
        return False
    bank = _the_bank_split_named(transaction, metadata)
    return (bank is not None
            and _MEMOS_THE_TRANSACTIONS_STATE.get(split_guid(bank)) == stated)


def _write_the_payment_memo(transaction, target, stated: str,
                            counterpart) -> None:
    """Write a `payment:` block's memo onto the split it states.

    `target` is `_the_split_a_block_states` — the settlement in this
    record's lot — which is what both writers read the memo back from,
    so a correction lands where the next export looks for it.

    `counterpart` follows it, and only where it still holds what the target
    held: that is how `ApplyPayment` leaves the two sides of a payment, and
    keeping them together is the difference between correcting a memo and
    breaking one in half, with the stale half the one no file ever shows. A
    payment retargeted from a bank feed keeps two different memos
    deliberately, so a side no block states is left as it is.
    """
    was = target.GetMemo() or ''
    if was == stated:
        return
    # By guid, not by identity: `GetSplitList()` hands back a fresh Python
    # wrapper on every call, so `split is target` is false for the very
    # split it came from. Measured — the credit half wrote nothing at all,
    # and the ordinary half only worked through the memo test below.
    follows = {split_guid(target)}
    if counterpart is not None and (counterpart.GetMemo() or '') == was:
        follows.add(split_guid(counterpart))
    for split in transaction.GetSplitList():
        if split_guid(split) in follows:
            split.SetMemo(stated)
    TRANSACTIONS_A_MEMO_CORRECTED.add(transaction.GetGUID().to_string())


def _refuse_editing_a_posted_record(kind: str, doc_id: str) -> None:
    """A posted invoice or bill is unposted before it is edited, not silently.

    Which edits one takes depends on whether it is posted, and the
    two states take opposite ones:

    | state | takes |
    |---|---|
    | posted | a `payment:` block, and nothing else |
    | unposted | its lines, its fields, its dates — and no payment |

    Recording a payment against a posted invoice is an edit like any
    other; it is simply the one an already-booked record is *for*. Every
    other change means rebuilding what the book has booked, and that is
    what needs saying out loud first.

    Rebuilding one from a ledger is not a small thing done quietly: it
    unposts the invoice, destroys every line and builds new ones, posts it
    again under a **new** transaction, and leaves the payments that settled
    it attached to a transaction that no longer exists. All of that on the
    strength of one edited word in one line, reported as `updated`.

    The way through is a command that says what it is doing —
    `unpost-invoices` / `unpost-bills` — and then this file. Refusing was
    tried once and removed as a dead end (Q-007), and rightly: there was no
    unpost command then, so a posted invoice could not be edited at all.
    There is one now.
    """
    # A bill's and an expense voucher's (Q-060) are both unposted by
    # `unpost-bills`.
    command = 'unpost-invoices' if kind == 'invoice' else 'unpost-bills'
    # Naming neither the invoice nor the bill: `import_business_objects`
    # prefixes every refusal with the one it was raised under, so saying it
    # here reads it twice.
    raise ValueError(
        f'this {kind} is posted, and this file changes it — its lines, or '
        f'what its `posted:` block says. A posted {kind} is one the book '
        f'has already booked, and rebuilding it from here would unpost it, '
        f'destroy and rebuild its lines, post it again under a new '
        f'transaction, and leave its payments settling a transaction that no '
        f'longer exists. Unpost it first — `{command} <book> {doc_id}` — and '
        f'import this file after, which puts it back on the posting it '
        f'already had. A `payment:` block is the one edit a posted {kind} '
        f'takes, and an unposted one takes no payment at all.')


def _set_the_entry_guid(book, entry, metadata) -> None:
    """Set on a fresh entry the guid its block states, if it states one.

    An entry is the last object in this format that had no identity of its
    own: every other block — a customer, an invoice, a transaction, a split
    — states `guid:`, and an entry did not, so a book rebuilt from an
    export held lines that were not the lines it came from. A file naming
    none is unaffected; the entry keeps the guid GnuCash assigned it.
    """
    declared = metadata.get('guid')
    if not _states_a_guid(declared):
        return
    _set_object_guid(book, entry, 'entry',
                     str(metadata.get('description', '')),
                     _normalise_guid(declared))


def _entry_guid_str(entry) -> str:
    """A line's guid, normalised.

    `Entry` has no `GetGUID` — the guid accessor is a QOF macro rather than
    a `gncEntry*` function, so the bindings pick up neither it nor an
    invoice's (CLAUDE.md §13). Read the way an invoice's is.
    """
    return _swig_invoice_guid_str(entry).replace('-', '').lower()


def _entries_paired_with_blocks(book, entry_directives, existing_entries):
    """`(chosen, orphaned)` — which existing line each block edits.

    **A block states its line's guid in `guid:`, and that is what it edits.**
    As a split block states its split's, and for the same reason: position is
    what decides where a block states no guid, and nothing else.

    Pairing at all is the point. Every line of an edited invoice used to be
    destroyed and built again, so a file correcting one word of one
    description handed both lines guids GnuCash had just minted, and anything
    that had recorded what they were pointed at nothing. A file the export
    wrote states each line's guid, so the guids came back — but a file stating
    none is the file a person edits.

    Two refusals, because the alternative to each is silent:

    - **two blocks naming one guid.** The second would fall through to
      position and edit some other line, so an invoice would come out of an
      import stating something the file did not say.
    - **a guid the book assigned to something else** — another invoice's line, an
      account, a transaction. Forcing it makes two objects with one guid, and
      a collection is a hash of them: the loser is unreachable.

    `chosen[i]` is the line block `i` edits, or `None` where the record has
    no line for it yet. `orphaned` is every existing line no block named, for
    the caller to remove and destroy.
    """
    held = {_entry_guid_str(entry) for entry in existing_entries}
    named = set()
    for directive in entry_directives:
        declared = directive.metadata.get('guid')
        if not _states_a_guid(declared):
            continue
        # A malformed guid raises here, as it raises in
        # `_set_the_entry_guid`, which reads this same key on a new line.
        wanted = _normalise_guid(declared)
        # Naming neither in either message: the caller prefixes every
        # refusal with the one it was raised under, and the split side
        # already reads that way.
        if wanted in named:
            raise ValueError(
                f'two lines state guid {wanted}. A guid is one line — say '
                f'which line each block is, or remove the guid: line from '
                f'the one that is new and let GnuCash assign it one')
        named.add(wanted)
        if wanted in held:
            continue
        in_use = _guid_in_use_anywhere(book, wanted)
        if in_use is not None:
            raise ValueError(
                f'guid {wanted} is an existing {in_use} in this book, not '
                f'a line of this one. A line of another invoice or bill '
                f'stays theirs; remove the guid: line to add '
                f'this as a new line')
        # Free: the block is a new line and this is the guid it asks for,
        # which `_set_the_entry_guid` sets on it.
    return _pair_entries(entry_directives, existing_entries)


def _the_guid_a_line_block_names(metadata) -> Optional[str]:
    """A line block's `guid:`, normalised, or None where it states none.

    The comparison that decides `unchanged` asks this, and a predicate that
    raises is one the caller cannot use. It does not: `import_invoice` and
    `import_bill` pair the lines through `_entries_paired_with_blocks` before
    they compare, and a guid nothing can parse is refused there.
    """
    declared = metadata.get('guid')
    if not _states_a_guid(declared):
        return None
    return _normalise_guid(declared)


def _pair_entries(entry_directives, existing_entries):
    """`(chosen, orphaned)` — the pairing itself, refusing nothing.

    Its own function because the comparison that decides `unchanged` has to
    pair the lines the way the rebuild pairs them, and cannot refuse
    anything while doing it.
    """
    by_guid = {_entry_guid_str(entry): entry for entry in existing_entries}
    chosen = [None] * len(entry_directives)
    taken = set()

    for index, directive in enumerate(entry_directives):
        wanted = _the_guid_a_line_block_names(directive.metadata)
        entry = by_guid.get(wanted) if wanted else None
        if entry is not None and wanted not in taken:
            chosen[index] = entry
            taken.add(wanted)

    spare = [entry for entry in existing_entries
             if _entry_guid_str(entry) not in taken]
    # A block stating no guid edits the line that already holds what it
    # says, where one does, and only then the line in its position. GnuCash
    # does not keep a record's line order: measured on all eleven builds, an
    # expense voucher's lines came back from a save in another order than
    # they were added, and the order differed from build to build (Q-060).
    # Paired by position alone, a file importing again exactly what it
    # imported before read as a change to every line, and a posted record
    # was refused for it.
    for index, already in enumerate(chosen):
        block = entry_directives[index]
        if already is None and not _the_guid_a_line_block_names(block.metadata):
            alike = next((entry for entry in spare
                          if _the_line_holds_what_the_block_says(entry, block)), None)
            if alike is not None:
                chosen[index] = alike
                spare.remove(alike)
    for index, already in enumerate(chosen):
        if already is None and spare and not _the_guid_a_line_block_names(
                entry_directives[index].metadata):
            chosen[index] = spare.pop(0)
    return chosen, spare


def _the_line_holds_what_the_block_says(entry, block) -> bool:
    """Whether a line already holds every field its block states.

    False for a block that does not read: the pairing refuses nothing, and
    the import refuses such a block where it reads it.
    """
    matches = (_entry_matches_bill_directive if block.type == DirectiveType.BILL_ENTRY
               else _entry_matches_invoice_directive)
    try:
        return matches(entry, block)
    except (KeyError, ValueError):
        return False


def _lines_match_their_blocks(record, entry_blocks, is_bill: bool) -> bool:
    """Does every line block match the line it would edit?

    Paired the way `_entries_paired_with_blocks` pairs them — by `guid:`
    first, by position only where a block states none — because the two have
    to agree about which line a block describes.

    Compared by position while the rebuild paired by guid, a file whose
    blocks were reordered read as a change to every line. On a **posted**
    invoice that is refused, and the remedy the refusal names does not
    help: after `unpost-invoices` the rebuild edits each line where it
    already is, the order never changes, and the next import
    of the same file is refused again — a file a merge reordered could not
    be imported at all.

    The mirror is worse because it is silent: two lines that trade only
    their `guid:` values match in every position, so the run reports
    `unchanged` over a book asserting the opposite of what the file says
    about which line is which.
    """
    held = list(record.GetEntries())
    if len(held) != len(entry_blocks):
        return False
    chosen, orphaned = _pair_entries(entry_blocks, held)
    if orphaned or any(entry is None for entry in chosen):
        return False
    matches = (_entry_matches_bill_directive if is_bill
               else _entry_matches_invoice_directive)
    return all(matches(entry, block)
               for entry, block in zip(chosen, entry_blocks))


def _splits_and_the_accounts_their_blocks_state(book, existing_tx, directive,
                                                root_account) -> list:
    """Settle which split each block's `guid:` identifies, once, for the whole
    transaction, and which account each block states for that split.

    The blocks are paired **within one account** below, which is right for a
    block stating no guid: position decides among that account's splits. It
    is wrong for the guid, which identifies a split of the transaction on
    whatever account it is currently on. Two things follow, and both are
    done here while every split is still in hand:

    - **A split keeps its guid when its account changes.** Changing a block's
      account line is the commonest edit anyone makes to an exported ledger,
      and that split moves to the account the block states. Left
      to the per-account pairing, that block found an empty group, built a
      new split with a guid GnuCash minted, and the old one was destroyed
      as an orphan of its own group — the identity lost on the one edit
      this format is written for.
    - **A guid the book has on something that is not a split of this
      transaction is refused**: another transaction's split, an account, a
      line, a lot. Fallen through to position, such a block put its amount
      and its memo on whichever split of its group was spare, which the
      file never named, and the run reported `Updated: 1`. A guid the book
      has nowhere still states no split, as it always did — that is the
      guid a new split is asking for.

    Two blocks naming one split are refused here rather than per account,
    because that is where both can be seen: one names `Expenses:Dining`
    and the other `Assets:Bank`, and each group on its own sees one.

    **Nothing is moved here.** The moves are returned for the caller to
    make once the transaction is open for editing, and this runs with the
    other checks before `BeginEdit`, which is what `update_transaction`
    says about itself: a file it refuses has moved nothing. Moving as it
    read, one block changed a split's account and a later one refused the
    file — and the run does not stop at an error, it collects it and saves
    what else it did, so whether that split reached disk under an account
    no file asked for rested on `xaccTransRollbackEdit` restoring
    `split->acc`, which nothing here measures across GnuCash 3.8 to 5.16.
    """
    by_guid = {split_guid(split): split
               for split in existing_tx.GetSplitList()}
    named = set()
    moves = []
    for child in directive.children:
        declared = child.metadata.get('guid')
        if not _states_a_guid(declared):
            continue
        # Malformed refuses, as `_the_lot_guid_stated` and the line blocks
        # do, rather than being read as "this block states no split". Read
        # that way it fell through to position — the pairing the guid is
        # written to end — and the commonest spelling to get here is an
        # all-digit guid with its quotes dropped, which the parser hands
        # over as a number.
        wanted = _normalise_guid(declared)
        if wanted in named:
            raise ValueError(
                f'two splits state guid {wanted}. A guid is one split — say '
                f'which split each block is, or remove the guid: line from '
                f'the one that is new and let GnuCash assign it one')
        named.add(wanted)

        split = by_guid.get(wanted)
        if split is None:
            in_use = _guid_in_use_anywhere(book, wanted)
            if in_use is not None:
                raise ValueError(
                    f'guid {wanted} is an existing {in_use} in this book, '
                    f'not a split of this transaction. Remove the guid: '
                    f'line to let this block update the split in its place')
            continue

        # Never empty: the parser refuses a split line with no account.
        wanted_account = child.props.get('account')
        if get_account_full_name(split.GetAccount()) == wanted_account:
            continue
        # Found: `update_transaction` refuses a block stating an account the
        # book has not got before anything else reads the block.
        account = find_account(root_account, wanted_account)
        # Not one that is in a lot. Moving the split would leave the lot —
        # a receivable's or a payable's — holding a split that now lives on
        # an expense account, and would step past the check that a
        # `lot_owner:` split is on an account of the right kind. What such
        # a split is doing is settling an invoice or a bill or standing as
        # an owner's credit, and moving it is that record's business.
        # `_lot_is_still_on_its_account` for the reason every reader of a
        # split's lot pointer here has one: it can be a pointer the book
        # has let go of.
        in_lot = split.GetLot()
        if in_lot is not None and _lot_is_still_on_its_account(split, in_lot):
            raise ValueError(
                f'the split {wanted} is in lot {_lot_guid_str(in_lot)} and '
                f'this file puts it on another account. A split in a lot is '
                f'settling an invoice or a bill or standing as an owner\'s '
                f'credit — take it out of the lot first (`unapply-payment`, '
                f'or its own `payment:` block) and change its account after')
        moves.append((split, account))
    return moves


def _splits_grouped_by_the_account_each_block_states(existing_tx, moves) -> dict:
    """account name → [splits], each split under the account the file states for it.

    The same grouping the rebuild works from, worked out without moving
    anything: a split whose block moves it to another account is grouped where it is
    going, so what the file would destroy can be settled — and refused —
    while the transaction is still untouched.
    """
    moving = {split_guid(split): get_account_full_name(account)
              for split, account in moves}
    grouped: dict[str, list] = {}
    for split in existing_tx.GetSplitList():
        name = (moving.get(split_guid(split))
                or get_account_full_name(split.GetAccount()))
        grouped.setdefault(name, []).append(split)
    return grouped


def _set_the_account_each_block_states(moves) -> None:
    """Make the moves `_splits_and_the_accounts_their_blocks_state` worked out.

    Called with the transaction open for editing, and after every block
    has been read, so a file that refuses has moved nothing.

    ctypes: `xaccSplitSetAccount` has a SWIG const-type mismatch, as
    `_retarget_counter_split_to_lot` records.
    """
    if not moves:
        return
    from infrastructure.gnucash.engine import load_gnc_engine

    lib = load_gnc_engine()
    for split, account in moves:
        lib.xaccSplitSetAccount(int(split.instance), int(account.instance))


def _splits_paired_with_blocks(split_directives, existing_splits):
    """`(chosen, orphaned)` — which existing split each block updates.

    **A block states its split's guid in `guid:`, and that is what it
    updates.** Position decides only where a block states none, which is what it always
    did: the export has written a guid under every split since Q-016, and
    this path went on pairing by account and then by the order the blocks
    happened to sit in. So a file rewritten with its two `Expenses:Dining`
    blocks the other way round moved the amounts between the two splits and
    reported `Updated: 1` — the book then contradicting the file that had
    just been imported into it.

    Two splits of the same amount are the case that moved in silence: 15.00
    for coffee and 15.00 for cake swap their *memos* and nothing else. No
    total changes, no balance changes, and no figure looks wrong.

    `chosen[i]` is the split block `i` updates, or `None` where the
    transaction holds no split for it yet. `orphaned` is every existing
    split no block named, for the caller to destroy.
    """
    by_guid = {split_guid(split): split for split in existing_splits}
    chosen = [None] * len(split_directives)
    taken = set()

    for index, directive in enumerate(split_directives):
        declared = directive.metadata.get('guid')
        if not _states_a_guid(declared):
            continue
        # Malformed raises here too, though the transaction-wide pass has
        # refused it already: what falls through this one is a spare split,
        # and a reader deciding for itself that a guid it cannot parse is
        # no guid is what put a block's amount on a split the file never
        # named.
        wanted = _normalise_guid(declared)
        split = by_guid.get(wanted)
        if split is None:
            # A guid this group has no split for is a split being created
            # under it — the fallback below hands a spare only to a block
            # stating no guid at all. What a guid may match is settled once
            # per transaction, before any of this, by
            # `_splits_and_the_accounts_their_blocks_state`: a split of another
            # transaction is refused there, and one of this transaction on
            # another account has been moved into this group by then, so it
            # is found above.
            continue
        chosen[index] = split
        taken.add(wanted)

    spare = [split for split in existing_splits
             if split_guid(split) not in taken]
    for index, already in enumerate(chosen):
        # A block stating a guid takes no spare, as a line block takes none:
        # its guid says which split it is, and the book has not got that
        # one, so it is a split being created — under the guid it asks for.
        # Handed a spare instead, it updated a split the file never named
        # and the guid it asked for was nowhere in the book.
        if (already is None and spare
                and not _the_guid_a_block_names(split_directives[index])):
            chosen[index] = spare.pop(0)
    return chosen, spare


def _the_new_splits_guid(book, split, directive, where: str) -> None:
    """Set on a split the update path creates the guid its block states.

    The create path has always done this. Without it here, a block's
    `guid:` decided which split it matched and then named nothing in the
    book it made — so a file adding a split under a chosen guid, or
    restoring one, came back with a guid GnuCash minted instead.
    """
    wanted = _the_guid_a_block_names(directive)
    if wanted:
        _set_object_guid(book, split, 'split', where, wanted)


def _the_guid_a_block_names(directive) -> Optional[str]:
    """A split block's `guid:`, normalised, or None where it names none.

    A guid nothing can parse raises, as it does everywhere else this
    format reads one. Answered `None`, it read as a block stating no split:
    the block took a spare by position, and the split it created had a
    guid GnuCash minted rather than the one the file asked for.
    """
    declared = directive.metadata.get('guid')
    if not _states_a_guid(declared):
        return None
    return _normalise_guid(declared)


def _is_a_credit_note(metadata) -> bool:
    """`credit_note:` on an invoice or bill block, read as a word.

    GnuCash's Business → New Credit Note makes a `gncInvoice` holding this
    flag, with its lines stored negated: a credit note for 200.00 holds a
    quantity of −2 at 100.00 and posts Sales +200.00 against A/R −200.00,
    the mirror of an invoice. Measured on 5.10.

    So the quantities in a ledger are the ones the book holds either way,
    and this one key decides which direction the same record posts. A
    block that leaves it out is an ordinary invoice or bill, which is what
    every ledger written before it said.
    """
    return _a_yes_or_no(metadata.get('credit_note', 'false'),
                        'credit_note', 'an invoice or bill block')


def _is_active(metadata, where: str) -> bool:
    """`active:` on an owner block, read as a word."""
    return _a_yes_or_no(metadata['active'], 'active', where)


def _paid_from_credit(metadata) -> bool:
    """`from_credit:` on a payment block, read as a word.

    One function rather than the same expression at six call sites: two of
    them order the payments and four apply them, and a spelling that ordered
    a block as cash and then applied it as credit would settle an invoice
    twice over.
    """
    return _a_yes_or_no(metadata.get('from_credit', 'false'),
                        'from_credit', 'a payment block')


#: The keys each side of an entry owns. `GncEntry` holds both sets, and
#: GnuCash shows each only in the window it belongs to: no bill window has a
#: discount column, and no invoice window has Billable or Payment.
_INVOICE_ONLY_ENTRY_KEYS = ('discount', 'discount_type', 'discount_how')
_BILL_ONLY_ENTRY_KEYS = ('billable', 'billable_to', 'payment_type')


def _refuse_the_other_sides_keys(md: dict, side: str) -> None:
    """A key of the other kind of block is refused, not passed over.

    Each setter reads only its own side's keys, so `discount: 10` on a bill
    entry would be read by nothing: the import exits 0, the book stores no
    discount, the export writes no discount line, and every later run reports
    `unchanged`. That is the silence these keys were reserved to end — and
    sharper than an invented key, because a reader has just been told these
    are real keys of this format.
    """
    if side == 'invoice':
        named = [key for key in _BILL_ONLY_ENTRY_KEYS if key in md]
        theirs, mine, window = 'a bill entry', 'an invoice entry', 'invoice'
    else:
        named = [key for key in _INVOICE_ONLY_ENTRY_KEYS if key in md]
        theirs, mine, window = 'an invoice entry', 'a bill entry', 'bill'
    if named:
        raise ValueError(
            f'{", ".join(named)}: {"is a key" if len(named) == 1 else "are keys"} '
            f'of {theirs}, not {mine}. GnuCash\'s {window} window has no such '
            f'column, so the value would be stored nowhere. Remove the line, '
            f'or put it under the block it describes')


def _the_discount_figure(md: dict):
    """The `discount:` figure as a GncNumeric, or a refusal naming the key.

    Named as a refusal rather than let out as `decimal.ConversionSyntax`.
    These keys used to be unknown on an entry block, and an unknown key there
    was neither stored nor reported — entries hold no custom metadata — so a
    ledger that used `discount:` for a sentence of its own imported without
    complaint and lost it. Now the key means something, and a file stating
    the old shape has to be told what happened rather than shown an exception
    from the decimal module.
    """
    stated = md.get('discount', '0')
    try:
        return string_to_gnc_numeric_quantity(str(stated))
    except Exception as unreadable:
        raise ValueError(
            f'discount: "{stated}" is not a number. This key sets the '
            f'discount on an invoice line, and takes a figure — '
            f'`discount: 10` with `discount_type: percent` or '
            f'`discount_type: value`. It was ignored by earlier versions, so '
            f'a ledger using it for something else needs the line '
            f'renamed') from unreadable


def _entry_fields_named(md: dict, side: str) -> dict:
    """Every entry field beyond the eight, resolved before an entry exists.

    Resolved first, and all at once, for two reasons.

    **A refusal must land before `Entry(book)`.** Every other way this line
    can be refused — an account the book has not got, a tax table it has not
    got — is resolved before the entry is created, so a refused line leaves
    no half-built `GncEntry` in an open edit, attached to nothing.

    **An unnamed key means GnuCash's default, not "leave it alone".** An
    entry block describes the whole line: every field below is written from
    it, defaults included, so a line comes out of an import holding what its
    block says and nothing it held before — which is what a line built from
    scratch holds, and the two paths must not differ. `action:` has always
    worked this way. Reading each key with `in` instead looked like the rest
    of the format and was not: a block that named `price` and no note kept
    the note when nothing else differed, and dropped it the moment some other
    field made the invoice rebuild. One keystroke decided whether a note
    survived, and the run said `updated` without saying what had gone.

    The defaults are GnuCash's own, measured on 5.10 by importing a ledger
    that names none of these keys: an empty note, a discount of 0, `percent`,
    `pretax`, not billable, `cash`. The comparison that decides `unchanged`
    resolves the same block through here, so a book differing from its
    defaults is seen and reported rather than quietly kept.
    """
    _refuse_the_other_sides_keys(md, side)
    where = 'an invoice entry' if side == 'invoice' else 'a bill entry'
    fields = {
        'notes': str(md.get('notes', '')),
        # The two tax flags read the same way `billable:` does. Read as
        # `== 'true'`, `taxable: "maybe"` imported as **not taxable** — the
        # costlier direction, and costlier still now that the flag decides
        # `entry_tax:`, every `breakdown:` block and the printed invoice's totals:
        # an invoice printed after the typo agrees with itself and re-imports
        # `unchanged` against a book that dropped the tax.
        'taxable': _a_yes_or_no(md['taxable'], 'taxable', where),
        'tax_included': _a_yes_or_no(
            md.get('tax_included', 'false'), 'tax_included', where),
    }
    if side == 'invoice':
        fields['discount'] = _the_discount_figure(md)
        fields['discount_type'] = _a_word_gnucash_knows(
            DISCOUNT_TYPES, md.get('discount_type', DEFAULT_DISCOUNT_TYPE),
            'discount_type', 'an invoice entry')
        fields['discount_how'] = _a_word_gnucash_knows(
            DISCOUNT_HOWS, md.get('discount_how', DEFAULT_DISCOUNT_HOW),
            'discount_how', 'an invoice entry')
    else:
        fields['billable'] = _a_yes_or_no(
            md.get('billable', 'false'), 'billable', 'a bill entry')
        # The id as the file wrote it, not the customer behind it: this same
        # resolution runs in the comparison, which has no book to look one up
        # in and is comparing what the export wrote against what the entry
        # holds. `_the_customer_billed` turns it into an owner, on the import
        # path only, before the entry exists.
        fields['billable_to'] = str(md.get('billable_to', ''))
        fields['payment_type'] = _a_word_gnucash_knows(
            PAYMENT_TYPES, md.get('payment_type', DEFAULT_PAYMENT_TYPE),
            'payment_type', 'a bill entry')
    return fields


def _the_customer_billed(book, customer_id: str, bill_id: str):
    """The customer a line is re-billed to, or `None` where it names nobody.

    Refused by name where the book has no such customer, and refused here
    rather than at the setter, so it lands before `Entry(book)` like every
    other way this line can be refused — a bill whose chargeback customer is
    a typo leaves no half-built entry behind.
    """
    if not customer_id:
        return None
    customer = book.CustomerLookupByID(customer_id)
    if customer is None:
        raise ValueError(
            f'billable_to: "{customer_id}" on bill {bill_id} matches no '
            f'customer in this book. The key re-bills the line to a '
            f'customer, so it takes a customer id — the same one a '
            f'`customer` block declares')
    return customer


def _apply_entry_fields(entry, fields: dict, side: str, billed_to=None) -> None:
    """Write what `_entry_fields_named` resolved onto a fresh entry.

    Written whatever the block said, defaults included, so the discount type
    and how are always a value GnuCash has a name for. Left unset they are 0,
    which the engine warns about on every read and rewrites on save.

    `billed_to` is the customer `_the_customer_billed` found, and `None` is
    written as deliberately as a customer is: an entry rebuilt from a block
    naming nobody must hold nobody, and the block is the whole of the line.
    """
    from infrastructure.gnucash.engine import load_gnc_engine

    entry.SetNotes(fields['notes'])
    if side == 'invoice':
        entry.SetInvTaxable(fields['taxable'])
        entry.SetInvTaxIncluded(fields['tax_included'])
        entry.SetInvDiscount(fields['discount'])
        entry.SetInvDiscountType(fields['discount_type'])
        entry.SetInvDiscountHow(fields['discount_how'])
    else:
        entry.SetBillTaxable(fields['taxable'])
        entry.SetBillTaxIncluded(fields['tax_included'])
        entry.SetBillable(fields['billable'])
        entry.SetBillPayment(fields['payment_type'])
        set_billable_to(load_gnc_engine(), int(entry.instance), billed_to)


def _gnc_numeric_equals(num, value_str: str) -> bool:
    """Compare a GncNumeric against a string-form value (e.g. '100', '2.5').

    Uses GncNumeric.equal() to compare exactly. The directive value is
    parsed with `string_to_gnc_numeric_quantity` so the precision matches
    what the importer would write.
    """
    return num.equal(string_to_gnc_numeric_quantity(value_str))


def _refuse_figures_that_are_not_the_books(record, directive, is_bill: bool):
    """Check a printed invoice's stated amounts against the invoice or bill the book holds.

    `entry_amount:`, `entry_tax:`, each `breakdown:` block and the three
    totals are what a printed invoice or bill says a line and the whole record
    are worth. They are not part of what makes it `unchanged` — they
    are derived, and a ledger need not state them — so a printed invoice whose amounts
    disagree with the book matched on everything else and returned before
    anything read them.

    What that let through is the case the amounts exist for: an invoice
    printed by an earlier release, whose totals were quantity × price added
    up, re-imported into a book that posts something else and reported
    `unchanged`, with `bill_total: 300.00` against an A/P split of 300.01
    and nothing said.

    What the file states is read first, and a file stating nothing is left
    alone without the book being asked anything. A ledger states these
    figures only if it was printed — the export writes none — so working
    them out regardless made every ordinary re-import pay for a comparison
    it would not make, and made one of them fail: a credit note exports as
    an ordinary block, and its lines and its totals come back with opposite
    signs, so the fit refused a record the file had said nothing about.
    """
    from infrastructure.gnucash.engine import load_gnc_engine as _load
    from services.bill_renderer import compute_bill_entry_informational
    from services.invoice_renderer import (
        compute_entry_informational,
        entries_fitted_to_the_invoice,
        record_totals,
        validate_entry_informational,
        validate_invoice_informational,
    )

    word = 'bill' if is_bill else 'invoice'
    entry_type = (DirectiveType.BILL_ENTRY if is_bill
                  else DirectiveType.INVOICE_ENTRY)

    stated_by_line = []
    for child in directive.children:
        if child.type != entry_type:
            continue
        stated_by_line.append((
            child,
            {k: child.metadata[k] for k in ('entry_amount', 'entry_tax')
             if k in child.metadata},
            [dict(block.metadata.items()) for block in child.children
             if block.type == DirectiveType.TAX_BREAKDOWN],
        ))
    declared_totals = {
        k: directive.metadata[k]
        for k in (f'{word}_subtotal', f'{word}_tax_total', f'{word}_total')
        if k in directive.metadata
    }
    if not declared_totals and not any(
            declared or breakdown
            for _child, declared, breakdown in stated_by_line):
        return

    lib = _load()
    entries = list(record.GetEntries())
    unit = record.GetCurrency().get_fraction()
    # Read with the record's own flag, as the writer read it: a credit note
    # holds its lines negated and states them positive, so asking without it
    # would compare the printed invoice against the mirror of what it says.
    is_credit_note = 1 if record.GetIsCreditNote() else 0

    # Worked out for the whole invoice rather than a line at a time, and fitted as
    # the writer fits it: a line's tax is rounded to make the printed invoice's
    # column add up, so the amount on the printed invoice is the fitted one and this is
    # what it is compared against. Read line by line instead, a printed
    # single-line yen invoice states its own 104 against a line of
    # 103.5, and the two only agreed within a tolerance.
    figures = [
        compute_bill_entry_informational(lib, int(raw.instance),
                                         is_credit_note) if is_bill
        else compute_entry_informational(lib, int(raw.instance),
                                         is_credit_note)
        for raw in entries
    ]
    subtotal, tax_total, total = record_totals(lib, record)
    fitted = entries_fitted_to_the_invoice(
        [(raw, amount, tax, breakdown)
         for raw, (amount, tax, breakdown) in zip(entries, figures)],
        unit)

    # Each block against the line it describes, found by matching rather than
    # by counting. GnuCash keeps the entries in its own order —
    # `gncInvoiceAddEntry` inserts by date, then date entered, then
    # description — so the third block of a file need not be the third line
    # of the book, and a figure judged against the wrong line refuses the
    # wrong entry by number or passes where two lines happen to agree.
    matches = (_entry_matches_bill_directive if is_bill
               else _entry_matches_invoice_directive)
    unpaired = list(range(len(entries)))
    for index, (child, declared, breakdown_declared) in enumerate(
            stated_by_line, 1):
        # Always one. Every caller has either paired this record's lines with
        # these blocks through `_lines_match_their_blocks`, or just built the
        # lines from them. A match compares every field, an absent key read as
        # the default the rebuild writes, so two blocks that match one line
        # match the same lines, and taking the first free one never leaves a
        # later block without its own.
        found = next(position for position in unpaired
                     if matches(entries[position], child))
        # A block stating no figures takes its line out of the running all
        # the same. Skipped before the pairing, it left its own line free
        # for a later block to be judged against: two lines alike in every
        # compared field, on a printed invoice where only the second states a tax, and
        # the second block matched the *first* line — refused against a
        # figure that belongs to the line above the one it describes.
        unpaired.remove(found)
        if not declared and not breakdown_declared:
            continue
        _raw, amount, tax, breakdown = fitted[found]
        validate_entry_informational(
            declared, breakdown_declared, (amount, tax, breakdown),
            entry_label=f'{word} {directive.props["id"]!r} entry #{index}',
        )

    if declared_totals:
        validate_invoice_informational(
            declared_totals, subtotal, tax_total, total,
            invoice_label=f'{word} {directive.props["id"]!r}',
        )


def _entry_matches_invoice_directive(entry, ed: 'PlaintextDirective') -> bool:
    """Compare an existing customer-invoice Entry to an INVOICE_ENTRY directive."""
    md = ed.metadata
    if entry.GetDate().strftime("%Y-%m-%d") != md['date']:
        return False
    if entry.GetDescription() != md['description']:
        return False
    if entry.GetAction() != md.get('action', ''):
        return False
    acct = entry.GetInvAccount()
    if acct is None or get_account_full_name(acct) != md['account']:
        return False
    if not _gnc_numeric_equals(entry.GetQuantity(), md['quantity']):
        return False
    if not _gnc_numeric_equals(entry.GetInvPrice(), md['price']):
        return False
    # Every field beyond the account and the figures, read through the same
    # resolution the import writes — so an unnamed key is compared against
    # the default the rebuild would set, not passed over, and a word is
    # read as a word on both sides. Left out of the comparison entirely, a
    # file that changed a discount imported as `unchanged` and the book kept
    # the old figure.
    fields = _entry_fields_named(md, 'invoice')
    if bool(entry.GetInvTaxable()) != fields['taxable']:
        return False
    if bool(entry.GetInvTaxIncluded()) != fields['tax_included']:
        return False
    if (entry.GetNotes() or '') != fields['notes']:
        return False
    if not entry.GetInvDiscount().equal(fields['discount']):
        return False
    if entry.GetInvDiscountType() != fields['discount_type']:
        return False
    if entry.GetInvDiscountHow() != fields['discount_how']:
        return False
    # The table as the writer and the exporter see it: both act on the table
    # itself, not on the flag — `import_bill` sets it whenever the block names
    # one, and `_format_bill_entry` emits it whenever the entry has one. Read
    # only when the entry is taxable, the comparison answered `None` for a
    # line that is not taxable and names a table, while the file said `GST`: a
    # disagreement no import could settle, so the record was destroyed and
    # rebuilt on every run — and on a posted one that unposts it, orphaning
    # the payments each time.
    desired_tt = md.get('tax_table')
    actual_tt_obj = entry.GetInvTaxTable()
    actual_tt = actual_tt_obj.GetName() if actual_tt_obj is not None else None
    return (desired_tt or None) == (actual_tt or None)


def _entry_matches_bill_directive(entry, ed: 'PlaintextDirective') -> bool:
    """Compare an existing vendor-bill Entry to a BILL_ENTRY directive.

    The tax flags included. They were left out on the reasoning that GnuCash
    does not persist `bill_taxable: false`, so comparing them would report
    `updated` on every re-import of a line that is not taxable. That was true of a vendor
    bill handled as a customer invoice — the entry then held an invoice
    pointer, and GnuCash writes the bill-side flags only for an entry that has
    a bill (CLAUDE.md §8). Handled as a bill, both flags round-trip, and
    leaving them out cost the other half: making a line not taxable in the ledger and
    importing again reported `unchanged` and left it taxable.
    """
    from infrastructure.gnucash.engine import load_gnc_engine

    md = ed.metadata
    if entry.GetDate().strftime("%Y-%m-%d") != md['date']:
        return False
    if entry.GetDescription() != md['description']:
        return False
    # Compared like an invoice's: one `GncEntry` field, shown in the bill
    # window's Action column too. Absent from this comparison while the
    # writer set it, an edited action would have imported as `unchanged`.
    if entry.GetAction() != md.get('action', ''):
        return False
    # Read through the resolution the import writes, as the invoice side is:
    # an unnamed key is compared against the default the rebuild sets.
    fields = _entry_fields_named(md, 'bill')
    if (entry.GetNotes() or '') != fields['notes']:
        return False
    if bool(entry.GetBillable()) != fields['billable']:
        return False
    # The customer the line is re-billed to, read the way the export writes
    # it. Left out, a bill whose chargeback customer the ledger had changed
    # answered "already matches", and the run reported `unchanged` while the
    # book kept the old one.
    #
    # A line charged back to a *job* matches neither a stated customer nor
    # nobody, so it is a difference like any other: the rebuild that follows
    # replaces it with what the file says, which is the only way a ledger can
    # fix such a line. Refusing here instead left a book that could be
    # neither exported nor re-imported.
    customer, other_owner = billable_to(load_gnc_engine(), int(entry.instance))
    if other_owner or customer != fields['billable_to']:
        return False
    if entry.GetBillPayment() != fields['payment_type']:
        return False
    acct = entry.GetBillAccount()
    if acct is None or get_account_full_name(acct) != md['account']:
        return False
    if not _gnc_numeric_equals(entry.GetQuantity(), md['quantity']):
        return False
    if not _gnc_numeric_equals(entry.GetBillPrice(), md['price']):
        return False
    if bool(entry.GetBillTaxable()) != fields['taxable']:
        return False
    # `tax_included:` is optional on a bill line and defaults to false, which
    # is the default the resolution applies. Asked for outright, the
    # comparison raised `KeyError: 'tax_included'` on every bill line that
    # leaves it off — which is most of them.
    if bool(entry.GetBillTaxIncluded()) != fields['tax_included']:
        return False
    # The table as the writer and the exporter see it: both act on the table
    # itself, not on the flag — `import_bill` sets it whenever the block names
    # one, and `_format_bill_entry` emits it whenever the entry has one. Read
    # only when the entry is taxable, the comparison answered `None` for a
    # line that is not taxable and names a table, while the file said `GST`: a
    # disagreement no import could settle, so the record was destroyed and
    # rebuilt on every run — and on a posted one that unposts it, orphaning
    # the payments each time.
    desired_tt = md.get('tax_table')
    actual_tt_obj = entry.GetBillTaxTable()
    actual_tt = actual_tt_obj.GetName() if actual_tt_obj is not None else None
    return (desired_tt or None) == (actual_tt or None)


def _refuse_a_lot_owner_naming_no_customer_or_vendor(directive) -> None:
    """Refuse a split's `lot_owner:` that states no customer, vendor or employee.

    `lot_owner:` says the split is an owner's credit and puts it in a lot of
    theirs. The owner is written as `customer:ID`, `vendor:ID` or
    `employee:ID`, the three owners the format writes. An ID with no kind, or
    another kind of owner, states none of them, and was read as nothing: the
    split was imported loose, reported as a transaction like any other, while
    the file said it was somebody's credit.

    Asked of the whole transaction before it is created or edited, so a
    refused file has changed nothing.
    """
    for child in directive.children:
        stated = child.metadata.get('lot_owner')
        if not stated:
            continue
        kind, owner_id, _ = _parse_lot_owner(str(stated))
        if kind in OWNER_KINDS.values() and owner_id:
            continue
        # A `lot_guid:` beside it says which credit, and would be read by
        # nothing too, so it is quoted where the file has one.
        written_guid = _the_characters_a_block_wrote(child.metadata, 'lot_guid')
        and_its_lot = (f' Its lot_guid {written_guid} would then be read by '
                       f'nothing either.' if written_guid else '')
        raise ValueError(
            f'lot_owner {str(stated)!r} on the split on '
            f'{child.props.get("account")!r} states no customer, vendor or '
            f'employee. It says the split is an owner\'s credit, and an owner '
            f'is written as `customer:ID`, `vendor:ID` or `employee:ID`, so '
            f'nothing could put the split in a lot of theirs.{and_its_lot} '
            f'Write the owner that way, or remove the lot_owner: line')


def _set_the_lines_bill_pointer(entry, bill) -> None:
    """Make sure a line being edited holds this bill's owner pointer.

    A `GncEntry` holds two owner pointers and GnuCash's XML writer emits
    the bill-side tax flags only inside `if (gncEntryGetBill(entry))`
    (CLAUDE.md §8). A line added through `gncInvoiceAddEntry` — which is
    what a vendor bill got before `wrap_invoice_or_bill`, and what any book
    written by such a release still holds — has the *invoice* pointer,
    so `b-taxable` and `b-taxincluded` are never written and come back
    defaulted: measured on 5.10, `taxable: false` reloads as true and
    `tax_included: true` reloads as false.

    Rebuilding a bill used to heal that by accident, every line being
    destroyed and added again through the bill's own `AddEntry`. Lines are
    edited in place now, so nothing heals it: such a bill compares unequal
    on every run — reported `updated` for ever while unposted, and refused
    with "unpost-bills first" once posted, which does not fix the pointer
    either.

    `gncEntrySetBill` sets it without touching the bill's entry list, which
    is why the repair is not `AddEntry`: `gncBillAddEntry` returns early
    only when the pointer already names this bill, so on an entry whose
    pointer is null it would set it *and* add a second reference to the
    list. SWIG has no `Entry.SetBill`, so this is ctypes.

    **The invoice pointer has to go with it.** The writer emits a reference
    for each pointer the entry holds, and the reader adds the entry to
    the bill's list once per reference — so a line left holding both
    came back listed twice, and the bill's own export then wrote two
    identical `entry:` blocks for one line. Measured on 5.10: with both
    pointers set the reloaded bill lists one entry twice; with only the
    bill pointer it lists it once and the tax flags written beside it
    survive the save (`a_legacy_bills_entry_owner_probe.py`).

    Called inside the entry's own edit bracket, as every write here is —
    the flags are written in the same bracket, which is what makes them
    reach the file at last.
    """
    from infrastructure.gnucash.engine import load_gnc_engine

    lib = load_gnc_engine()
    entry_ptr = qof_pointer(entry)
    bill_ptr = qof_pointer(bill)
    if lib.gncEntryGetBill(entry_ptr) == bill_ptr:
        return
    lib.gncEntrySetBill(entry_ptr, bill_ptr)
    lib.gncEntrySetInvoice(entry_ptr, None)


def _the_characters_a_block_wrote(metadata, key: str) -> str:
    """The characters a block wrote for a guid key, stripped, or ''.

    Not the value: an unquoted all-digit guid arrives as a number keeping
    the digits it was written with, and `int` has no `.strip()`. Every
    other guid-bearing key reads those digits through `_normalise_guid`;
    the two on a `payment:` block read the value itself and died on the
    form this release legalised — `txn_guid: 2222…22`, which is the
    literal the payment documentation uses.
    """
    declared = metadata.get(key)
    if not _states_a_guid(declared):
        return ''
    return str(getattr(declared, 'source', declared)).strip()


def _refuse_a_payment_guid_nothing_can_parse(directive) -> None:
    """A `txn_guid:` or `txn_split_guid:` nothing can parse refuses, before
    the invoice or bill is compared to the file.

    Read late, or not at all. A record that otherwise matches its file
    answers on `txn_guid:` and returns, so `txn_split_guid:` was never
    looked at: the line was read by nothing — not stored, not acted on,
    `unchanged` reported, and the same silence on every later run. That is
    the case `_the_lot_guid_stated` refuses for in the same release, and a
    guid a reader mistyped says which split settles which record, which is
    not a thing to guess at.

    `_normalise_guid` raises it, so the message is the one the format's
    own table prints — `Invalid GUID format: 'hello'` — wherever a guid is
    misspelt, rather than a second wording for the same mistake.
    """
    for block in directive.children:
        if block.type != DirectiveType.PAYMENT:
            continue
        for key in ('txn_guid', 'txn_split_guid'):
            declared = block.metadata.get(key)
            if _states_a_guid(declared):
                _normalise_guid(declared)
        # The same guids, in the spelling that states them as directives
        # rather than as keys. Read only out of `block.metadata`, this guard
        # missed them entirely, and the two ways that bit are the two this
        # function exists for: where the record otherwise matched, the parse
        # error was swallowed downstream, the block scored one bare slot, and
        # the run said `unchanged` with the mistyped line read by nobody;
        # where it did not, the rebuild ran first and `Unpost(False)`
        # destroyed the posting before the guid was ever parsed.
        for child in getattr(block, 'children', []):
            if child.type == DirectiveType.PAYMENT_TRANSACTION:
                _normalise_guid(child.props['guid'])
                # Every child a `PaymentSplit`: the parser refuses any other line
                # under a `Transaction`.
                for split in getattr(child, 'children', []):
                    _normalise_guid(split.props['guid'])


def _refuse_one_split_stated_by_two_payment_blocks(directive) -> None:
    """Refuse two payment blocks stating the same split, before anything is compared.

    One split is one settlement, stated once. `the_settlement_a_block_states`
    refuses a `PaymentSplit` repeated inside one block, and nothing looked
    across two. Measured on 5.10, a paid invoice's own block read back with its
    payment block repeated read as a payment being added: it changed nothing,
    and the run reported `updated` and saved the book on every read of the
    file. With another memo, the second copy's memo replaced the first, with
    nothing said.

    By guid, whichever spelling states it, `txn_split_guid:` or `PaymentSplit`,
    and asked after `_refuse_a_payment_guid_nothing_can_parse`, so every guid
    here parses.
    """
    kind = 'bill' if directive.type == DirectiveType.BILL else 'invoice'
    seen = set()
    for block in directive.children:
        if block.type != DirectiveType.PAYMENT:
            continue
        # The `Transaction` block decides where both are written, as it does
        # when the payment is applied.
        _txn, stated = the_settlement_a_block_states(block)
        declared = block.metadata.get('txn_split_guid')
        for guid in stated or ([declared] if _states_a_guid(declared) else []):
            wanted = _normalise_guid(guid)
            if wanted in seen:
                raise ValueError(
                    f'{kind} {directive.props.get("id", "")!r}: split {wanted} is '
                    f'stated by two `payment:` blocks. A split settles a {kind} '
                    f'once, so each block must state a split of its own. Remove '
                    f'the repeated block, or state in the second one the split it '
                    f'means.')
            seen.add(wanted)


_PAYMENT_FIGURES = (
    ('amount', 'payment amount must be a number, got {!r}'),
    ('prepayment', 'prepayment field must be a number, got {!r}'),
    ('settled_amount', 'payment settled_amount {!r} is not a number'),
    ('share_price', 'payment share_price {!r} is not a number'),
)


def _refuse_a_payment_figure_nothing_can_read(directive) -> None:
    """A payment block's figure that is not a number refuses, before the
    invoice or bill is compared to the file.

    `amount:`, `prepayment:`, `settled_amount:` and `share_price:` are numbers
    written with a point. A block stating its transaction is matched by guid,
    so on a record that otherwise matched nothing read them: `1OO` for `100`
    was answered `unchanged`. A decimal comma is the same mistake, as
    `docs/multi-currency.md` says of `60,00` for `60.00`; on a new book
    `amount: 100,00` was refused as `[<class 'decimal.ConversionSyntax'>]`,
    and `prepayment: 50,00` on a block stating no transaction was read as
    50.00.

    Asked once, here, so every reader after it takes a number: `#None` is not
    one, and an empty value states nothing.
    """
    for block in directive.children:
        if block.type != DirectiveType.PAYMENT:
            continue
        for key, refusal in _PAYMENT_FIGURES:
            if key not in block.metadata:
                continue
            text = str(block.metadata[key]).strip()
            if not text:
                # An empty figure states nothing — except the amount of a block
                # stating no transaction, which records the payment from what it
                # states. Passed over, INV-001 read back with `amount: ""`
                # compared as changed and was unposted to be rebuilt before the
                # amount was read (measured on 5.10).
                if key == 'amount' and not _names_its_transaction(block.metadata, block):
                    raise Exception(refusal.format(text))
                continue
            try:
                Fraction(text)
            except (ValueError, ZeroDivisionError) as exc:
                raise Exception(refusal.format(text)) from exc


def _refuse_an_amount_that_is_not_the_applied_splits(record, pay_dir, post_acct,
                                                     kind: str, splits) -> None:
    """`amount:` on a block that applies its splits is the sum of them.

    README says so, and the reason is that one file has to mean one thing in
    two books: where the transaction is held the splits applied settle by their
    own figures, and where it is not the payment is entered from the block. So
    `amount: 60` on a block applying 60 and 40 settled the invoice by 100 in
    one and entered 60 in the other.

    Nothing weighed it, because a grouped block is matched by the guids it
    states — `_single_payment_matches`, the only other reader of `amount:`,
    never runs for one. That holds however many splits are named, so a block
    naming exactly one is asked too: it takes the single-split branch, whose
    `amount:` check runs only for a *parked* split, and its slot states a guid
    like any other, so `amount: 999` beside a 60.00 split was read by nobody.

    Each split's own size added up, not the size of their sum, which is what
    the export writes: the two agree wherever the settling splits share a sign,
    and a ledger written the other way round was refused by its own reader.
    """
    stated = (str(pay_dir.metadata.get('amount', '')) or '').strip()
    if not stated:
        return
    # A number: `_refuse_a_payment_figure_nothing_can_read` refused anything
    # else before the record was compared.
    claimed_total = Fraction(stated)
    named_total = sum((abs(numeric_to_fraction(split.GetAmount()))
                       for split in splits), Fraction(0))
    if claimed_total == named_total:
        return
    raise Exception(
        f'{kind} {record.GetID()}: this block states '
        f'{_account_money_str(claimed_total, post_acct)} and applies '
        f'{"a split holding" if len(splits) == 1 else "splits coming to"} '
        f'{_account_money_str(named_total, post_acct)}. '
        f'`amount:` on a payment that applies its splits is the sum of them, '
        f'and a '
        f'residue beside it is stated separately with `prepayment:`: read '
        f'into a book that holds this transaction the splits settle by their '
        f'own figures, and into one that does not the payment is entered from '
        f'the block — so the two would disagree about what moved. State the '
        f'total, or apply only the splits it covers.')


def _refuse_a_split_that_is_not_placeable(split, post_acct, record, kind: str,
                                          key: str) -> None:
    """A split a payment may put in this record's lot, and one it may not.

    Two kinds are placeable: one already on the record's own receivable or
    payable — the settlement as it stands — and one sitting on an account
    money passes through, waiting to be identified as the settlement, which is
    what Q-039 is about. Re-accounting an `Imbalance` split is that second
    kind, and it is what the mechanism is for; before Q-039 only the first was
    accepted.

    Everything else is refused, for two different reasons.

    **Income, expense and equity.** A split there is not money waiting to be
    identified — it is the other side of what the entry already records — so
    moving one to the receivable takes a sale out of the P&L: measured on a
    cash-sale entry, the revenue left `Income:Sales`, the invoice read paid,
    and the entry balanced exactly as before, at exit 0.

    With one exception, and only for a **bill**: where the bill's own posting
    books that same account, the split is a second copy of the bill's own line
    — the supplier having been paid before the bill was posted — and
    moving it to the payable is what leaves the cost booked once. A cost is a
    cost whichever entry holds it. Revenue is not, so an invoice is refused
    on the same shape; `may_become_the_settlement` holds the rule.

    **Anything holding units rather than money.** A settlement is restated in
    the record's own currency, and units are not a currency, so the
    restatement overwrites them: measured on a sale of fund units, naming the
    fund's split moved 1.000 FUNDX onto a USD receivable as 100.00 USD, so the
    fund was short a unit, the invoice read paid, and the entry balanced in
    dollars, at exit 0. Nothing else on this path asks it.

    That one is asked of the **commodity**, not the type, because a type does
    not answer it. GnuCash sets an account's type and its commodity
    independently and `import_account` writes them independently, so
    `type: Asset` beside `commodity.namespace: "FUND"` is a book this tool
    builds — measured, and it loses the units exactly as a Mutual Fund account
    does. Refusing the securities *types* would have closed the account a
    reader expects to hold units and left open the one they do not.

    So the types are a list of what may move, not of what may not: the two are
    different lists, and stating the refusals is what let the fund units
    through in the first place.

    Asked of the split about to move rather than of the spelling that chose it.
    Put on the naming branch alone it left the same split movable through
    `txn_guid:`, which reaches the same place.
    """
    # A split always has an account (CLAUDE.md finding 12).
    account = split.GetAccount()
    if account.GetType() in (ACCT_TYPE_RECEIVABLE, ACCT_TYPE_PAYABLE):
        return
    if may_become_the_settlement(account, record):
        return
    # A bill's own account is the payable; telling its reader about a
    # receivable names an account their book has not got. Asked of the shared
    # helper, so this refusal and the ones `payment_links.py` raises two
    # statements later cannot drift apart — which they had.
    own_account = the_records_own_account(kind)
    commodity = account.GetCommodity()
    why = ('holds ' + commodity.get_mnemonic() + ', which is not a currency'
           if not holds_money(account) and commodity is not None
           else 'is neither this ' + kind.lower() + "'s own " + own_account
           + ' nor an account money passes through')
    # A units split is refused whoever posts where, so the advice about the
    # posting is not offered to one: it would send a reader whose fund sits on
    # an account the record posts to down a path that cannot take them.
    if not holds_money(account):
        raise Exception(
            f'{kind} {record.GetID()}: the split {key} would place is on '
            f'{get_account_full_name(account)!r}, which {why}. A settlement '
            f'on this {kind.lower()}\'s {own_account} is restated in its own '
            f'currency, and units are not money, so putting this split on that '
            f'account would overwrite them. State the guid of the split that '
            f'received the money.')
    # And the posting is offered only where it could actually take this split.
    # It is a bill's allowance, an invoice's never — revenue leaving the profit
    # and loss being the failure this path was reported for — and on a bill it
    # is closed to income and equity, a bill's own line being bookable to
    # either. A rebate split was told to state the guid of a split this bill
    # posts to, and handed back the account it had just stated.
    #
    # And only where the posting books an account that could take one. A bill
    # whose only entry is a rebate posts to the payable and to income, so
    # there is no such account and the advice has nothing to offer. Printed
    # anyway it said the bill posted to "nothing yet", which reads as a bill
    # that has not been posted; this one had been.
    posting_books = accounts_the_posting_books(record)
    could_move_it = (kind.lower() == 'bill'
                     and account.GetType() not in (ACCT_TYPE_INCOME,
                                                   ACCT_TYPE_EQUITY)
                     and bool(posting_books))
    remedy = (f'This one posts to '
              f'{", ".join(repr(name) for name in posting_books)}. State the '
              f'guid of a split on an account this {kind.lower()} posts to, '
              f'or the guid of the split that received the money.'
              if could_move_it
              else 'State the guid of the split that received the money.')
    allowance = (f' — unless this {kind.lower()} posts to that same account, '
                 f'when the split is a second copy of its own line, and moving '
                 f'it to the payable is what leaves the cost booked once'
                 if could_move_it else '')
    raise Exception(
        f'{kind} {record.GetID()}: the split {key} would place is on '
        f'{get_account_full_name(account)!r}, which {why}. A split a payment '
        f'places is either the settlement already, or money waiting somewhere '
        f'to be identified as one. An income, expense or equity split is the '
        f'other side of what the entry records, so moving it to the '
        f'{own_account} takes it out of the books it belongs to while every '
        f'figure goes on balancing{allowance}. {remedy}')


def _park_the_declared_residue(record, book, lib, existing_tx, post_acct,
                               txn_guid: str, declared: str,
                               claimed_guids, fx_rates=None) -> None:
    """`prepayment:` reconciled against the splits this block does not name.

    What a payment left over is what it did not settle, so the figure is
    weighed against the receivable splits of the transaction **outside** the
    ones the block claims — one for the spelling that names a single split,
    all of them for a `Transaction` block that names several. Each loose one
    becomes a lot of the owner's; a sibling already parked keeps the lot
    `lot_owner:` put it in, and still counts toward the declared figure.

    Written against a single split alone, a payment of two settling
    splits counted its own other half as residue: 60 named, 40 settling
    beside it and 50 genuinely left over came to 90 against a declared 50, so
    a ledger this tool wrote was refused by its own importer in any book that
    had to build the transaction rather than look it up.
    """
    # A number, as `_refuse_a_payment_figure_nothing_can_read` made it.
    declared_prepay = Fraction(declared)
    loose_siblings = []
    actual_prepay = Fraction(0)
    for raw_sp in existing_tx.GetSplitList():
        if split_guid(raw_sp) in claimed_guids:
            continue
        # A split always has an account (CLAUDE.md finding 12).
        sp_acct = raw_sp.GetAccount()
        if get_account_full_name(sp_acct) != get_account_full_name(post_acct):
            continue
        # Not another record's portion, and not an orphan of this tool's own
        # unpost. `payment_residue` — which writes every `prepayment:` line —
        # skips both, and a reader that counted the first made 230.00 of a
        # 50.00 residue on a wire covering two invoices.
        if _is_not_a_residue(raw_sp):
            continue
        actual_prepay += abs(numeric_to_fraction(raw_sp.GetAmount()))
        if raw_sp.GetLot() is None:
            loose_siblings.append(raw_sp)
    if actual_prepay != declared_prepay:
        raise Exception(
            f'declared `prepayment: {declared}` does not '
            f'match the residual AR/AP splits on tx {txn_guid!r} '
            f'(sum of loose siblings = '
            f'{_account_money_str(actual_prepay, post_acct)})')
    cost = _the_overpayments_cost(record, existing_tx.GetDate().date(), fx_rates)
    existing_tx.BeginEdit()
    for sib in loose_siblings:
        new_lot_ptr = lib.gnc_lot_new(int(book.instance))
        lib.xaccAccountInsertLot(int(post_acct.instance), new_lot_ptr)
        lib.gnc_lot_add_split(new_lot_ptr, int(sib.instance))
        # The residual is the record owner's credit — attach the owner so the
        # parked lot is visible to the open_prepayment summary /
        # find-prepayments, not a silent ownerless credit.
        _attach_record_owner_to_lot(lib, record, new_lot_ptr)
        # And it is money the book holds and owes back, so it opens a cost
        # basis, as the residue of a split the import divides does. Asked here,
        # once the split is in its owner's lot, since that lot is what makes
        # it a credit rather than a settlement. Only a split parked here: one
        # already in a lot came with the lot `lot_owner:` put it in, and with
        # whatever `cost_basis_balance:` its file stated. Measured without
        # this: a 200.00 USD wire divided in the file left its 100.00 USD
        # credit "none recorded" from a CAD bank, and unlisted from a USD one,
        # where the same wire divided by the import was listed at 100.00.
        if cost is not None:
            record_borrowed_basis(sib, cost)
    existing_tx.CommitEdit()
    # And the dollars that arrived with the credit, on the bank's split, as
    # the same wire divided by the import opens them (Q-054). Whether or not
    # the credit was parked here: in an export, `lot_owner:` has put it in its
    # lot already, and a book written before Q-054 has no cost basis on the
    # bank's split for the export to state. A split that has one is left as
    # it is.
    if cost is not None:
        _open_the_bank_split_an_overpayment_brought_in(existing_tx, record, cost)


def _the_account_the_file_posts_to(book, directive):
    """The receivable or payable the `posted:` block names, or None.

    Read from the file rather than from the record, because the check that
    wants it runs before the record is in hand — an unchanged one is never
    looked up at all.
    """
    for child in directive.children:
        if child.type != DirectiveType.POSTED:
            continue
        for key in ('ar_account', 'ap_account'):
            name = child.metadata.get(key)
            if name:
                return find_account(book.get_root_account(), name)
    return None


def _refuse_a_stated_amount_the_applied_splits_contradict(book, directive,
                                                          post_acct) -> None:
    """`amount:` against the splits the block applies, before the comparison.

    Asked on the apply side alone it was asked only of a record being changed,
    and a record that already matches is never applied — a grouped block's slots
    pair by guid, and nothing in the comparison reads `amount:`. So editing a
    settled block's figure reported `unchanged` and left the ledger stating 60
    for money that moved 100, which is the "one file, two meanings in two
    books" the check exists to close, arriving by the one door it could not
    see.

    **The spelling that states its splits, and only that one.** `amount:` is a
    different figure on the other: `_bank_side_figure_of` reads it as what
    moved through the bank, residue included, which is what the overpayment
    remedy prints — `amount: 120` beside a 100.00 split and `prepayment: 20`.
    Weighed against the split the key states, that remedy is refused by the tool that
    printed it, on eight round-trips. So the two are asked different questions
    on purpose, and README says which is which.

    Only where the book holds the splits and they sit on this record's own
    posted account. A guid matching nothing is a printed invoice being read into a fresh
    book, where the payment is entered from the block and there is no split to
    weigh; and a split still parked on another account states a figure that
    stood in for the receivable, which
    `_refuse_a_payment_that_would_fall_short` weighs against the bank instead.
    """
    if post_acct is None:
        return
    for block in directive.children:
        if block.type != DirectiveType.PAYMENT:
            continue
        if _paid_from_credit(block.metadata):
            continue
        stated = (str(block.metadata.get('amount', '')) or '').strip()
        if not stated:
            continue
        # Only the spelling that states its splits. `amount:` means a different
        # figure on the other one — `_bank_side_figure_of` reads it as what
        # moved through the bank, residue and all — so weighing it against the
        # splits would refuse the remedy this tool prints for an overpayment:
        # `amount: 120` naming a 100.00 split beside `prepayment: 20`. The two
        # spellings genuinely differ here, and README says which is which.
        _txn, stated = the_settlement_a_block_states(block)
        wanted = [_normalise_guid(guid) for guid in stated]
        if not wanted:
            continue
        # Per block. Written as `return` these two skipped every *later* block
        # on the record as well, so one block pasted from another book's printed invoice
        # — its guids matching nothing here — silenced the check for a second
        # block that misstated splits this book does hold.
        found = []
        for guid in wanted:
            split = _the_split_this_book_holds(book, guid)
            if split is None:
                found = None
                break
            account = split.GetAccount()
            if account is None or get_account_full_name(account) != \
                    get_account_full_name(post_acct):
                found = None
                break
            found.append(split)
        if found is None:
            continue
        # And the residue it declares, against the receivable splits of the
        # transaction the block does *not* name — which is what the apply side
        # weighs it against, and which nothing weighed once the settlement was
        # in the book. `prepayment:` sat where `amount:` sat: a grouped block's
        # slots pair by guid, so the comparison that reads it for the key
        # spelling never runs for this one, and editing a settled block's
        # `prepayment: 50` to `999` read back `unchanged` with the ledger
        # asserting a credit the book has not got.
        _refuse_a_residue_the_transaction_contradicts(
            found[0].GetParent(), block, post_acct, set(wanted))
        _refuse_an_amount_that_is_not_the_applied_splits(
            _RecordName(directive), block, post_acct,
            'Bill' if directive.type == DirectiveType.BILL else 'Invoice',
            found)


def _refuse_a_payment_account_its_transaction_did_not_use(book, directive) -> None:
    """A block stating its transaction and an account that transaction has no split on refuses.

    The block says where the money went twice: `txn_guid:` states the movement,
    and `account:` states the account it went through. Where the book holds that
    transaction and it has no split on that account, the two disagree, and
    nothing an import does makes them agree. Measured on 5.10, a paid invoice's
    own block read back with `bank_account:` changed read as a changed payment:
    the invoice was unposted, its posting transaction destroyed and posted
    again under a new one, and `updated` reported with exit 0. The export still
    wrote the old account, and every later read of the file did it all again.

    So it is asked before the comparison, beside the other refusals nothing is
    written ahead of. Only where the book holds the transaction: a guid that
    matches nothing is a printed invoice read into a book that never held the money, and
    the payment is recorded from the block. A `from_credit:` block states no
    account, because no bank moved anything.
    """
    for block in directive.children:
        if block.type != DirectiveType.PAYMENT or _paid_from_credit(block.metadata):
            continue
        block_txn, _splits = the_settlement_a_block_states(block)
        txn_guid = block_txn or _the_characters_a_block_wrote(block.metadata, 'txn_guid')
        account = block.metadata.get('account') or block.metadata.get('bank_account')
        if not _states_a_guid(txn_guid) or not account:
            continue
        transaction = _find_transaction_by_guid(book, _normalise_guid(txn_guid))
        # A posting never reaches here: `_refuse_a_payment_stating_a_posting`
        # refuses one just before, and correcting `account:` would not change
        # that answer.
        if transaction is None:
            continue
        # A split always has an account (CLAUDE.md finding 12).
        if any(get_account_full_name(split.GetAccount()) == account
               for split in transaction.GetSplitList()):
            continue
        kind = 'bill' if directive.type == DirectiveType.BILL else 'invoice'
        raise Exception(
            f'{kind} {directive.props.get("id", "")!r}: this block says the money '
            f'is in {account!r}, and tx {_normalise_guid(txn_guid)!r} has no split '
            f'on that account. Check `account:` against the transaction, or state '
            f'the guid of the transaction the payment is really on.')


def _refuse_a_payment_stating_a_posting(book, directive, record) -> None:
    """A payment block stating a posting transaction refuses, before anything is compared.

    `refuse_a_posting_transaction` says why a posting pays nothing, and it was
    asked only when the payment was applied. On a record the book holds, that
    is after the rebuild: measured on 5.10, a paid invoice's ledger read back
    with its payment's `txn_guid:` set to the invoice's own posting read as a
    changed payment, the rebuild unposted the invoice and so destroyed that
    posting, the guid then matched nothing, and the payment the invoice had was
    put back. The run reported `updated` with exit 0, a corrected memo never
    landed, and every later read did the same under a new posting guid.

    `record` is the invoice or bill the book holds, or None for one this file
    creates, which has no posting of its own yet.
    """
    kind = 'Bill' if directive.type == DirectiveType.BILL else 'Invoice'
    asked_of = record if record is not None else _RecordName(directive)
    for block in directive.children:
        if block.type != DirectiveType.PAYMENT or _paid_from_credit(block.metadata):
            continue
        block_txn, _splits = the_settlement_a_block_states(block)
        txn_guid = block_txn or _the_characters_a_block_wrote(block.metadata, 'txn_guid')
        if not _states_a_guid(txn_guid):
            continue
        wanted = _normalise_guid(txn_guid)
        transaction = _find_transaction_by_guid(book, wanted)
        if transaction is not None:
            refuse_a_posting_transaction(
                asked_of, transaction, kind,
                '`Transaction`' if block_txn else '`txn_guid:`', wanted)


def _refuse_a_payment_block_that_cannot_settle_its_record(book, directive, record) -> None:
    """A payment block stating a split or an account that cannot settle its record refuses.

    Asked before the comparison. A record whose block matches it on
    `txn_guid:` is answered `unchanged` and no payment is applied, so the
    refusals the payment path makes were never asked, while the block's memo
    was still written onto whatever split the block stated. Measured on 5.10,
    each of these read `unchanged` with exit 0:

    - a split in another invoice's or bill's lot: one deposit settling INV-A
      and INV-B, and INV-A's block read on its own stating INV-B's split, wrote
      INV-A's memo onto INV-B's settlement;
    - the payment's own side: `txn_split_guid:` stating the split on the
      account the block says the money moved through, which settles nothing,
      and the memo went onto the bank split;
    - the account the record posts to stated as the payment's account: the
      memo went onto the receivable split, and the bank split did not follow.

    A split or a transaction the book does not hold is passed over, as a printed invoice
    read into another book states them. A `from_credit:` block states no account
    and is checked where the credit is spent.
    """
    kind = 'bill' if directive.type == DirectiveType.BILL else 'invoice'
    doc_id = directive.props.get('id', '')
    asked_of = record if record is not None else _RecordName(directive)
    posted = _the_account_the_file_posts_to(book, directive)
    posted_name = get_account_full_name(posted) if posted is not None else None
    for block in directive.children:
        if block.type != DirectiveType.PAYMENT or _paid_from_credit(block.metadata):
            continue
        account = block.metadata.get('account') or block.metadata.get('bank_account')
        if account and account == posted_name:
            raise Exception(
                f'{kind} {doc_id!r}: this payment block states {account!r} as the '
                f'account the money moved through, and that is the account this '
                f'{kind} posts to. A payment moves money between that account and '
                f'another one: state the account the money went through.')
        block_txn, stated = the_settlement_a_block_states(block)
        txn_guid = block_txn or _the_characters_a_block_wrote(block.metadata, 'txn_guid')
        declared = block.metadata.get('txn_split_guid')
        splits = stated or ([declared] if _states_a_guid(declared) else [])
        if not _states_a_guid(txn_guid) or not splits:
            continue
        transaction = _find_transaction_by_guid(book, _normalise_guid(txn_guid))
        if transaction is None:
            continue
        held = {split_guid(split): split for split in transaction.GetSplitList()}
        key = '`PaymentSplit`' if block_txn else '`txn_split_guid:`'
        for guid in splits:
            wanted = _normalise_guid(guid)
            split = held.get(wanted)
            if split is None:
                continue
            # A split always has an account (CLAUDE.md finding 12).
            # Said as the payment path says it, which is where a record that is
            # being changed met it before this.
            if account and get_account_full_name(split.GetAccount()) == account:
                raise Exception(
                    f'{kind.capitalize()} {doc_id}: {key} {wanted!r} is on '
                    f'{account!r}, and this {kind} posts to {posted_name!r}. Every '
                    f'split a payment applies has to be one that settles this '
                    f'{kind} — apply the {the_records_own_account(kind)} splits, '
                    f'not the bank side.')
            _refuse_a_split_settling_another_record(
                asked_of, split, kind.capitalize(), doc_id, wanted)


def _refuse_a_payment_account_with_no_commodity(book, directive) -> None:
    """A payment block whose account has no commodity refuses, stating the account.

    GnuCash keeps an account with no commodity through a save and a reload, so
    a book can hold one, and a payment through it has no currency to be
    recorded in. Measured on 5.10, a block paying into one ended the import
    with `'NoneType' object has no attribute 'get_mnemonic'`, read off the
    account while working out the rate the payment settles at.

    Asked before the comparison, beside the other refusals nothing is written
    ahead of. An account the book does not hold is left to the refusal that
    says so, and a `from_credit:` block states no account, because no bank moved
    anything.
    """
    root = book.get_root_account()
    for block in directive.children:
        if block.type != DirectiveType.PAYMENT or _paid_from_credit(block.metadata):
            continue
        name = block.metadata.get('account') or block.metadata.get('bank_account')
        # Not asked with no name: `find_account` answers that with the root.
        account = find_account(root, name) if name else None
        if account is None or account.GetCommodity() is not None:
            continue
        kind = 'bill' if directive.type == DirectiveType.BILL else 'invoice'
        raise Exception(
            f'{kind} {directive.props.get("id", "")!r}: {name!r} has no '
            f'commodity, so a payment through it has no currency to be '
            f'recorded in. Set a commodity on the account, and import again.')


def _refuse_a_split_on_an_account_with_no_commodity(book, directive) -> None:
    """A transaction block with a split on an account with no commodity refuses, before anything is built.

    GnuCash keeps such an account through a save and a reload, and a split is
    an amount of its account's commodity, so a split on one has none to be an
    amount of. `export` refuses a book holding one. Measured on 5.10: `import`
    took the split at exit 0, as a new transaction and with `--strategy update`
    alike, stored an amount of 10/1 beside a value of 1000/100, and wrote a
    book the export then refused.

    Asked first on both ways in, so the cost and balance checks never meet
    such an account. An account the book has not got is left to the refusal
    that says so.
    """
    root = book.get_root_account()
    # Every child is a split: the parser refuses any other line under a
    # transaction.
    for child in directive.children:
        name = child.props['account']
        account = find_account(root, name)
        if account is None or account.GetCommodity() is not None:
            continue
        raise Exception(
            f'{name!r} has no commodity, and the transaction '
            f'{directive.props.get("tx_desc") or ""!r} on '
            f'{directive.props.get("date", "?")} has a split on it. A split is '
            f'an amount of its account\'s commodity, so this one has none to '
            f'be an amount of. Set a commodity on the account, and import again.')


class _RecordName:
    """Just enough of a record for a refusal to name the file's own id.

    The amount check runs before the invoice or bill is in hand — that is the
    point of it — so it is passed the id the directive states rather than one
    read back off an object that may not exist yet.
    """

    def __init__(self, directive):
        self._id = directive.props.get('id', '')

    def GetID(self):  # noqa: N802 - matches the GnuCash object it stands in for
        return self._id

    def GetPostedTxn(self):  # noqa: N802 - matches the GnuCash object it stands in for
        """None: a record the book does not hold yet has no posting."""
        return None

    def GetPostedLot(self):  # noqa: N802 - matches the GnuCash object it stands in for
        """None: a record the book does not hold yet has no lot."""
        return None


def _is_not_a_residue(split) -> bool:
    """Whether this split is something other than what a payment left over.

    The writer's rule, in one place both readers ask. `payment_residue` — which
    writes every `prepayment:` line — skips two kinds of split, and copying
    only the first over made the readers disagree with it:

    - one in a lot that names an invoice or a bill, which is that record's own
      portion of the deposit;
    - one this tool's own unpost orphaned, which is a settlement waiting to be
      put back rather than money left over. An orphan is *not* the first kind —
      unposting leaves the lot naming nothing (CLAUDE.md §10), which is the
      whole reason the mark exists — so it slipped through: measured, a wire
      whose other settlement had been unposted counted that loose 50.00 toward
      a declared 30.00 and made it 80.00, and the export was refused by its own
      importer before the comparison that would have said `unchanged`.
    """
    return _settles_another_record(split) or is_a_bank_paid_orphan(split)


def _settles_another_record(split) -> bool:
    """Whether this split is some invoice's or bill's own portion.

    A split sitting in a lot that names a record was never left over — it is
    that record's share of the deposit. `payment_residue`, the writer of every
    `prepayment:` line, skips one for exactly that reason, and a reader that
    counted it made 230.00 of a 50.00 residue on a wire covering two invoices,
    refusing a ledger this tool had itself written.

    Unless it was spent from the owner's credit, which the writer excepts too:
    that money was the owner's on the day the payment landed, and a rebuild
    reaches the block before anything has taken it.
    """
    lot = split.GetLot()
    if lot is None or not _lot_is_still_on_its_account(split, lot):
        return False
    if _split_came_from_credit(split):
        return False
    # `qof_instance`, not `qof_pointer`: this is the SWIG call, which wants the
    # wrapper rather than the address (CLAUDE.md finding 17), and
    # `_refuse_a_split_settling_another_record` asks the same question the same
    # way a few lines above.
    return bool(gc.gncInvoiceGetInvoiceFromLot(qof_instance(lot)))


def _refuse_a_residue_the_transaction_contradicts(transaction, block,
                                                  post_acct, claimed) -> None:
    """`prepayment:` against the splits the block does not name.

    The same question `_park_the_declared_residue` asks on the apply side, and
    for the same reason — a residue is what the payment did not settle, so it
    is weighed against the receivable splits of the transaction outside the
    ones claimed.

    Asked here as well because the apply side never sees a record that already
    matches, and a grouped block's slots pair by split guid: the comparison
    that reads `prepayment:` for the key spelling does not run for this one.
    So an edited figure read back `unchanged`, leaving the ledger asserting a
    credit the book does not hold.
    """
    stated = (str(block.metadata.get('prepayment') or '')).strip()
    if not stated or transaction is None:
        return
    # A number, as `_refuse_a_payment_figure_nothing_can_read` made it.
    declared = Fraction(stated)
    actual = Fraction(0)
    for split in transaction.GetSplitList():
        if split_guid(split) in claimed:
            continue
        account = split.GetAccount()
        if account is None or get_account_full_name(account) != \
                get_account_full_name(post_acct):
            continue
        if _is_not_a_residue(split):
            continue
        actual += abs(numeric_to_fraction(split.GetAmount()))
    if actual == declared:
        return
    # No `Invoice <id>:` prefix — `import_business_objects` wraps every
    # failure with the record's own name, and saying it here printed it twice.
    raise Exception(
        f'this block declares `prepayment: '
        f'{_account_money_str(declared, post_acct)}` and the splits it does '
        f'not apply come to {_account_money_str(actual, post_acct)} on '
        f'{get_account_full_name(post_acct)!r}. A residue is what the payment '
        f'did not settle, so it is what the transaction has left over. State '
        f'that, or apply the splits the rest of it settles.')


def _the_split_this_book_holds(book, guid: str):
    """The split with this guid, or None where the book has not got it."""
    from gnucash import Split
    from gnucash.gnucash_core_c import GncGUID, string_to_guid, xaccSplitLookup

    gnc_guid = GncGUID()
    # Parses: both callers pass a guid `_normalise_guid` has read, and it
    # refuses one that does not.
    string_to_guid(guid, gnc_guid)
    raw = xaccSplitLookup(gnc_guid, book.instance)
    return Split(instance=raw) if raw else None


def _refuse_a_credit_block_stating_a_transaction(directive) -> None:
    """`Transaction` / `PaymentSplit` on a `from_credit:` block, before the
    record is compared to the file.

    There is no grouped spelling of a credit block — the directives are read by
    the branch that links a bank transaction, and a `from_credit:` block goes
    to the one that spends an owner's credit, which knows only `txn_guid:` and
    `txn_split_guid:`.

    Asked inside that branch, it was asked only of a block being *applied*, and
    an unchanged record never gets there. `payment_slots` counts a settlement
    per `PaymentSplit` whatever kind of block it sits in, and a slot stating a
    guid is matched by that guid alone, so an exported credit block — which
    already states its transaction and split in the two keys — with a
    `Transaction` naming the same two added to it matched its own settlement
    and reported `unchanged`, with the directive read by nobody. That is the
    silent unread line the refusal exists for, on the one path that never
    reached it. So it is asked here, beside the guid guard, ahead of the
    comparison and of any unpost.
    """
    for block in directive.children:
        if block.type != DirectiveType.PAYMENT:
            continue
        if not _paid_from_credit(block.metadata):
            continue
        named = [child for child in getattr(block, 'children', [])
                 if child.type in (DirectiveType.PAYMENT_TRANSACTION,
                                   DirectiveType.PAYMENT_SPLIT)]
        if not named:
            continue
        # No `invoice "…":` prefix — `import_business_objects` wraps every
        # failure with one, and saying it here printed the record twice.
        raise Exception(
            'a payment with '
            '`from_credit: true` states the credit it applies in `txn_guid:` '
            'and `txn_split_guid:`. There is no grouped spelling of a credit '
            'block — a `Transaction` block is read by the branch that links a '
            'bank transaction, and this is not it — so the `Transaction` here '
            'would be a line the file states and the run ignores. State the '
            'credit in those two keys, or drop `from_credit:` if a bank '
            'transaction really settled this.')


def _refuse_a_credit_block_stating_an_account_or_a_date(directive) -> None:
    """`account:`, `bank_account:` or `date:` on a `from_credit:` block, before
    the record is compared to the file.

    A credit moves no money, so a block spending one has no account and no
    date of its own. Asked only where the credit was applied, an unchanged
    record never got there: measured on 5.10, INV-002 settled out of its
    customer's credit and read back from its own export with any of the three
    added to that block reported `unchanged` with exit 0, and the line was
    read by nobody.
    """
    for block in directive.children:
        if block.type != DirectiveType.PAYMENT or not _paid_from_credit(block.metadata):
            continue
        md = block.metadata
        # No `invoice "…":` prefix — `import_business_objects` wraps every
        # failure with one.
        for key in ('bank_account', 'account'):
            if md.get(key):
                raise Exception(
                    f'a payment with `from_credit: true` states no account — '
                    f'the money is already in the book, on the credit '
                    f'`txn_split_guid:` states. Drop `{key}:`, or drop `from_credit:` '
                    f'if a bank really paid this.')
        if md.get('date'):
            raise Exception(
                'a payment with `from_credit: true` has no date of its own — '
                'GnuCash records none for applying a credit. Use '
                '`credit_dated:` for the date of the transaction the credit '
                'arrived in.')


def _the_file_states_a_posting_this_book_has(book, directive) -> bool:
    """Does the `posted:` block's `posted_txn_guid:` name a transaction
    this book holds *now*?

    Asked before a rebuild unposts, because `gncInvoiceUnpost` destroys the
    posting transaction: afterwards a guid that named this book's own
    posting names nothing at all, and the two cases — an invoice being
    rebuilt where it lives, and one read into a book that never held its
    transactions — become indistinguishable by the only thing left to ask.
    """
    for block in directive.children:
        if block.type != DirectiveType.POSTED:
            continue
        declared = block.metadata.get('posted_txn_guid')
        if not _states_a_guid(declared):
            return False
        return _find_transaction_by_guid(
            book, _normalise_guid(declared)) is not None
    return False


def _note_a_posting_guid_this_book_has_not_got(declared, kind: str, id_: str,
                                               was_this_books: bool) -> None:
    """Say that a `posted_txn_guid:` named nothing here, and a posting was
    made instead.

    Not an error: a printed invoice states the *source* book's posting
    transaction, and reading it somewhere else is what printing one is for.
    But it was silent, while the payment side has always said the same
    thing about `txn_guid:` — so the one line of the printed invoice that could not
    be honoured passed without a word, and a reader comparing two books
    found a posting transaction they had no way to know had been minted
    here.

    Said once, where the posting is made. A later import of the same file
    changes nothing and says nothing.

    **Not where this run destroyed the posting itself.** An ordinary edit
    to a posted invoice — its notes, its due date — unposts it, and
    `gncInvoiceUnpost` destroys the posting transaction, so by the time the
    file's guid is looked up it names nothing whatever book this is. Said
    there, the note would tell a reader that their own ledger names a
    transaction their book has not got, for what is a supported edit, and
    the guid it quotes was the book's own moments earlier. The caller asks
    before unposting, and this stays quiet where the answer was yes.

    **Nor after `unpost-invoices` / `unpost-bills`**, the remedy the
    line-edit refusal names, though nothing here has to know that: the
    posting was destroyed in an earlier run and no check could remember
    it, but an export is the whole book, so the posting transaction is in
    the ledger's transaction section under the same guid and is created
    before the invoices and bills are read. By the time the `posted:` block is
    reached the guid matches a transaction this book has — the one it always
    was — and the record is linked back to it rather than posted afresh.
    Measured, in `test_a_printed_invoice_reads_into_another_book.py`.

    So what is left to speak about is a printed invoice read where its
    transactions are not: a printed one, which has no transaction
    section at all.
    """
    if not _states_a_guid(declared) or was_this_books:
        return
    guid = _normalise_guid(declared)
    logging.warning(
        'posted_txn_guid %r matches no transaction in this book; posting %s '
        '%r afresh', guid, kind, id_)
    _echo_note(f'note: posted_txn_guid {guid!r} matches no transaction in this '
               f'book — posting {kind} {id_!r} afresh, under a new '
               f'transaction of its own. Export from this book for its guid.')


def _posted_matches_directive(invoice, posted_dir: 'PlaintextDirective',
                              ar_or_ap_key: str) -> bool:
    """Compare an existing posted invoice/bill's posting state to a POSTED directive."""
    md = posted_dir.metadata
    # Asked only of a posted record, which has its posted account and its
    # posting transaction: both callers check it is posted first.
    posting_acct = invoice.GetPostedAcc()
    if get_account_full_name(posting_acct) != md[ar_or_ap_key]:
        return False
    posted_date = invoice.GetDatePosted()
    if posted_date.strftime("%Y-%m-%d") != md['date']:
        return False
    due_date = invoice.GetDateDue()
    if due_date.strftime("%Y-%m-%d") != md['due']:
        return False
    posting_txn = invoice.GetPostedTxn()
    if posting_txn.GetDescription() != md['memo']:
        return False
    declared_posted_guid = md.get('posted_txn_guid')
    if not _states_a_guid(declared_posted_guid):
        return True
    wanted = _normalise_guid(declared_posted_guid)
    if _normalise_guid(posting_txn.GetGUID().to_string()) == wanted:
        return True
    # A guid this book does not hold is not authoritative, which is what the
    # payment side has always said about `txn_guid:` and this side did not.
    # A printed invoice states the *source* book's posting transaction, and
    # the book that reads it posts one of its own under a guid GnuCash
    # minted — so read strictly, the invoice was out of date the moment it
    # arrived, and every re-import of the same unedited file unposted it,
    # destroyed the posting, orphaned the payment with a warning about it,
    # and posted it again under a new guid. Measured on a printed invoice
    # read twice into another book: bdfc62ec… became fb35b412….
    #
    # Where the book does hold that transaction, it is a real disagreement:
    # the file says this record is posted through one transaction and the
    # book has it posted through another, so the file is out of date.
    return _find_transaction_by_guid(posting_acct.get_book(), wanted) is None


def _spend_the_owners_credit_valued_in_another_currency(record) -> None:
    """Spend the owner's credit valued in another currency, oldest first, as a `from_credit:` block spends one.

    GnuCash's own application values such a credit at par on 3.8, 4.4 and 4.13
    (CLAUDE.md finding 19). Measured on 4.13 for part of one: 40.00 USD taken
    from a 100.00 USD credit received from a CAD bank at 1.37 left 97.00 USD of
    credit valued at 97.00 CAD, with no cost basis balance, and the import
    exited 0. So such a credit is divided here, where the value is divided with
    the amount and the cost basis moves onto what is left, and `AutoApplyPayments`
    applies whatever the record still owes after.

    Only a credit whose value is not its amount, which is the one the engine
    gets wrong. A credit valued in its own currency, a settlement an unpost
    loosened, and a credit note are left to the engine as before. So where an
    owner holds both kinds, the credit valued in another currency is spent
    first, whatever its date against the other.
    """
    from infrastructure.gnucash.engine import load_gnc_engine

    post_acct = record.GetPostedAcc()
    lot = record.GetPostedLot()
    is_bill = record.GetOwnerType() in _PAYABLE_OWNERS
    kind = 'Bill' if is_bill else 'Invoice'
    owner = _the_customer_or_vendor_of(record)
    credits = []
    for split in post_acct.GetSplitList():
        amount = numeric_to_fraction(split.GetAmount())
        # A customer's credit is a credit of the receivable, a vendor's a debit
        # of the payable.
        if amount == 0 or (amount > 0) != is_bill:
            continue
        if numeric_to_fraction(split.GetValue()) == amount:
            continue
        if not _sits_in_an_owners_credit(split) or _recorded_owner_of(split) != owner:
            continue
        credits.append(split)
    credits.sort(key=lambda split: (split.GetParent().GetDate(), split_guid(split)))

    for split in credits:
        owed = _still_owed(record, lot, post_acct)
        if owed <= 0:
            break
        covering = abs(numeric_to_fraction(split.GetAmount()))
        if covering > owed:
            _settle_from_one_split(
                load_gnc_engine(), post_acct.get_book(), record, split.GetParent(),
                split, post_acct, lot, owed, covering, kind, record.GetID(),
                from_credit=True)
        else:
            _attach_split_to_lot(split, lot)
            _mark_spent_credit(split)


def _apply_owner_credit(record) -> None:
    """Have the engine apply the owner's credit to this invoice or bill.

    What `auto_apply_credit: true` asks for: whichever of the owner's open
    credits the engine reaches for, in its own order. A `from_credit:` block
    does not come here — it states the credit to spend, and one bigger than the
    record goes through `_settle_from_one_split`, which takes no instruction
    from the engine about which credit it is. What the application does to the
    splits — carving a credit, copying stored figures onto everything it makes
    — is put right here, once, rather than at each caller.
    """
    account = record.GetPostedAcc()
    _spend_the_owners_credit_valued_in_another_currency(record)
    # One walk for both: the keys, and which splits were here beforehand. That
    # second question used to have a walk of its own, and the first was
    # filtered to the splits holding cost basis keys; now that it reads the whole
    # account, its own guids are the answer.
    basis_before = _basis_splits_on(account)
    lot_before = _splits_in_lot(record)
    record.AutoApplyPayments()
    _move_basis_across_applied_credit(record, basis_before, set(basis_before))
    _mark_applied_from_credit(record, lot_before)
    posting, spent = _the_credit_spent_draws_on_the_records_cost_basis(record)
    # `auto_apply_credit: true` has no line to state where a difference goes.
    # A credit recorded at another cost than the record's realizes one, and
    # the file has to say where: spent by a `from_credit:` block, which states
    # it with a `$residual$` line.
    realized = _what_spending_the_credit_realized(
        record.GetBook(), record, posting, spent)
    if realized:
        kind = kind_of(record)
        base = record.GetBook().get_table().lookup('CURRENCY', base_currency())
        raise Exception(
            f'{kind} {record.GetID()}: `auto_apply_credit: true` spends a credit '
            f'recorded at another cost than the {kind} was posted at, which '
            f'realizes {money_text(realized, base.get_fraction())} '
            f'{base_currency()}, and nothing in the {kind} says where that '
            f'belongs. Spend the credit with a `payment:` block stating '
            f'`from_credit: true`, and add to it a split saying where the '
            f'difference goes, e.g. `Income:FX Gain {RESIDUAL_AMOUNT} '
            f'{base_currency()}`.')


def _a_credit_is_being_added(record, asks_for_credit: bool) -> bool:
    """The file asks for the owner's credit and the record has not taken
    it — one more thing being added, and a payment like any other.

    One question, asked in the three places that turn on it: whether the
    invoice or bill is `unchanged`, whether the only difference is additions, and
    whether there is a credit left to apply once they are made. Written out
    three times instead, they disagreed — the comparison counted a credit
    request as a difference while the classifier that records a payment
    without a rebuild counted it as nothing, so the one file that asks for
    a credit went to the rebuild and its posting was destroyed.
    """
    return asks_for_credit and not _record_consumed_credit(record)


def _apply_what_the_file_adds(record, added_pays, asks_for_credit, book,
                              is_bill, fx_rates) -> None:
    """Record the payments a file adds to an invoice or bill the book has booked.

    Cash first and the owner's credit after, which is the order a file read
    from scratch applies them and the order the lot ends up holding them
    in. `added_pays` arrives that way from the classifier; the credit is
    applied here because it is the one addition that is not a block.
    """
    for pay_dir in added_pays:
        _apply_payment_directive(record, pay_dir, book, is_bill=is_bill,
                                 fx_rates=fx_rates)
    if _a_credit_is_being_added(record, asks_for_credit):
        _apply_owner_credit(record)


def _cash_before_credit(payment_dirs):
    """Payment blocks in the order they are applied: cash first, credit after.

    What a credit may take is what the record still owes, so it waits for
    every payment that moves money. The lot ends up holding them in this
    order too, which is why the comparison that decides whether a file
    changed anything reads them this way rather than as the file wrote them.
    """
    cash = [pay for pay in payment_dirs if not _paid_from_credit(pay.metadata)]
    credit = [pay for pay in payment_dirs if _paid_from_credit(pay.metadata)]
    return cash + credit


def _asks_for_credit(directive) -> bool:
    """True iff this file asks for the owner's credit to be applied.

    The header flag is a request, and a file that states it accounts for
    whatever the request applied. An export describes the same settlement the
    other way round, as a payment block stating the credit it spent, and
    states no flag.
    """
    return _a_yes_or_no(
        directive.metadata.get('auto_apply_credit', 'false'),
        'auto_apply_credit', 'an invoice or bill block')


def _split_came_from_credit(split) -> bool:
    """True iff this split settled its invoice or bill out of the owner's credit.

    Recorded on the split when the credit was applied, and read here and by
    the exporter alike. Nothing about the split says it otherwise: once
    applied, it sits in the record's lot exactly as a bank payment's split
    does.
    """
    return as_a_bool(get_custom_metadata(split).get(APPLIED_FROM_CREDIT_KEY)) is True


def _looks_like_consumed_credit(split, this_lot_id: int) -> bool:
    """The reading for a book written before the fact was recorded.

    Every book `auto_apply_credit:` has ever produced has credits applied and
    nothing on the splits that applied them, so a book from an earlier
    version would otherwise read as differing from the very file that built
    it — and be unposted and rebuilt, which re-runs the application and
    leaves invoices whose lot GnuCash discards on load.

    So where nothing is recorded, the old reading stands: the payment has
    splits in another record's lot (what it was made against) and in a lot
    no invoice or bill owns (what it left over). It is the reading this replaced,
    with the faults that made it worth replacing — it says nothing of a
    credit consumed to the last cent — but for these books it is the only
    evidence there is, and it is what they were being read by before.
    """
    import gnucash.gnucash_core_c as _gc
    # A split is always in a transaction.
    transaction = split.GetParent()
    in_another_records_lot = False
    in_a_credit_lot = False
    for index in range(transaction.CountSplits()):
        other = transaction.GetSplit(index)
        account = other.GetAccount()
        if account is None or account.GetType() not in (ACCT_TYPE_RECEIVABLE,
                                                        ACCT_TYPE_PAYABLE):
            continue
        lot = other.GetLot()
        if lot is None or int(lot) == this_lot_id:
            continue
        # A lot an unpost abandoned names nothing either, and is not evidence
        # that anything was left over as credit — the last reader of "no
        # invoice on the lot" to be brought to the same predicate as the
        # rest. Left out, a deposit settling three invoices with one of them
        # unposted read the first one's bank settlement as credit
        # consumed, and the file disagreeing with the book forced an
        # unpost-and-rebuild that changed nothing.
        if is_a_bank_paid_orphan(other):
            continue
        if _gc.gncInvoiceGetInvoiceFromLot(lot):
            in_another_records_lot = True
        else:
            in_a_credit_lot = True
    return in_another_records_lot and in_a_credit_lot


def _credit_splits_in_lot(record) -> set:
    """The guids of the splits in this record's lot that came from credit.

    What the application recorded, where it recorded anything; the older
    reading of the lots where it did not, so a book written before this keeps
    being read the way it always was.
    """
    from gnucash import Split
    lot = record.GetPostedLot()
    if lot is None:
        return set()
    posting_txn = record.GetPostedTxn()
    posting_guid = posting_txn.GetGUID().to_string() if posting_txn else None
    this_lot_id = int(lot.instance)

    recorded, looks_like = set(), set()
    for raw in lot.get_split_list():
        split = Split(instance=raw)
        # A split is always in a transaction.
        transaction = split.GetParent()
        if posting_guid is not None and transaction.GetGUID().to_string() == posting_guid:
            continue
        if _split_came_from_credit(split):
            recorded.add(split.GetGUID().to_string())
        elif _looks_like_consumed_credit(split, this_lot_id):
            looks_like.add(split.GetGUID().to_string())
    return recorded or looks_like


def _lot_payment_splits(record, asked_for_credit: bool = False):
    """The AR/AP-side splits in the record's posted lot that the file must
    account for, in GnuCash's iteration order, excluding the posting tx's own.

    Used by both `_payments_match_directive` (strict count + field equality)
    and `_payments_only_added_diff` (every held payment is one the file
    states, and what it states besides is what is being added).

    A credit that settled this record is a payment like any other and the
    file says so, with a `from_credit: true` block — so its split is counted
    here and matched against that block. The exception is a file that asks
    for the credit instead of describing it, with `auto_apply_credit: true`
    on the header: the request accounts for whatever it applied, so those
    splits are left out and the header is what matches them.
    """
    from gnucash import Split
    lot = record.GetPostedLot()
    if lot is None:
        return []
    posting_txn = record.GetPostedTxn()
    posting_txn_guid = posting_txn.GetGUID().to_string() if posting_txn else None
    from_credit = _credit_splits_in_lot(record) if asked_for_credit else set()
    out = []
    for raw in lot.get_split_list():
        s = Split(instance=raw)
        # A split is always in a transaction.
        tx = s.GetParent()
        if posting_txn_guid is not None and tx.GetGUID().to_string() == posting_txn_guid:
            continue
        if s.GetGUID().to_string() in from_credit:
            continue
        out.append(s)
    return out


def _names_its_transaction(md, block=None) -> bool:
    """Whether a payment block points at a transaction the book may hold.

    Both spellings: the `txn_guid:` key, and the `Transaction` directive a
    grouped block states instead of it. Read as the key alone, every reader
    of this question answered "no" for a grouped block.

    Off the children rather than through `the_settlement_a_block_states`, which
    refuses the shapes a directive may not take — this is asked from the
    comparison path, where refusing is not its to do and the guards that do it
    have already run.
    """
    if str(md.get('txn_guid') or '').strip():
        return True
    return any(child.type == DirectiveType.PAYMENT_TRANSACTION
               for child in getattr(block, 'children', ()) or ())


def _bank_side_figure_of(md, block=None) -> Optional[Fraction]:
    """What a payment block says moved through the bank, or None.

    A block states two figures when the payment converts: `amount:` in the
    invoice's or bill's own currency, and how much of the bank's currency that came to —
    `settled_amount:` outright, or `share_price:` as the rate to reach it.
    Both spellings are documented and the refusal that asks for one offers
    both, so reading only one makes an answer depend on which word was used.

    In one place because the two comparisons that need it drifted apart:
    `_single_payment_matches` compared `amount:` against the bank split and so
    judged every converting payment different from the file that wrote it —
    100 against 780.00 HKD — which made re-importing an unchanged
    third-currency ledger rebuild the record, and rebuilding a settled one
    whose cost basis a sale draws on was refused outright. Measured on three
    shapes: `invoice 'INV-USD-INTO-HKD' cannot be unposted`, on the second
    read of the file the book was built from.

    And the residue, on a block that states a transaction. There `amount:` is
    this record's own slice and `prepayment:` what the movement left over,
    so the bank moved the two together — the same sum `_apply_payment_directive`
    makes when it rebuilds such a block into a book that has not got the money.
    Read as the slice alone, everything that asks "is this movement already
    here?" compared 100.00 against a 250.00 bank split and answered no: a
    printed overpayment read into a foreign book a second time found neither
    its own payment, nor its own unpost-marked orphan, nor the duplicate guard's
    match, and minted a second 250.00 — on every read after the first, exiting 0.

    Left out of the `settled_amount:` arm, which states the bank's own figure
    outright and needs no arithmetic to reach it.

    None where the block states no amount at all, which a bare retarget does
    not have to.
    """
    stated = str(md.get('amount', '')).strip()
    if not stated:
        return None
    # Every figure here is a number: `_refuse_a_payment_figure_nothing_can_read`
    # refused anything else before any of this was asked.
    figure = abs(Fraction(stated))
    residue = str(md.get('prepayment') or '').strip()
    # Either spelling of "this block states its transaction". Read as the
    # `txn_guid:` key alone, a grouped block — which writes `Transaction` /
    # `PaymentSplit` *instead of* the two keys — had its residue dropped, so
    # the same payment measured 100 here and 150 through the key spelling.
    # A printed invoice of one then failed to match the payment it had itself
    # entered: 100.00 against a 150.00 bank split, so the record read as
    # changed on every read after the first, and its posting was destroyed and
    # rebuilt each time. That is the failure this function's own docstring
    # records for the key spelling, arriving through the other one.
    if residue and _names_its_transaction(md, block):
        figure += abs(Fraction(residue))
    settled = str(md.get('settled_amount') or '').strip()
    if settled:
        return abs(Fraction(settled))
    rate = str(md.get('share_price') or '').strip()
    if rate:
        return abs(figure * Fraction(rate))
    return figure


def _prepayment_amount_for(in_lot_split):
    """Sum of absolute amounts of AR/AP-side splits on `in_lot_split`'s
    parent transaction OTHER than `in_lot_split` itself.

    Returns 0 when the payment tx has exactly one AR/AP split — the normal
    full-or-partial-payment case. Returns the residual amount when GnuCash
    split the payment across multiple AR/AP lots (overpayment → in-invoice lot
    + one or more prepayment lots). Exact, as a `Fraction`: the figure is
    compared against a declared `prepayment:`, and a float sum of cents would
    make that comparison a matter of tolerance.
    """
    tx = in_lot_split.GetParent()
    in_lot_guid = in_lot_split.GetGUID().to_string()
    total = Fraction(0)
    for s in tx.GetSplitList():
        if s.GetGUID().to_string() == in_lot_guid:
            continue
        # A split always has an account (CLAUDE.md finding 12).
        acct = s.GetAccount()
        if acct.GetType() in (ACCT_TYPE_RECEIVABLE, ACCT_TYPE_PAYABLE):
            total += abs(numeric_to_fraction(s.GetAmount()))
    return total


def _single_payment_matches(split, pd) -> bool:
    """Compare one AR/AP-side payment split against one PAYMENT directive.

    Returns True iff the directive's fields match the underlying bank-side
    transaction. Two directive flavours:
      - **Normal**: bank_account, date, amount, memo, num all compared.
      - **Retarget (txn_guid)**: only bank_account and the tx GUID itself
        — date/amount/memo on the directive aren't authoritative.

    The memo compared is the **settling** split's — `split`, the one in
    this record's lot, which is what every writer states in a block
    (`payment_memo_of`) and what the import writes a correction to. It
    used to be the bank side's, and both writers used to read it there.

    Identifying the bank-side split: an overpayment tx has THREE splits —
    bank + AR/AP-in-lot + AR/AP-in-prepayment-lot. We must find the
    bank-side split by account match (the directive declares
    `bank_account` authoritatively), not by exclusion against the
    AR/AP-side split we were passed — the latter would pick the
    other AR/AP split when iteration order put it first.
    """
    md = pd.metadata
    tx = split.GetParent()
    if _paid_from_credit(md):
        # A credit block names no account, because nothing paid out of one.
        # The split it names is the whole of what it claims, so matching it
        # is matching that split — which is the one in this record's lot.
        # Through `_normalise_guid`, as everywhere else a guid is read: a
        # hyphenated or upper-case one names the same split, and reading it
        # raw here would send an identical file down the rebuild path.
        try:
            wanted_tx = _normalise_guid(md.get('txn_guid') or '')
            wanted_split = _normalise_guid(md.get('txn_split_guid') or '')
        except Exception:
            return False
        if _normalise_guid(tx.GetGUID().to_string()) != wanted_tx:
            return False
        # The split the file named is the split in the lot even where the
        # credit was bigger than the record: dividing one settles with the
        # split the file stated and parks the rest as a new one, so what the file
        # stated is what settled it.
        return _normalise_guid(split.GetGUID().to_string()) == wanted_split
    bank_acct_name = _payment_xfer_account_name(md)
    bank_split = None
    for s in tx.GetSplitList():
        account = s.GetAccount()
        if account is not None and get_account_full_name(account) == bank_acct_name:
            bank_split = s
            break
    if bank_split is None:
        return False
    # Normalised on both sides, as the `from_credit:` branch above already
    # does: a hyphenated or upper-case guid names the same transaction, and
    # compared raw it sent an otherwise identical file down the rebuild path.
    try:
        directive_txn_guid = _normalise_guid(md.get('txn_guid') or '')
    except Exception:
        directive_txn_guid = ''
    if directive_txn_guid:
        if _normalise_guid(tx.GetGUID().to_string()) == directive_txn_guid:
            return True
        # A guid the book does not hold is not authoritative here either.
        # `_apply_payment_directive` records such a payment from the block —
        # that is what makes a printed invoice readable in another book — so
        # the payment now in the book has a guid GnuCash minted, and the
        # file still names the source book's. Read as a mismatch, the record
        # was out of date on every run: unposted, its posting destroyed and
        # its payment orphaned, and the rebuild then met the orphan it had
        # just made and refused. The file imported once and never again.
        #
        # Compared on what the block otherwise says, below, which is the same
        # reading that let it be created in the first place.
        book = bank_split.GetAccount().get_book()
        if _find_transaction_by_guid(book, directive_txn_guid) is not None:
            return False
    # And only where the block says enough to be compared that way. A retarget
    # names a movement the book already holds, so it restates none of it —
    # `bank_account:` and the guid are the whole block, which is what every
    # round-trip fixture here writes. Falling through regardless read keys it
    # never held: with the transaction it stated since deleted and a second
    # payment's split left to be tried against, the run stopped at
    # `invoice "X": is missing the required field 'date'`, which is not true of
    # that block and not something its writer could act on.
    if 'date' not in md or 'amount' not in md:
        return False
    if tx.GetDate().strftime("%Y-%m-%d") != md['date']:
        return False
    # Against the bank's own figure, because the bank's split is what is being
    # compared. `amount:` alone is the record's own currency, so a converting
    # payment never matched the transaction it had itself written.
    wanted = _bank_side_figure_of(md, pd)
    if wanted is None or numeric_to_fraction(bank_split.GetAmount().abs()) != wanted:
        return False
    # Off the split the block states the memo of, which both writers read
    # it from: the one `txn_split_guid:` names, and otherwise `split` —
    # the settlement in this record's lot, which is what the block was
    # written from. Compared against the bank split, a block stating the
    # memo an export printed matched no payment; and a
    # payment matching no block is a *changed* invoice, so the run
    # unposted it, rebuilt it, orphaned the bank transaction it already
    # had and applied the block afresh — two bank transactions for money
    # that moved once.
    #
    # A `txn_split_guid:` this transaction has no split for is the settling
    # split, the same as if the block had named none. That is not an edge
    # case: it is every printed invoice read into another book, for as
    # long as it exists there. The block states the *source* book's split,
    # the payment here was made by `ApplyPayment` under guids GnuCash
    # minted, and the two never meet. Answered "no split", the comparison
    # said no payment matched, so the record read as changed and was
    # unposted, rebuilt and posted again under a new transaction — on
    # every import of the same unedited file. Measured: two identical
    # imports moved it from bdfc62ec… to fb35b412….
    named = (_the_split_a_block_states(tx, md)
             if _states_a_guid(md.get('txn_split_guid')) else None)
    stating = named or split
    if (stating.GetMemo() or '') != md.get('memo', ''):
        return False
    if (tx.GetNum() or '') != md.get('num', ''):
        return False
    # Q-015: compare prepayment portion (sum of AR/AP-side splits OTHER
    # than the in-lot one) against the directive's `prepayment:` field.
    # Missing on the directive ⇔ 0 in the book.
    actual_prepay = _prepayment_amount_for(split)
    raw_prepay = md.get('prepayment')
    if raw_prepay is None or str(raw_prepay).strip() == '':
        expected_prepay = Fraction(0)
    else:
        # A number, as `_refuse_a_payment_figure_nothing_can_read` made it.
        expected_prepay = Fraction(str(raw_prepay).strip())
    # Both sides are exact, so they are equal or they are not — no tolerance.
    return actual_prepay == expected_prepay


def _pair_off_payments(pay_splits, payment_dirs, book=None):
    """Pair each payment the record holds with a block that describes it.

    Returns `(claimed, unclaimed)` — how many splits found a block, and the
    blocks left over in the order the file wrote them.

    Taking each split's first match is not the same question. Where one block
    states its transaction by guid and another describes the same amount, date
    and memo, the described block fits either payment while the named one fits
    only the payment it names: claiming the described block for the wrong split
    leaves the named block with nothing it can match, and a pairing that exists
    is reported as none. What follows is either a file that made a book reading
    as a change to it — unpost, rebuild, orphaned payments — or, on the
    add-a-payment path, a block that describes a payment already in the lot
    being treated as a new one and applied a second time.

    So a block is released again when the split holding it can be paired
    elsewhere. That is Kuhn's augmenting-path search, which finds the largest
    pairing there is, so a pairing is missed only when there genuinely is none.
    Both lists are one invoice's or bill's payments — a handful — and the cost is the
    product of their lengths.
    """
    slots = payment_slots(payment_dirs, book)
    claimed_by = {}

    def find_a_block_for(split_index, tried):
        for slot_index, (block, only) in enumerate(slots):
            if slot_index in tried:
                continue
            split = pay_splits[split_index]
            if only is not None:
                # A slot of a block that stated its splits fits that split and
                # no other, so a grouped block cannot claim a settlement it
                # did not name.
                if split_guid(split) != only:
                    continue
            elif not _single_payment_matches(split, block):
                continue
            tried.add(slot_index)
            holder = claimed_by.get(slot_index)
            if holder is None or find_a_block_for(holder, tried):
                claimed_by[slot_index] = split_index
                return True
        return False

    claimed = sum(1 for index in range(len(pay_splits))
                  if find_a_block_for(index, set()))
    # By block, not by slot: a grouped block is accounted for when every slot
    # of it found a settlement, and left over when any did not.
    covered = {}
    for slot_index, (block, _only) in enumerate(slots):
        covered.setdefault(id(block), [block, True])
        if slot_index not in claimed_by:
            covered[id(block)][1] = False
    unclaimed = [block for block, whole in covered.values() if not whole]
    return claimed, unclaimed


def _payments_match_directive(record, payment_dirs, asked_for_credit=False) -> bool:
    """True iff the record's posted-lot payments match the directives
    one-for-one (same count, same field values). Used by the strict
    `_invoice_matches_directive` / `_bill_matches_directive`.
    """
    pay_splits = _lot_payment_splits(record, asked_for_credit)
    # Slots, not blocks: one payment made of several splits is one block and
    # several settlements, and counting blocks called such a record changed by
    # its own export.
    # With the book, because what a block's names are worth depends on it: in
    # one that does not hold the transaction they name splits of somewhere
    # else, the import drops them, and the block accounts for the single
    # payment `ApplyPayment` makes.
    book = record.GetBook()
    if len(pay_splits) != len(payment_slots(payment_dirs, book)):
        return False
    # Matched by searching, as the add-a-payment classifier does: two cash
    # blocks, or two credit blocks, sit in the lot in an order of the lot's
    # own choosing, and reading them off against the file position by
    # position calls an unchanged record changed and rebuilds it.
    claimed, _ = _pair_off_payments(pay_splits, payment_dirs, book)
    return claimed == len(pay_splits)


#: gnucash-plaintext's own keys on an expense voucher's two remittance lines
#: (Q-060). Each line holds the other's guid, because nothing in GnuCash
#: records that two lines of a voucher are one remittance and GnuCash does not
#: keep their order. The liability line also holds the guid of the bank
#: transaction that paid the remittance, where the block states one, and the
#: guid of the split in it that the remittances replace, where the block
#: states that too. A line block cannot state any of them: an entry's keys are
#: its fields.
REMITTANCE_PARTNER_KEY = 'remittance_partner'
REMITTANCE_TXN_KEY = 'remittance_txn_guid'
REMITTANCE_TXN_SPLIT_KEY = 'remittance_txn_split_guid'

_REMITTANCE_KEYS = ('description', 'amount', 'expense_account', 'liability_account')
_REMITTANCE_OPTIONAL_KEYS = ('txn_guid', 'txn_split_guid', 'expense_line_guid',
                             'liability_line_guid')


def _expand_remittances(directive) -> list:
    """Put each `remittance:` block of an expense voucher in place as the two lines it is stored as (Q-060).

    A remittance is an amount the employee's salary owes the CRA or the MPF
    trustee: a cost on `expense_account:` and owed on `liability_account:`
    until it is remitted. GnuCash has no remittance, so it is two lines of the
    voucher, one of `amount:` on the expense account and one of minus
    `amount:` on the liability account. Put in place before anything reads the
    block, so every check and comparison a line goes through applies to these.

    Returns `(expense line block, liability line block, remittance block)` for
    each, in the file's order, and keeps them on the voucher block for the
    remittance link to read.
    """
    if not _is_a_voucher(directive):
        return []
    pairs = []
    children = []
    for child in directive.children:
        if child.type != DirectiveType.REMITTANCE:
            if pairs and child.type == DirectiveType.BILL_ENTRY:
                raise ValueError(
                    'an `entry:` block is written after a `remittance:` block. '
                    'An expense voucher writes its blocks in this order: its '
                    '`entry:` blocks, then its `remittance:` blocks, then '
                    '`posted:`, then its `payment:` blocks')
            children.append(child)
            continue
        if any(c.type in (DirectiveType.POSTED, DirectiveType.PAYMENT) for c in children):
            raise ValueError(
                'a `remittance:` block is written after `posted:` or a '
                '`payment:` block. An expense voucher writes its blocks in this '
                'order: its `entry:` blocks, then its `remittance:` blocks, then '
                '`posted:`, then its `payment:` blocks')
        md = child.metadata
        missing = [key for key in _REMITTANCE_KEYS if key not in md]
        if missing:
            raise ValueError(
                f'a `remittance:` block states {", ".join(f"`{k}:`" for k in _REMITTANCE_KEYS)}; '
                f'this one has no {", ".join(f"`{k}:`" for k in missing)}')
        unread = sorted(set(md) - set(_REMITTANCE_KEYS) - set(_REMITTANCE_OPTIONAL_KEYS))
        if unread:
            raise ValueError(
                f'a `remittance:` block reads {", ".join(_REMITTANCE_KEYS + _REMITTANCE_OPTIONAL_KEYS)}, '
                f'and nothing would read {", ".join(f"`{k}:`" for k in unread)}')
        amount = _a_remittance_amount(md['amount'])
        if 'txn_guid' in md:
            _normalise_guid(str(md['txn_guid']))
        if 'txn_split_guid' in md:
            if 'txn_guid' not in md:
                raise ValueError(
                    'a `remittance:` block has `txn_split_guid:` and no '
                    '`txn_guid:`. `txn_split_guid:` is the guid of a split in the '
                    'transaction `txn_guid:` gives')
            _normalise_guid(str(md['txn_split_guid']))
        expense = _a_remittance_line(directive, child, 'expense_account',
                                     amount, 'expense_line_guid')
        liability = _a_remittance_line(directive, child, 'liability_account',
                                       -amount, 'liability_line_guid')
        children += [expense, liability]
        pairs.append((expense, liability, child))
    directive.children = children
    directive.props['remittances'] = pairs
    return pairs


def _a_remittance_line(voucher, block, account_key: str, price: Fraction, guid_key: str):
    """One of the two line blocks a `remittance:` block is stored as.

    Dated the voucher's opening date, of quantity 1 and not taxed, which is
    what the export reads back as a remittance.
    """
    md = block.metadata
    line = PlaintextDirective(DirectiveType.BILL_ENTRY, block.level, block.line, voucher)
    line.metadata = {'date': voucher.metadata['date_opened'],
                     'description': md['description'], 'account': md[account_key],
                     'quantity': '1', 'price': str(price), 'taxable': 'false'}
    if guid_key in md:
        line.metadata['guid'] = md[guid_key]
    return line


def _a_remittance_amount(value) -> Fraction:
    """A `remittance:` block's `amount:`, a figure above zero, or a refusal."""
    try:
        amount = Fraction(str(value).strip())
    except (ValueError, ZeroDivisionError):
        raise ValueError(f'a `remittance:` block\'s amount: "{value}" is not a figure') from None
    if amount <= 0:
        raise ValueError(
            f'a `remittance:` block\'s amount: {value} is not above zero. It is '
            f'what the employee\'s salary owes the CRA or the MPF trustee')
    return amount


def _write_remittance_keys(pairs, lines_of) -> bool:
    """Write which two lines are one remittance, and the transaction that paid it; whether anything changed.

    `lines_of` maps a line block's `id()` to the line it is.
    """
    changed = False
    for expense_block, liability_block, block in pairs:
        expense, liability = lines_of[id(expense_block)], lines_of[id(liability_block)]
        held_by = {
            id(expense): {REMITTANCE_PARTNER_KEY: _entry_guid_str(liability)},
            id(liability): {REMITTANCE_PARTNER_KEY: _entry_guid_str(expense)},
        }
        if 'txn_guid' in block.metadata:
            held_by[id(liability)][REMITTANCE_TXN_KEY] = _normalise_guid(
                str(block.metadata['txn_guid']))
        if 'txn_split_guid' in block.metadata:
            held_by[id(liability)][REMITTANCE_TXN_SPLIT_KEY] = _normalise_guid(
                str(block.metadata['txn_split_guid']))
        for line in (expense, liability):
            wanted = held_by[id(line)]
            if (get_custom_metadata(line) or {}) != wanted:
                line.BeginEdit()
                set_custom_metadata(line, wanted)
                line.CommitEdit()
                changed = True
    return changed


def _link_remittance_transactions(directives, book) -> list:
    """Link each bank transaction the vouchers' `remittance:` blocks state to the remittances it paid (Q-060).

    One transaction to the CRA or the MPF trustee pays the remittances of every
    employee it covers. It comes into the book from the bank with the amount
    paid on some account, such as Assets:Suspense or the salary expense
    account, and may also hold the bank's fee for the transfer. It may hold
    the employees' contributions on one split and the employer's on another.
    Every remittance the book holds stating it is read first, this file's
    salary accruals being in the book by now. The remittances giving one
    split in `txn_split_guid:`, added up, must be that split's amount
    (`_the_splits_the_remittances_replace`). Each such split is then replaced
    by one split per liability account those remittances are owed on, of
    their total on it. The bank splits and the fee are not touched.

    Read from the whole book, not from the file, so that a second file
    stating a transaction another file has already linked is refused: the
    remittances it pays add up to more than it paid.

    A transaction already holding exactly those totals on those accounts is
    `unchanged`, which is what an export imported again meets. Anything else
    is refused and nothing is changed: no amount of the payment is put on an
    account the file did not state.

    Returns `(transaction guid, status)` for each transaction the file states.
    """
    stated = []
    for directive in directives:
        for _, _, block in directive.props.get('remittances', []):
            if 'txn_guid' in block.metadata:
                guid = _normalise_guid(str(block.metadata['txn_guid']))
                if guid not in stated:
                    stated.append(guid)
    if not stated:
        return []
    held_by_the_book = _remittances_the_book_holds(book)

    statuses = []
    for guid in stated:
        transaction = _find_transaction_by_guid(book, guid)
        if transaction is None:
            raise ValueError(
                f'remittance transaction {guid}: this book has no transaction '
                f'with that guid. Import the payment from the bank first, then '
                f'state its guid in `txn_guid:`')
        currency = transaction.GetCurrency().get_mnemonic()
        totals = {}
        for voucher, account, amount, _ in held_by_the_book[guid]:
            if voucher.GetCurrency().get_mnemonic() != currency:
                raise ValueError(
                    f'remittance transaction {guid} is in {currency}, and '
                    f'expense voucher "{voucher.GetID()}" is in '
                    f'{voucher.GetCurrency().get_mnemonic()}')
            name = get_account_full_name(account)
            totals[name] = totals.get(name, Fraction(0)) + amount
        # The voucher's own lines are on these accounts, so the book has them,
        # and they are kept in the voucher's currency, which is the
        # transaction's (`_refuse_a_remittance_owed_in_another_currency`).
        root = book.get_root_account()
        accounts = {name: find_account(root, name) for name in totals}
        held = dict.fromkeys(totals, Fraction(0))
        for split in transaction.GetSplitList():
            name = get_account_full_name(split.GetAccount())
            if name in held:
                held[name] += numeric_to_fraction(split.GetAmount())
        if held == totals:
            statuses.append((guid, 'unchanged'))
            continue
        replacements = _the_splits_the_remittances_replace(
            transaction, guid, totals, held, accounts, held_by_the_book[guid])
        transaction.BeginEdit()
        for split, owed_from_it in replacements:
            (first_name, first_amount), *rest = owed_from_it.items()
            split.SetAccount(accounts[first_name])
            split.SetAmount(string_to_gnc_numeric_quantity(str(first_amount)))
            split.SetValue(string_to_gnc_numeric_quantity(str(first_amount)))
            for name, amount in rest:
                added = Split(book)
                added.SetParent(transaction)
                added.SetAccount(accounts[name])
                added.SetAmount(string_to_gnc_numeric_quantity(str(amount)))
                added.SetValue(string_to_gnc_numeric_quantity(str(amount)))
        transaction.CommitEdit()
        statuses.append((guid, 'linked'))
    return statuses


def _owed_on(totals: dict, accounts: dict) -> str:
    """`1950.00 on MPF Payable, …`: each liability account's figure, as a refusal states them."""
    return ', '.join(f'{_account_money_str(amount, accounts[name])} on {name}'
                     for name, amount in totals.items())


def _the_splits_the_remittances_replace(transaction, guid: str, totals: dict, held: dict,
                                        accounts: dict, remittances: list) -> list:
    """Each split of the remittance transaction that remittances paid by it replace, with what they owe on each liability account.

    Returns `[(split, {liability account: amount})]`, for the splits not yet
    replaced; nothing is changed here.

    A `remittance:` block gives in `txn_split_guid:` the split its remittance
    was paid from. One transfer to the MPF trustee or to a plan's trustee may
    hold the employees' contributions on one split and the employer's on
    another, as a book kept on the cash basis records them: the employees'
    on the salary expense account, the employer's on its own expense account.
    So the remittances giving one split are taken together, and their total
    must be that split's amount. A split already on a liability account its
    remittances are owed on was replaced by an earlier import, and is left
    alone; what the transaction holds on the liability accounts must then be
    exactly what those remittances owe.

    Where no block gives a split, the remittances replace the transaction's
    only split off the liability accounts of an amount above zero. A bank
    charges a fee for the transfer, and the fee is a split of the same
    transaction, so where there are more such splits the refusal adds the
    advice to give one in `txn_split_guid:`. Where one split is given, the
    blocks giving none are taken with it.

    Refused, with nothing changed, where some blocks give no split and others
    give several, the transaction has no split of a guid given, a split's
    amount is not the total of the remittances giving it, or the transaction
    already holds other amounts on the liability accounts.
    """
    groups = {}
    for _, account, amount, txn_split_guid in remittances:
        name = get_account_full_name(account)
        owed = groups.setdefault(txn_split_guid, {})
        owed[name] = owed.get(name, Fraction(0)) + amount
    given = sorted(g for g in groups if g)
    if None in groups and len(given) > 1:
        raise ValueError(
            f'remittance transaction {guid}: its `remittance:` blocks give the '
            f'splits {", ".join(given)} in `txn_split_guid:`, and some give no '
            f'split. Where the remittances are paid from more than one split of a '
            f'transaction, each `remittance:` block gives the split its '
            f'remittance was paid from')

    def already_holds():
        return ValueError(
            f'remittance transaction {guid} already holds {_owed_on(held, accounts)}, '
            f'and the remittances stating it add up to {_owed_on(totals, accounts)}')

    def in_all(owed):
        total = sum(owed.values())
        return (f'{_owed_on(owed, accounts)}, '
                f'{_account_money_str(total, accounts[next(iter(owed))])} in all')

    if not given:
        if any(held.values()):
            raise already_holds()
        return [(_the_split_the_remittances_replace(transaction, guid, totals, in_all(totals)),
                 totals)]
    if len(given) == 1:
        groups = {given[0]: totals}

    replacements = []
    replaced_before = dict.fromkeys(totals, Fraction(0))
    for txn_split_guid in given:
        owed = groups[txn_split_guid]
        found = [split for split in transaction.GetSplitList()
                 if split_guid(split) == txn_split_guid]
        if not found:
            raise ValueError(
                f'remittance transaction {guid} has no split with the guid '
                f'{txn_split_guid} that `txn_split_guid:` gives')
        if get_account_full_name(found[0].GetAccount()) in owed:
            for name, amount in owed.items():
                replaced_before[name] += amount
        else:
            replacements.append((txn_split_guid, found[0], owed))
    if held != replaced_before:
        raise already_holds()
    differing = [(txn_split_guid, split, owed) for txn_split_guid, split, owed in replacements
                 if numeric_to_fraction(split.GetAmount()) != sum(owed.values())]
    if differing and len(given) == 1:
        txn_split_guid, split, owed = differing[0]
        raise ValueError(
            f'remittance transaction {guid}: the remittances stating it add up to '
            f'{in_all(owed)}, and the split {txn_split_guid} that `txn_split_guid:` '
            f'gives holds {_listed([split])}')
    if differing:
        raise ValueError(
            f'remittance transaction {guid}: '
            + '; '.join(f'the remittances giving the split {txn_split_guid} in '
                        f'`txn_split_guid:` add up to {in_all(owed)}, and that split '
                        f'holds {_listed([split])}'
                        for txn_split_guid, split, owed in differing))
    return [(split, owed) for _, split, owed in replacements]


def _the_split_the_remittances_replace(transaction, guid: str, totals: dict, owed: str):
    """The split remittances giving no `txn_split_guid:` replace: the transaction's only split off the liability accounts of an amount above zero, of their total.

    Refused, with nothing changed, where there is no such split, more than
    one, or one of another amount. Where more than one split could be meant,
    the refusal adds the advice to give one in `txn_split_guid:`.
    """
    total = sum(totals.values())
    holding = [split for split in transaction.GetSplitList()
               if get_account_full_name(split.GetAccount()) not in totals
               and numeric_to_fraction(split.GetAmount()) > 0]
    if len(holding) != 1 or numeric_to_fraction(holding[0].GetAmount()) != total:
        advice = ('. Add `txn_split_guid:` to the `remittance:` blocks, with the '
                  'guid of the split they replace' if len(holding) > 1 else '')
        raise ValueError(
            f'remittance transaction {guid}: the remittances stating it add up '
            f'to {owed}, and it has to hold one split of that amount on a '
            f'holding account for them to take its place. It holds: '
            f'{_listed(holding)}{advice}')
    return holding[0]


def _listed(splits) -> str:
    """Each split's amount and account, as a refusal lists them; `none` for no split."""
    return ', '.join(
        f'{_account_money_str(numeric_to_fraction(s.GetAmount()), s.GetAccount())} '
        f'on {get_account_full_name(s.GetAccount())}' for s in splits) or 'none'


def _refuse_a_remittance_owed_in_another_currency(book, directive, pairs) -> None:
    """Refuse a remittance owed on an account kept in another currency than the voucher's.

    The remittance is paid by a transaction in the voucher's currency, and the
    split it puts on the liability account holds the same figure as its
    value. On an account in another currency that figure would be a different
    amount of money. Asked before the voucher is posted.
    """
    currency = directive.metadata.get('currency')
    root = book.get_root_account()
    for _, _, block in pairs:
        name = block.metadata['liability_account']
        account = find_account(root, name)
        if account is not None and account.GetCommodity().get_mnemonic() != currency:
            raise ValueError(
                f'a remittance is owed in the voucher\'s currency, {currency}, '
                f'and {name} is kept in {account.GetCommodity().get_mnemonic()}')


def _remittances_the_book_holds(book) -> dict:
    """`{transaction guid: [(salary accrual, liability account, amount, split guid or None)]}` — every remittance whose liability line, on a salary accrual, says that transaction paid it."""
    from gnucash import Query

    held = {}
    query = Query()
    query.search_for('gncInvoice')
    query.set_book(book)
    for raw in query.run():
        voucher = wrap_invoice_or_bill(raw)
        if voucher.GetOwnerType() != _GNC_OWNER_EMPLOYEE:
            continue
        for line in voucher.GetEntries():
            keys = get_custom_metadata(line) or {}
            guid = keys.get(REMITTANCE_TXN_KEY)
            if guid:
                held.setdefault(guid, []).append(
                    (voucher, line.GetBillAccount(),
                     -numeric_to_fraction(line.GetBillPrice()),
                     keys.get(REMITTANCE_TXN_SPLIT_KEY)))
    query.destroy()
    return held


def _refuse_a_block_nothing_reads_under_the_record(directive, kind: str) -> None:
    """Refuse a block under an invoice or bill that is not a line, its posting or a payment.

    The import reads those three under a record, and a line's own blocks
    under its `entry:`. Anything else, such as a line's `breakdown:` written
    under the invoice itself, was read by nothing: the record was answered
    `created` and the block went missing with nothing said.
    """
    line = DirectiveType.BILL_ENTRY if kind == 'bill' else DirectiveType.INVOICE_ENTRY
    for child in directive.children:
        if child.type not in (line, DirectiveType.POSTED, DirectiveType.PAYMENT):
            raise ValueError(
                f'a `{child.line.strip()}` block is not read under '
                f'{"a bill" if kind == "bill" else "an invoice"}, only `entry:`, '
                f'`posted:` and `payment:` blocks are')


#: The place of each block inside an invoice or bill: lines, then the posting, then payments.
_BLOCK_ORDER = {
    DirectiveType.INVOICE_ENTRY: 0,
    DirectiveType.BILL_ENTRY: 0,
    DirectiveType.POSTED: 1,
    DirectiveType.PAYMENT: 2,
}


def _refuse_blocks_out_of_their_order(directive, kind: str) -> None:
    """Refuse an invoice's or bill's blocks written out of their order.

    README states one order: the `entry:` blocks, then `posted:`, then the
    `payment:` blocks. The import reads the blocks as written, posting at
    `posted:` and paying at each `payment:`, so a `posted:` written before an
    `entry:` posted the record before that line existed. Measured on 5.10, a
    100.00 invoice put 0.00 on the receivable and the run said `Errors: 0`.

    Asked after `_refuse_a_block_nothing_reads_under_the_record`, so every
    block is one of the three.
    """
    furthest = None
    for child in directive.children:
        rank = _BLOCK_ORDER[child.type]
        if furthest is not None and rank < _BLOCK_ORDER[furthest.type]:
            raise ValueError(
                f'a `{child.line.strip()}` block is written after '
                f'`{furthest.line.strip()}`. '
                f'{"A bill" if kind == "bill" else "An invoice"} writes its blocks '
                f'in this order: its `entry:` blocks, then `posted:`, then its '
                f'`payment:` blocks')
        furthest = child if furthest is None or rank > _BLOCK_ORDER[furthest.type] else furthest


def _make_pending_before_unpost(book, record, kind: str, ident: str) -> None:
    """Make what draws on a record's cost basis pending before the import unposts it, and say so.

    The same rule `unpost-invoices` and `unpost-bills` follow: the unpost
    destroys the record's cost basis, and each disposal that drew on it is
    made pending its cost basis rather than refusing the unpost.
    """
    made_pending = make_pending_what_draws_on_the_records_cost_basis(book, record)
    if made_pending:
        _echo_note(
            f'⚠ {kind} {ident!r}: unposting it destroys its cost basis, so '
            f'{len(made_pending)} disposal(s) that drew on it are now pending their '
            f'cost basis, `cost_basis_split_guid: $pending$`, until an edit states '
            f'the one each draws on: ' + '; '.join(made_pending))


def _emit_orphan_warning_before_unpost(record, kind: str, ident: str,
                                       on_orphan_warning):
    """Q-015: every importer-side `Unpost(False)` on a paid record must
    surface the resulting orphan(s) to the user. Call this *before*
    `record.Unpost(False)` — once unposted, the lot's invoice association
    is destroyed and the orphans can no longer be enumerated from `record`.

    `on_orphan_warning(kind, ident, orphans)` is invoked only when the
    record has at least one payment-class transaction attached to its
    posted lot. If the callback is None (library callers that don't want
    the warning surfaced) the helper is a no-op aside from the
    `find_lot_payment_transactions` call, which is safe.

    Also marks the splits about to be orphaned, whether or not anyone wanted
    the warning — the warning is for the user, the mark is for
    `_sits_in_an_owners_credit`, which has no other way to tell an abandoned
    lot from an owner's credit. That is why every importer-side
    `Unpost(False)` calls this, including the ones with nothing to warn about.
    """
    from use_cases.unpost_business_objects import (
        find_lot_payment_transactions,
        refuse_an_unpost_that_would_delete_a_transaction,
    )
    # Before anything is written, as `unpost-invoices` asks it: GnuCash would
    # delete a journal entry with the posting.
    refuse_an_unpost_that_would_delete_a_transaction(record, kind, ident)
    # Every caller is about to unpost a record the book has posted.
    mark_splits_orphaned_by_unpost(record)
    orphans = find_lot_payment_transactions(record)
    # Every command that can unpost passes a callback; only a library caller
    # leaves it out.
    if orphans and on_orphan_warning is not None:
        on_orphan_warning(kind, ident, orphans)


# Account-type categories for a payment's transfer (non-AR/AP) account.
_ASSET_ACCT_TYPES = {0, 1, 2, 5, 6}   # BANK, CASH, ASSET, STOCK, MUTUAL
# Written symbolically, because GnuCash's enum is not in the order a reader
# expects: ASSET is 2 and CREDIT is 3, so a literal {3, 4} looks like it
# should be {2, 3} and is not.
_LIABILITY_ACCT_TYPES = {ACCT_TYPE_CREDIT, ACCT_TYPE_LIABILITY}
_EXPENSE_ACCT_TYPE = 9                 # EXPENSE
_EQUITY_ACCT_TYPE = 10                 # EQUITY


def _payment_xfer_account_name(md):
    """The payment block's transfer account, accepting `account:` (canonical)
    or the legacy `bank_account:` alias. Despite the legacy name the account
    need not be a bank — an expense routes an invoice payment to a bad-debt
    write-off. If both keys are present they must name the same account."""
    acct = md.get('account')
    bank = md.get('bank_account')
    if acct and bank and acct != bank:
        raise Exception(
            f"payment declares both account: {acct!r} and bank_account: "
            f"{bank!r} — they must name the same account")
    name = acct or bank
    if not name:
        raise Exception("payment block has no account: (or bank_account:)")
    return name


def _validate_payment_account_type(account, is_bill, name):
    """Constrain a payment's transfer account by side. The account where a
    payment lands may be:

    - an **asset** (bank / cash received or paid) — the ordinary payment, either
      side;
    - **owner's equity** — an entity-aware deposit / clearing account, either
      side. A Canadian sole proprietor has no separate business bank: the
      business tax return reports only income and expense, so customer receipts
      (and bills paid from personal funds) flow through `Equity:Owner equity`
      rather than a bank. (A corporation that routes through a shareholder loan
      models "due from director" as an *asset*, which the asset case already
      covers.)
    - a **liability**, **bills only** — a credit card, or any account the debt
      moved to. Paying a supplier on the company card settles the bill and
      leaves the company owing the card issuer instead; the money never passes
      through an asset. An invoice settled into a liability is not the same
      thing and stays rejected.
    - an **expense** — a bad-debt write-off, **invoices only**. An unpaid bill we
      owe is debt forgiveness (a gain booked to income), out of scope, so an
      expense on a bill is rejected.

    Other types are rejected: income on an invoice double-counts the revenue
    already recognised at posting; AR/AP itself, the root, trading, etc. are
    never a payment counter account."""
    t = account.GetType()
    if t in _ASSET_ACCT_TYPES or t == _EQUITY_ACCT_TYPE:
        return
    if not is_bill and t == _EXPENSE_ACCT_TYPE:
        return  # invoice bad-debt write-off
    if is_bill and t in _LIABILITY_ACCT_TYPES:
        return  # paid on a card, or the debt moved elsewhere
    if is_bill:
        raise Exception(
            f"a bill payment must use an asset, owner's-equity or liability "
            f"account; {name!r} is none of these (an unpaid bill is debt "
            f"forgiveness — a gain — so an expense is out of scope)")
    raise Exception(
        f"an invoice payment must use an asset account (cash received), an "
        f"owner's-equity deposit account, or an expense account (bad-debt "
        f"write-off); {name!r} is none of these")


def _require_posting_currency_match(record_currency: str, ar_ap_account,
                                    kind: str, ident: str, account_name: str):
    """Refuse to post a record to an A/R or A/P account in another currency.

    This is the rule GnuCash's own post dialog enforces — it builds the
    post-to picker from `gncOwnerGetCommoditiesList()`, so an account in
    another currency is never offered. The filter lives in the GUI;
    `gncInvoicePostToAccount` takes no exchange rate and validates nothing, so
    a tool driving the engine directly inherits no protection and the posting
    is written with an A/R amount of zero: the lot closes on its own posting
    date, the record reads as settled the day it was issued, and a later
    payment finds no open lot to join.
    """
    commodity = ar_ap_account.GetCommodity()
    account_currency = commodity.get_mnemonic() if commodity is not None else '?'
    if account_currency == record_currency:
        return
    side = 'A/P' if kind == 'bill' else 'A/R'
    raise Exception(
        f'{kind} {ident!r} is in {record_currency} but {side} account '
        f'{account_name!r} is in {account_currency} — a record posts only to an '
        f'{side} account denominated in its own currency. Post it to a '
        f'{record_currency} {side} account, or issue the {kind} in '
        f'{account_currency}.')


def _require_the_account_can_hold_the_total(record, ar_ap_account, kind: str,
                                            ident: str, account_name: str):
    """Refuse to post a total the receivable or payable cannot hold exactly.

    An amount this tool writes is one the account can express, or it is
    refused — never one rounded to fit. A price has as many decimals as it
    needs; an amount does not, and the two have to reconcile: 1.819 a litre is
    an ordinary price, and it is a *quantity* of ten that makes the amount
    18.19 rather than a figure the book then rounds. Where they cannot both be
    true the file is saying something the book cannot record, and saying so is
    the answer.

    GnuCash rounds instead. Posting a 30.05 total to a receivable kept to the
    tenth writes 30.10, so the invoice is owed a figure it was never issued
    for, every payment afterwards is measured against the rounded one, and
    nothing in the book disagrees. An account may be kept to any unit — that is
    the user's to set, and this tool round-trips it — but an invoice or bill whose
    total lands between two of them belongs to neither.
    """
    commodity = ar_ap_account.GetCommodity()
    unit = ar_ap_account.GetCommoditySCU() or (
        commodity.get_fraction() if commodity is not None else 100)
    total = abs(numeric_to_fraction(record.GetTotal()))
    if (total * unit).denominator == 1:
        return
    side = 'A/P' if kind == 'bill' else 'A/R'
    raise Exception(
        f'{kind} {ident!r} totals '
        f'{exact_text(total)}, which {side} account '
        f'{account_name!r} cannot hold — its smallest unit is '
        f'{money_text(Fraction(1, unit), unit)}. Posting it would round the '
        f'total, so the {kind} would be owed a figure it was not issued for. '
        f'Price the entries so the total lands on that unit, or set a finer '
        f'`commodity_scu:` on the account.')


def _attach_posting_rate(record, book, directive, entry_type, post_date,
                         fx_rates, kind: str, ident: str):
    """Attach the rate that values entries booked to an account in another
    currency, so a foreign-currency record recognises income or expense in the
    book's own currency at its posting-date rate.

    GnuCash values such an entry from a price attached to the record itself —
    `gncInvoicePostAddSplit` looks the account's commodity up in the invoice's
    own price list and aborts the whole posting when it finds none ("Multiple
    commodities with no price"), writing nothing while still reporting the
    record created. So the rate is attached before posting, and a date no rate
    covers is refused here rather than silently dropped by the engine.
    """
    record_commodity = record.GetCurrency()
    record_currency = record_commodity.get_mnemonic()
    root = book.get_root_account()

    wanted = {}
    for entry_directive in directive.children:
        if entry_directive.type != entry_type:
            continue
        # Never None: this is called from the `posted:` block, every `entry:`
        # block comes before it (`_refuse_blocks_out_of_their_order`), and each
        # of those refused an account the book has not got.
        account = find_account(root, entry_directive.metadata['account'])
        commodity = account.GetCommodity()
        if commodity is None or commodity.get_mnemonic() == record_currency:
            continue
        wanted.setdefault(commodity.get_mnemonic(), commodity)

    if not wanted:
        return

    as_of = post_date.date() if hasattr(post_date, 'date') else post_date
    for mnemonic, commodity in sorted(wanted.items()):
        if fx_rates is None:
            raise Exception(
                f'{kind} {ident!r} is in {record_currency} and books to a '
                f'{mnemonic} account, so posting it needs the '
                f'{record_currency}/{mnemonic} rate on '
                f'{as_of.isoformat()} — pass --fx-rates <file>')
        try:
            entry_rate = fx_rates.rate_fraction(mnemonic, as_of)
            record_rate = fx_rates.rate_fraction(record_currency, as_of)
        except MissingFxRateError as exc:
            raise Exception(
                f'{kind} {ident!r} posts on {as_of.isoformat()} and books to a '
                f'{mnemonic} account: {exc}') from exc
        # A GNCPrice reads "1 unit of commodity = value units of currency", and
        # the engine looks it up by the *entry account's* commodity, so this is
        # how many units of the record's currency one unit of that account's
        # commodity buys.
        value = entry_rate / record_rate
        price = GncPrice(book)
        price.set_commodity(commodity)
        price.set_currency(record_commodity)
        price.set_value(GncNumeric(value.numerator, value.denominator))
        # `set_time64` with a `datetime`, which is the setter on every
        # supported build — checked on all eleven, 3.4 included, and `set_time`
        # is on none of them, so the `except AttributeError` that used to be
        # here could not fire. It read as a version guard for a GnuCash 3.x
        # that does not exist.
        price.set_time64(post_date)
        price.set_source_string('user:xfer-dialog')
        price.set_typestr('transaction')
        record.AddPrice(price)


def _the_customer_or_vendor_behind(lib, owner_ptr):
    """('customer'|'vendor'|'employee', id) of the owner behind an owner, or None.

    A job's invoice, and the lot an unpost leaves on one, report the job, and a
    job is for a customer, whose money it is, as `export` writes it. Read as
    the job, every check comparing two owners answered nothing, and nothing is
    refused on silence. Measured on 5.10: C-OTHER's invoice stating the payment
    an unpost left on C-JOB's job invoice was settled out of it at exit 0, and
    the job's invoice was settled out of C-OTHER's payment the same way. An
    owner that is none of the three returns None.
    """
    end = lib.gncOwnerGetEndOwner(owner_ptr)
    kind = OWNER_KINDS.get(lib.gncOwnerGetType(end))
    raw_id = lib.gncOwnerGetID(end)
    owner_id = raw_id.decode('utf-8', errors='replace') if raw_id else ''
    if not kind or not owner_id:
        return None
    return (kind, owner_id)


def _the_customer_or_vendor_of(record):
    """`_the_customer_or_vendor_behind` the owner of an invoice or bill."""
    from infrastructure.gnucash.engine import load_gnc_engine

    lib = load_gnc_engine()
    return _the_customer_or_vendor_behind(
        lib, lib.gncInvoiceGetOwner(qof_pointer(record)))


def _owner_of_a_credit_beside(lib, split, transaction):
    """The owner of a credit lot on this transaction, where exactly one names one.

    For the half of a divided credit that has no lot of its own. Dividing makes
    two splits of one transaction — the part that settled an invoice or bill,
    which goes into that record's lot, and the credit left over, which goes into a
    lot of its owner's. Exported and read into a fresh book, the first arrives
    loose: the export writes no `lot_owner:` for it, because that line is
    derived from live lot state and a posted record's lot is not an owner's. So the
    book knows whose money it is and cannot say — until the credit beside it is
    asked. Without this, another owner's invoice could name that split by guid
    and settle out of it, which is the exact slip the guard exists to catch.

    Asked **only of a split that says it came out of a credit**. The import
    writes `applied_from_credit` on every split it moves out of one, and that
    is what separates the two halves of one divided credit from two owners'
    portions of one deposit. Without it the inference reaches too far: a
    deposit that is partly Alpha paying in advance and partly Beta's payment puts
    beside Alpha's credit lot a split that was never Alpha's, and Beta stating
    their own portion — by guid, the documented spelling — was refused and
    told to check guids that were correct.

    Only a lot **no invoice or bill owns** answers. A sibling in a posted
    record's lot says who that record is for and nothing about the loose split beside it.
    Several such lots disagreeing answer nothing either.
    """
    import gnucash.gnucash_core_c as _gc

    if not get_custom_metadata(split).get(APPLIED_FROM_CREDIT_KEY):
        return None

    named = set()
    live_lots = {}
    for index in range(transaction.CountSplits()):
        sibling = transaction.GetSplit(index)
        lot = sibling.GetLot()
        if lot is None:
            continue
        # Membership before dereference: a split can hold a pointer the book
        # has let go of (finding 9 plus `gnc_lot_remove_split`), and this walks
        # every sibling rather than one split — so each account's lot
        # list is read once rather than once per sibling on it. Per account,
        # because the siblings are not all on one: a bank entry holding a
        # customer's advance and a vendor's prepayment has a credit on the
        # receivable and one on the payable, and the two receivables of this
        # issue are two accounts as well. Measuring every credit against
        # whichever account came first drops the rest as lots the book has let
        # go of, and one owner is then named out of two — the loose half
        # refused to the owner whose money it may be, and credited to the other.
        # A split always has an account (CLAUDE.md finding 12).
        account = sibling.GetAccount()
        account_ptr = int(account.instance)
        if account_ptr not in live_lots:
            live_lots[account_ptr] = _live_lot_pointers(account)
        # And a posted record's lot is its record's, not an owner's.
        if (qof_pointer(lot) not in live_lots[account_ptr]
                or _gc.gncInvoiceGetInvoiceFromLot(qof_instance(lot))):
            continue
        buffer = ctypes.create_string_buffer(256)
        owner_ptr = ctypes.cast(buffer, ctypes.c_void_p)
        if lib.gncOwnerGetOwnerFromLot(ctypes.c_void_p(int(lot)), owner_ptr) != 1:
            continue
        kind = OWNER_KINDS.get(lib.gncOwnerGetType(owner_ptr))
        raw_id = lib.gncOwnerGetID(owner_ptr)
        owner_id = raw_id.decode('utf-8', errors='replace') if raw_id else ''
        if kind and owner_id:
            named.add((kind, owner_id))
    return named.pop() if len(named) == 1 else None


def _lot_is_still_on_its_account(split, lot) -> bool:
    """Whether the account still lists this lot — membership, not dereference.

    The one question it is safe to ask about a lot pointer a split is holding,
    since the answer comes from the account rather than from the pointer. See
    `_live_lot_pointers`, which every other reader here goes through.

    How a split came to hold a pointer the book had let go of, within one
    import: settlements were attached with `xaccSplitSetLot`, which does not
    add the split to the lot's own split list (finding 9). If that same run
    then unposted the invoice — a later directive in the same file restating
    it — GnuCash saw a lot whose listed splits were only the posting's,
    emptied it, and freed it, while the settlement went on pointing there.
    `_attach_split_to_lot` now uses `gnc_lot_add_split`, which lists the
    split, so the lot is not emptied from under it that way.

    Not directly tested: constructing it needs one file that both settles an
    invoice and restates it, since a save and reload between the two rebuilds
    every lot list from `split->lot` and the pointer stops dangling. The guard
    is one list walk, and what it guards against is a segfault in the middle of
    the money path.
    """
    # A split always has an account (CLAUDE.md finding 12).
    return qof_pointer(lot) in _live_lot_pointers(split.GetAccount())


def _recorded_owner_of(split):
    """Whose money a split is — ('customer'|'vendor', id) — or None.

    The lot first: an owner's credit sits in a lot of theirs, and a posted
    record's lot belongs to whoever that invoice or bill is for.

    A split in no lot has no owner of its own, and its transaction answers for
    it only where that transaction holds a single receivable or payable
    split. One deposit settles the invoices of several owners at once, and the
    owner GnuCash records on it is whichever of them it happened to record —
    reading that for an unlotted split calls the second owner's money the
    first owner's. Where there is only one such split there is no ambiguity,
    and a payment GnuCash wrote for one owner is the shape a guid gets copied
    out of.

    A split that *has* a lot is answered by that lot or not at all — the
    transaction is not asked behind it. A lot with no owner is one GnuCash's
    View → Lots makes ("New Lot" attaches none); `find-prepayments` warns about
    the ones nothing states an owner for, and a `lot_owner:` line states one's
    owner. Reading the transaction for such a split would answer from some
    *other* lot on it, which is the shared-deposit misattribution this function
    exists to avoid, so the silence stands.

    None means the book says nothing, which is the ordinary case for a
    transaction off a bank feed, and nothing is refused on that silence. Where
    a file states a transaction and no split at all, the caller asks this of
    the split the retarget would move — `_refuse_another_owners_split` on the
    answer `_retarget_choices` returns — so one question is asked about one
    split whichever way the file addressed it.
    """
    from infrastructure.gnucash.engine import load_gnc_engine
    # Signatures are set in `_setup_lib_restypes` with every other one, and
    # the four names are in the list `load_gnc_engine` verifies — so an engine
    # without them fails before a book is opened rather than leaving this
    # check quietly doing nothing.
    lib = load_gnc_engine()
    buffer = ctypes.create_string_buffer(256)
    owner_ptr = ctypes.cast(buffer, ctypes.c_void_p)

    # The lot, and only the lot. A split in no lot is nobody's yet, and the
    # transaction cannot answer for it: one deposit settles the invoices of
    # several owners at once, so its owner is whichever of them GnuCash
    # recorded, and reading that for an unlotted split calls the second
    # owner's money the first owner's. Where the transaction is the whole of
    # what a file names — `txn_guid:` with no split — this is asked of the
    # split the retarget picked, not of the transaction.
    lot = split.GetLot()
    if lot is None:
        # Not lotted yet, so the lot cannot say. The transaction can, but only
        # where it holds one receivable or payable split: a deposit settling
        # several owners' invoices records whichever owner GnuCash put on it,
        # and reading that for an unlotted split calls the second owner's
        # money the first owner's. With a single such split there is no
        # ambiguity, and a payment written by GnuCash for one owner is the
        # ordinary shape a guid can be copied out of. A split is always in a
        # transaction.
        transaction = split.GetParent()
        business_splits = 0
        for index in range(transaction.CountSplits()):
            account = transaction.GetSplit(index).GetAccount()
            if account is not None and account.GetType() in (ACCT_TYPE_RECEIVABLE,
                                                             ACCT_TYPE_PAYABLE):
                business_splits += 1
        if business_splits != 1:
            # Several, so the transaction cannot answer — but where this split
            # says it came out of a credit, the credit beside it can. See
            # `_owner_of_a_credit_beside`.
            return _owner_of_a_credit_beside(lib, split, transaction)
        if lib.gncOwnerGetOwnerFromTxn(
                ctypes.c_void_p(int(transaction.instance)), owner_ptr) != 1:
            return None
    elif (not _lot_is_still_on_its_account(split, lot)
          or lib.gncOwnerGetOwnerFromLot(ctypes.c_void_p(int(lot)), owner_ptr) != 1):
        # Membership first: a pointer the account no longer lists is a lot the
        # book has let go of, and asking it anything is a question about freed
        # memory (`_lot_is_still_on_its_account` says how a split came to hold
        # one). Same membership-before-dereference rule the retarget readers
        # follow, and this is reached ahead of them —
        # `_refuse_another_owners_split` runs first.
        return None

    return _the_customer_or_vendor_behind(lib, owner_ptr)


def _refuse_if_not_this_owner(record, theirs, kind: str, doc_id: str, what: str) -> None:
    """Refuse when the book records *theirs* as somebody else's money."""
    if theirs is None:
        return
    mine = _the_customer_or_vendor_of(record)
    # Silence is not a refusal anywhere in this check: a record whose owner is
    # neither a customer nor a vendor says nothing about whose money the split
    # is.
    if mine is None or theirs == mine:
        return
    # Kind as well as id: a customer and a vendor can be filed under the same
    # id, and `customer:C001` is not `vendor:C001`.
    raise Exception(
        f'{kind} {doc_id}: {what} is {theirs[0]} {theirs[1]}\'s money, and '
        f'this {kind.lower()} is {mine[0]} {mine[1]}\'s — one owner\'s '
        f'payment cannot settle another\'s {kind.lower()}. Check the guids '
        f'against the {theirs[0]} they belong to.')


def _refuse_a_payment_that_would_fall_short(md, held: Fraction,
                                            outstanding: Fraction, account,
                                            kind: str, doc_id: str,
                                            txn_guid: str,
                                            names_its_split: bool = False,
                                            key: str = '`txn_split_guid:`',
                                            amount_from_the_bank: bool = False) -> None:
    """Refuse where the split found is smaller than both the stated payment
    and what the invoice or bill still owes.

    A block stating only its transaction leaves the choice of split to the
    importer, and what that finds is not always the money the file was written
    about: a settlement can have been divided or spent since, leaving a
    different split of the same transaction in its place. Taking it settles
    the record by however much it happens to hold and stops, which is a
    quiet way to leave one part-paid out of somebody else's money.

    Measured against *both* figures because a smaller split is ordinary on its
    own. An invoice settled by two blocks and then rebuilt meets its own money
    divided in two, and the block stating the whole 50.00 finds the 20.00 that
    is left — with the other 30.00 already back in its lot, so
    nothing falls short and nothing is refused. What is refused is the split
    that covers neither: the file says 100.00 arrived, 60.00 is all that is
    there, and the whole 100.00 is owed still.

    Silent where the file states no `amount:`. It is not a required field on
    this spelling, and a block that says nothing about the figure asserts no
    wrong one.
    """
    stated = (str(md.get('amount', '')) or '').strip()
    if not stated:
        return
    # A number, as `_refuse_a_payment_figure_nothing_can_read` made it.
    claimed = Fraction(stated)
    # Both figures are the record's own money. `amount:` is written in the
    # record's currency, and `held` comes from `the_settlement_amount`,
    # which reads a split parked in another currency off the bank, restated in
    # the record's currency.
    if held >= claimed or held >= outstanding:
        return
    raise Exception(
        f'{kind} {doc_id}: this block says {_account_money_str(claimed, account)} '
        f'arrived, but the split it would take on tx {txn_guid!r} holds '
        f'{_account_money_str(held, account)} and the {kind.lower()} is owed '
        f'{_account_money_str(outstanding, account)} — so taking it would leave '
        f'the {kind.lower()} part-paid out of money this file does not '
        f'describe. What it was written about has been divided or spent since. '
        + (f'That figure is what the bank received: the split {key} states '
           f'is parked, so its own figure stood in for the '
           f'{the_records_own_account(kind)} rather '
           f'than stating it. State what really settles this '
           f'{kind.lower()} now.'
           if names_its_split and amount_from_the_bank else
           f'The split {key} states is the one holding that figure, so '
           f'state what really settles this {kind.lower()} now, or state the '
           f'guid of the split that does.'
           if names_its_split else
           f'State in {key} the guid of the split meant, or state what '
           f'really settles this {kind.lower()} now.'))


def _sits_outside_the_bank(split, bank_acct_name: str) -> bool:
    """True when the split has an account and it is not the bank's.

    The three retarget helpers below each asked this, spelled out, and each
    read the account twice or bound it with an assignment expression. One
    function instead: Python 3.7 on Debian 10 has no `:=`, and the question is
    the same one in all three places.

    A split with no account is not a book this tool can write and, on every
    supported GnuCash, not one a command can be handed either — 5.x drops such
    a transaction on load and 4.x and below crash inside `qof_session_load`
    (CLAUDE.md finding 12). The `is not None` is what keeps the reader safe
    rather than a case anything reaches.
    """
    account = split.GetAccount()
    return (account is not None
            and get_account_full_name(account) != bank_acct_name)


def _why_nothing_can_move(transaction, bank_acct_name: str, txn_guid: str,
                          kind: str, doc_id: str) -> Exception:
    """The refusal for a `txn_guid:` with no split the retarget may take.

    Returned rather than raised, so the caller's `raise` is where the reading
    stops — a helper that refuses by raising reads, at the call site, like a
    check that might let you past.

    Two things bring a caller here and they are not the same. Usually the
    transaction's splits are all spoken for: each settles an invoice or bill that
    reads as paid, and taking one would leave that record unpaid with every
    figure still balancing. Saying "no non-bank split" — the only thing this
    could report before it knew the difference — sends the reader looking for
    something plainly in front of them. The other is the literal absence,
    which is a different mistake with a different remedy.

    A split holding an owner's credit is not one of the two. It is a tier of
    the search (`_placeable_lotted_splits`), so a transaction holding one
    never gets here, and naming it among the possible obstacles sent the
    reader looking for a credit they have not got.

    For the first, the remedy is the one the ambiguity refusal names, because
    the fact underneath is the same: a transaction says which invoice or bill
    each of its splits settles only if the file says so, and `txn_split_guid:`
    says it.
    """
    takeable = [split for split in transaction.GetSplitList()
                if _sits_outside_the_bank(split, bank_acct_name)]
    if not takeable:
        return Exception(
            f'{kind} {doc_id}: tx {txn_guid!r} has no split outside '
            f'{bank_acct_name!r} to settle it with. Name a transaction whose '
            f'other side can be linked to this one, or write a payment block with '
            f'`amount:` and `date:` to have one made.')
    return Exception(
        f'{kind} {doc_id}: every split of tx {txn_guid!r} outside '
        f'{bank_acct_name!r} already settles an invoice or a bill — '
        f'taking one would leave that unpaid with no figure disagreeing. State '
        f'the guid of a transaction with money that settles nothing yet, or, '
        f'if one of these splits really belongs to this {kind}, state that '
        f'split\'s own guid in `txn_split_guid:` and unpick what it is '
        f'settling now.')


def _retarget_candidates(transaction, bank_acct_name: str):
    """The splits a retarget could place: the sides that are not the bank's,
    and not already in a lot.

    Not filtered by account type. A transaction off a bank feed has an
    Imbalance split where the receivable will be, and re-accounting that one is
    what the mechanic is for — so what may move is "not the bank" rather than
    "a receivable or payable".

    Not the lotted ones, either. A transaction this tool has already divided
    holds the residue it parked, in a lot of the owner's, and that split has
    been placed: retargeting is about placing one that has not.
    """
    return [split for split in transaction.GetSplitList()
            if _sits_outside_the_bank(split, bank_acct_name)
            and split.GetLot() is None]


def _retarget_choices(transaction, bank_acct_name: str, own_lot, record):
    """Every split the mover would weigh, from the surest tier that has any.

    The caller takes the first of what comes back as the split to move, and
    hands the whole tier to `_refuse_an_ambiguous_retarget`. Worked out once
    per payment block: walking a receivable's lot list is walking one lot per
    invoice the book has ever posted there, and asking it for each question
    separately made an import cost the product of its invoices and the book's
    history.

    The last tier covers two things a file may legitimately name. One is an
    owner's parked credit, which an invoice or bill may spend. The other is the
    rebuild: re-importing a paid one unposts it, which detaches the
    record but leaves the lot on the account with the split still in it, so
    the split is neither loose nor in the record's new lot. Nothing about the
    two lots differs — both are live, owner-attached, and name nothing — and
    they do not have to differ here, because both answer the same question the
    same way. What turns on the difference is whether moving the split spends
    a credit; `_sits_in_an_owners_credit` is where that is decided, and it is
    decided by reading what the unpost wrote down rather than by asking the lot.

    A lot the account no longer lists belongs with those: the book has let go
    of it, so it names nothing either, and such a pointer is not one to ask
    anything of. It does not have to be asked — a live lot is in its account's
    lot list, so absence from that list is membership rather than dereference.

    What is left after those is a split settling *another* invoice or bill, in a lot
    that is live and holds one reading as paid. Moving it leaves that
    record silently unpaid with every figure still balancing, and no file
    asked for it, so nothing is returned and the caller refuses.

    The tiers, surest first: the split this record's own unpost abandoned;
    then splits in no lot; then one in this record's own lot; then whatever
    else is placeable — another record's orphan, or an owner's credit.

    The marked orphan leads because it is the only tier that says *this*
    record. A split in no lot is merely unclaimed, and where a transaction
    holds both — a deposit covering two invoices, one of them being rebuilt
    while the other's portion has not been imported yet — taking the loose one
    settles this one out of the sibling's money and abandons its own
    settlement, with no ambiguity to refuse because only one split is loose.

    Returning a tier rather than a split is what lets `_refuse_an_ambiguous_
    retarget` count exactly what the mover would choose between. Counting
    something else is how both of this guard's failures happened: it counted
    receivable-typed splits while the mover took "the side that is not the
    bank", and then lot-less splits while the mover falls back to lotted ones.
    Two splits in a tier the mover never reaches are not an ambiguity, and one
    it does reach is.
    """
    # Worked out at most once, and only where a tier needs it: it walks the
    # account's whole lot list, which is one lot per invoice the book has ever
    # posted there. The ordinary block has a loose split waiting and never
    # reaches a tier that asks.
    from functools import lru_cache

    @lru_cache(maxsize=None)
    def placeable():
        return _placeable_lotted_splits(transaction, bank_acct_name, own_lot)

    # A rebuild's own orphan is not a choice between anything: this record
    # was settled by this split, and the unpost that separated them said so.
    # Without the tier, one overpaid by retarget could not be edited —
    # its transaction holds the orphan *and* the residue it parked, which are
    # two placeable splits and so read as ambiguous, though only one of them
    # was ever this record's.
    #
    # The mark is a KVP read, so which splits could be this record's own is
    # answered before any lot list is walked; only if one is does placeability
    # get asked.
    # Compared only when there is a guid to compare: unmarked splits report ''
    # and a record with no readable guid would report '' too, which would make
    # every placeable split read as this record's own orphan.
    guid = _swig_invoice_guid_str(record)
    marked = [split for split in transaction.GetSplitList()
              if guid and _orphaned_from(split) == guid]
    if marked:
        wanted = {int(split.instance) for split in marked}
        mine = [split for split in placeable()
                if int(split.instance) in wanted]
        if mine:
            return mine

    loose = _retarget_candidates(transaction, bank_acct_name)
    if loose:
        return loose

    mine_ptr = (qof_pointer(own_lot)
                if own_lot is not None else None)
    # The bank filter every other tier applies. A lot belongs to one account,
    # so a bank split cannot be in this record's receivable lot and the filter
    # can never fire — kept because dropping it would make the tiers disagree
    # about what "a split the mover could take" means, and the reader has to
    # be able to read one and know the rest.
    own = [split for split in transaction.GetSplitList()
           if _sits_outside_the_bank(split, bank_acct_name)
           and _sits_in_the_lot(split, mine_ptr)]
    if own:
        return own

    return placeable()


def _placeable_lotted_splits(transaction, bank_acct_name: str, own_lot):
    """The already-lotted splits a retarget may still place.

    A split in a lot naming no invoice or bill: an owner's parked credit, or what an
    unpost abandoned. A lot the account no longer lists counts as naming none
    — the book has let go of it — and is answered by membership rather than by
    handing a pointer the engine may have freed back to the engine.

    Excludes this record's own lot, which the caller answers ahead of these and
    which is never ambiguous — it is the record's own.

    Shared by the mover and by `_refuse_an_ambiguous_retarget`, so the two
    cannot disagree about what could be picked. They did: the guard counted
    only lot-*less* splits, so a transaction holding two of an owner's credits
    — which the `txn_split_guid:` + `prepayment:` path can leave, parking each
    loose sibling in its own lot — was not ambiguous by that measure while the
    mover had two to choose between and took whichever came first. On a foreign
    book the two can have different costs, so split order would decide which
    cost basis was consumed, and with it the gain realized.
    """
    mine_ptr = (qof_pointer(own_lot)
                if own_lot is not None else None)
    live_lots = {}
    placeable = []
    for split in transaction.GetSplitList():
        account = split.GetAccount()
        if account is None or get_account_full_name(account) == bank_acct_name:
            continue
        lot = split.GetLot()
        if lot is None:
            continue                        # offered as a candidate already
        lot_ptr = qof_pointer(lot)
        if lot_ptr == mine_ptr:
            continue
        # Once per account rather than once per split: the walk is over one lot
        # per invoice the book has ever posted there.
        account_ptr = int(account.instance)
        if account_ptr not in live_lots:
            live_lots[account_ptr] = _live_lot_pointers(account)
        # A lot the account no longer lists was destroyed and holds no invoice or bill, so
        # it is placeable, and it is asked first: a pointer the book has freed
        # is not one to hand to the engine.
        if (lot_ptr not in live_lots[account_ptr]
                or not gc.gncInvoiceGetInvoiceFromLot(qof_instance(lot))):
            placeable.append(split)
    return placeable


def _sits_in_an_owners_credit(split) -> bool:
    """Whether moving this split out of its lot spends an owner's credit.

    An owner's credit is a live lot that names no invoice or bill and does name an owner.
    All three are asked. Live, because a destroyed lot holds nothing and is no
    pointer to question. Naming none, because a lot that names one is that
    record's lot and its splits settle it. An owner, because a lot can name
    nothing and belong to nobody — GnuCash opens lots on stock and asset
    accounts to match sales against purchases, and stripping the cost basis off
    one of those would take a figure this tool did not put there.

    False, too, for a settlement an unpost orphaned, which is otherwise
    identical: live lot, naming nothing, owner attached. Nothing in the book
    separates the two, so the unpost writes it down at the time and this reads
    what it wrote (`ORPHANED_BY_UNPOST_KEY`, CLAUDE.md finding 10).

    Whose orphan it is does not enter into it — what settles the question is
    whether the money ever came out of credit, which the split says by
    holding `applied_from_credit` or not. An orphan that did is credit still,
    loose again and spendable by anyone the owner owes; an orphan that did not
    is a bank's payment waiting to be put back, whichever record's unpost
    loosened it. `_apply_credit_payment_directive` reads the same fact off the
    same split for the same reason.

    What turns on it is the bookkeeping a settlement does. Spending a credit
    takes the cost basis off the split it spent and notes where the money came
    from, exactly as a `from_credit:` block does; a file reaching the same
    physical move through a bare `txn_guid:` gets the same accounting, rather
    than a split left holding a cost basis for currency it no longer holds.
    """
    lot = split.GetLot()
    if lot is None:
        return False
    if is_a_bank_paid_orphan(split):
        # An unpost loosened this, and it never came out of credit — so a bank
        # paid it, and it is a settlement waiting to be put back rather than
        # anybody's credit to spend. True whichever record's unpost left it:
        # `unpost-invoices B` and then a file settling A off B's deposit is one
        # step and reachable, and calling it a credit there strips the cost basis
        # off currency the bank still holds and exports a block that named an
        # account and a date as `from_credit:` stating neither.
        return False
    # A split always has an account (CLAUDE.md finding 12).
    account = split.GetAccount()
    # Membership first, so a lot the book has let go of is never asked for
    # its invoice.
    if (qof_pointer(lot) not in _live_lot_pointers(account)
            or gc.gncInvoiceGetInvoiceFromLot(qof_instance(lot))):
        return False
    raw = qof_instance(lot)
    from infrastructure.gnucash.engine import load_gnc_engine
    lib = load_gnc_engine()
    buffer = ctypes.create_string_buffer(256)
    owner_ptr = ctypes.cast(buffer, ctypes.c_void_p)
    return lib.gncOwnerGetOwnerFromLot(ctypes.c_void_p(int(raw)), owner_ptr) == 1


# A dict for the length of a stretch of lot-membership questions that nothing
# between them can change the answer to, and None everywhere else. Opened by
# `_lot_membership_unchanged`, which is the only thing that should write it.
_LIVE_LOT_MEMO = None


@contextmanager
def _lot_membership_unchanged():
    """Answer repeated "is this lot still the account's" from one walk.

    The guards a settlement runs before it moves anything each ask that, and
    each answer costs the account's whole lot list — one lot per invoice ever
    posted on a receivable, with a `GList` node built in Python for every one.
    Three guards on the same split therefore walked the same list three times,
    and re-importing an export of a long-lived book paid the product of its
    invoices and its history. `_retarget_choices` was corrected for exactly
    this and the guards beside it were not.

    Held open only where nothing can move a split, which is what makes a
    remembered answer safe: posting an invoice opens a lot, parking a residue
    opens another, and `gnc_lot_remove_split` destroys one when its listed
    splits run out — so a memo living across any of those would report a live
    lot as one the book had let go of, and the reader treats that as a lot
    holding nothing. Nested opens keep the outer dict and leave it in place,
    so a stretch inside another does not end the outer one early.
    """
    global _LIVE_LOT_MEMO
    outer = _LIVE_LOT_MEMO
    _LIVE_LOT_MEMO = {} if outer is None else outer
    try:
        yield
    finally:
        _LIVE_LOT_MEMO = outer


def _live_lot_pointers(account):
    """Every lot the account still has, as raw pointers.

    Membership, not dereference. A split whose lot is missing from here is
    holding a pointer the book no longer has, and asking that pointer anything
    is a question about freed memory; asking the *account* is safe whatever the
    split holds.

    Nothing here calls `gnc_lot_destroy` or `xaccAccountRemoveLot` directly,
    and unposting does not destroy the lot either — finding 10 in CLAUDE.md is
    that it leaves it on the account, which is what makes the rest of this
    necessary. But `gnc_lot_remove_split` destroys a lot once its *listed*
    splits run out, and a split attached with `xaccSplitSetLot` (finding 9)
    was not on that list, so a lot could be emptied and freed while such a
    split still pointed at it. Membership is what answers that safely, and the
    cost of asking is one list walk against a segfault.
    """
    from infrastructure.gnucash.engine import iterate_glist, load_gnc_engine

    account_ptr = int(account.instance)
    memo = _LIVE_LOT_MEMO
    if memo is not None and account_ptr in memo:
        return memo[account_ptr]
    lib = load_gnc_engine()
    pointers = set(iterate_glist(
        lib, lib.xaccAccountGetLotList(account_ptr),
        lambda _lib, data: int(data)))
    if memo is not None:
        memo[account_ptr] = pointers
    return pointers


def _refuse_an_ambiguous_retarget(bank_acct_name: str, txn_guid: str,
                                  kind: str, doc_id: str, candidates) -> None:
    """Refuse `txn_guid:` alone where the transaction offers several splits.

    A block stating only a transaction is retargeted by moving the side that is
    not the bank — and where there are several such sides, the one that moves
    is whichever the transaction returns first. That is a choice made by split
    order, not by the file, and it moves real money: on a deposit covering two
    customers, the second customer's invoice was part-settled by the first
    customer's portion because that portion was written first.

    `txn_split_guid:` is how a file says which, and the shared-deposit
    workflow is written that way already. So this is refused for what the file
    leaves unsaid rather than judged by whose money it is — judging by owner is
    order-dependent, since a portion already settled into its own record's
    lot names an owner while a portion still loose names nobody, so the same
    file would import or not depending on what ran before it.

    Counted with `_retarget_choices`, which is what the mover picks from, so
    the two cannot disagree about what is ambiguous. Counting receivable-typed
    splits instead missed a deposit booked net of a bank fee: by that measure
    there is one receivable and no ambiguity, while the mover has two sides to
    choose between and took the 5.00 fee — a 100.00 invoice reading as settled
    by 5.00, with the receivable split left loose.

    Not every lotted split is a candidate, because most are settling an
    invoice or bill and are not the mover's to take. A block that overpays divides
    its transaction and leaves the residue in a lot, so counting everything
    made the record it settled uneditable ever after: the same file, with
    anything else about the invoice changed, came back to a transaction now
    holding two receivable splits and was refused — with the remedy reachable
    only by re-exporting.

    `candidates` is the tier `_retarget_choices` returned — worked out once by
    the caller and passed to both this and the mover, so the two cannot disagree
    about what is ambiguous and the account's lot list is walked once.

    The ones that *are* candidates are counted, whether or not they are lotted.
    Counting only the loose ones left the mover's later choices unguarded: a
    transaction can hold two of an owner's credits, and with no loose split
    beside them the guard saw nothing to be ambiguous about while the mover
    took whichever came first. On a foreign book those two can have different
    costs, so split order would decide which cost basis was consumed and with it the
    gain realized.
    """
    if len(candidates) < 2:
        return
    raise Exception(
        f'{kind} {doc_id}: tx {txn_guid!r} holds {len(candidates)} splits '
        f'that are not {bank_acct_name!r} and could each settle this '
        f'{kind.lower()}, and this block states only the transaction — which of '
        f'them it would take is decided by the order they happen to be in, not '
        f'by anything in the file. Add `txn_split_guid:` with the guid of the '
        f'split this '
        f'{kind.lower()} is paid by; that is how one deposit settles several '
        f'invoices or bills, and how a payment booked net of a fee says which '
        f'side is the payment.')


def _refuse_a_split_settling_another_record(record, split, kind: str,
                                            doc_id: str,
                                            named: str) -> None:
    """Refuse a split a payment applies that already settles another record.

    The bare `txn_guid:` spelling cannot reach one — `_placeable_lotted_splits`
    leaves out any split whose lot names an invoice or bill, because moving it settles
    this one by leaving that one unpaid with every figure still balancing.
    Stating the split outright reached it unguarded, and this change set is what
    makes that the advertised route: `_why_nothing_can_move` tells the reader
    to "name it outright with `txn_split_guid:` and unpick what it is settling
    now", and the error table says the same. Unpicking is a thing to do to the
    other record first, not a thing this can do on the reader's behalf.

    This record's *own* lot is not another's: re-importing an export
    states the split already in it, and a rebuild re-attaches its own
    settlement. Only a lot naming some other invoice or bill is refused.
    """
    lot = split.GetLot()
    # Membership before dereference, as every other reader of a lot pointer
    # here does (`_lot_is_still_on_its_account` says how a split came to hold
    # a pointer the book had let go of).
    if lot is None or not _lot_is_still_on_its_account(split, lot):
        return
    raw = qof_instance(lot)
    other = gc.gncInvoiceGetInvoiceFromLot(raw)
    if not other:
        return
    mine = record.GetPostedLot()
    if mine is not None and qof_pointer(mine) == qof_pointer(lot):
        return
    raise Exception(
        f'{kind} {doc_id}: the split txn_split_guid states, {named!r}, is in '
        f'another invoice\'s or bill\'s lot — it settles that one, and taking it here '
        f'would leave it unpaid with every figure in the book still '
        f'balancing. Unpick it there first (re-import that one without '
        f'the payment block that claims it), or apply money that is not '
        f'already spoken for.')


def _refuse_an_amount_the_split_does_not_hold(pay_dir, split, record, kind: str,
                                               doc_id: str, split_guid_text) -> None:
    """Refuse a block whose `amount:` is not what the split it states holds, where that split is attached whole.

    A split already on the record's own receivable or payable, stated by
    `txn_split_guid:` with no `prepayment:` beside it, is attached whole. So
    a block stating another amount makes the file mean two things. In the book
    holding the transaction, the record is paid what the split holds,
    whatever `amount:` says: a block stating 1,000.00 against a 2,720.00
    split recorded 2,720.00 paid and said nothing (Q-051). Read into a book
    that never held the transaction, the guids resolve to nothing and the
    payment is entered from the block, at 1,000.00. An export states the
    split's own amount.

    Not a block declaring `prepayment:`. Its `amount:` states what moved
    through the bank, and its `prepayment:` is weighed against the
    transaction's other receivable or payable splits, the ones the block does
    not apply: the overpayment remedy states 120.00 beside a 100.00 split and
    `prepayment: 20`. Not a split parked on another account either, which is
    moved onto the record's and may be in another currency than the block's
    amount.
    """
    on = split.GetAccount()
    if ('amount' not in pay_dir.metadata or 'prepayment' in pay_dir.metadata
            or on is None or record.GetPostedAcc() is None
            or get_account_full_name(on) != get_account_full_name(record.GetPostedAcc())):
        return
    # Both as sizes: which way the split runs is the record's, and a block
    # written with a sign, as a refund can be, states the same figure.
    stated = abs(Fraction(str(pay_dir.metadata.get('amount'))))
    held = abs(numeric_to_fraction(split.GetAmount()))
    if stated == held:
        return
    account = split.GetAccount()
    raise Exception(
        f'{kind} {doc_id}: the payment block states amount: '
        f'{pay_dir.metadata.get("amount")}, and the split txn_split_guid states, '
        f'{split_guid_text}, holds {_account_money_str(held, account)}. The split is '
        f'attached whole, so here the {kind.lower()} would be paid what it '
        f'holds, and in a book that never held the transaction the payment '
        f'would be entered at {pay_dir.metadata.get("amount")}. State amount: '
        f'{_account_money_str(held, account)}, or declare the part that is '
        f'not this {kind.lower()}\'s with prepayment:.')


def _refuse_another_owners_split(record, split, kind: str, doc_id: str) -> None:
    """Refuse a split the book records as somebody else's money.

    A payment block reaches its split by guid, and a guid copied out of a
    large export says nothing about whose money it is. Attaching one owner's
    to another's invoice leaves that invoice reading as paid though nobody
    paid it, and the owner who really paid with no record of what they are
    owed — nothing in the book disagrees afterwards, because every figure in
    it still balances.
    """
    _refuse_if_not_this_owner(record, _recorded_owner_of(split), kind, doc_id,
                              'the split named by txn_split_guid')


def _apply_credit_payment_directive(record, pay_dir, book, is_bill) -> None:
    """Settle an invoice or bill out of the owner's existing credit.

    Applying a credit moves no money. The currency is already in the book,
    sitting on a lot of the owner's that names no invoice or bill, and applying it is
    putting that split in this record's lot — which is what closes the lot
    and marks it paid. So the block states no bank account and no
    date of its own: it states the split (`txn_guid:` / `txn_split_guid:`), how
    much of the record that split settles, and the date of the transaction
    the credit arrived in, as `credit_dated:`.

    What the file states is checked rather than trusted, the way a stated cost
    or a stated balance is: the split must exist on the named transaction, be
    on this record's own posted account, hold the amount the block claims
    with the sign a credit has on that side, and still be the owner's to spend.
    """
    kind = 'Bill' if is_bill else 'Invoice'
    md = pay_dir.metadata
    doc_id = record.GetID()

    # A `Transaction`, an account or a date beside `from_credit:` is refused
    # by `_refuse_a_credit_block_stating_a_transaction` and
    # `_refuse_a_credit_block_stating_an_account_or_a_date`, which every path
    # here goes through: both are asked of the whole directive at the top of
    # `import_invoice` and `import_bill`, ahead of the comparison. Asked again
    # here they could never fire — an unchanged record does not reach this
    # function at all, which is the reason the checks moved out.

    txn_guid = _the_characters_a_block_wrote(md, 'txn_guid')
    split_guid_declared = _the_characters_a_block_wrote(md, 'txn_split_guid')
    if not txn_guid or not split_guid_declared:
        raise Exception(
            f'{kind} {doc_id}: a payment with `from_credit: true` must state '
            f'the credit it applies, in `txn_guid:` and `txn_split_guid:`. '
            f'Without them the file says a credit was applied without saying '
            f'which — write `auto_apply_credit: true` on the '
            f'{kind.lower()} to have any of the owner\'s credit applied.')

    # A credit is applied only to a posted record, and posting makes its lot:
    # `import_invoice` and `import_bill` refuse a `payment:` block on one the
    # file leaves unposted.
    lot = record.GetPostedLot()
    post_acct = record.GetPostedAcc()

    existing_tx = _find_transaction_by_guid(book, txn_guid)
    if existing_tx is None:
        raise Exception(f'{kind} {doc_id}: txn_guid {txn_guid!r} not found in book')

    # Parses: `_refuse_a_payment_guid_nothing_can_parse` has read it already.
    target_guid = _normalise_guid(split_guid_declared)
    target_split = next(
        (s for s in existing_tx.GetSplitList()
         if s.GetGUID().to_string().replace('-', '').lower() == target_guid), None)
    if target_split is None:
        raise Exception(
            f'{kind} {doc_id}: txn_split_guid {split_guid_declared!r} not found '
            f'on tx {txn_guid!r}')

    target_acct = target_split.GetAccount()
    if (target_acct is None or post_acct is None
            or get_account_full_name(target_acct) != get_account_full_name(post_acct)):
        raise Exception(
            f'{kind} {doc_id}: the credit split lives on '
            f'{get_account_full_name(target_acct) if target_acct else None!r} '
            f'but this {kind.lower()} is posted to '
            f'{get_account_full_name(post_acct) if post_acct else None!r} — a '
            f'credit is only spendable against the account it sits on')

    stated_date = (md.get('credit_dated') or '').strip()
    if stated_date and existing_tx.GetDate().strftime('%Y-%m-%d') != stated_date:
        raise Exception(
            f'{kind} {doc_id}: `credit_dated: {stated_date}` does not match tx '
            f'{txn_guid!r}, which is dated '
            f'{existing_tx.GetDate().strftime("%Y-%m-%d")}')

    amount = numeric_to_fraction(target_split.GetAmount())
    # A credit is on the side an invoice or bill is not posted on: a customer's
    # is a credit of the receivable, a vendor's a debit of the payable.
    if (amount > 0) != bool(is_bill) or amount == 0:
        raise Exception(
            f'{kind} {doc_id}: the split txn_split_guid states holds '
            f'{_account_money_str(amount, post_acct)}, which is not a '
            f'credit on {get_account_full_name(post_acct)} — a credit this '
            f'{kind.lower()} can spend is '
            f'{"a debit" if is_bill else "a credit"} of that account')

    stated_amount = (str(md.get('amount', '')) or '').strip()
    if stated_amount:
        # A number, as `_refuse_a_payment_figure_nothing_can_read` made it.
        claimed = Fraction(stated_amount)
        if claimed != abs(amount):
            raise Exception(
                f'{kind} {doc_id}: `amount: '
                f'{_account_money_str(claimed, post_acct)}` does not '
                f'match the credit split, which holds '
                f'{_account_money_str(abs(amount), post_acct)}. The '
                f'`amount:` says what the split holds, not what this '
                f'{kind.lower()} takes of it — a credit bigger than the '
                f'{kind.lower()} is divided, and what it took is what the '
                f'export writes back.')

    # Membership before dereference, like every other reader here — and this
    # one sits a line away from `_refuse_a_split_settling_another_record`,
    # which asks the same question of the same split under the rule.
    #
    # Both readings walk the account's lot list to answer about one split, and
    # the division that could change the answer comes after them, so the list
    # is read once for the pair.
    with _lot_membership_unchanged():
        existing_lot = target_split.GetLot()
        if (existing_lot is not None
                and _lot_is_still_on_its_account(target_split, existing_lot)
                and gc.gncInvoiceGetInvoiceFromLot(existing_lot)):
            raise Exception(
                f'{kind} {doc_id}: the split txn_split_guid states is already '
                f'in another invoice\'s or bill\'s lot — it settled that one '
                f'and is not the owner\'s to spend again')
        # The third spelling has to answer as the other two do, and this is
        # where it can be told wrong. A split an unpost orphaned looks like an
        # owner's credit from every angle — live lot, naming nothing, the owner
        # still on it — and `find-prepayments` and the exported
        # `open_prepayment:` block both offer it as spendable, which is how a
        # reader is led to write this block about it.
        #
        # Whether it really came out of credit is on the split, written when
        # the credit was spent, and it survives the unpost. Where it says so,
        # the file is right and the rebuild proceeds: that is how a
        # credit-settled invoice comes back from its own export. Where it
        # does not, a bank paid this and the file is asserting something the
        # book contradicts — and that holds whichever record's unpost
        # loosened it, which is the same predicate `_sits_in_an_owners_credit`
        # asks of the same split.
        if is_a_bank_paid_orphan(target_split):
            raise Exception(
                f'{kind} {doc_id}: the split txn_split_guid states is a '
                f'settlement a bank paid, left loose when the invoice or bill '
                f'it settled was unposted — no credit was spent on it. '
                f'Unposting leaves the money in a lot of the owner\'s, which '
                f'is what makes it look like a credit. Drop `from_credit:` '
                f'and state the transaction\'s guid in `txn_guid:` to attach it as '
                f'the bank payment it is, or re-post what it settled.')
        _refuse_another_owners_split(record, target_split, kind, doc_id)

    # A credit bigger than what the record still owes is divided rather than
    # attached whole. Attaching it takes the lot past zero — measured, a 50.00
    # credit on a 30.00 invoice leaves the lot at −20.00 with `IsPaid` false
    # and the customer's 20.00 gone from `find-prepayments`, which lists only
    # lots naming no invoice or bill. So it is divided here, from the figures the file
    # named — through `_settle_from_one_split`, the mechanic an overpaying bank
    # transfer goes through — rather than by asking the engine, which takes no
    # instruction about which credit to spend and carves differently from one
    # version to the next.
    #
    # What is still owed, not what the record was created for: cash blocks
    # are applied before credit ones, so a 100.00 invoice with 80.00 of cash
    # on it owes 20.00 by the time a credit block is read, and measuring
    # against the 100.00 let a 50.00 credit in whole.
    outstanding = _still_owed(record, lot, post_acct)
    if outstanding <= 0:
        raise Exception(
            f'{kind} {doc_id}: owes nothing for this credit to settle — the '
            f'payments already on it cover it in full. Attaching the credit '
            f'anyway would take its lot past zero, leaving the '
            f'{kind.lower()} neither settled nor open and the owner\'s money '
            f'inside its lot where nothing can spend it again.')
    if abs(amount) > outstanding:
        # A credit bigger than the record it settles is an overpayment by
        # another name, and takes the path an overpaying bank transfer has
        # always taken: the record is settled with what it owes, and the
        # rest becomes the owner's credit in a lot of its own. The only thing
        # this caller contributes is which split — it was named by guid, so
        # there is nothing for the mechanic to find.
        #
        # Whose money is left over has to be known before any is parked as
        # theirs. A split in no lot has no owner recorded, and where its
        # transaction pays more than one of them, none can be worked out from
        # it either — attaching the residue to this record's owner would
        # hand them a credit that may be somebody else's. Dividing whole is
        # the shape that needs it; taken whole, no new credit is invented.
        if target_split.GetLot() is None:
            raise Exception(
                f'{kind} {doc_id}: the credit txn_split_guid states is in no '
                f'lot, so nothing in the book says whose it is — and it is '
                f'bigger than this {kind.lower()}, so what is left of it would '
                f'be parked as a credit for an owner nobody can confirm. State '
                f'the credit\'s owner first, with `lot_owner:` on that split, '
                f'or apply a credit that fits the {kind.lower()} whole.')
        from infrastructure.gnucash.engine import load_gnc_engine
        _settle_from_one_split(
            load_gnc_engine(), book, record, existing_tx, target_split,
            post_acct, lot, outstanding, abs(amount), kind, doc_id,
            from_credit=True)
    else:
        _attach_split_to_lot(target_split, lot)
        _mark_spent_credit(target_split)

    # Last, so that the credit left behind by a division keeps the memo it
    # arrived with rather than the one written about settling this record.
    memo = md.get('memo')
    if memo is not None:
        target_split.SetMemo(memo)


def _the_tax_table_named(book, name: str, kind: str, ident: str):
    """The tax table a line names, or a refusal.

    Swallowed, a name the book does not hold left the entry with no table —
    and the comparison that decides whether a record is up to date reads the
    name the file states against the table the entry holds, so the two could
    never agree. A posted invoice was then unposted, its posting transaction
    destroyed, its payments orphaned, and the whole thing rebuilt, on every
    import, reported as `updated` with no error at all.

    A line naming a table is asking for it. The book either has it or the file
    is wrong, and saying so once is cheaper than a rebuild that never settles.
    """
    raw = gc.gncTaxTableLookupByName(book.instance, name)
    if not raw:
        raise Exception(
            f'{kind} {ident!r}: tax table {name!r} is not in this book. A line '
            f'naming a table must name one the book holds — declare it with a '
            f'`taxtable "{name}"` block, or take `tax_table:` off the line.')
    return TaxTable(instance=raw)


def _the_transaction_this_record_orphaned(bank_account, record_guid: str,
                                          pay_dir=None) -> str:
    """The guid of the settlement this record's own unpost loosened, or None.

    Walked from the bank account because that is the side a payment block
    names, while the mark is written on the split the unpost loosened — the
    receivable's — so the transaction is what joins them.

    Matched on `record_guid`, not on the mark's presence: one deposit can
    settle two invoices, and rebuilding the first marks that transaction
    while its other portion is still money the book independently had. Asked
    as a bare presence, the first one's mark hid the whole deposit from
    the second one's duplicate check and the second was paid again —
    measured, two extra bank transactions on a run that exited 0.

    An invoice settled twice out of one account has two such orphans, and the
    block has to be matched to its own. `pay_dir` is what says which: the figure it
    states, and the day it states it on.

    Not "whichever comes first". A retarget checks the block's figure against
    the split it would move, so a block handed the wrong movement is refused —
    `this block says 60.00 arrived, but the split it would move … holds
    40.00`, on a file that is correct. First-match happens to pair them right
    while the account's splits are in the order the record lists its
    payments, which is why this looked like it did not matter; measured by
    walking that list the other way, the correction was refused outright.

    Nothing where nothing matches. A bare retarget cannot arrive here — both
    callers ask only when the block `describes_itself`, which needs a date, an
    amount and an account — so a block reaching this and matching no orphan is
    one describing a movement neither orphan is. Handing it the first marked
    orphan anyway attached a 60.00 settlement to a block stating 55.00 and
    reported `updated`: the figure the file states, ignored in silence.
    Answering None sends it where it was going: a guid that resolves to
    nothing goes to the duplicate check and then to recording the payment the
    block describes, and a block stating no guid is recorded as a payment.

    `_attach_split_to_lot` clears the mark, so a second block finds the other
    one rather than the same one twice.

    The block's own figure and date are compared before the mark is read. Every
    guard here is a plain read with no side effect, so their order does not
    change which transaction is returned — but the mark is a KVP read, one per
    split of each candidate, where the other two are a subtraction and a date.
    This runs for every payment block whose `txn_guid:` resolves to nothing,
    which is every block of a printed invoice read anywhere but its own book, and
    for every block stating no guid, and it walks the whole bank account each
    time.
    """
    # `record_guid` is never empty: both callers pass the record's own, and a
    # record the book holds has one.
    wanted = _bank_side_figure_of(pay_dir.metadata, pay_dir) if pay_dir else None
    stated_date = ((pay_dir.metadata.get('date') or '').strip()
                   if pay_dir else '')
    for split in bank_account.GetSplitList():
        # A split is always in a transaction.
        transaction = split.GetParent()
        if transaction.GetGUID().to_string() in _PAYMENTS_THIS_RUN_MADE:
            continue
        if wanted is not None and abs(numeric_to_fraction(
                split.GetAmount())) != wanted:
            continue
        if stated_date and transaction.GetDate().strftime(
                '%Y-%m-%d') != stated_date:
            continue
        if not any(_orphaned_from(other) == record_guid
                   for other in transaction.GetSplitList()):
            continue
        return transaction.GetGUID().to_string()
    return None


def _the_record_a_transaction_settles(transaction):
    """The posted invoice or bill this transaction is applied to, or None.

    Read from the lot on the transaction's own receivable/payable split, which
    is where GnuCash records that a movement settled one.

    Asked of the *invoice* in the lot, not of the lot: a posted record's lot
    has no owner of its own — GnuCash attaches one when it is
    unposted (CLAUDE.md finding 10) — so `gncOwnerGetOwnerFromLot` answers
    nothing here, and every owner-reading path in this module skips such
    lots for that reason. Measured, asking the lot: `theirs=None` on the very
    split that settles the other invoice.
    """
    import gnucash.gnucash_core_c as _gc

    from infrastructure.gnucash.utils import wrap_invoice_or_bill

    for split in transaction.GetSplitList():
        account = split.GetAccount()
        if account is None or account.GetType() not in (ACCT_TYPE_RECEIVABLE,
                                                        ACCT_TYPE_PAYABLE):
            continue
        lot = split.GetLot()
        if lot is None:
            continue
        raw = _gc.gncInvoiceGetInvoiceFromLot(qof_instance(lot))
        if not raw:
            continue
        return wrap_invoice_or_bill(raw)
    return None


def _settles_another_owners_record(record, transaction) -> bool:
    """Whether this transaction settles an invoice or bill belonging to somebody else.

    Payments that agree on every field the guard compares are ordinary: two
    invoices for 100.00, paid into one account on one day, stating whatever
    memo the bank split had. That happens between two customers and it
    happens within one — a customer with two invoices out settles them as they
    come — and printed from the book they were made in, both blocks arrive
    anywhere else with guids that name nothing.

    Whose money it is decides it, and it decides it through the remedy. The
    refusal this feeds tells the reader to correct the guid to the transaction
    it found, and correcting it retargets that movement onto the record in
    hand. Between two of one owner's invoices that is a real operation and may
    well be what was meant: their receipt, their invoice, applied to the wrong
    one. Across owners it is not an operation at all — customer A's receipt
    cannot settle customer B's invoice — so a match there can only be a
    coincidence of date, figure and memo, and refusing on it would offer a
    remedy that does not exist.

    Nor "settles anything at all", which looks like the simpler question
    and is the wrong one: a mistyped guid naming a movement that already
    settled *this owner's* other invoice is the case the guard exists for,
    and skipping every settled record's money let that duplicate straight through
    again — measured, two extra transactions on the third-currency shape,
    which is one customer's second invoice naming the first one's movement.

    A job's invoice is the customer's the job is for. False on silence, as
    every owner check here is: a record whose owner is neither a customer nor
    a vendor says nothing, and money in nobody's lot is what the guard is for.
    """
    mine = _the_customer_or_vendor_of(record)
    if mine is None:
        return False
    other = _the_record_a_transaction_settles(transaction)
    if other is None:
        return False
    theirs = _the_customer_or_vendor_of(other)
    if theirs is None:
        return False
    return theirs != mine


def _a_transaction_matching_the_payment_block(book, pay_dir, bank_account,
                                              is_bill, record):
    """A transaction the book already holds that this payment block describes.

    Asked only where a `txn_guid:` named nothing, to tell a mistyped retarget
    from an invoice being rebuilt into a fresh book. The two state the same
    fields and the same unresolvable guid; the difference is whether the money
    is already here.

    Matched on what a payment block states about the movement it names — the
    date, the amount, and the account it went through — because those are the
    three the block itself states, and a retarget block states them precisely
    so a reader can check the guid against them. A rebuild into a fresh book
    matches nothing, so it passes through untouched.

    Returns a short description of the first match, for the refusal to quote,
    or None.
    """
    stated_date = (pay_dir.metadata.get('date') or '').strip()
    # The bank's own figure, because the bank's split is what is being
    # compared — `_bank_side_figure_of` is where the two spellings of it are
    # read, and the sibling comparison in `_single_payment_matches` reads it
    # through the same function so the two cannot answer differently again.
    wanted = _bank_side_figure_of(pay_dir.metadata, pay_dir)
    # Both are there. This is asked only of a block that describes itself — a
    # date, an amount and an account — and `_bank_side_figure_of` answers None
    # only where the block states no `amount:`.

    # The memo too, and it is what makes this about *this* payment. Two
    # customers each paying 100.00 into one account on one day is ordinary,
    # and a date and an amount cannot tell them apart — so rebuilding one
    # invoice into a book holding the other's deposit was refused outright,
    # with the message naming somebody else's money and offering to edit a
    # file this tool wrote. A payment block states a memo to say which
    # movement it is; blocks that state none still match on the other two,
    # which is the shape a bare retarget has.
    stated_memo = (pay_dir.metadata.get('memo') or '').strip()
    account_name = get_account_full_name(bank_account)
    for split in bank_account.GetSplitList():
        # A split is always in a transaction.
        transaction = split.GetParent()
        if transaction.GetGUID().to_string() in _PAYMENTS_THIS_RUN_MADE:
            continue
        if transaction.GetDate().strftime('%Y-%m-%d') != stated_date:
            continue
        moved = numeric_to_fraction(split.GetAmount())
        if abs(moved) != wanted:
            continue
        # And which way it moved. A bill's payment sends money out and an
        # invoice's brings it in, so an outgoing 400.00 and an incoming 400.00
        # on one day are not the same movement — matched on the absolute
        # figure alone, a printed bill read into a book holding a customer's
        # deposit of the same size was refused, with a receipt named as the
        # reason a payment could not be recorded.
        if (moved < 0) != is_bill:
            continue
        if stated_memo and (split.GetMemo() or '').strip() != stated_memo:
            continue
        # And not money that already settles another owner's invoice or bill.
        # Everything above can agree between two of them — two customers each
        # paying 100.00 into one account on one day, both printed elsewhere so
        # both guids match nothing, and printed blocks state whatever memo the
        # payment had. `_PAYMENTS_THIS_RUN_MADE` excuses only what this process
        # made, so read one file at a time the second invoice was refused for
        # the first one's payment: `invoice INV-OTHER: … describes one it
        # already has — 'Spelling Customer' for 100.00`, naming another
        # customer's receipt as the reason this invoice could not be paid.
        #
        # Another owner's settled invoice is not the movement this block is
        # about, whatever the two have in common. This owner's still is — that
        # is the mistyped guid the guard exists for.
        if _settles_another_owners_record(record, transaction):
            continue
        # With its guid, because the message tells the reader to correct the
        # one in their file to this transaction's — and without it they have
        # to go and run `find-transactions` to act on a hard refusal.
        #
        # And with the invoice or bill that movement is already applied to, when it is
        # applied to one. This owner's two invoices, each genuinely paid the
        # same figure on the same day with the same memo, reach here with
        # nothing left to tell them apart, and the refusal is right — the file
        # says nothing that distinguishes the two movements. What it owes the
        # reader is why: money already settling `invoice "INV-A"` is plainly
        # not this one's receipt, and the line that says so is the one
        # that sends them to `drop txn_guid:` rather than to the ledger.
        settled = _the_record_a_transaction_settles(transaction)
        applied = ''
        if settled is not None and settled.GetID():
            kind = ('bill' if settled.GetOwnerType() in _PAYABLE_OWNERS
                    else 'invoice')
            applied = f', already settling {kind} "{settled.GetID()}"'
        description = transaction.GetDescription() or '(no description)'
        return (f'{stated_date} {description!r} for '
                f'{_account_money_str(wanted, bank_account)} in '
                f'{account_name}{applied} (txn_guid: '
                f'{transaction.GetGUID().to_string()})')
    return None


def _apply_payment_directive(record, pay_dir, book, is_bill, fx_rates=None):
    """Apply one payment block, and answer for any cost basis it stops pricing.

    Q-040: a block that links an existing transaction replaces one of its
    splits, and where that split held the transaction's only base-currency
    figure, whatever foreign currency the transaction brought in stops being
    priced. Every spelling of the link does it — `txn_guid:` alone,
    `txn_split_guid:`, a `Transaction` block of several splits — and each
    reaches it down a path of its own, so the question is asked here, at the
    one door all of them return through, rather than at each.

    `_keep_or_discard_a_cost_basis` holds the decision and why the
    two sides differ.
    """
    linked = _transactions_a_payment_block_edits(
        book, _the_guids_a_payment_block_states(pay_dir))
    priced_before = _priced_bases_in(linked)
    converts = (bool(linked) and not _paid_from_credit(pay_dir.metadata)
                and _a_linked_payment_converts(record, book, pay_dir))
    lot_before = _lot_transaction_guids(record) if converts else None
    _apply_the_payment_directive(record, pay_dir, book, is_bill, fx_rates,
                                 residual_placed_later=converts)
    _keep_or_discard_a_cost_basis(book, priced_before, is_bill, record, linked)
    _what_the_link_made_the_records(book, record, linked)
    if converts:
        _book_payment_fx_difference(
            record, book, pay_dir,
            find_account(book.get_root_account(), _payment_xfer_account_name(pay_dir.metadata)),
            is_bill, lot_before, fx_rates)
    posting, spent = _the_credit_spent_draws_on_the_records_cost_basis(record)
    if _paid_from_credit(pay_dir.metadata):
        _book_what_spending_the_credit_realized(book, record, pay_dir, posting, spent)


def _a_linked_payment_converts(record, book, pay_dir) -> bool:
    """Whether a payment linked by `txn_guid:` converts the record's currency, stating no cost basis for it.

    A transaction the book already holds — off a bank feed, or paid by a
    director — that settles a USD invoice out of a Canadian dollar bank
    converts the invoice's dollars: the settling split consumes the invoice's
    cost basis, and the proceeds of the dollars differ from what they cost
    (Q-054). The payment GnuCash writes is answered by
    `_book_payment_fx_difference`, and a linked one joins the record's lot the
    same way and is answered the same way: the settlement drawn on the
    record's cost basis and restated at its cost, and the difference put on
    the block's `$residual$` line, or the block refused for want of one.
    Linked without that, the invoice's cost basis stood for dollars the book
    no longer held, and the balance sheet did not balance by the difference.

    Not where the settling split already states a cost basis: the file wrote
    the settlement at the record's cost and the difference in the transaction
    itself, as an export does.
    """
    record_currency = record.GetCurrency().get_mnemonic()
    bank_account = find_account(book.get_root_account(),
                                _payment_xfer_account_name(pay_dir.metadata))
    if (record_currency == base_currency() or bank_account is None
            or bank_account.GetCommodity().get_mnemonic() == record_currency
            or record.GetPostedLot() is None):
        return False
    posting = record.GetPostedTxn()
    posted = get_account_full_name(record.GetPostedAcc())
    # A book keeping no cost bases (Q-049) has no cost to restate the
    # settlement at, so the link leaves it as the bank's entry priced it.
    if not book_keeps_cost_bases(book) or not any(
            establishes_cost_basis(split) for split in posting.GetSplitList()
            if get_account_full_name(split.GetAccount()) == posted):
        return False
    named = pay_dir.metadata.get('txn_split_guid')
    settling = find_split_by_guid(book, _normalise_guid(str(named))) if named else None
    return settling is None or not cost_basis_guid_of(settling)


def _apply_the_payment_directive(record, pay_dir, book, is_bill, fx_rates=None,
                                 residual_placed_later=False):
    """Apply one PAYMENT directive to an already-posted invoice or bill.

    Used by both the normal rebuild path (after entries/posted have been
    re-applied) and the Q-015 add-payment fast path (the record is still
    posted and is mutated in-place).


    For invoices, `ApplyPayment(+amount)` closes the AR lot. For bills,
    AP has the opposite sign convention so we pass `-amount`; see Q-014
    notes in `CLAUDE.md` for the accounting reasoning.
    """
    if _paid_from_credit(pay_dir.metadata):
        _apply_credit_payment_directive(record, pay_dir, book, is_bill)
        return

    bank_acct_name = _payment_xfer_account_name(pay_dir.metadata)
    bank_account = find_account(book.get_root_account(), bank_acct_name)
    if bank_account is None:
        kind = 'bill' if is_bill else 'invoice'
        raise Exception(f'Payment account {bank_acct_name!r} not found when applying {kind} payment')
    _validate_payment_account_type(bank_account, is_bill, bank_acct_name)

    # Q-016: the field holding the bank-tx-split pointer was renamed
    # from `payment_split_guid:` to `txn_split_guid:` so the prefix
    # mirrors `txn_guid:`. Fail loudly on the legacy name rather than
    # silently fall through to the iterative-retarget path — that path
    # is fragile/wrong in multi-invoice and same-amount cases, and a
    # silent fallback would erode the round-trip identity guarantee.
    if pay_dir.metadata.get('payment_split_guid'):
        raise Exception(
            'payment_split_guid: is no longer accepted — rename to '
            'txn_split_guid: (the field points at a split on the bank '
            'tx named by txn_guid:, so the prefix matches)'
        )

    txn_guid = _the_characters_a_block_wrote(pay_dir.metadata, 'txn_guid')
    # Whether the block pointed at money at all, kept because `txn_guid` is
    # cleared below when it named nothing — and what `amount:` means further
    # down turns on the difference between a block that names a movement and
    # one that describes the payment to make.
    _named_a_transaction = bool(txn_guid)
    # What the file actually wrote, so a refusal names something the reader can
    # find. The directive guids are copied into `txn_guid` / `named_split`
    # below, and every message downstream went on saying `txn_guid:` and
    # `txn_split_guid:` — keys a reader who wrote `Transaction` /
    # `PaymentSplit` could grep their ledger for and find neither of.
    txn_key = '`txn_guid:`'
    split_key = '`txn_split_guid:`'
    # What the block states, read once into a local. The reattach below finds
    # the record's own settlement and the split the file states goes with the
    # guid it was written against, so both change — and they change for this
    # application, not for the directive, which is the file's record of what
    # was written.
    named_split = _the_characters_a_block_wrote(pay_dir.metadata,
                                                'txn_split_guid')
    # A `Transaction "…"` block under the payment names the settlement instead,
    # and its `PaymentSplit "…"` children name every split of it that settles
    # this record. It decides where both are present: someone correcting an
    # exported block adds the directive to it, and having to delete two keys
    # first earns nothing. The run says the keys went unread, because that is
    # not a thing the book afterwards can show — and it matters most when the
    # two name different transactions.
    block_txn, block_splits = the_settlement_a_block_states(pay_dir)
    if block_txn:
        # Normalised before comparing, as every other guid comparison here is:
        # one written with dashes or in capitals and the other without name the
        # same transaction, and told they differ a reader goes looking for a
        # disagreement that is not there.
        if txn_guid and _normalise_guid(txn_guid) != _normalise_guid(block_txn):
            _echo_note(
                f'note: {kind_of(record)} {record.GetID()!r}: `txn_guid:` '
                f'is {txn_guid} and the `Transaction` block is '
                f'{block_txn} — the block decides, and the key is not read.')
        elif txn_guid or named_split:
            _echo_note(
                f'note: {kind_of(record)} {record.GetID()!r}: `txn_guid:` and '
                f'`txn_split_guid:` are not read where a `Transaction` block '
                f'states the settlement — the block decides. Remove the two '
                f'keys, or the block.')
        txn_guid = block_txn
        _named_a_transaction = True
        txn_key = '`Transaction`'
        split_key = '`PaymentSplit`'
        named_split = block_splits[0] if len(block_splits) == 1 else ''
        refuse_several_splits_this_cannot_divide(
            book, block_txn, block_splits, record)
    # A guid names money the book may already hold, and a book that does not
    # hold it is being told about the payment for the first time — *if* the
    # block says everything needed to make it. A block that only points at a
    # transaction, naming no date or amount of its own, is a reference and
    # nothing else: a guid that resolves to nothing there is a stale or
    # mistyped reference, and it is refused as one. That is the case a printed invoice
    # lands in: `print-invoice` and `print-bill` state the transactions' guids so the
    # same book relinks them rather than paying twice, and the same file read
    # into a fresh book, reconstructing from that printed invoice, has nothing to
    # relink. Refused, the two purposes were exclusive: stating the money's guid
    # duplicated it on re-import into the same book, and leaving it out left
    # the printed invoice unreadable anywhere else.
    # The account through the one resolver the rest of the file uses:
    # `account:` is the canonical key and `bank_account:` the accepted alias,
    # so asking for one spelling made the answer depend on which word the
    # writer used — the alias minted a payment, the canonical key refused the
    # run, for the same block.
    # A transaction this file states and the run refused, whether as a new
    # transaction or as an edit. The money moved in that transaction as the
    # file writes it, so recording a payment from the block would enter it a
    # second way, and settling from what the book still holds would settle
    # from a version the file replaces (Q-051).
    refused = next((reason for guid, reason in _TRANSACTIONS_THE_RUN_REFUSED.items()
                    if txn_guid and guid == str(txn_guid).replace('-', '').lower()),
                   None)
    if refused is not None:
        # The transaction's own reason last, as it was written: it can end
        # in a list, and a sentence pasted after it ran into the list's last
        # line.
        raise Exception(
            f'{kind_of(record)} {record.GetID()}: {txn_key} {txn_guid} is a '
            f'transaction this file states, and it was not imported. No '
            f'payment is recorded from this block, because the money moved '
            f'in that transaction. Correct it, and import the file again. '
            f'Why it was not imported: {refused}')
    describes_itself = bool(
        pay_dir.metadata.get('date') and pay_dir.metadata.get('amount')
        and _payment_xfer_account_name(pay_dir.metadata))
    if (txn_guid and describes_itself
            and _find_transaction_by_guid(book, txn_guid) is None):
        # First: the settlement this record's own rebuild just loosened.
        #
        # A printed invoice states the guids of the book it was printed
        # from, so re-imported anywhere else they match nothing. The first such
        # import records the payment from the block, which is right — the money
        # was not here. Editing a field and importing again rebuilds the
        # invoice, and the rebuild unposts it, which leaves that payment on
        # the bank account with its splits loose. The guid still names the
        # other book, so the second run met its own orphan: refused as money
        # already here, and a printed invoice could be read into a book once
        # and never corrected.
        #
        # Recording from the block instead is worse, not better — measured, the
        # correction left two bank transactions for one movement, exit 0 — so
        # what is wanted is neither refusal nor a fresh payment but the
        # reattachment the rebuild is entitled to. The mark says which
        # settlement that is (CLAUDE.md finding 10); stating its transaction
        # hands the ordinary retarget path a resolvable guid, and
        # `_retarget_choices` takes the marked orphan as its surest tier.
        #
        # The block's `txn_split_guid:` goes with the old guid — it names a
        # split in the book that printed it — so the search is by mark rather
        # than by that name.
        mine = _the_transaction_this_record_orphaned(
            bank_account, _swig_invoice_guid_str(record), pay_dir)
        if mine is not None:
            # Which movement it reattached, not merely that it did. An invoice
            # settled twice out of one account has two loose settlements and
            # the block does not say which is its own, so a reader checking
            # what a correction did to their book has nothing else to read —
            # and neither had a test.
            logging.info(
                'txn_guid %r matches no transaction in this book; reattaching '
                'the settlement this rebuild loosened instead: %s',
                txn_guid, mine)
            _echo_note(f'note: txn_guid {txn_guid!r} matches no transaction in '
                       f'this book — reattaching the settlement this rebuild '
                       f'loosened, {mine}')
            # In locals, not back into the directive. `pay_dir.metadata` is
            # the file's record of what the writer wrote, and a run that
            # substitutes its own answer into it leaves nothing able to say
            # what the ledger said — the guid written here is one GnuCash
            # minted, not one the reader can find in their file.
            named_split = ''
            # And the splits a `Transaction` block named go with it. They name
            # splits of the book the invoice was printed from, and the settlement
            # being reattached here is this book's own. Left standing, a
            # printed invoice stating them could be read into a foreign book once
            # and never corrected: the second run rebuilds, unposts — which
            # destroys the posting — and only then refuses, `PaymentSplit …
            # is not a split of tx …`.
            block_splits = []
            txn_guid = mine
        # Otherwise, only when the money is not already here. A rebuild into a
        # fresh book and a mistyped retarget against the book that holds the
        # transaction are the same three fields and the same missing guid —
        # what tells them apart is whether the block describes something the
        # book already has. Recording it from the block regardless entered the
        # payment a second time for money that moved once, and said so in a
        # note on stderr while exiting 0.
        already = None if mine is not None else \
            _a_transaction_matching_the_payment_block(
                book, pay_dir, bank_account, is_bill, record)
        if already is not None:
            kind = 'bill' if is_bill else 'invoice'
            raise Exception(
                f'{kind} {record.GetID()}: txn_guid {txn_guid!r} matches no '
                f'transaction in this book, but this payment block describes '
                f'one it already has — {already} on {bank_acct_name!r}. '
                f'Recording it would enter the same money twice. Correct the '
                f'guid to that transaction, or drop `txn_guid:` if this '
                f'payment really is a second one.')
        elif mine is None:
            # Said, not silent: a stale reference and an invoice being rebuilt
            # into a book that never held its bank transaction reach here
            # alike, and only the reader can tell which they meant.
            logging.warning(
                'txn_guid %r matches no transaction in this book; recording the '
                'payment from the block instead', txn_guid)
            _echo_note(f'note: txn_guid {txn_guid!r} matches no transaction in '
                       f'this book — recording the payment from the block')
            txn_guid = ''
            named_split = ''
            # As above: the splits the block states belong to the transaction the
            # guid pointed at, and there is no such transaction here.
            block_splits = []
    elif not txn_guid and describes_itself:
        # A block stating no transaction states the payment to make, and after
        # an unpost that payment can already be on the bank. Changing a posted
        # invoice is refused with the route `unpost-invoices`, then import the
        # file again, and a file may state no guid. Measured on
        # 5.10: read as a payment to make, the block put a second 100.00 on the
        # bank for the 100.00 received once, and the run exited 0.
        #
        # The same search the guid that matches nothing gets: a split this
        # record's unpost marked, on the day and for the figure the block
        # states. A block describing any other movement matches nothing and is
        # recorded as before.
        #
        # The memo is read first, as the payment made below reads it, so a
        # block with no `memo:` is refused the same way whichever it becomes.
        stated_memo = pay_dir.metadata['memo']
        record_guid = _swig_invoice_guid_str(record)
        mine = _the_transaction_this_record_orphaned(bank_account, record_guid,
                                                     pay_dir)
        if mine is not None:
            _echo_note(f'note: {kind_of(record)} {record.GetID()!r}: the '
                       f'payment of {pay_dir.metadata["date"]} is the settlement '
                       f'its unpost left, {mine} — put back rather than paid '
                       f'again')
            # And it takes what the block states of it. The day and the figure
            # found it, and the memo and the number are what a person edits:
            # a paid invoice whose memo is corrected is rebuilt, and the
            # payment made by the rebuild had the new memo. Put back
            # unedited, the book kept the old one, and the next import read
            # the block as changed again.
            #
            # Written on the split the unpost marked, which is the one the
            # retarget below moves into the lot. Two splits marked for this
            # record are refused there as ambiguous, before anything is saved.
            put_back = _find_transaction_by_guid(book, mine)
            marked = next(split for split in put_back.GetSplitList()
                          if _orphaned_from(split) == record_guid)
            _write_the_payment_memo(
                put_back, marked, stated_memo,
                _its_counterpart(put_back, marked, pay_dir.metadata))
            # Absent is none, as it is for the payment made below: a block
            # stating no guid states the payment whole.
            number = pay_dir.metadata.get('num', '')
            if (put_back.GetNum() or '') != number:
                put_back.BeginEdit()
                put_back.SetNum(number)
                put_back.CommitEdit()
            txn_guid = mine
    if txn_guid:
        # Retarget: existing bank tx is retargeted into the AR/AP lot
        # without `ApplyPayment` (no new tx, preserves original tx GUID
        # and KVP). Counter-split retargeting closes the lot when the
        # AR/AP-side split sum hits zero.
        #
        # The transaction already exists and already has whatever splits it
        # was written with, so a split line here would be placed nowhere —
        # except the `$residual$` of a linked payment that converts the
        # record's currency, which `_book_payment_fx_difference` places once
        # the transaction is linked (`_a_linked_payment_converts`).
        if not residual_placed_later:
            _require_no_unplaced_payment_splits(
                pay_dir, 'bill' if is_bill else 'invoice',
                'it attaches an existing transaction with `txn_guid:`, which '
                'already has its own splits',
                remedy=('Put the split(s) in that transaction — it is an ordinary '
                        'transaction and takes any number — and drop them from the '
                        'payment block.'))
        existing_tx = _find_transaction_by_guid(book, txn_guid)
        if existing_tx is None:
            raise Exception(
                f'{txn_key} {txn_guid!r} not found in book')
        # Above every branch below, because it is true of all of them: a
        # transaction that records what a bill owes cannot also be what pays
        # it, whichever key pointed at it and whichever of its splits the file
        # went on to state.
        refuse_a_posting_transaction(
            record, existing_tx, 'Bill' if is_bill else 'Invoice',
            txn_key, txn_guid)
        # Only where no split is named: `txn_guid:` alone retargets whichever
        # counter split the transaction holds, so a check hanging off
        # `txn_split_guid:` would be one a file walks past by writing one line
        # less, and the transaction is then all there is to judge. Where a
        # split *is* named, that split's own owner is what matters and is
        # checked below — one deposit settles the invoices of several owners at
        # once, each block stating its own portion, and asking the transaction
        # there refuses the second invoice for the first one's owner.
        #
        # A split in no lot is answered for by its transaction where that
        # transaction holds a single receivable or payable split, and by
        # nothing where it holds several — none of them can be shown to be
        # the one, which is the shared-deposit shape above. Dividing such a
        # split is refused outright, for the same absence of a lot.
        #
        # Whose money it is is asked of the split that will move, whether the
        # file named it or the retarget found it — one question, one answer.
        # Asked of the whole transaction instead, a deposit whose other portion
        # had already been settled into its own record's lot named that
        # record's owner, and the second owner's invoice was refused for the
        # first one's money though the split it would move was its own. Which
        # way round the two were imported decided it.
        # Worked out once and passed down. Every question below asks the same
        # one — which split would move — and answering it walks the account's
        # whole lot list, one lot per invoice ever posted there. Nothing
        # between here and the move changes the transaction, so asking three
        # times made an import's cost the product of its invoices and the
        # book's history, which is the shape `_still_owed` exists to avoid.
        #
        # Inside the branch that uses it, and not above: a block stating its
        # split needs none of this, and every block a book's own export writes
        # states one. Worked out unconditionally, re-importing an export paid
        # for that walk on every payment block and threw the answer away.
        choices = []
        # Nor where a `Transaction` block states its splits: the ambiguity this
        # guard refuses is the importer having to choose, and a file naming two
        # splits has chosen. Left in, it refused the very shape the block was
        # added to express — "2 splits could each settle this, name one" at a
        # file that named both.
        if not named_split and not block_splits:
            # The search and the guard on what it picked ask the same account
            # the same question, and nothing between them moves a split.
            with _lot_membership_unchanged():
                choices = _retarget_choices(existing_tx, bank_acct_name,
                                            record.GetPostedLot(), record)
                _refuse_an_ambiguous_retarget(
                    bank_acct_name, txn_guid,
                    'Bill' if is_bill else 'Invoice', record.GetID(), choices)
                moving = choices[0] if choices else None
                if moving is not None:
                    _refuse_another_owners_split(
                        record, moving, 'Bill' if is_bill else 'Invoice',
                        record.GetID())
        post_acct = record.GetPostedAcc()
        # A payment is applied only to a posted record, and posting makes its
        # lot: `import_invoice` and `import_bill` refuse a `payment:` block on
        # one the file leaves unposted.
        lot = record.GetPostedLot()
        from infrastructure.gnucash.engine import load_gnc_engine
        lib = load_gnc_engine()
        kind_word = 'Bill' if is_bill else 'Invoice'

        # Q-016: if `txn_split_guid:` is declared, the directive
        # identifies the exact AR/AP-side split on the bank tx (named
        # by `txn_guid:` above) to attach to this invoice/bill's lot.
        # No retargeting math, no counter-split splitting — just
        # attach. This is the multi-invoice-1-bank-tx mechanism and
        # also the deterministic single-invoice path. Composes with
        # `prepayment:` for the overpayment-via-retarget case: the
        # specified split closes the invoice/bill, and the remaining
        # AR/AP-side splits stay in their prepay lot.
        # Several splits of one transaction settling one record: one payment,
        # and each split states its own figure, so all that is being said is
        # which of them are this record's. Claimed together, before the single
        # branch below, which has nothing to divide and would take only the
        # first.
        if len(block_splits) > 1:
            # Every split applied is judged before any of them is attached. Asked
            # split by split with the attach in the same pass, a refusal on the
            # third left the first two in this record's lot — a file that
            # changed nothing having half-settled the invoice, which is the
            # partial answer that reads as a whole one (CLAUDE.md finding 14).
            # Harmless only while an invoice's errors re-raise past the save,
            # which the comment above says is not a property to build on.
            claimed = []
            # Named splits that are not on the payable yet. Collected while
            # judging and moved after it, so a refusal from a later name
            # leaves the transaction as it was.
            to_move = []
            # One memo for the whole judging phase. Each split applied asks three
            # guards that walk the receivable's lot list — one lot per invoice
            # ever posted there — and nothing in the loop moves a split, the
            # attach coming after it. The single-split branch wraps exactly
            # these three for exactly this reason, and `_lot_membership_-`
            # `unchanged`'s own docstring records the guards beside a corrected
            # reader being left unwrapped as a mistake already made once.
            with _lot_membership_unchanged():
                for guid in block_splits:
                    wanted = _normalise_guid(guid)
                    claiming = next(
                        (split for split in existing_tx.GetSplitList()
                         if split_guid(split) == wanted), None)
                    if claiming is None:
                        raise Exception(
                            f'PaymentSplit {guid!r} is not a split of tx '
                            f'{txn_guid!r}')
                    # On this record's own receivable, or on an account a
                    # split may be moved off — the same question the branch
                    # below asks of the one split it names. Without either a
                    # `PaymentSplit` naming the *bank* split passed every
                    # other guard — no lot, no owner, settling nothing — and
                    # put the bank side in the record's lot.
                    #
                    # Naming several is how a reader writes the link out
                    # themselves: a bill whose payment separated the tax has a
                    # split for the cost and one for the tax, and naming both
                    # says which are this bill's rather than leaving the run to
                    # work it out from the accounts alone.
                    # Never the side `account:` names. That is where the money
                    # moved through, and it may be moved off in the sense the
                    # predicate means — a bank is on the list — so without
                    # naming it here a `PaymentSplit` on the bank was moved
                    # onto the receivable and put in the record's lot, which
                    # is the mistake this whole check was written for.
                    # A split always has an account (CLAUDE.md finding 12).
                    on = claiming.GetAccount()
                    movable = (get_account_full_name(on)
                               != get_account_full_name(post_acct)
                               and get_account_full_name(on) != bank_acct_name
                               and may_become_the_settlement(on, record))
                    if not movable and (get_account_full_name(on)
                                        != get_account_full_name(post_acct)):
                        raise Exception(
                            f'{kind_word} {record.GetID()}: PaymentSplit '
                            f'{guid!r} is on {get_account_full_name(on)!r}'
                            f', and this {kind_word.lower()} posts to '
                            f'{get_account_full_name(post_acct)!r}. Every '
                            f'split a payment applies has to be one that '
                            f'settles this {kind_word.lower()} — apply the '
                            f'{the_records_own_account(kind_word)} splits, '
                            f'not the bank side.')
                    # `record` so this exempts the record's own lot, as the
                    # settling-another-record refusal below it always has.
                    # Without it the stricter one spoke first and called this
                    # record's own settlement somebody else's — which is the
                    # state a second settling split added to an
                    # already-settling transaction arrives in, since that
                    # classifies as an addition and no unpost marks the split
                    # that is already there.
                    #
                    # A split that has still to be moved asks these three as
                    # well. Skipping them for it left this spelling looser
                    # than `txn_split_guid:`, which asks the lot guard for
                    # exactly the same case — and README says this one is the
                    # stricter of the two.
                    refuse_to_move_a_split_out_of_its_lot(
                        claiming, guid, txn_guid, record, '`PaymentSplit`')
                    _refuse_another_owners_split(
                        record, claiming, kind_word, record.GetID())
                    _refuse_a_split_settling_another_record(
                        record, claiming, kind_word, record.GetID(), guid)
                    if movable:
                        to_move.append(claiming)
                    claimed.append(claiming)
            # What they come to, against what is still owed. Every other
            # spelling of a payment weighs this and the grouped one did not:
            # two splits of 60.00 against a 100.00 invoice attached both and
            # left the lot at −20, the invoice reading paid and 20.00 of the
            # customer's money in no credit lot, at exit 0. This is the
            # spelling that claims several splits in one step, so what is over
            # is not a settlement at all: it is the owner's credit, and the
            # block says so by leaving it out of the `Transaction` and
            # declaring it with `prepayment:`, which is weighed against the
            # splits the block does not name.
            #
            # Only the splits actually joining the lot are counted. One
            # already in it is this record's settlement already and is part of
            # what `_still_owed` has taken off; counted again, adding a second
            # settling split to a transaction that already settles this record
            # would weigh the whole payment against the remainder of itself.
            # `amount:` is the sum of the splits the block applies — README says
            # so, and the reason is that one file has to mean one thing in two
            # books: where the transaction is held the splits applied settle by
            # their own figures, and where it is not the payment is entered
            # from the block. Nothing weighed it, because a grouped block is
            # matched by guid and `_single_payment_matches` — the only reader
            # of `amount:` — never runs for it. So `amount: 60` on a block
            # naming 60 and 40 settled the invoice by 100 here and entered 60
            # there, the same file meaning two things at exit 0 either way.
            # All of them, not only the ones joining the lot: the figure states
            # the payment, and a payment does not shrink because part of it is
            # already settled.
            _refuse_an_amount_that_is_not_the_applied_splits(
                record, pay_dir, post_acct, kind_word, claimed)
            # All of them together. A bill with a separate tax entry posts to
            # the expense account and the tax account, so a payment that
            # recorded the tax separately has a split on each. Judged one at a
            # time, applying the cost split would pass while the tax split
            # stayed on the tax account.
            require_every_duplicated_split_to_be_applied(
                record, to_move, kind_word, split_key)
            # Moved once every name has been judged, so a refusal on the
            # second leaves the first where it was. Each keeps its own figure:
            # the block stated it, and what it holds is what the reader said
            # settles this record — the cost split and the tax split add up to
            # what the bill owes without either being restated.
            #
            # Each figure is asked whether the payable can hold it, before any
            # of them moves. `relink_a_parked_split` asks the same question on
            # the other branch and for the same reason: asked after the move,
            # the answer arrives once the book already holds a figure this
            # tool cannot read back. A split can reach here from an account
            # kept to a finer unit than the payable, which is a book GnuCash
            # itself wrote.
            from use_cases.export_transactions import (
                refuse_a_figure_the_currency_cannot_hold,
            )
            bank_split = the_split_on(existing_tx, bank_acct_name)
            for claiming in to_move:
                refuse_a_figure_the_currency_cannot_hold(
                    numeric_to_fraction(claiming.GetAmount()), post_acct,
                    'the settlement')
            # The sign, which both other spellings ask through
            # `relink_a_parked_split`. A settlement cancels what the posting
            # put on the account, so it is the posting's sign reversed.
            # Without this a supplier's refund, recorded as two negative
            # expense splits, was applied to a bill: −60.00 and −40.00 joined
            # a lot already holding the posting's −100.00, the lot reached
            # −200.00, the bill read as owing 200.00, and every figure
            # balanced, at exit 0.
            #
            # Asked of every split the block claims, not only of the ones
            # about to move. A split already on the record's own payable is
            # claimed where it is, and asked only of the movers this arm had
            # no sign check at all: the same refund booked straight to the
            # payable as −60.00 and −40.00 reached the same −200.00 lot, by
            # the same exit 0.
            for claiming in claimed:
                refuse_a_settlement_read_off_the_wrong_split(
                    claiming.GetAmount(), claiming, post_acct,
                    bank_split or claiming, '`PaymentSplit`',
                    posted=_posting_amount_of(record, post_acct),
                    kind=kind_word)
            owed_now = _still_owed(record, lot, post_acct)
            joining = Fraction(0)
            for claiming in claimed:
                in_lot = claiming.GetLot()
                if (in_lot is not None
                        and _lot_is_still_on_its_account(claiming, in_lot)
                        and qof_pointer(in_lot) == qof_pointer(lot)):
                    continue
                joining += abs(numeric_to_fraction(claiming.GetAmount()))
            if joining > owed_now:
                _refuse_if_nothing_owed(owed_now, kind_word, record.GetID())
                raise Exception(
                    f'{kind_word} {record.GetID()}: the splits this payment '
                    f'applies come to '
                    f'{_account_money_str(joining, post_acct)} against '
                    f'{_account_money_str(owed_now, post_acct)} still owed. '
                    f'A payment applies the splits that settle the '
                    f'{kind_word.lower()} and claims every one of them, so '
                    f'applying more than it owes settles it out of money that '
                    f'is not a settlement. What is over is the owner\'s '
                    f'credit: leave it out of the `Transaction` block and '
                    f'declare it with `prepayment:` beside them, which is '
                    f'weighed against the splits the block does not apply.')
            # Every judgement is made before the first split moves, which is
            # what the comment above the sign check promises. The figures this
            # refusal reads are on the splits either way, so asking it first
            # costs nothing — and asking it after left the in-memory book with
            # some splits moved and some not.
            for claiming in to_move:
                existing_tx.BeginEdit()
                lib.xaccSplitSetAccount(int(claiming.instance),
                                        int(post_acct.instance))
                existing_tx.CommitEdit()
            # Read before the move, as the single-split branch does, and for
            # the same reason: attaching is what takes a split out of the
            # credit it was sitting in. Only a split holding both the orphan
            # mark and `applied_from_credit` reaches it — the lot guard turns
            # every other lotted split away, and it exempts orphans — so no
            # export produces this. The two branches answering the same
            # question differently is the thing worth avoiding.
            spent = [claiming for claiming in claimed
                     if _sits_in_an_owners_credit(claiming)]
            for claiming in claimed:
                _attach_split_to_lot(claiming, lot)
            for claiming in spent:
                _mark_spent_credit(claiming)
            # And what the payment left over, weighed against the splits this
            # block does *not* state. A grouped block can state `prepayment:`
            # for the same reason a single-split one can — a residue is the
            # payment's, not any one split's — and it is the only place a
            # printed invoice can say the residue exists, having no transaction
            # section to hang a `lot_owner:` on. Refused here, a printed invoice of a
            # two-split payment beside a 50.00 residue entered 100.00 for
            # money that moved 150.00 and never created the owner's 50.00.
            raw_prepay = pay_dir.metadata.get('prepayment')
            declared_prepay_str = (
                '' if raw_prepay is None else str(raw_prepay).strip())
            if declared_prepay_str:
                _park_the_declared_residue(
                    record, book, lib, existing_tx, post_acct, txn_guid,
                    declared_prepay_str,
                    {_normalise_guid(guid) for guid in block_splits}, fx_rates)
            return

        declared_split_guid = named_split
        if declared_split_guid:
            # Parses: `_refuse_a_payment_guid_nothing_can_parse` has read it.
            target_split_guid = _normalise_guid(declared_split_guid)
            target_split = None
            for raw_sp in existing_tx.GetSplitList():
                if raw_sp.GetGUID().to_string().replace('-', '').lower() == target_split_guid:
                    target_split = raw_sp
                    break
            if target_split is None:
                raise Exception(
                    f'{split_key} {declared_split_guid!r} not found on '
                    f'tx {txn_guid!r}'
                )
            target_acct = target_split.GetAccount()
            # Whether the split still has to be moved to the receivable.
            # Wherever the bookkeeper booked it while working out what it
            # settled, naming it is how a reader says what it turned out to be,
            # so it is moved and restated rather than refused. Only after that
            # is it compared to the posted account below, because by then it is
            # on it. It asks `may_become_the_settlement`, which is what
            # the refusal just above asks, so a split that may not move is
            # never one this reads as needing to — by construction, rather than
            # by that refusal happening to run first.
            # A split always has an account (CLAUDE.md finding 12).
            not_there_yet = may_become_the_settlement(
                target_acct, record)
            _refuse_a_split_that_is_not_placeable(
                target_split, post_acct, record, kind_word, split_key)
            require_every_duplicated_split_to_be_applied(
                record, [target_split], kind_word, split_key)
            # And the stated figure against the split, where the block named it
            # with a `Transaction` and the split states its own settlement.
            #
            # The exemption is for a split **foreign** to the receivable, whose
            # own figure stood in for it — `_refuse_a_payment_that_would_fall_`
            # `short` weighs that against the bank instead, further down.
            # Scoped to `not_there_yet`, a split in the record's own currency
            # took it too: `the_settlement_amount` returns that split's own
            # figure as authoritative, and nothing else caught an
            # overstatement — 100.00 against 100.00 owed passes both the
            # fall-short and the overpayment refusals — so `amount: 999`
            # imported at exit 0 and entered 999.00 in any book that had to
            # build the transaction from the block.
            states_its_own = commodity_of(target_acct) == commodity_of(post_acct)
            if block_splits and states_its_own:
                _refuse_an_amount_that_is_not_the_applied_splits(
                    record, pay_dir, post_acct, kind_word, [target_split])
            # Whoever the book says that money is with, it is not spendable on
            # anybody else's invoice or bill — the guids reach a split directly, and
            # a wrong pair otherwise settles this record out of another
            # owner's payment without a figure anywhere disagreeing.
            # All three read the same lot list to answer about the same split,
            # and nothing between them moves anything — so it is read once.
            #
            # Ahead of the relink below, not after it, so that a refused file
            # has changed nothing — which is what every other refusal on this
            # branch already promised and this one did not keep: asked after,
            # a refusal left the split on the receivable, both figures
            # restated and the transaction requoted. It also stops the owner
            # guard reading our own writing. `_recorded_owner_of` consults the
            # transaction only where it holds exactly one receivable or
            # payable split, and a transaction of a bank and a parked split
            # holds none until the relink puts one there — so the owner it
            # found after the move was an artefact of the move. Before it, the
            # book says nothing about whose money a parked split is, and
            # nothing is refused on that silence.
            with _lot_membership_unchanged():
                _refuse_another_owners_split(
                    record, target_split, 'Bill' if is_bill else 'Invoice',
                    record.GetID())
                _refuse_a_split_settling_another_record(
                    record, target_split, 'Bill' if is_bill else 'Invoice',
                    record.GetID(), declared_split_guid)
                _refuse_an_amount_the_split_does_not_hold(
                    pay_dir, target_split, record, 'Bill' if is_bill else 'Invoice',
                    record.GetID(), declared_split_guid)

                # Read before the move, which is what takes the split out of
                # the credit. The third spelling of one settlement: naming the
                # split outright says which, not where it comes from, so a
                # guid landing on an owner's parked credit spends that credit
                # exactly as the two shorter spellings do — and the ambiguity
                # refusal sends readers here by name, so this is the route a
                # transaction holding two credits is meant to be settled
                # through.
                spends_credit = _sits_in_an_owners_credit(target_split)

                # Inside the memo with the other three, being a fourth walk of
                # the same lot list about the same split. It sat just outside
                # the `with` and paid for its own walk; kept last so the order
                # a file meets these refusals in is unchanged.
                if not_there_yet:
                    refuse_to_move_a_split_out_of_its_lot(
                        target_split, declared_split_guid, txn_guid, record,
                        split_key)
            if not_there_yet:
                bank_split = the_split_on(existing_tx, bank_acct_name)
                refuse_when_the_amount_cannot_be_read(
                    existing_tx, target_split, bank_split, post_acct,
                    bank_acct_name, txn_guid, kind_word, split_key)
                # The same two questions about the amount that the
                # `txn_guid:`-alone branch
                # asks, because this branch now performs the same restatement:
                # the figure written onto the receivable is the bank's, not
                # the split's, so it is as much the tool's to justify here.
                # Asked nowhere, stating the split let a 120.00 receipt settle
                # a 100.00 invoice — lot at −20, invoice paid, no credit
                # anywhere — and let a block claiming 100.00 settle it with
                # the 60.00 the bank actually got. Both are what the sibling
                # branch refuses, and the overpayment refusal's own remedy
                # sends readers to this spelling.
                owed_now = _still_owed(record, lot, post_acct)
                # Never None here: `refuse_when_the_amount_cannot_be_read`,
                # just above, turns away both shapes `the_settlement_amount`
                # has no figure for.
                weighed = the_settlement_amount(
                    existing_tx, target_split, post_acct, bank_acct_name)
                # This spelling already states its split, so the remedy the
                # other one ends on — stating the guid of the split meant —
                # would be circular here, and would point at a key a
                # `PaymentSplit` writer's file does not contain.
                _refuse_a_payment_that_would_fall_short(
                    pay_dir.metadata, weighed, owed_now, post_acct,
                    kind_word, record.GetID(), txn_guid,
                    names_its_split=True, key=split_key,
                    # Where the parked split is foreign to the receivable,
                    # `the_settlement_amount` reads the figure off the bank
                    # split — so telling the reader the split stated
                    # "holds" it sent them to look at a CAD 166.80 for a
                    # quoted 120.00 USD.
                    amount_from_the_bank=(
                        commodity_of(target_split.GetAccount())
                        != commodity_of(post_acct)))
                # `carves=False`: this branch relinks the split stated and
                # attaches it, and divides nothing. A residue beside it has to
                # be its own split already — which after a relink there is
                # not, so the `prepayment:` check below would tell a reader
                # who declared one that the loose siblings sum to 0.00. The
                # sibling branch does carve, and keeps the default.
                refuse_an_overpayment_this_cannot_carve(
                    target_split, post_acct, weighed, owed_now, txn_guid,
                    kind_word, record.GetID(), carves=False, key=split_key)
                relink_a_parked_split(
                    lib, existing_tx, target_split, post_acct, bank_split,
                    split_key, posted=_posting_amount_of(record, post_acct),
                    kind=kind_word)
                target_acct = target_split.GetAccount()
            # Q-016 defensive check: that split's account must match
            # the invoice/bill's posted AR/AP account. A typo in
            # `txn_split_guid:` pointing at a split on a DIFFERENT
            # AR account would otherwise attach to the wrong lot silently.
            if get_account_full_name(target_acct) != get_account_full_name(post_acct):
                raise Exception(
                    f'{split_key} {declared_split_guid!r} on tx {txn_guid!r} '
                    f'lives on {get_account_full_name(target_acct)!r} but the '
                    f'invoice/bill\'s posted account is {get_account_full_name(post_acct)!r}'
                )
            _attach_split_to_lot(target_split, lot)
            if spends_credit:
                _mark_spent_credit(target_split)

            # If `prepayment:` is also declared, the user is composing
            # explicit-split routing with an overpayment residual. The
            # standalone tx import created the residual as a loose AR/AP
            # split (no lot membership); we need to park it in a fresh
            # prepay lot here. (In the multi-invoice case there is no
            # `prepayment:` — the sibling AR splits belong to OTHER
            # invoices' lots and their own directives will attach them.)
            raw_prepay = pay_dir.metadata.get('prepayment')
            declared_prepay_str = '' if raw_prepay is None else str(raw_prepay).strip()
            if declared_prepay_str:
                _park_the_declared_residue(
                    record, book, lib, existing_tx, post_acct, txn_guid,
                    declared_prepay_str, {target_split_guid}, fx_rates)
            return

        # Q-015: detect overpayment via retarget. The counter-split's
        # absolute amount = bank-side amount. If it exceeds what the record
        # still owes the user is asking us to overpay; that requires the
        # `prepayment:` field on the directive (we will not silently leave the
        # lot in an overpaid state).
        # The same tier worked out above, not asked again: nothing since has
        # touched the transaction, and the `txn_split_guid:` branch that could
        # have moved a split has already returned.
        counter_split = choices[0] if choices else None
        counter_amount_abs = the_settlement_amount(
            existing_tx, counter_split, post_acct, bank_acct_name)
        # What is still owed, counting what an earlier `txn_guid:` block on
        # this same record attached a moment ago. Compared with the whole
        # total instead, two retargeted cash blocks would each be measured
        # against all of it, and the second would read as an overpayment of
        # everything the first had already paid.
        invoice_remaining_abs = _still_owed(record, lot, post_acct)

        # Both of these before the overpayment arm below, which `return`s.
        # Installed after it they guarded only the branch that settles exactly,
        # and the same file overpaying walked past them into the carve: an
        # income split re-accounted onto the receivable and divided 100/20, or
        # the bank's own deposit moved there at +100 with +20 parked as a
        # "credit" that is a debit. Both balanced, both exited 0. Neither reads
        # anything the overpayment arithmetic works out, so asking them here
        # costs nothing and covers the whole branch.
        # Only where one was found. `choices` can be empty — every side of the
        # transaction spoken for, or none but the bank's — and that has its own
        # refusal further down, which says which of the two happened.
        if counter_split is not None:
            _refuse_a_split_that_is_not_placeable(
                counter_split, post_acct, record, kind_word, txn_key)
            require_every_duplicated_split_to_be_applied(
                record, [counter_split], kind_word, txn_key)
            refuse_a_settlement_read_off_the_wrong_split(
                counter_split.GetAmount(), counter_split, post_acct,
                the_split_on(existing_tx, bank_acct_name) or counter_split,
                txn_key, posted=_posting_amount_of(record, post_acct),
                kind=kind_word)

        # Asked before the split is moved, and of both figures at once: the
        # money this file describes may have been divided or spent since it was
        # written, leaving a smaller split of the same transaction to be found
        # in its place.
        if counter_amount_abs is not None:
            _refuse_a_payment_that_would_fall_short(
                pay_dir.metadata, counter_amount_abs, invoice_remaining_abs,
                post_acct, 'Bill' if is_bill else 'Invoice',
                record.GetID(), txn_guid)

        refuse_an_overpayment_this_cannot_carve(
            counter_split, post_acct, counter_amount_abs,
            invoice_remaining_abs, txn_guid, kind_word, record.GetID())

        # Exact figures, so "more than the record has left" is a plain
        # comparison rather than one with an epsilon.
        if counter_amount_abs is not None and \
                counter_amount_abs > invoice_remaining_abs:
            # Asked before any residual is worked out. A lot can already be
            # past zero — `txn_split_guid:` states a split outright and attaches
            # it without comparing it to what is owed — and a negative
            # outstanding turns the arithmetic below into nonsense: what the
            # payment can take reads as less than nothing, so the residual
            # comes out larger than the transaction, and the message quotes
            # both. Nothing owed and less than nothing owed are the same
            # answer to the same question.
            _refuse_if_nothing_owed(invoice_remaining_abs,
                                    'Bill' if is_bill else 'Invoice',
                                    record.GetID())
            # What is left over is what the payment does not take, and what it
            # takes is floored to the unit the account is kept to — the same
            # figure `_settle_from_one_split` will apply. Subtracting the
            # unfloored amount states a residual the book does not create: on a
            # receivable kept to the tenth, 50.00 against 30.05 owed declares
            # 19.95 and parks 20.00.
            # Asked before the residual is worked out, so a reader is told the
            # real obstacle rather than sent to declare a `prepayment:` that is
            # accepted here and refused at the point of applying it.
            expected_prepay = counter_amount_abs - _refuse_if_below_the_accounts_unit(
                invoice_remaining_abs, post_acct,
                'Bill' if is_bill else 'Invoice', record.GetID())
            raw_declared = pay_dir.metadata.get('prepayment')
            declared_str = '' if raw_declared is None else str(raw_declared).strip()
            kind = 'bill' if is_bill else 'invoice'
            if not declared_str:
                raise Exception(
                    f'tx {txn_guid!r} amount '
                    f'{_account_money_str(counter_amount_abs, post_acct)} '
                    f'exceeds {kind} remaining '
                    f'{_account_money_str(invoice_remaining_abs, post_acct)}; '
                    f'add `prepayment: '
                    f'{_account_money_str(expected_prepay, post_acct)}` to the payment '
                    f'block to accept the residual as a pre-payment credit, '
                    f'or link a bank tx whose other side matches the '
                    f'{kind}\'s outstanding amount exactly.'
                )
            # A number, as `_refuse_a_payment_figure_nothing_can_read` made it.
            declared = Fraction(declared_str)
            if declared != expected_prepay:
                raise Exception(
                    f'declared `prepayment: {declared_str}` does not match the '
                    f'computed residual '
                    f'{_account_money_str(expected_prepay, post_acct)} '
                    f'(tx counter-split '
                    f'{_account_money_str(counter_amount_abs, post_acct)} − '
                    f'{_account_money_str(_takeable_from(invoice_remaining_abs, post_acct), post_acct)} '
                    f'this payment can take of the {kind}\'s '
                    f'{_account_money_str(invoice_remaining_abs, post_acct)} '
                    f'outstanding).'
                )
            _settle_from_one_split(
                lib, book, record, existing_tx, counter_split, post_acct, lot,
                invoice_remaining_abs, counter_amount_abs,
                kind.capitalize(), record.GetID(),
                from_credit=_sits_in_an_owners_credit(counter_split),
                overpaid_at=_the_overpayments_cost(
                    record, existing_tx.GetDate().date(), fx_rates))
            return

        if counter_split is None:
            raise _why_nothing_can_move(
                existing_tx, bank_acct_name, txn_guid,
                'Bill' if is_bill else 'Invoice', record.GetID())

        # Exact or partial retarget: the whole split moves.
        #
        # A `prepayment:` stated on this branch is not checked, and that is not
        # an oversight. Nothing is being parked here — the split covers what is
        # owed and no more — so there is no figure of this import's making to
        # compare it against. The one file that states it and lands here is a
        # rebuilt overpaid invoice, whose residue was parked by the run that
        # first read it and is still where that run left it; the figure is
        # right, and it is the export that recomputes it. The overpaying branch
        # above checks strictly because there it says what this import is about
        # to create.
        #
        # Read before the move, which is what takes the split out of the credit.
        spends_credit = _sits_in_an_owners_credit(counter_split)
        # A split parked on an account of another currency states a
        # figure that is not the settlement, so moving it alone would book that
        # figure against the receivable — 139.00 CAD read as 139.00 USD. It is
        # restated from what the bank received instead, exactly as the branch
        # that states the split outright does. Same two refusals first, and both
        # come before anything moves.
        if commodity_of(counter_split.GetAccount()) != commodity_of(post_acct):
            bank_split = the_split_on(existing_tx, bank_acct_name)
            refuse_when_the_amount_cannot_be_read(
                existing_tx, counter_split, bank_split, post_acct,
                bank_acct_name, txn_guid, kind_word)
            # `txn_key`, because this branch is reached by a block that wrote
            # no `txn_split_guid:` — and on the grouped spelling, no key at
            # all. A refusal from inside naming one would send the reader
            # looking for a line their file has not got, which is what the
            # key locals exist to prevent.
            relink_a_parked_split(
                lib, existing_tx, counter_split, post_acct, bank_split,
                txn_key, posted=_posting_amount_of(record, post_acct),
                kind=kind_word)
            _attach_split_to_lot(counter_split, lot)
        else:
            # The sign was asked above, for the whole branch: this arm does not
            # reach the restatement that holds the guard, and neither does
            # the overpayment arm that returns before it.
            _retarget_counter_split_to_lot(lib, existing_tx, counter_split,
                                           post_acct, lot)
        if spends_credit:
            _mark_spent_credit(counter_split)
        return

    pay_date = datetime.strptime(pay_dir.metadata['date'], "%Y-%m-%d")
    amount_str = pay_dir.metadata['amount']
    memo = pay_dir.metadata['memo']
    num = pay_dir.metadata.get('num', '')
    # What `amount:` means depends on whether the block points at money.
    #
    # A block stating a transaction states this record's own *slice* of it —
    # it has to, because one deposit can settle several invoices and the bank
    # figure would over-report every one of them — and `prepayment:` states
    # what that movement left over. A block stating none states the payment to
    # make, and `prepayment:` declares what it will leave; twenty-odd fixtures
    # here are written that way and are unaffected.
    #
    # So rebuilding a block of the first kind, where the guid named nothing,
    # means making the whole movement: the slice plus the residue. Read as the
    # payment itself, a printed 250.00 deposit against a 100.00 invoice entered
    # 100.00 — the bank 150.00 below the deposit, the owner's credit never
    # created — and once the printed block stated its residue, the same file
    # was refused
    # outright for declaring a residue its own payment could not leave.
    if _named_a_transaction and str(
            pay_dir.metadata.get('prepayment', '')).strip():
        posted_account = record.GetPostedAcc()
        residue = stated_money(
            pay_dir.metadata['prepayment'], record.GetCurrency(),
            f'the prepayment on this {"bill" if is_bill else "invoice"}',
            scu=(posted_account.GetCommoditySCU()
                 if posted_account is not None else None))
        whole = numeric_to_fraction(stated_money(
            amount_str, record.GetCurrency(),
            f'the payment amount on this {"bill" if is_bill else "invoice"}',
            scu=(posted_account.GetCommoditySCU()
                 if posted_account is not None else None))
        ) + numeric_to_fraction(residue)
        amount_str = money_text(
            whole,
            (posted_account.GetCommoditySCU()
             if posted_account is not None else None)
            or record.GetCurrency().get_fraction())
    # Judged against the currency, like every other booked amount. This is the
    # figure that settles the record, stated in that record's own currency,
    # and it was the last place the rule was not applied: `18.191` on a split
    # line is refused, and the same figure on this line was taken, rounded by
    # GnuCash to 18.19 on the way into the splits, and reported `Errors: 0` —
    # so the invoice was settled by a figure the file never stated and the
    # next export wrote 18.19 back. Measured.
    #
    # Against the receivable's own unit as well as the currency's, because
    # that is the account the settling split lands on and is stored at. Left
    # to the currency alone, `amount: 18.19` on a receivable kept to whole
    # dollars produced amount 18 against value 18.19 on a same-currency split,
    # and the export wrote `amount: 18` back — the account arm of the check
    # exists for exactly that and never ran here.
    #
    # The figure paid is the money this reads, not a quantity: an amount is
    # held at its currency's unit, where a line's quantity or price is a ratio
    # read exactly. A bill passes it negated (CLAUDE.md finding 7).
    _posted = record.GetPostedAcc()
    paid = stated_money(
        amount_str, record.GetCurrency(),
        f'the payment amount on this {"bill" if is_bill else "invoice"}',
        scu=_posted.GetCommoditySCU() if _posted is not None else None)
    amount = paid.neg() if is_bill else paid
    exchange = _payment_exchange_rate(record, bank_account, pay_dir, is_bill)
    lot_before = _lot_transaction_guids(record)
    # Pass txn=None: GnuCash creates the payment transaction internally.
    # Passing a manually-allocated Transaction causes a segfault on
    # GnuCash 3.8 (ubuntu20) because the tx is not initialised before
    # ApplyPayment uses it.
    record.ApplyPayment(None, bank_account, amount, exchange, pay_date, memo, num)
    # Noted as this run's, so a later block in the same file does not meet it
    # and read it as money the book already had. Found through the lot, which
    # is where `ApplyPayment` just put it.
    settled = _settlement_transaction_in(record, lot_before)
    if settled is not None:
        _PAYMENTS_THIS_RUN_MADE.add(settled.GetGUID().to_string())
    _check_declared_prepayment(
        record, pay_dir, lot_before, 'bill' if is_bill else 'invoice')
    _book_payment_fx_difference(record, book, pay_dir, bank_account, is_bill,
                                lot_before, fx_rates)
    _record_overpaid_basis(record, lot_before, pay_date, fx_rates)


def _recorded_cost_of(record):
    """What this record's own posting priced its currency at, or None.

    The figure a credit left by overpaying it is worth: the payment itself
    states no base-currency amount when it is made in the record's own
    currency, so there is nothing in it to divide, and the posting is the only
    place the book says what that currency cost.

    None for a record in the book's own currency, which has no cost to record.
    """
    currency = record.GetCurrency()
    if currency is None or currency.get_mnemonic() == base_currency():
        return None
    # Posting makes the posting transaction and its split on the posted account
    # together, so that split is always there to read.
    posted_name = get_account_full_name(record.GetPostedAcc())
    return next(cost_of(split)
                for split in record.GetPostedTxn().GetSplitList()
                if get_account_full_name(split.GetAccount()) == posted_name)


def _check_declared_prepayment(record, pay_dir, lot_before, kind) -> None:
    """What the block says is left over has to be what is left over.

    `prepayment:` states the credit a payment beyond what is owed leaves
    behind. On the `txn_guid:` routes this tool carves the residue itself and
    compares the figure exactly; on this one GnuCash carves it, and nothing
    read the declaration at all — so `prepayment: 50` on a payment that left
    100.00 imported with `Errors: 0` and the next export wrote `prepayment:
    100.00` back. The identical misstatement written the other way is
    refused. One file, two answers, decided by which spelling was used.

    Read after `ApplyPayment` because that is what makes the splits, and
    before anything is drawn down, so a refusal costs nothing.
    """
    declared = pay_dir.metadata.get('prepayment')
    if declared is None or str(declared).strip() == '':
        # Silence is allowed here, and deliberately: on this route `amount:`
        # already says how much is paid and GnuCash carves the residue from
        # it, so an overpayment needs no second figure to be unambiguous.
        # Twenty-odd fixtures across the suite express an overpayment exactly
        # that way. The `txn_guid:` route demands the declaration because
        # there *this* tool divides an existing split and has to be told where
        # to cut — a different question with the same key.
        #
        # Answered before the lot is walked, which is the common case paying
        # for a figure it then discards.
        return

    # Asked right after `ApplyPayment` on a posted record, which always has
    # its account and its lot.
    posted_account = record.GetPostedAcc()
    lot = record.GetPostedLot()
    payment_txn = _settlement_transaction_in(record, lot_before)
    if payment_txn is None:
        return

    posted_name = get_account_full_name(posted_account)
    in_lot = {split_guid(Split(instance=raw)) for raw in lot.get_split_list()}
    left_over = sum(
        (abs(numeric_to_fraction(split.GetAmount()))
         for split in payment_txn.GetSplitList()
         if split.GetAccount() is not None
         and get_account_full_name(split.GetAccount()) == posted_name
         and split_guid(split) not in in_lot),
        Fraction(0))

    # Through `stated_money`, so the figure is judged against the currency
    # and the account it will sit on, like every other booked amount here.
    stated = numeric_to_fraction(stated_money(
        declared, record.GetCurrency(), f'the prepayment on this {kind}',
        scu=posted_account.GetCommoditySCU()))
    if stated != left_over:
        raise Exception(
            f'this {kind} payment declares `prepayment: {declared}` but '
            f'leaves {_account_money_str(left_over, posted_account)} over — '
            f'the payment settles what the {kind} owes and the rest becomes '
            f'the owner\'s credit, so the two have to agree. State the figure '
            f'the payment actually leaves, or change the amount it pays.')


def _record_overpaid_basis(record, lot_before, pay_date=None, fx_rates=None) -> None:
    """Open the two cost bases an overpayment makes: one owed and one held.

    A payment beyond the record puts two splits on the A/R or A/P account: the
    part that settles it, in the record's lot, and the credit left over, in a
    lot of its own. On an invoice paid 200.00 USD for 100.00 into a US dollar
    bank, the receivable goes from +100.00 to −100.00 and the bank from 0 to
    +200.00. The first 100.00 settles the invoice, whose own cost basis stands
    for the dollars it collected. The other 100.00 does not belong to the
    company yet: past zero on the receivable it is a liability cost basis,
    owed back to the customer, and on the bank it is an asset cost basis of
    the dollars that arrived with it.

    Both are new, made by the payment, so both are at the payment's own rate:
    the rate its transaction states where it states one in the book's own
    currency, and otherwise the rates file's rate for the payment's date.

    For the payment GnuCash writes itself, which is the caller here: the
    splits it made are found by walking the record's lot. A payment this tool
    divides has its residue in hand and writes to it directly — a retargeted
    split is in a lot for every purpose except `gnc_lot_get_split_list`, which
    does not see it until the book is written and read back.
    """
    # Asked right after `ApplyPayment` on a posted record, which always has its
    # lot.
    lot = record.GetPostedLot()
    basis_cost = _the_overpayments_cost(
        record, pay_date.date() if pay_date is not None else None, fx_rates)
    if basis_cost is None:
        return
    posted_account = record.GetPostedAcc()
    posted_name = get_account_full_name(posted_account)

    # Only the payment just made, and only its splits. Walking the whole
    # account reaches every other record's settlement split on it — none of
    # them in this record's lot — and stamps them with this record's cost:
    # two ordinary foreign invoices sharing one A/R account had the second
    # payment open a phantom cost basis on the first invoice's settling split, and
    # the book claimed 400.00 USD sellable while the bank held 300.00.
    payment_txn = None
    for raw in lot.get_split_list():
        # A split is always in a transaction.
        parent = Split(instance=raw).GetParent()
        if parent.GetGUID().to_string() not in lot_before:
            payment_txn = parent
            break
    if payment_txn is None:
        return

    settled = {split_guid(Split(instance=raw)) for raw in lot.get_split_list()}
    overpaid = Fraction(0)
    for split in payment_txn.GetSplitList():
        # A split always has an account (CLAUDE.md finding 12).
        if get_account_full_name(split.GetAccount()) != posted_name:
            continue
        if split_guid(split) in settled:
            continue                 # the part that settled the record
        record_borrowed_basis(split, basis_cost)
        overpaid += abs(numeric_to_fraction(split.GetAmount()))
    if not overpaid:
        return
    # What the bank's split brought in past zero, as the import records it for
    # a transaction a file states: a bill overpaid out of a US dollar bank
    # holding none takes it below zero, and that is what its cost basis is
    # opened for. Recorded here, the payment GnuCash writes and the same
    # payment stated in a file build the same book.
    mark_what_arrives_past_zero(payment_txn)
    _open_the_bank_split_an_overpayment_brought_in(payment_txn, record, basis_cost)


def _the_overpayments_cost(record, day, fx_rates) -> Optional[Fraction]:
    """What the currency an overpayment brought in cost: the payment's own rate.

    The rates file's rate for the payment's day, and the rate the record was
    recorded at where no rates file was given. None for a record in the book's
    own currency, which opens no cost basis at all.
    """
    currency = record.GetCurrency()
    if currency is None or currency.get_mnemonic() == base_currency():
        return None
    if fx_rates is not None and day is not None:
        return fx_rates.rate_fraction(currency.get_mnemonic(), day)
    return _recorded_cost_of(record)


def _open_the_bank_split_an_overpayment_brought_in(transaction, record, cost) -> None:
    """Open the cost basis of the dollars an overpayment moved on the bank's side.

    The bank's split, in the record's currency, bringing in what was paid past
    the record (`brought_in_by`). Into the bank, for an invoice, those are
    dollars held: an asset cost basis. Out of a bank holding none of them, for
    a bill, the bank owes them past the bill paid: a liability cost basis, the
    mirror. Money leaving a bank that held it is a disposal of dollars held,
    and opens nothing here; nor does a bank kept in another currency, whose
    split is no cost basis of the record's currency.
    """
    posted_name = get_account_full_name(record.GetPostedAcc())
    currency = record.GetCurrency().get_mnemonic()
    for split in transaction.GetSplitList():
        if (get_account_full_name(split.GetAccount()) == posted_name
                or split_commodity(split) != currency):
            continue
        amount = numeric_to_fraction(split.GetAmount())
        if amount > 0 or (amount < 0 and brought_in_by(split) < -amount):
            record_what_an_overpayment_brought_in(split, cost)
            return


def _still_owed(record, lot, post_account) -> Fraction:
    """What this invoice or bill still owes, counting every payment already on it.

    Its total less what has been paid. The total is the starting point rather
    than the lot's balance because a record whose posting transaction is
    attached rather than freshly posted has not joined that lot yet.

    What has been paid comes from the lot's own splits. That list includes
    every payment this import attached, because `_attach_split_to_lot` puts a
    split in a lot with `gnc_lot_add_split`, which lists it.

    Measured when a payment attached with `xaccSplitSetLot` was missing from
    that list (CLAUDE.md finding 9): a 100.00 invoice with an 80.00
    retargeted cash block and a 50.00 credit block read as owing its whole
    100.00 when the credit was applied, so the credit was attached whole
    instead of divided — the lot at −30.00 with `IsPaid` false, and the
    customer's 50.00 inside a lot they cannot spend from. Cash blocks are
    applied before credit ones precisely so the credit takes what is left, and
    how the cash arrived cannot be allowed to change that figure.
    """
    posting_guid = record.GetPostedTxn().GetGUID().to_string()
    # What the posting actually put on the account, which on one kept coarser
    # than the record's total is not that total.
    posted = _posting_amount_of(record, post_account)
    owed = abs(posted)

    # Signed, against the direction the posting went. A payment has the
    # opposite sign to the posting and reduces what is owed; anything with
    # the *same* sign — an adjustment posted against the record rather than
    # against a credit lot — adds to it. Summing absolute amounts reads that
    # second kind as a payment and reports it as owing less than it
    # does, so a later payment would be taken for an overpayment it is not.
    # No file in this tree produces one today, which is why the arithmetic is
    # written to be right rather than guarded by a test.
    toward_settlement = -1 if posted >= 0 else 1

    def _reduction(split):
        # A split is always in a transaction.
        if split.GetParent().GetGUID().to_string() == posting_guid:
            return Fraction(0)          # the posting itself is not a payment
        return toward_settlement * numeric_to_fraction(split.GetAmount())

    for split in _everything_the_lot_holds(lot):
        owed -= _reduction(split)
    return owed


def _posting_amount_of(record, post_account) -> Fraction:
    """What this record's posting put on its receivable or payable, signed.

    The figure every payment on the lot has to cancel. It is the record's own
    total wherever the account can hold that total, which posting now requires
    — but it is read from the split rather than assumed, because the split is
    what the lot contains and what a payment has to sum to zero against. The
    sign comes with it: an invoice debits the receivable and a bill credits the
    payable, and that is what tells the caller which way a payment counts.

    Asked only of a posted record, with the account it posted to. Posting
    makes the posting transaction, the lot and the split on that account
    together, so the split is always there to read.
    """
    posted_name = get_account_full_name(post_account)
    return next(numeric_to_fraction(split.GetAmount())
                for split in record.GetPostedTxn().GetSplitList()
                if get_account_full_name(split.GetAccount()) == posted_name)


def _lot_transaction_guids(record) -> set:
    """The transactions currently in this record's posted lot.

    `gnc_lot_get_split_list` hands back raw pointers, so each one is wrapped
    before use — a bare SwigPyObject has no Split methods.
    """
    # Asked only before a payment is applied, of a posted record, which always
    # has its lot; and a split is always in a transaction.
    return {Split(instance=raw).GetParent().GetGUID().to_string()
            for raw in record.GetPostedLot().get_split_list()}


def holdable_unit(commodity, scu: int) -> int:
    """The smallest unit a figure on this account has to be a whole number of.

    The coarser of the account's own unit and the currency's, because the
    figure has to survive both: judged against the account alone, a
    `commodity_scu: 1000` account accepted 18.191 CAD and the amount then sat
    at the account's unit while its value was rounded to the currency's — one
    split stating two figures for one sum. Judged against the currency alone,
    a book kept to whole dollars took 18.19.

    A security is held to the account's unit alone. It is counted in units, not
    converted, so its account is the only authority for how finely it divides —
    a fund declared `fraction: 100` and kept to thousandths holds 12.345 units,
    and taking the coarser of the two would call that unholdable.

    The currency's unit is what the book will still hold *after the save*, not
    what this run's file restated the commodity to. GnuCash writes an ISO
    currency by code and looks its fraction up again on the way back in, so a
    finer one declared in a file lasts only as long as the import — and read
    here it was a rule the file could widen its way past.

    One function because there were three copies of this and they disagreed.
    Two were corrected for the widened fraction and the third was not, so a
    file stating a whole-cent `amount:` and a `cost_basis_balance: "60.001"`
    behind `fraction: 1000` was accepted, and the reopened book held a balance
    it could not express: displayed rounded, unremarked by `--verify-costs`,
    and written back out into a file the importer then refuses.

    Never asked of an account with no commodity: a transaction with a split
    on one is refused before any figure on it is judged, a payment through one
    is refused before its figures are read, and `import-beancount` refuses an
    `open` line that states no currency.
    """
    if (commodity.get_namespace() or '').upper() != 'CURRENCY':
        return scu
    return min(scu, _PERSISTED_CURRENCY_FRACTION.get(
        commodity.get_mnemonic(), commodity.get_fraction()))


def stated_money(text, commodity, what: str, scu: int = None) -> GncNumeric:
    """A money amount the file states, refused when its currency cannot hold it.

    2.005 CAD is half a cent. Truncating it to 2.00 — which is what building
    the numeric as `int(Decimal(s) * fraction)` does — books a figure nobody
    wrote, and leaves `$residual$` absorbing the missing half cent into a
    second one. A figure the file states is honoured or refused, never
    adjusted; only a *computed* figure is rounded, by GnuCash, because there is
    no stated number to honour.

    A rate is not money and is not passed through here: it has no smallest unit
    and legitimately has more decimals than the currency does.

    `scu` is the account's own smallest unit where the caller knows it, which
    is not always the currency's: GnuCash stores a unit per account and this
    tool round-trips it as `commodity_scu:`. It is what the figure is finally
    *stored* at, and the figure is judged against whichever of the two is
    coarser, so it has to survive both.

    Both directions matter and each was got wrong on its own. Judged against
    the account alone, a `commodity_scu: 1000` account accepted 18.191 — the
    amount then sat at the account's unit while its value was rounded to the
    currency's, one split stating two figures for one sum. Judged against the
    currency alone, an account kept to whole dollars accepted 18.19 and
    `to_money` rounded it to 18, leaving the counterpart split at 18.19 and
    GnuCash parking the difference in Imbalance-CAD. Both were measured, and
    both reported `Errors: 0`.
    """
    # A point, never a comma. In most of the world a comma separates
    # thousands, and read as a point `value: "1,350"` booked 1.35 CAD with
    # the other 1348.65 in Imbalance-CAD and `Errors: 0`.
    raw = str(text).strip()
    try:
        value = Fraction(raw)
    except (ValueError, ZeroDivisionError) as exc:
        raise Exception(f'{what} must be a number, got {text!r}') from exc
    # No null-commodity fallback. The refusal below reads the commodity's
    # mnemonic and its fraction without asking, so one of the two was wrong —
    # and a fallback that only holds until the figure is refused is the worse
    # half: it turns the message this exists to print into an AttributeError.
    # An account has a commodity; nothing in this tree makes one that
    # does not.
    if scu is None:
        scu = commodity.get_fraction()
    # Judged against the *currency*, whatever unit the account is kept to.
    # GnuCash lets an account hold a finer figure than its commodity has;
    # this tool does not follow it there. `18.190` passes — it is `18.19`
    # with a trailing zero, and scales to 1819 hundredths exactly — while
    # `18.191` is refused.
    #
    # What the account's own unit bought was a book GnuCash could not keep
    # straight: the amount was stored at the account's finer unit and the
    # value at the currency's, so a split in the transaction's own currency
    # came out with an amount of 18.191 against a value of 18.190 and an
    # invented rate of 1819000/1819100 between CAD and CAD. Nothing caught
    # it — both splits were wrong by the same factor in opposite directions,
    # so the values still summed to zero, and the value sum is all anything
    # checks. Measured on GnuCash 5.10: `Errors: 0`, and saved.
    # Against whichever unit is *coarser*, because the figure has to survive
    # both. The currency, so a finer `commodity_scu:` cannot smuggle a tenth
    # of a cent past as money. And the account, because that is what the
    # amount is finally stored at: an account kept to whole dollars rounds
    # 18.19 to 18 on the way in, the counterpart split keeps 18.19, and
    # GnuCash parks the 0.19 in Imbalance-CAD — measured, with the summary
    # reporting `Errors: 0`. Judging only the currency lets that through.
    # Only money is judged against its commodity's unit. A security is not
    # money — fund units are quoted to three decimals and more — so a quantity
    # is held to the account's unit alone, the same line `string_to_gnc_
    # numeric` draws for the beancount path and that `establishes_cost_basis`
    # and `_check_stated_balances` draw for theirs. Judged as money, a FUND
    # declared `fraction: 100` on an account kept to thousandths refused
    # `12.345` units with a message calling them "not money this book can
    # record", which is true and beside the point.
    # The commodity is always there: `holdable_unit` below dereferences it
    # unconditionally, and so does the refusal further down. A guard here as
    # well said something the next line contradicts, which is the drift
    # `holdable_unit`'s own docstring was written to stop — and a
    # short-circuited `and` records no arc, so branch coverage would not have
    # caught it.
    is_currency = (commodity.get_namespace() or '').upper() == 'CURRENCY'
    holdable = holdable_unit(commodity, scu)
    if (value * holdable).denominator != 1:
        # Which unit it failed against, and only a currency can fail against
        # the currency's — a security is judged by the account alone, so
        # `12.3456` FUNDX on an account kept to thousandths must be told to
        # round to 0.001, not handed the currency's 0.01 and called "not
        # money this book can record". Both claims would be false for it:
        # three decimals are legal here, and fund units are not money.
        #
        # The currency's own unit through the same reader the rule used, so
        # the figure named here is the one the figure was judged against.
        currency_scu = holdable_unit(commodity, commodity.get_fraction())
        finer_than_currency = (is_currency
                               and (value * currency_scu).denominator != 1)
        raise Exception(
            f'{what} states {raw} {commodity.get_mnemonic()}, which is finer '
            f'than '
            + (f'that currency: its smallest unit is '
               f'{money_text(Fraction(1, currency_scu), currency_scu)}, and a '
               f'booked amount is a whole number of those. A trailing zero is '
               f'fine — 18.190 is 18.19 — but a figure that needs the extra '
               f'digit is not money this book can record.'
               if finer_than_currency else
               f'that account is kept to: its smallest unit is '
               f'{money_text(Fraction(1, scu), scu)}. Round the figure, or '
               f'set a smaller unit on the account — `commodity_scu:` in '
               f'plaintext, `gnucash-scu:` in beancount.'))
    return to_money(value, scu)


def _basis_relevant_accounts(existing_tx) -> set:
    """The accounts whose figures a cost basis in this transaction rests on.

    A cost basis rests on its own split — the amount that arrived, the value it
    arrived at, the rate between them — and on nothing else, *except* where
    the transaction is stated in a foreign currency. There the split's own
    value is in that currency too, so `cost_of` gets the CAD rate by adding up
    the CAD splits: their amounts over what those amounts are worth
    (`_base_per_unit_of`). Each of those is then a figure the cost basis rests on.

    A split that is neither is the other side of the transaction, and moving
    it cannot change what any cost basis here holds or what it cost. Comparing every
    split refused an ordinary correction. A USD deposit is entered with its
    other split on a CAD account — Due From Director, say, because nobody yet
    knows what the money was for — and later that split is moved to income,
    because it turns out to have been a sale. The USD split is untouched
    throughout: same account, same amount, same `value:`, same `share_price:`,
    so `cost_of` returns the same figure before and after and the cost basis cannot
    have moved. The edit was refused all the same, and the only way through
    the refusal offered was to delete the transaction and enter it again.
    """
    accounts = set()
    # True where the transaction is stated in a foreign currency, which is
    # when the CAD splits are what the rate is worked out from.
    the_rate_comes_from_the_cad_splits = (
        transaction_currency(existing_tx) != base_currency())
    for split in existing_tx.GetSplitList():
        account = split.GetAccount()
        name = get_account_full_name(account) if account is not None else ''
        it_is_a_basis_or_draws_on_one = (establishes_cost_basis(split)
                                         or cost_basis_guid_of(split))
        it_supplies_the_rate = (the_rate_comes_from_the_cad_splits
                                and split_commodity(split) == base_currency())
        if it_is_a_basis_or_draws_on_one or it_supplies_the_rate:
            accounts.add(name)
    return accounts


def _is_a_base_currency_account(root, name: str) -> bool:
    """Whether this account is kept in the book's own currency.

    An account the file declares in the same run is already made by the time a
    transaction is read, so a split on a brand-new CAD account answers True
    here — which is the case this exists for.
    """
    # Always a name, the parser refusing a split line with no account, and
    # always an account: `update_transaction` refuses one the book has not got
    # before `_require_no_cost_basis_edit` reads the block.
    account = find_account(root, name)
    commodity = account.GetCommodity()
    return (commodity is not None
            and commodity.get_mnemonic() == base_currency())


def _is_a_foreign_currency_account(root, name: str) -> bool:
    """Whether this account is kept in a currency other than the book's own.

    Asked of a split the file states on an account the transaction has never
    used — one it is *adding*. Such a split brings currency in or takes it
    out, so it belongs in the comparison even though the account is on neither
    side of the booked figures. Left out, an update could append
    `Assets:Bank:EUR 60.00 EUR` to a CAD-stated purchase holding a USD cost basis:
    the accounts to compare came from the transaction the book holds, the new
    split was on none of them, the two sides matched, and the edit went
    through. No cost basis opened for those euros — currency in the book reading
    `none recorded`, which nothing can sell and `--verify-costs` leaves out of
    both sides of its totals.

    Only an added one. Asked of every foreign split, this took in the ones the
    transaction already had — a settlement beside the credit, say — and their
    figures cannot always be resolved from a block that is not restating them,
    so an edit that only clears a KVP was refused as though it had moved a
    figure. Measured on GnuCash 5.16, where such a block cleared two keys and
    was refused; the other nine builds resolved the same rows and let it
    through, which is the kind of split that is not the same book on every
    build (CLAUDE.md finding 17).

    Securities are not this: a share is counted and priced rather than
    converted, and no cost basis is opened for one.
    """
    # Always a name, the parser refusing a split line with no account, and
    # always an account: `update_transaction` refuses one the book has not got
    # before `_require_no_cost_basis_edit` reads the block.
    account = find_account(root, name)
    commodity = account.GetCommodity()
    return (commodity is not None
            and (commodity.get_namespace() or '').upper() == 'CURRENCY'
            and commodity.get_mnemonic() != base_currency())


def _basis_figures_in_book(existing_tx, relevant):
    """What a cost basis depends on, as the book holds it: which account each
    split is on, the amount it moves, the value it moves, and the cost basis it
    picks. Memos, descriptions, actions and dates are absent because none of
    them can change what a cost basis holds or what it cost, and so are the splits
    `relevant` leaves out, for the reason stated there."""
    rows = []
    for split in existing_tx.GetSplitList():
        account = split.GetAccount()
        name = get_account_full_name(account) if account is not None else ''
        if name not in relevant:
            continue
        rows.append((
            name,
            numeric_to_fraction(split.GetAmount()),
            numeric_to_fraction(split.GetValue()),
            numeric_to_fraction(split.GetSharePrice()),
            # `$pending$` as itself: a pending split and one stating no cost
            # basis are different disposals, and an edit clearing `$pending$`
            # is read as the new transaction it makes.
            PENDING if is_pending(split)
            else (cost_basis_guid_of(split) or '').replace('-', '').lower(),
        ))
    return sorted(rows, key=lambda row: (row[0], row[1], row[2], row[3], row[4]))


def _basis_figures_in_directive(directive, booked, relevant, book, priced_by_cad,
                                already_used=frozenset()):
    """The same figures as the incoming version states them.

    A split that states no `value:` is worth its amount, which is what the
    format means by leaving it out, or its amount times a `share_price:` it
    states instead: the edit writes it so either way.

    Three kinds of split are compared. The accounts the booked side uses. Any
    split this file points at a cost basis with, whichever account it is on: a
    disposal written onto an account no cost basis rested on is still a disposal,
    and leaving it out would compare two sets that agree while a new pick had
    appeared between them. And, where the cost is worked out from the CAD
    splits, **every** CAD split the file states, including one on an account
    this transaction has never used.

    That last is what a first version of this missed. The accounts to compare
    were read from the transaction the book holds, so a split the file *adds*
    was on an account outside that set and was dropped — the two sides then
    matched and the edit went through. Measured on
    `fx_two_base_splits_at_different_rates.txt`: leaving all four splits
    untouched and adding `Expenses:Other 20.00 CAD` against `Income:Misc
    -20.00 CAD` re-priced the cost basis from 25/18 to 19/14, silently. Removing a
    split was always caught, because a removed split is on the booked side.
    """
    booked_rates = {(row[0], row[1]): row[3] for row in booked}
    root = book.get_root_account()
    rows = []
    # Every child is a split: the parser refuses any other line under a
    # transaction.
    for child in directive.children:
        account = str(child.props.get('account', ''))
        if (account not in relevant
                and not _the_pick_a_block_states(child)
                and not (priced_by_cad
                         and _is_a_base_currency_account(root, account))
                and not (account not in already_used
                         and _is_a_foreign_currency_account(root, account))):
            continue
        raw_amount = str(child.props.get('amount', ''))
        if raw_amount == RESIDUAL_AMOUNT:
            # Unresolvable here, and it would change the amount by definition.
            return None
        try:
            # A point, never a comma, as `stated_money` reads a figure.
            amount = Fraction(raw_amount)
        except (ValueError, ZeroDivisionError):
            return None
        stated_value = child.metadata.get('value')
        if stated_value is None:
            # Every split has a value; the format leaves `value:` out where
            # it is the amount, and the edit writes it so.
            value = amount
        else:
            try:
                value = Fraction(str(stated_value))
            except (ValueError, ZeroDivisionError):
                return None
        # The rate counts as much as the value. Where the block states no
        # value the update path applies a stated `share_price:` and GnuCash
        # recomputes value = amount × price, so editing `share_price:` alone
        # moves the figure `cost_of` derives a basis from — 1.35 re-priced to
        # 2.00 CAD/USD while the guard saw nothing move. Where it states both
        # amounts, those set the price and a `share_price:` beside them is
        # not applied, so the rate is theirs: value over amount, as
        # `GetSharePrice` answers for the book's side. A split of no amount has
        # no such price, and is read as before.
        stated_rate = child.metadata.get('share_price')
        if (stated_value is not None or stated_rate is None) and amount:
            rate = value / amount
        elif stated_rate is None:
            rate = booked_rates.get((account, amount))
            if rate is None:
                return None
        else:
            try:
                rate = Fraction(str(stated_rate))
            except (ValueError, ZeroDivisionError):
                return None
            # With no `value:` beside it, the price is what the edit values
            # the split at: `SetSharePrice` revalues it at amount × price.
            value = value if stated_value is not None else amount * rate
        # Read as the book's side is: `$pending$` as itself.
        picked = str(_the_pick_a_block_states(child) or '')
        rows.append((account, amount, value, rate,
                     PENDING if picked == PENDING else picked.replace('-', '').lower()))
    return sorted(rows, key=lambda row: (row[0], row[1], row[2], row[3], row[4]))


def _stated_txn_type(directive) -> str:
    """The `txn_type:` this directive states, checked. `''` when it states none.

    Read before anything is written, like a stated cost: knowing whether a
    character is one GnuCash uses takes only the character, so there is no
    reason for the answer to arrive after a transaction has been rewritten and
    its splits attached to lots. An unset field arrives as `N` or, from an
    export older than this, as a NUL byte; neither states anything.
    """
    stated = str(directive.metadata.get('txn_type', '')).strip()
    if not stated or stated in ('N', '\x00'):
        return ''
    # GnuCash knows three: an invoice/bill posting, a payment, a link. A
    # character it does not know would land in engine state and export back
    # out, so a typo would become permanent rather than staying inert.
    if stated not in ('I', 'P', 'L'):
        raise Exception(
            f'txn_type: {stated!r} is not one of I (posting), P (payment) or '
            f'L (link)')
    return stated


def _restore_txn_type(transaction, directive) -> None:
    """Put a stated `txn_type:` back on the transaction itself.

    A payment exports as `txn_type: P`; restored as a KVP alone it left the
    engine field unset, so a re-imported payment was no longer a payment to
    anything that asks GnuCash — `find-orphan-payments` among them — and the
    next export wrote the unset field back out as a NUL byte. Both the create
    and the update path go through here, or the two disagree about what a
    re-imported payment is.
    """
    stated = _stated_txn_type(directive)
    if not stated:
        return
    # Through SWIG, the way this module already sets a payment's type
    # elsewhere — no ctypes, and no argtypes to declare on a shared handle.
    gc.xaccTransSetTxnType(transaction.instance, stated)


def _stated_amount(child) -> Fraction:
    """The amount a split line states, or 0 for `$residual$` and anything else not a figure."""
    raw = str(child.props.get('amount', ''))
    return Fraction(raw) if re.fullmatch(r'-?\d+(?:\.\d+)?', raw) else Fraction(0)


def _what_the_line_takes(child, splits) -> Fraction:
    """A split line's amount, and for `$residual$` what the other lines leave over.

    `$residual$` is in the transaction's own currency, so what it takes is the
    other lines' values added up, the other way. Read as nothing, a sale whose
    Canadian dollars were written as the residual was refused as an expense.
    """
    if str(child.props.get('amount', '')) != RESIDUAL_AMOUNT:
        return _stated_amount(child)
    return -sum((_split_value_fraction(other) for other in splits
                 if other is not child
                 and str(other.props.get('amount', '')) != RESIDUAL_AMOUNT), Fraction(0))


def _what_an_edited_split_spends(root, child, existing_tx, when):
    """`(commodity, side, account, amount, spent)` where this block's split spends a holding.

    A holding being foreign currency or a security, on a side of the book, left
    by the split. A security's side is its account's type: a negative amount on
    an asset. A currency's is read from its account's balance on the
    transaction's date, without the transaction's own splits on it, as the
    import reads a new transaction's (Q-047): 1,000.00 USD into an account at
    −500.00 pays off 500.00 owed, and 200.00 charged to a card holding a
    credit of 200.00 spends 200.00 held. Read by type alone, an edit could do
    either stating no guid and go through. None for anything else — a split in
    the book's own currency, one on an income or expense account, one bringing
    units in, a `$residual$` split, and one stating a `cost_basis_split_guid:`,
    which `_require_no_cost_basis_edit` answers.
    """
    name = str(child.props['account'])
    account = find_account(root, name)
    commodity = account.GetCommodity().get_mnemonic()
    side = account_side(account)
    amount = _stated_amount(child)
    if (commodity == base_currency() or side is None or amount == 0
            or _the_pick_a_block_states(child)):
        return None
    if not is_a_currency(account.GetCommodity()):
        spends = (amount < 0) == (side == 'asset')
        return (commodity, side, name, amount, abs(amount)) if spends else None
    day_after = datetime.combine(when + timedelta(days=1), datetime.min.time())
    before = numeric_to_fraction(account.GetBalanceAsOfDate(day_after)) - sum(
        (numeric_to_fraction(split.GetAmount()) for split in existing_tx.GetSplitList()
         if get_account_full_name(split.GetAccount()) == name
         and existing_tx.GetDate().date() <= when),
        Fraction(0))
    after = before + amount
    held = max(after, Fraction(0)) - max(before, Fraction(0))
    owed = max(-after, Fraction(0)) - max(-before, Fraction(0))
    if held < 0:
        return (commodity, 'asset', name, amount, -held)
    if owed < 0:
        return (commodity, 'liability', name, amount, -owed)
    return None


def _refuse_an_edit_that_adds_a_disposal(existing_tx, directive, book) -> None:
    """Refuse an edit that makes a transaction spend a holding a cost basis stands for.

    A new transaction doing that is refused unless it states the cost basis it
    came out of, and a transfer, a share sale and a purchase written wholly in
    a foreign currency meet checks of their own. An edit runs none of them —
    they are asked of a transaction as it is created — so a Canadian dollar
    bank fee edited into 100.00 US dollars spent, stating no guid, was accepted,
    and the cost basis went on holding every dollar. The route that runs every
    check is to delete the transaction and import it afresh, which is where
    this sends the reader, as `_require_no_cost_basis_edit` does.

    A split the transaction already has, with the same figure, is not added by
    the edit, so correcting the memo of an old spend goes through; and a side
    the book keeps no cost basis for has nothing to answer, as on a new
    transaction.
    """
    root = book.get_root_account()
    already = {(get_account_full_name(split.GetAccount()),
                numeric_to_fraction(split.GetAmount()))
               for split in existing_tx.GetSplitList()}
    when = datetime.strptime(str(directive.props['date']), '%Y-%m-%d').date()
    splits = [child for child in directive.children if child.type == DirectiveType.SPLIT]
    read = [(child, _what_an_edited_split_spends(root, child, existing_tx, when))
            for child in splits]
    for child, found in read:
        if found is None:
            continue
        commodity, side, name, amount, spent = found
        if (name, amount) in already or not a_cost_basis_is_kept_for(book, commodity, side):
            continue
        # The file's splits, read as a new transaction's are, so the refusal
        # says what kind of transaction the edit makes.
        kind = what_a_disposal_is(
            commodity, side, _account_money_str(spent, find_account(root, name)),
            [a_part(find_account(root, name), amount, spent if side == 'liability'
                    else Fraction(0))],
            [a_part(find_account(root, str(other.props['account'])),
                    _what_the_line_takes(other, splits),
                    other_found[4] if other_found and other_found[1] == 'liability'
                    else Fraction(0))
             for other, other_found in read if other is not child])
        raise Exception(
            f'{why_it_consumes_a_cost_basis(kind, "this edit makes the transaction")} '
            f'An edit runs none of the checks a disposal meets. Delete the '
            f'transaction and import it afresh, with `{COST_BASIS_SPLIT_KEY}:` '
            f'on the split that disposes of it.')


def _require_no_cost_basis_edit(existing_tx, directive):
    """Whether an in-place edit moves a figure a cost basis is read from.

    None where no figure it compares has moved, or where `--atomic` defers the question, and
    the rows compared — the book's and the file's — where something has.
    Something moving does not mean a cost basis has: `update_transaction` then
    compares the cost bases themselves, before the edit and once it is applied,
    and refuses only where they differ (Q-048).

    Only the figures matter. A memo, a description, an action, a date, a
    doc_link — none of them can change what a cost basis holds or what it cost, so
    editing those on a transaction that touches a cost basis is ordinary and goes
    through. Changing an amount, a value, an account or the cost basis a split
    picks can change it, and cannot be checked from here: the rules that
    govern a sale run over a transaction's splits once they are book state,
    and an in-place edit has already overwritten what the old amounts drew
    before anything can re-check them. Left alone, that accepted a sale of
    400.00 USD against a cost basis holding 60.00, reported `Updated: 1`, and left
    the cost basis still reading 60.00.

    Deleting the transaction and importing it afresh is the route that works,
    and reaches the same end state: deleting a sale puts back on the cost basis
    exactly what that sale drew, and the new import runs every check.

    **`--atomic` defers most of this and not all of it.** An atomic run does
    not check blocks as they land: it applies the whole file and reads the
    book it left, before saving anything, which is what repairing a cost basis
    needs — the state a repair reaches cannot be arrived at in any order
    without one of these checks refusing on the way. Re-point a disposal and
    its value no longer matches the cost basis it now draws on; take the cost
    basis off first and the disposal draws on a split that is no cost basis.

    What the finished book cannot answer is how much a disposal took. A cost basis
    balance falls only where `apply_cost_basis_picks` draws it down, and that
    runs on the create path alone, so an edited disposal is never measured
    against what its cost basis holds — and the balance afterwards reads the same
    whether the edit landed or not. So a block restating what a disposal takes
    is refused under the flag as it is without it, while re-pointing one at
    another cost basis, which moves no figure, goes through.
    """
    involved = any(establishes_cost_basis(split) or cost_basis_guid_of(split)
                   or is_pending(split)
                   for split in existing_tx.GetSplitList())
    picks_a_basis = any(
        child.type == DirectiveType.SPLIT and _the_pick_a_block_states(child)
        for child in directive.children)
    if not involved and not picks_a_basis:
        return

    relevant = _basis_relevant_accounts(existing_tx)
    booked = _basis_figures_in_book(existing_tx, relevant)
    # Whether the cost is worked out from the CAD splits — true where the
    # transaction is stated in a foreign currency, before the edit or after
    # it. Either way round, because a file may restate the currency itself,
    # and then the CAD splits start or stop mattering.
    stated_currency = str(directive.metadata.get('currency.mnemonic', '') or '')
    priced_by_cad = (transaction_currency(existing_tx) != base_currency()
                     or (stated_currency and stated_currency != base_currency()))
    # Off an account, the way every other reader here gets it: a Transaction
    # has no `GetBook`. A split always has an account (CLAUDE.md finding 12),
    # and a transaction the book holds always has a split: measured on 5.10, a
    # block with none is dropped by GnuCash, and the book never holds it.
    book = next(split.GetAccount().get_book()
                for split in existing_tx.GetSplitList())
    incoming = _basis_figures_in_directive(
        directive, booked, relevant, book, priced_by_cad,
        already_used={get_account_full_name(split.GetAccount())
                      for split in existing_tx.GetSplitList()
                      if split.GetAccount() is not None})
    # The currency the transaction is stated in prices a cost basis as much as any
    # figure on it, and is on none of the rows compared above. `cost_of` reads
    # a transaction stated in the book's own currency as value over amount and
    # a foreign-stated one through its CAD splits, so moving
    # `currency.mnemonic:` from USD to CAD re-priced this fixture's cost basis from
    # 25/18 to 1 — 100.00 over 100.00 — with all four splits byte-identical
    # and the two sides of the comparison matching.
    #
    # Refused under `--atomic` as well. The deferral is for figures the
    # finished book can be asked about, and a re-priced cost basis is caught there
    # only by the sales measured against it: those are compared in the book's
    # own currency, so a cost basis with no such sale under it moves at no cost to
    # any check.
    the_currency_moved = (bool(stated_currency)
                          and stated_currency != transaction_currency(existing_tx))
    if incoming is not None and incoming == booked and not the_currency_moved:
        return          # nothing a cost basis rests on has moved

    # A figure a cost basis is read from has moved, which does not mean the
    # cost basis has: moving the split that sets the rate to another account,
    # or dividing it between two, leaves every cost basis where it was. So the
    # cost bases are compared, before the edit and once it is applied: where
    # they differ the edit is read as a new transaction would be, and refused
    # where another transaction draws on one that moves (`update_transaction`).
    return booked, incoming


def _the_figures_can_be_deferred(before, after, currency_moved: bool) -> bool:
    """Whether `--atomic` defers the refusal of an edit moving a cost basis another transaction draws on.

    That is the repair no single block can make: each block is refused while
    the others still read as they were, so the refusal waits for the finished
    book, which asks the same questions of everything the file leaves. Only
    there: an edit nothing else rests on is read as a new transaction would be
    (Q-051), under the flag as without it.

    Only where the edit leaves every disposal of its own as it was — the
    split, the cost basis it states, what it draws and its value — because a
    deferred edit is applied in place, and a disposal applied in place
    draws nothing: re-pointed or restated, it would leave one cost basis short
    and another undrawn. Nor where the transaction's currency moves.
    """
    draws = [fact for fact in before if fact[0] == 'draws']
    return (deferring_edits_in_place() and not currency_moved
            and draws == [fact for fact in after if fact[0] == 'draws'])


def _defer_to_the_finished_book(book, existing_tx) -> None:
    """Leave an edit `_the_figures_can_be_deferred` defers to the finished book, or refuse it where that book cannot ask.

    It cannot where a disposal on the cost basis is stated in a foreign
    currency: its value is in no base-currency figure, so the finished book
    cannot ask whether it is still valued at what the cost basis cost.
    Deferred there, a basis with only such disposals beneath it was
    re-priced, saved, and called sound.
    """
    guid = existing_tx.GetGUID().to_string()
    unvaluable = a_disposal_the_finished_book_cannot_value(book, existing_tx)
    if not unvaluable:
        return
    raise Exception(
        f'transaction {guid} holds a cost basis that {unvaluable} draws '
        f'on, and --atomic cannot defer the refusal to edit it here: a '
        f'disposal stated in a foreign currency states its value in no '
        f'{base_currency()} figure, so the finished book cannot ask whether '
        f'it is still valued at what this cost basis cost. Delete this '
        f'transaction and import the new version instead: '
        f'`delete-transactions --by-guid {guid.replace("-", "")}` puts back '
        f'on the cost basis exactly what was drawn from it, and the fresh '
        f'import checks the new figures against it.')


def _with_values_the_import_requires(book, existing_tx, before, after):
    """The facts after an edit, with a disposal whose value alone moved to what the import requires read as it was.

    A book an earlier import wrote holds the last disposal of a cost basis at
    its own share of the cost rounded, 3,802.81 where what is left of the
    cost is 3,802.82, so the realized gain it records is 0.01 short. Restating
    that value draws the same currency from the same cost basis, on the same
    date, and leaves every cost basis's balance, cost and date as they were:
    only the value moves, and to the one figure an import of the disposal
    would require. So the edit is how such a book is corrected, and it stands.
    A value moved anywhere else is still a change, and refused.
    """
    was = {(fact[0], fact[1]): fact for fact in before}
    read = []
    for fact in after:
        old = was.get((fact[0], fact[1]))
        if (fact[0] == 'draws' and old is not None and old != fact
                and old[:7] + old[8:] == fact[:7] + fact[8:]):
            split = next(each for each in existing_tx.GetSplitList()
                         if split_guid(each) == fact[1])
            # Only the last disposal, and only to what is left: the one
            # correction a book an earlier import wrote needs. Any other
            # disposal's value moved is a change, whatever it moves to.
            left = what_is_left_of_the_cost(
                split, find_split_by_guid(book, fact[4]), fact[4], fact[6],
                split.GetParent().GetCurrency().get_fraction(), drawn_already=True)
            # And stated in the book's own currency, which is what `left` is
            # in: a value stated in another is in no figure to compare it with.
            if (transaction_currency(split.GetParent()) == base_currency()
                    and left is not None and fact[7] == left):
                fact = old
        read.append(fact)
    return read


def _an_edit_moving_a_cost_basis(book, existing_tx, rows, before, after,
                                 booked_unit, drawing) -> str:
    """The refusal of an edit that changes a cost basis another transaction draws on: what changed, and a route that works.

    Which splits the book holds and the file states differently, then what
    that does to the cost basis. Refused with no more than "touches a cost
    basis", a reader could not tell which line of a long block had moved.

    **And a route that can be taken.** A transaction whose cost basis
    something draws on cannot be deleted before what draws on it. Sent to
    delete it alone, the reader was refused a second time. So the command
    printed deletes those first and then it, in one run, which is the order
    `delete-transactions` accepts.

    Everything about the book is taken from before the edit: the transaction
    is still open, and reads as the edit leaves it. `booked_unit` is how
    finely its currency then divided, `before` holds its cost bases, and
    `drawing` is `transactions_drawing_on` read before the edit opened.
    """
    guid = existing_tx.GetGUID().to_string().replace('-', '')
    root = book.get_root_account()
    stated_unit = existing_tx.GetCurrency().get_fraction()

    def a_split(row, unit):
        commodity = find_account(root, row[0]).GetCommodity()
        text = (f'{money_text(row[1], commodity.get_fraction())} '
                f'{commodity.get_mnemonic()} on {row[0]!r} valued at '
                f'{money_text(row[2], unit)}')
        # The pick too: a split whose pick alone is cleared or changed would
        # otherwise read the same in the book as in the file.
        if row[4]:
            text += f', drawn on cost basis {row[4]}'
        return text

    said = []
    if rows is not None and rows[1] is not None:
        booked, incoming = rows
        stated = list(incoming)
        held = []
        for row in booked:
            if row in stated:
                stated.remove(row)
            else:
                held.append(row)
        if held:
            said.append('the book holds ' + '; '.join(a_split(row, booked_unit)
                                                      for row in held))
        if stated:
            said.append('the file states ' + '; '.join(a_split(row, stated_unit)
                                                       for row in stated))

    # Each change with why it cannot be made in place: the reader is told what
    # the edit would do to the book, not only that it touches a cost basis.
    was = {(fact[0], fact[1]): fact for fact in before}
    would = {(fact[0], fact[1]): fact for fact in after}
    dated = {(fact[-1], would[key][-1]) for key, fact in was.items()
             if key in would and fact[-1] != would[key][-1]}
    for old_date, new_date in sorted(dated):
        said.append(f'it is dated {old_date} and would be dated {new_date} — a cost '
                    f'basis is dated when its currency arrived and a disposal when it '
                    f'drew one down, and what the cost bases held on every day between '
                    f'would change')
    # Compared only because the date moved, where no figure compared moved or
    # `--atomic` deferred what did: the date is the reason, and a figure the
    # run would have deferred is not stated as one.
    # Only the cost bases the old version established: nothing can draw on one
    # the new version adds, so it moves nothing another transaction rests on.
    for key in (sorted(was) if rows is not None else []):
        old, new = was[key], would.get(key)
        if key[0] == 'basis':
            if new is None:
                said.append(f'cost basis {key[1]} on {old[2]!r} would be gone — '
                            f'every split drawing on it would draw on a cost basis '
                            f'the book no longer holds')
            else:
                if old[2] != new[2]:
                    said.append(f'cost basis {key[1]} on {old[2]!r} would be on '
                                f'{new[2]!r} — a cost basis stands for what the '
                                f'account it is on holds, and a split spending from '
                                f'{old[2]!r} would draw on a cost basis kept on '
                                f'{new[2]!r}')
                if old[6] != new[6]:
                    said.append(f'cost basis {key[1]} costs {exact_text(old[6])} '
                                f'{base_currency()}/{old[3]} and would cost '
                                f'{exact_text(new[6])} — every disposal already '
                                f'drawn on it was valued at what it cost, and every '
                                f'gain measured against it would move')
                if old[5] != new[5] or old[4] != new[4]:
                    said.append(f'cost basis {key[1]} brought in {exact_text(old[5])} '
                                f'{old[3]} {"held" if old[4] == "asset" else "owed"} '
                                f'and would bring in {exact_text(new[5])} '
                                f'{"held" if new[4] == "asset" else "owed"} — it would '
                                f'stand for other currency than what arrived')

    route = (
        f'{len(drawing)} transaction(s) draw on its cost basis — '
        f'{"; ".join(label for _guid, label in drawing)} — and it cannot be '
        f'deleted before them. Delete them with it and import them all '
        f'again: `delete-transactions --by-guid '
        f'{" ".join(each.replace("-", "") for each, _label in drawing)} {guid}` '
        f'deletes those first and puts back on each cost basis what they '
        f'drew from it, and the fresh import checks every figure.')
    # Every difference in the facts has a sentence above. Should a fact gain a
    # field none of them reads, the refusal still says what kind of thing moved.
    reasons = ('; '.join(said)
               or 'what a cost basis in it holds, or what a disposal in it draws, '
                  'would differ')
    return (f'transaction {guid} touches a cost basis another transaction draws '
            f'on, and this edit would change it, so it cannot be edited in place: '
            f'{reasons}. What draws on it drew at its figures, and would be left '
            f'drawing on a cost basis that is gone or is no longer the one it drew '
            f'on; an edit nothing else rests on is read as a new transaction would '
            f'be. {route}')


def _refuse_a_new_version_that_does_not_balance(transaction, leaving) -> None:
    """Refuse, before the commit, a new version whose values do not add up to nothing.

    GnuCash balances a transaction at its commit by adding a split on an
    `Imbalance` account for the difference. A new version read as a new
    transaction has to be a correct one, and a figure no line of the file
    states is not (Q-051): a fee's `share_price:` restated from 0.8 to 0.9
    left 1.00 USD for GnuCash to park, and the edit went through.
    """
    values = sum((numeric_to_fraction(split.GetValue())
                  for split in transaction.GetSplitList()
                  if split_guid(split) not in leaving),
                 Fraction(0))
    if values:
        currency = transaction.GetCurrency()
        raise Exception(
            f'the new version of this transaction does not balance: its values '
            f'come to {money_text(values, currency.get_fraction())} '
            f'{currency.get_mnemonic()}, which GnuCash would put on an '
            f'Imbalance account. State the values so they add up to nothing, '
            f'or write `$residual$` as the amount of one split to take the '
            f'difference.')


def _a_split_moves(transaction, directive) -> bool:
    """Whether the block puts a split on another account, or at another amount, than the book holds.

    A `$residual$` split is compared by its account alone. Its amount is what
    the other splits leave over, so it moves only where they do, or where the
    residual goes to another account. Compared as the token, it never equalled
    the book's figure, and a block changing only its description was read as a
    new transaction.
    """
    def amount(text):
        try:
            return Fraction(str(text))
        except (ValueError, ZeroDivisionError):
            return str(text)
    held = Counter((get_account_full_name(split.GetAccount()),
                    numeric_to_fraction(split.GetAmount()))
                   for split in transaction.GetSplitList())
    stated = Counter((str(child.props.get('account', '')), amount(child.props.get('amount', '')))
                     for child in directive.children
                     if str(child.props.get('amount', '')) != RESIDUAL_AMOUNT)
    residual = sorted(str(child.props.get('account', '')) for child in directive.children
                      if str(child.props.get('amount', '')) == RESIDUAL_AMOUNT)
    return bool(stated - held) or sorted(name for name, _ in (held - stated).elements()) != residual


def _own_cost_bases_another_transaction_draws_on(book, transaction, before) -> set:
    """Which of the cost bases the old version established another transaction draws on.

    Asked of `splits_drawing_on`'s index of the book, not by walking it: an
    update file booking many statement lines asks it once for each.

    Under `--atomic`, of the book the file leaves: a split whose transaction
    this file restates draws on what the file's version of it states (Q-053).
    """
    here = transaction.GetGUID().to_string()
    return {fact[1] for fact in before if fact[0] == 'basis'
            and any(split.GetParent().GetGUID().to_string() != here
                    and _still_draws_once_the_file_is_applied(split, fact[1])
                    for split in splits_drawing_on(book, fact[1]))}


def _the_transactions_the_file_draws_on_it_with(directive) -> set:
    """Under `--atomic`, the transactions whose version in this file draws on a split of this block's.

    They come after it, whatever the book holds of them when the block is
    applied: a fee the file states drawing on a deposit's cost basis was spent
    out of what the deposit brought in (Q-053). So the account's balance the
    deposit is read against leaves them out, as it leaves out what draws on
    it in the book. Counted in, the fee's version booked onto an invoice,
    still in the book when the deposit is put back, read the deposit as
    repaying 0.72 USD and bringing in 2,719.28.
    """
    if not running_atomic():
        return set()
    itself = the_guid_a_block_names(directive.metadata)
    drawing = _what_the_file_draws_on_each_split()
    # Its own splits drawing on each other are already taken off with it.
    return {transaction for guid in _SPLITS_THE_FILE_STATES_OF_EACH_TRANSACTION.get(itself, ())
            for transaction in drawing.get(guid, ()) if transaction != itself}


def _what_the_file_draws_on_each_split() -> dict:
    """Each split guid the file's blocks draw on, to the transactions whose blocks draw on it.

    Built once per run, the first time it is asked, and not as the file is
    read: under `--strategy update` a position is replaced with the guid it
    points at before any transaction is edited, and the first edit that asks
    comes after that. Asked for each edit touching a cost basis, a walk of
    every split the file states made a large update file quadratic.
    """
    global _WHAT_THE_FILE_DRAWS_ON
    if _WHAT_THE_FILE_DRAWS_ON is None:
        _WHAT_THE_FILE_DRAWS_ON = {}
        for split, transaction in _DRAWS_THE_FILE_STATES.values():
            drawn = _the_draw_a_split_block_states(split)
            if drawn is not None:
                _WHAT_THE_FILE_DRAWS_ON.setdefault(drawn, set()).add(transaction)
    return _WHAT_THE_FILE_DRAWS_ON


def _still_draws_once_the_file_is_applied(split, basis_guid: str) -> bool:
    """Whether the split draws on the cost basis in the book the file leaves.

    Under `--atomic` the book is checked once the file is applied, so a split
    whose transaction the file restates draws on what the file's version of
    it states, and on nothing where that version leaves the split out. A fee
    booked onto the invoice its deposit collected then no longer holds the
    deposit's cost basis in place, though the book still has the fee's old
    version when the deposit is edited. Without `--atomic` a refused block
    leaves its old version saved, so the book is asked as it stands.
    """
    if not running_atomic():
        return True
    if split.GetParent().GetGUID().to_string() not in _TRANSACTIONS_THE_FILE_RESTATES:
        return True
    stated = _DRAWS_THE_FILE_STATES.get(split_guid(split))
    return stated is not None and _the_draw_a_split_block_states(stated[0]) == basis_guid


def _cost_bases_moved_under_other_transactions(book, transaction, before, after) -> List[str]:
    """The cost bases of this transaction that another draws on, and that the edit changes or no longer establishes.

    An edit is read as the transaction would be read if it were new, and is
    accepted where the book is correct afterwards (Q-051). A cost basis
    nothing else draws on may change, or not be established at all: a
    deposit booked as an invoice's collection establishes none, because the
    dollars' cost is the invoice's. One another transaction draws on may not,
    because that transaction drew at its figures and would be left drawing on
    nothing, or valued at a cost that is no longer this one's.
    """
    drawn_on = _own_cost_bases_another_transaction_draws_on(book, transaction, before)
    was = {fact[1]: fact for fact in before if fact[0] == 'basis'}
    now = {fact[1]: fact for fact in after if fact[0] == 'basis'}
    return sorted(guid for guid in drawn_on if was.get(guid) != now.get(guid))


def _what_the_book_holds_apart(transaction, taken: Dict[str, Fraction]) -> dict:
    """For each cost basis the transaction establishes, the part of its stored balance its own figures do not explain.

    Read before the edit. Imported new, a cost basis would hold what
    `what_a_new_import_would_open` returns, less what the transaction's own
    splits draw on it. A stored balance differs from that by what a file
    stated: currency sold outside the book, which README calls the balance's
    whole purpose. An edit read as new opens its cost bases afresh, so that
    difference is put back afterwards (`_keep_what_the_book_held_apart`).
    Opened afresh and left there, 2,000.00 USD stated of a 2,719.28 deposit
    came back as 2,719.28, and offered again the 719.28 sold elsewhere.

    None for a cost basis holding no balance, which is read as holding
    nothing and is left holding none. A balance that will not parse is left
    out, and the edit leaves it where it is for `--verify-costs` to report.
    """
    apart = {}
    for guid, figure in what_a_new_import_would_open(transaction).items():
        split = next(each for each in transaction.GetSplitList() if split_guid(each) == guid)
        if malformed_cost_basis_balance_of(split):
            continue
        held = cost_basis_balance_of(split)
        apart[guid] = None if held is None else held - (figure - taken.get(guid, Fraction(0)))
    return apart


def _put_back_what_the_old_version_drew(book, taken: Dict[str, Fraction],
                                        put_back: Dict[str, Fraction]) -> None:
    """Put back, once the edit is committed, what the old version drew.

    Records in `put_back` what was put back, which is what a refused new
    version draws again when the old one is restored. Deleting a transaction
    puts back on each cost basis what its splits drew, and an edit read as a
    new transaction does the same before the new version draws.

    Each cost basis is recorded as soon as its amount is back, in the
    caller's own dict. Returned at the end instead, putting back failed on
    its second cost basis, over a `cost_basis_brought_in` that will not
    parse, and left the caller holding nothing: the first kept what was put
    back on it, and the saved book offered it twice.

    A balance this file states is left as the file states it, and nothing is
    put back on it: it is stated net of the file's own disposals, and the
    new version's are among them.
    """
    # Only on a cost basis holding a stored balance. One holding none is read
    # as holding nothing, whether it never had one or the file cleared it a
    # block earlier, and putting an amount back on it would open it at everything its
    # split brought in: the repair that clears a deposit's stranded balance and
    # re-points the fee that drew on it had the balance back at 2,720.00.
    for guid, amount in taken.items():
        basis = find_split_by_guid(book, guid)
        if (basis is not None and has_cost_basis_balance(basis)
                and not balance_came_from_file(basis)):
            put_back_on_cost_bases(book, {guid: amount})
            put_back[guid] = amount


def _clear_what_the_old_version_opened(book, transaction, before, apart: dict) -> set:
    """Clear the stored balance of each cost basis the old version established and nothing else draws on.

    Returns those cost bases. The new version opens each afresh if its shape
    still establishes it, and leaves none behind where it does not — kept,
    the deposit of an invoice's collection went on offering the dollars the
    invoice's own cost basis already stands for. A balance this file states
    stays, and one `_what_the_book_holds_apart` left out, which will not
    parse, stays too.

    Apart from putting back, so a failure here still leaves the caller
    holding what was put back, to draw it again when the old version is
    restored.
    """
    own = {fact[1] for fact in before if fact[0] == 'basis'}
    drawn_on = _own_cost_bases_another_transaction_draws_on(book, transaction, before)
    cleared = set()
    # Inside an edit of its own: a KVP written outside one never reaches disk
    # (CLAUDE.md finding 11).
    transaction.BeginEdit()
    for split in transaction.GetSplitList():
        guid = split_guid(split)
        if guid not in own - drawn_on or guid not in apart or balance_came_from_file(split):
            continue
        # What the run found, before it is taken off: written again after,
        # the balance would read as found empty.
        note_the_balance_the_run_found(split)
        metadata = dict(get_custom_metadata(split))
        metadata.pop(COST_BASIS_BALANCE_KEY, None)
        set_custom_metadata(split, metadata)
        cleared.add(guid)
    transaction.CommitEdit()
    cost_bases_changed()
    return cleared


def _keep_what_the_book_held_apart(book, transaction, apart: dict, cleared: set) -> None:
    """Put back, on each cost basis the edit opened afresh, what `_what_the_book_holds_apart` read.

    A cost basis that held no balance holds none again. One whose shape no
    longer establishes it holds none, and is left so. Refused where the new
    version's own splits draw more than the cost basis holds once what was
    sold outside the book stays sold.
    """
    for guid in sorted(cleared):
        split = find_split_by_guid(book, guid)
        if split is None or not has_cost_basis_balance(split):
            continue
        if apart[guid] is None:
            transaction.BeginEdit()
            metadata = dict(get_custom_metadata(split))
            metadata.pop(COST_BASIS_BALANCE_KEY, None)
            set_custom_metadata(split, metadata)
            transaction.CommitEdit()
            continue
        held = cost_basis_balance_of(split) + apart[guid]
        if held < 0:
            commodity = split.GetAccount().GetCommodity()
            unit = commodity.get_fraction()
            raise Exception(
                f'cost basis {guid} would hold '
                f'{money_text(held - apart[guid], unit)} {commodity.get_mnemonic()} '
                f'as this edit opens it. The book held '
                f'{money_text(-apart[guid], unit)} less than its figures add up '
                f'to, which a file stated as sold outside the book. So the '
                f'transaction\'s own splits would draw {money_text(-held, unit)} '
                f'more than it holds.')
        write_cost_basis_balance(split, held)
    cost_bases_changed()


def _the_transaction_as_it_stands(transaction) -> dict:
    """Everything an edit can change, read so a refused edit can be put back."""
    try:
        doc_link = transaction.GetDocLink()
    except AttributeError:
        doc_link = transaction.GetAssociation()
    from infrastructure.gnucash.engine import load_gnc_engine
    return {
        # Set from the block before the commit, and stored on GnuCash 3.4 to
        # 4.8: put back without it, a refused edit saved a deposit as a
        # payment there.
        'txn_type': load_gnc_engine().xaccTransGetTxnType(int(transaction.instance)),
        'date': transaction.GetDate(),
        'num': transaction.GetNum(),
        'description': transaction.GetDescription(),
        'notes': transaction.GetNotes(),
        'doc_link': doc_link,
        'currency': transaction.GetCurrency(),
        'metadata': dict(get_custom_metadata(transaction)),
        'splits': [{
            'guid': split_guid(split),
            'account': split.GetAccount(),
            'amount': split.GetAmount(),
            'value': split.GetValue(),
            'memo': split.GetMemo(),
            'action': split.GetAction(),
            # Which the import never writes, and GnuCash's register does: a
            # split the edit removed is made again, and made unreconciled it
            # lost what the register recorded.
            'reconcile': split.GetReconcile(),
            'reconciled_on': split.GetDateReconciled(),
            'metadata': dict(get_custom_metadata(split)),
        } for split in transaction.GetSplitList()],
    }


def _put_the_old_version_back(book, transaction, stood: dict,
                              put_back: Optional[Dict[str, Fraction]] = None,
                              taken_after: Optional[Dict[str, Fraction]] = None) -> None:
    """Restore a transaction whose new version was refused after it was committed.

    The new version is read from the book, so a refusal comes after the
    commit. What it drew is put back, what was put back of the old
    version's draws on cost bases outside it is drawn again, and every field
    and split is set back as it stood, each split under its own guid — the
    stored cost basis balances of its own splits included, which is what they
    were before the edit put anything back.
    """
    put_back_on_cost_bases(book, taken_after or {})
    own = {each['guid'] for each in stood['splits']}
    for guid, amount in (put_back or {}).items():
        basis = find_split_by_guid(book, guid) if guid not in own else None
        if basis is not None:
            lower_cost_basis_balance(basis, amount)
    transaction.BeginEdit()
    transaction.SetCurrency(stood['currency'])
    # The moment it was posted at, not its date: the normalizing setter moves
    # a transaction posted at local midnight, as GnuCash 3.4 to 4.8's register
    # writes one, to 10:59 UTC.
    transaction.SetDatePostedSecs(stood['date'])
    transaction.SetNum(stood['num'] or '')
    transaction.SetDescription(stood['description'] or '')
    transaction.SetNotes(stood['notes'] or '')
    try:
        transaction.SetDocLink(stood['doc_link'] or '')
    except AttributeError:
        transaction.SetAssociation(stood['doc_link'] or '')
    set_custom_metadata(transaction, stood['metadata'])
    gc.xaccTransSetTxnType(transaction.instance, stood['txn_type'].decode('ascii'))
    current = {split_guid(split): split for split in transaction.GetSplitList()}
    for guid, split in current.items():
        if guid not in own:
            split.Destroy()
    for each in stood['splits']:
        split = current.get(each['guid'])
        if split is None:
            split = Split(book)
            split.SetParent(transaction)
            _set_object_guid(book, split, 'split', 'the transaction put back', each['guid'])
        split.SetAccount(each['account'])
        split.SetAmount(each['amount'])
        split.SetValue(each['value'])
        split.SetMemo(each['memo'] or '')
        split.SetAction(each['action'] or '')
        split.SetReconcile(each['reconcile'])
        split.SetDateReconciledSecs(each['reconciled_on'])
        set_custom_metadata(split, each['metadata'])
    transaction.CommitEdit()
    # The balances the refused version stated are not stated any more: the
    # book holds the old ones, and a later block drawing on one lowers it.
    # Left marked, a sale restated further down the file drew nothing.
    for split in transaction.GetSplitList():
        forget_stated_balance(split)
    cost_bases_changed()




def _splits_in_lot(record):
    """The guids of everything in this record's posted lot, or an empty set.

    Taken before a credit is applied and compared with the same walk after,
    it says which splits the application put there — which nothing else in
    the book records.
    """
    # Asked only before the owner's credit is applied, which both import paths
    # refuse for an unposted record, and a posted record always has its lot.
    return {Split(instance=raw).GetGUID().to_string()
            for raw in record.GetPostedLot().get_split_list()}


def _mark_applied_from_credit(record, lot_before) -> list:
    """Record on each split that it settled this record out of credit.

    Whether a payment was a bank payment or a credit applied afterwards is
    not a question the book can be asked later. Once applied, a consumed
    credit's split sits in the record's lot exactly as a bank payment's
    split does, and GnuCash keeps no record of the lot it came from — so a
    reader is left inferring it, and on the day a deposit is taken and an
    invoice posted against it there is nothing left to infer from.

    The tool knows, because it is the one applying it. What it knows it
    writes down, on the splits the application moved into this lot, and the
    export reads that rather than guessing.

    Returns the splits it marked.
    """
    # Asked only after the owner's credit is applied, which both import paths
    # refuse for an unposted record, and a posted record always has its lot.
    lot = record.GetPostedLot()
    marked = []
    for raw in lot.get_split_list():
        split = Split(instance=raw)
        if split.GetGUID().to_string() in lot_before:
            continue
        # `AutoApplyPayments` searches for open, owner-attached lots that name
        # nothing, which is exactly what an unpost leaves behind — this record's
        # own, so a rebuilt invoice can be handed back the settlement it
        # already had, or another one's, which the engine will take just
        # as readily since both name the same owner. Either way a bank paid
        # that money and no credit was spent: marking it would call a bank
        # payment a credit applied and take the account and the date it came
        # from out of the export.
        #
        # The same question `_sits_in_an_owners_credit` and
        # `_apply_credit_payment_directive` ask of the same split — how the
        # money was paid, not whose orphan it is.
        if is_a_bank_paid_orphan(split):
            # It is in a posted record's lot now, so it is a settlement again — and
            # the engine's own `gnc_lot_add_split` put it there, which is the
            # one route into a lot that does not pass `_attach_split_to_lot`.
            # Cleared here or the split sits in that lot still calling
            # itself an orphan.
            #
            # A settlement holds no cost basis either, whatever brought it here. No
            # route has been found that marks a split holding one — the
            # residue `record_borrowed_basis` writes to lands in a fresh owner
            # lot, never the posted one — so this is the rule stated rather
            # than a defect corrected, and it costs one dict comprehension not
            # to depend on that staying true.
            _strip_a_settlements_basis(split)
            _forget_orphaned_by_unpost(split)
            continue
        # A split is always in a transaction.
        transaction = split.GetParent()
        metadata = dict(get_custom_metadata(split))
        metadata[APPLIED_FROM_CREDIT_KEY] = True
        # A settlement holds no balance: this currency has been spent on the
        # invoice, whether the credit went whole into it or was carved. Nor
        # is it anybody's orphan — the engine copies the source split's
        # whole slot frame onto the splits it makes, so a mark can arrive here
        # describing a split this one merely came from.
        #
        # The cost stays, for `_mark_spent_credit`'s reason: it says how the
        # currency was acquired, which spending it does not change, and it is
        # the only thing that can price this split again if the record is
        # unposted.
        for key in (COST_BASIS_BALANCE_KEY, ORPHANED_BY_UNPOST_KEY):
            metadata.pop(key, None)
        transaction.BeginEdit()
        set_custom_metadata(split, metadata)
        transaction.CommitEdit()
        marked.append(split)
    return marked


def _the_credit_spent_draws_on_the_records_cost_basis(record) -> tuple:
    """Draw the record's cost basis down by the owner's credit spent on it.

    Spending a customer's credit on an invoice settles what they owe out of
    what they are owed: the credit's liability cost basis falls, and so does
    the invoice's asset cost basis, the receivable going to zero in the
    invoice's lot (Q-054). No dollar arrives in a bank, so nothing else stands
    for the invoice's dollars afterwards. Left standing, an overpaid invoice's
    customer spending 30.00 of their credit on a second invoice left the book
    offering 150.00 USD held against the 120.00 its bank held.

    Each split the credit put in the record's lot states the record's posting
    split as the cost basis it drew on, as a settlement converted into
    Canadian dollars does, and the posting's balance falls by its amount.

    Returns the posting and the credit splits it pointed at it, for
    `_what_spending_the_credit_realized`.
    """
    # Both callers have a posted record, which has all three.
    posted_account = record.GetPostedAcc()
    posting_txn = record.GetPostedTxn()
    lot = record.GetPostedLot()
    here = get_account_full_name(posted_account)
    posting = next((split for split in posting_txn.GetSplitList()
                    if get_account_full_name(split.GetAccount()) == here), None)
    spent = []
    if posting is None or not has_cost_basis_balance(posting):
        return posting, spent
    for raw in lot.get_split_list():
        split = Split(instance=raw)
        metadata = dict(get_custom_metadata(split))
        if not came_out_of_credit(split) or metadata.get(COST_BASIS_SPLIT_KEY):
            continue
        metadata[COST_BASIS_SPLIT_KEY] = split_guid(posting)
        transaction = split.GetParent()
        transaction.BeginEdit()
        set_custom_metadata(split, metadata)
        transaction.CommitEdit()
        lower_cost_basis_balance(posting, abs(numeric_to_fraction(split.GetAmount())))
        spent.append(split)
    return posting, spent


def _what_spending_the_credit_realized(book, record, posting, spent) -> Fraction:
    """What the owner's credit spent on this record realized, in the base currency.

    A customer's 100.00 USD credit, owed at 1.37 CAD/USD, spent on an invoice
    of 100.00 USD posted at 1.42: a receivable recorded at 142.00 CAD is paid
    off by a credit recorded at 137.00 CAD, and the 5.00 CAD between them is
    lost on the day the credit is spent. Spent on a bill, the mirror: what
    the vendor was owed at the bill's cost is paid off by what the book held
    with them at the credit's.

    Each part is rounded to the base currency's smallest unit first, as the
    book holds them, so the difference is the one the two recorded figures
    leave. Nothing where no credit was spent. A credit is pointed at a
    posting only where the posting holds a cost basis balance, so the
    record's cost is there to read whenever one was.
    """
    if not spent:
        return Fraction(0)
    record_cost = cost_of(posting)
    scu = book.get_table().lookup('CURRENCY', base_currency()).get_fraction()
    realized = Fraction(0)
    for split in spent:
        credit_cost = cost_of(split)
        if credit_cost is None:
            continue
        units = abs(numeric_to_fraction(split.GetAmount()))
        at_the_credit = numeric_to_fraction(to_money(units * credit_cost, scu))
        at_the_record = numeric_to_fraction(to_money(units * record_cost, scu))
        realized += (at_the_record - at_the_credit if kind_of(record) == 'bill'
                     else at_the_credit - at_the_record)
    return realized


def _book_what_spending_the_credit_realized(book, record, pay_dir, posting, spent) -> None:
    """Book what a `from_credit:` block's credit realized, on the account its `$residual$` line states.

    The block states where the difference goes and gnucash-plaintext works
    out the figure, as a payment converting a record's currency does:

        payment:
            from_credit: true
            …
            Income:FX Gain $residual$ CAD

    The credit's split is the settlement: it is in the record's lot, stating
    the record's posting split as the cost basis it draws on. So its
    transaction is written as a converting payment's is: stated in the base
    currency, the settlement valued at the record's cost, and the `$residual$`
    split, marked as the split that took the difference, taking what that
    leaves. C-US's credit of 100.00 USD, received at 1.37 CAD/USD, settling
    an invoice posted at 1.32: the bank's 200.00 USD at 274.00 CAD, the split
    settling the first invoice at −137.00, the credit at −132.00, and 5.00 CAD
    gained on Income:FX Gain.

    A difference with no `$residual$` line is refused. A credit spent at the
    record's own cost realizes nothing, and nothing is written for it.
    """
    kind = kind_of(record)
    realized = _what_spending_the_credit_realized(book, record, posting, spent)
    prepared = _check_payment_split_lines(book, pay_dir, kind, base_currency())
    if realized == 0:
        return
    base = book.get_table().lookup('CURRENCY', base_currency())
    if not prepared:
        credit_cost = cost_of(spent[0])
        record_cost = cost_of(posting)
        units = sum((abs(numeric_to_fraction(split.GetAmount())) for split in spent),
                    Fraction(0))
        currency = record.GetCurrency().get_mnemonic()
        raise Exception(
            f'the credit this payment spends, '
            f'{money_text(units, record.GetCurrency().get_fraction())} '
            f'{currency}, was recorded at {exact_text(credit_cost)} '
            f'{base_currency()}/{currency}, and the {kind} was posted at '
            f'{exact_text(record_cost)} {base_currency()}/{currency}, so spending '
            f'it realizes {money_text(realized, base.get_fraction())} {base_currency()} — add a '
            f'split to the payment block saying where that belongs, e.g. '
            f'`Income:FX Gain {RESIDUAL_AMOUNT} {base_currency()}`')
    record_cost = cost_of(posting)
    scu = base.get_fraction()
    for transaction in {split.GetParent().GetGUID().to_string(): split.GetParent()
                        for split in spent}.values():
        here = {split_guid(split) for split in spent}
        # What each split is worth in the base currency before the settlement
        # is restated. A transaction stated in the record's currency, as the
        # payment GnuCash writes into a bank kept in it is, converts at what
        # the credit cost: the rate its overpayment was received at.
        if transaction_currency(transaction) == base_currency():
            rate = Fraction(1)
        else:
            rate = cost_of(next(split for split in transaction.GetSplitList()
                                if split_guid(split) in here))
        figures = []
        for split in transaction.GetSplitList():
            amount = split.GetAmount()
            if split_guid(split) in here:
                units = numeric_to_fraction(amount)
                value = units * record_cost
            elif split_commodity(split) == base_currency():
                value = numeric_to_fraction(amount)
            else:
                value = numeric_to_fraction(split.GetValue()) * rate
            figures.append((split, amount, numeric_to_fraction(to_money(value, scu))))
        leftover = -sum((value for _, _, value in figures), Fraction(0))
        transaction.BeginEdit()
        transaction.SetCurrency(base)
        for split, amount, value in figures:
            split.SetAmount(amount)
            split.SetValue(to_money(value, scu))
        for account in prepared:
            gain = Split(book)
            gain.SetParent(transaction)
            gain.SetAccount(account)
            gain.SetAmount(to_money(leftover, scu))
            gain.SetValue(to_money(leftover, scu))
            gain.SetMemo(pay_dir.metadata.get('memo', ''))
            mark_as_having_taken_the_residual(gain)
        transaction.CommitEdit()


def _basis_splits_on(account):
    """Every split on this account, by guid, with its amount and its keys.

    Keyed by guid with the amount and the keys themselves, so the same walk
    taken again can say which splits changed size and which are new — the
    whole account, because what has to follow the engine's carve is not
    written on the split that gets carved.

    A split holding cost basis keys has a balance and a cost to move. A bank-paid
    orphan usually holds neither — the cost basis of a settled invoice sits on
    its posting split — and has a mark to move instead: without it, the engine
    could carve one and the remainder would arrive unmarked in the same
    abandoned lot, passing every test a credit passes, which is the harm this
    whole area exists to prevent, reached by spending forty of a hundred.

    And a split holding nothing at all can still have a sale measured against
    it. A credit overpaid from a CAD bank stores no cost, being priced by its
    own transaction; spending it takes its balance; an unpost hands it back
    with neither key on it and a sale still stating its guid. Filtered on the
    keys, that credit was never looked at, the engine halved it, and the sale
    was left drawing on the part that settles the invoice.
    """
    # The posted account of a record whose owner's credit is being applied,
    # which both import paths refuse for an unposted record.
    found = {}
    for split in account.GetSplitList():
        found[split_guid(split)] = (numeric_to_fraction(split.GetAmount()),
                                    dict(get_custom_metadata(split)))
    return found


def _move_basis_across_applied_credit(record, before, existed_before=frozenset()) -> None:
    """Move a credit's cost basis onto what is left of the credit.

    Applying a customer's credit to an invoice does not set the credit aside.
    GnuCash reduces the split to the part being applied and carves the
    remainder into a new split in the same transaction, so a 100.00 USD credit
    meeting a 40.00 USD invoice becomes a 40.00 split and a 60.00 one.

    The keys stay where they were, on the split that shrank. That leaves the
    applied 40.00 saying `cost_basis_balance: "100.00"` — a balance for
    currency it no longer holds, inert only for as long as nothing reads it,
    and one unapply away from offering 100.00 of a 40.00 lump — while the
    60.00 the customer still has left is a prepayment with no cost at all, so
    `fx-balances` stops listing it and none of it can be sold.

    Both halves are put right here: the applied part loses its keys, and
    the remainder takes the cost the credit was acquired at with a balance of
    its own size. Nothing is invented — the cost is the one already recorded
    on the split the remainder was carved from.

    The lot cannot be used to work out which is which: a lot's tie to its
    invoice is not visible through `gncInvoiceGetInvoiceFromLot` until the
    session is written, so in here the applied split still reads as the
    prepayment it was a moment ago. What is visible is size — the split that
    got smaller is the one that was applied.
    """
    # The posted account of a record whose owner's credit is being applied, and
    # `before` is every split it held, the posting's among them, so never empty.
    account = record.GetPostedAcc()
    after = {split_guid(split): split for split in account.GetSplitList()}

    for guid, (old_amount, metadata) in before.items():
        # Still there: applying a credit reduces a split and carves a new one,
        # and destroys none. Measured with both halves of one divided credit
        # applied back into one invoice's lot on 5.10 and 3.8, where the two
        # stayed two splits.
        split = after[guid]
        new_amount = numeric_to_fraction(split.GetAmount())
        if abs(new_amount) >= abs(old_amount):
            continue                    # untouched by this application

        old_available = None
        unreadable = False
        raw = metadata.get(COST_BASIS_BALANCE_KEY)
        if raw is not None:
            try:
                old_available = Fraction(str(raw))
            except (ValueError, ZeroDivisionError):
                unreadable = True

        # A split is always in a transaction.
        transaction = split.GetParent()
        # Always bracketed, even when the engine already has this transaction
        # open: a KVP written outside an edit does not mark the transaction
        # dirty, so it is dropped on the way to disk. GnuCash counts edit
        # levels, so entering one it is already in is safe.
        transaction.BeginEdit()

        # The remainder is the split this transaction gained that holds
        # exactly what the credit lost. Size says which one: applying 40.00 of
        # a 100.00 credit leaves 60.00 behind, so the new 60.00 split on this
        # account is the customer's remaining credit.
        #
        # What the engine copies a slot frame onto, measured on GnuCash 5.10,
        # 4.13, 4.4, 3.8 and 5.15: the *applied* part, which keeps the source
        # split's guid and with it every slot the source had — basis keys and
        # `orphaned_by_unpost` alike. The carved remainder comes out with an
        # empty frame, holding neither. So the only split with any keys to
        # remove is the applied one, handled below; the remainder is written
        # rather than stripped, and no third split is made at all.
        #
        # The mark on the applied part is `_mark_applied_from_credit`'s to
        # clear, and it does.
        carved_off = abs(old_amount) - abs(new_amount)
        for sibling in transaction.GetSplitList():
            if (get_account_full_name(sibling.GetAccount())
                    != get_account_full_name(account)):
                continue
            sibling_guid = split_guid(sibling)
            if sibling_guid == guid:
                # The applied part is a settlement now, and settlements have
                # no cost basis.
                #
                # The mark stays in what is written back, and must: this runs
                # before `_mark_applied_from_credit`, which reads it to decide
                # whether the split is a bank's payment or a credit applied,
                # and then strips it itself. Excluding it here — which looks
                # like making the two independent — deletes the evidence the
                # next reader needs, so a bank-paid orphan the engine had
                # partly spent came out stamped `applied_from_credit` and
                # exported as a credit with no account and no date.
                #
                # The balance goes and the cost stays, the rule
                # `_mark_spent_credit` follows for the credit this tool
                # divides. What is left to sell is the balance, and settling
                # the invoice ends that; what the currency cost is a fact
                # about how it arrived, and it is the only thing that can
                # price this split again if the invoice is unposted — a
                # credit paid in the invoice's own currency has no
                # base-currency figure anywhere in its transaction. This runs
                # before `_mark_applied_from_credit`, which re-reads this
                # frame, so a cost dropped here is dropped for good.
                set_custom_metadata(sibling, {
                    key: value for key, value in metadata.items()
                    if key != COST_BASIS_BALANCE_KEY})
                continue
            if sibling_guid in existed_before:
                # It was here before the credit was applied, so it is not what
                # the credit was carved into — whatever its size. Left alone:
                # a settlement written by an earlier payment holds no cost basis
                # keys of its own, and the engine copies none onto a split it
                # did not make.
                #
                # Size alone does not say which split is the remainder, which
                # is what this list is for. Measured: a 250.00 payment against
                # a 100.00 invoice leaves 150.00 of credit beside the 100.00
                # that settled it, and applying 50.00 of that credit carves a
                # 100.00 remainder — the same figure as the settlement sitting
                # in the same transaction. Taken for the remainder, the
                # settlement was handed the credit's balance and cost, and the
                # customer's real remaining credit was left with none: absent
                # from the listing, and refused as a cost basis.
                continue
            # So this is the remainder: the one split on the account the
            # engine's carve made. Measured across the whole suite on every
            # supported build, applying a credit makes exactly one. The only
            # other ever seen was the split 3.8, 4.4 and 4.13 add when they
            # value a foreign credit at par (CLAUDE.md finding 19), and a credit
            # valued in another currency is spent before the engine is asked.
            sibling_meta = dict(get_custom_metadata(sibling))
            available = (carved_off if old_available is None
                         else min(old_available, carved_off))
            # What the source was, the remainder still is. Spending part of a
            # settlement an unpost loosened does not turn the rest into the
            # owner's credit — the bank paid all of it — so the mark goes
            # forward. Without this, forty of a hundred spent left the sixty
            # unmarked in the same abandoned lot, passing every test a credit
            # passes: listed as one, spendable by a `from_credit:` block, and
            # exported as a credit applied with no account and no date.
            if ORPHANED_BY_UNPOST_KEY in metadata:
                sibling_meta[ORPHANED_BY_UNPOST_KEY] = metadata[
                    ORPHANED_BY_UNPOST_KEY]
                set_custom_metadata(sibling, sibling_meta)
            # A cost basis moves only where the source had one. A split reaches
            # this walk whatever it holds, and most hold nothing — a
            # bank-paid orphan, a credit an unpost handed back — so opening a
            # basis for one would invent currency the split never brought in.
            if (COST_BASIS_BALANCE_KEY in metadata
                    or COST_BASIS_COST_KEY in metadata):
                if COST_BASIS_COST_KEY in metadata:
                    sibling_meta[COST_BASIS_COST_KEY] = metadata[
                        COST_BASIS_COST_KEY]
                    set_custom_metadata(sibling, sibling_meta)
                if unreadable:
                    # A balance that will not parse goes across as it reads,
                    # as `_move_basis_to_residue` moves it when this tool
                    # divides the credit. Read as absent, the whole remainder
                    # was written over it: `20,00` came out as a clean
                    # `60.00`, and `--verify-costs` had no text left to report.
                    sibling_meta[COST_BASIS_BALANCE_KEY] = raw
                    set_custom_metadata(sibling, sibling_meta)
                else:
                    # Through the same writer every balance goes through, so
                    # it lands at this split's own smallest unit and keeps the
                    # keys already on it.
                    write_cost_basis_balance(sibling, available)
            # And what was already measured against this credit is measured
            # against the remainder now. The guid the disposals state is the
            # applied part's, which lost its cost basis keys a few lines above
            # and settles the invoice — no cost basis, so `--verify-costs`
            # reports them and the export writes a ledger that is refused on
            # the way back in.
            move_disposals_to_the_new_basis(
                account.get_book(), guid, sibling)
        transaction.CommitEdit()


def _check_payment_split_lines(book, pay_dir, kind: str, bank_currency: str):
    """Judge a payment block's split lines, and return the accounts to write.

    What a settlement realizes goes on a split the block writes for itself, in
    the same shape a transaction uses:

        payment:
            …
            Income:FX Gain $residual$ CAD

    No key states an account and nothing is configured: the split says where
    the gain belongs, and `$residual$` takes what the rest of the entry leaves
    over, exactly as it does in a transaction.

    Run before the settlement touches anything, because everything here is
    knowable from the block and the account tree — and what follows it lowers
    a cost basis.
    """
    extra_dirs = [child for child in pay_dir.children
                  if child.type == DirectiveType.SPLIT]
    root = book.get_root_account()
    residual_dirs = [d for d in extra_dirs
                     if str(d.props.get('amount', '')) == RESIDUAL_AMOUNT]
    if len(residual_dirs) > 1:
        raise Exception(
            f'{len(residual_dirs)} splits on this payment ask for '
            f'{RESIDUAL_AMOUNT} — only one can take the residual')

    prepared = []
    for split_dir in extra_dirs:
        account_name = split_dir.props['account']
        account = find_account(root, account_name)
        if account is None:
            raise Exception(
                f'Account {account_name!r} not found for a split on this '
                f'{kind} payment')
        if split_dir not in residual_dirs:
            # The difference a settlement realizes is the one figure in this
            # entry that nobody moved: it is what the rate did. Everything
            # else in a payment is a movement with a date and a counterparty
            # of its own, and arrives as its own transaction — from a bank
            # import like anything else.
            #
            # Which is why this is not a question about what the line *is*.
            # Nothing here identifies a charge: an account is not a fee
            # because of its name, and this tool never reads one that way.
            # The test is only whether the line is the residual.
            #
            # Left open, whatever it was also had to be valued, and a figure
            # taken out of the settlement reduces the rate the currency
            # converted at: 274.00 CAD produced with 2.00 kept prices the
            # currency at 272/200, so that 2.00 lands in the cost basis of any
            # credit the payment leaves, where every later sale of that
            # currency is measured against it.
            raise Exception(
                f'split on {account_name!r} in this {kind} payment is not '
                f'{RESIDUAL_AMOUNT}. A payment block states only the '
                f'difference the settlement realizes — the one figure in it '
                f'that moved no money. Anything that did move money is its '
                f'own transaction, with its own date, and leaves the rate '
                f'this settlement converted at alone')
        commodity = account.GetCommodity()
        if commodity is None or commodity.get_mnemonic() != bank_currency:
            raise Exception(
                f'split on {account_name!r} in this {kind} payment is in '
                f'{commodity.get_mnemonic() if commodity else "?"} but the '
                f'settlement is stated in {bank_currency}')
        # And it lands in the profit and loss, because that is what it is: the
        # difference between the rate the record was booked at and the rate it
        # settled at, which is income when the book gained and an expense when
        # it lost. Sent to a bank or another asset the entry still balances —
        # the residual absorbs whatever is left wherever it is put — and the
        # difference never reaches the income statement, sitting in the balance
        # sheet as though the money had merely moved.
        #
        # The account's type decides, and nothing else: an account is not a
        # gain account because of its name.
        if account.GetType() not in (ACCT_TYPE_INCOME, ACCT_TYPE_EXPENSE):
            raise Exception(
                f'{RESIDUAL_AMOUNT} on {account_name!r} posts to a '
                f'{xaccAccountGetTypeStr(account.GetType())} account — the '
                f'difference a settlement realizes is a gain or a loss, so it '
                f'belongs in income or expense. Anywhere else absorbs it into '
                f'the balance sheet, where the year\'s exchange result never '
                f'sees it')
        prepared.append(account)
    return prepared


def _check_stated_balances(book, directive) -> None:
    """Read every `cost_basis_balance:` in this directive before it lands.

    A stated balance is authoritative and nothing downstream questions it: a
    sale is measured against it, and valued at the cost basis cost. That makes it
    the one figure a file can write that conjures currency — 150.00 stated on
    a split that brought in 100.00 leaves 50.00 sellable that never arrived,
    and the gain booked on selling it is computed against a cost the book did
    pay. So it is checked here, on both ways in, against the split's own
    figures: a number, not negative, not finer than the currency can hold, and
    not more than the split brings in.

    The unparseable case is the quiet one. `60,00` for `60.00` — one wrong
    character in an export — used to leave the split *noted* as having stated
    a balance, so the sale below it in the same file was skipped as already
    accounted for, while the cost basis, having no readable balance, was opened at
    its full amount. Forty sold USD came back, silently, and the figure then
    parses so nothing afterwards finds it odd.
    """
    root = book.get_root_account()
    # Every child is a split: the parser refuses any other line under a
    # transaction.
    for child in directive.children:
        stated = child.metadata.get(COST_BASIS_BALANCE_KEY)
        if stated is None or removes_the_key(stated):
            continue
        account_name = str(child.props.get('account', ''))
        account = find_account(root, account_name)
        if account is None:
            continue        # the account check further in says so plainly
        commodity = account.GetCommodity()
        currency = commodity.get_mnemonic() if commodity is not None else ''
        where = f'{COST_BASIS_BALANCE_KEY} on split {account_name!r}'

        # On the split that holds the currency, before anything about the
        # figure. A purchase writes two lines and the balance belongs on one
        # of them; put on the other it passes every test of the figure itself
        # — 60.00 is a number, positive, in whole cents, less than the 135.00
        # that line states — and says nothing, because no cost basis lives on a
        # split in the book's own currency. The cost basis it was meant for is then
        # left without a balance and opens at its full amount, so a file
        # asking for 60.00 available leaves 100.00 in the book with no error.
        # `cost_basis_cost:` is refused on the same line for the same reason.
        if currency == base_currency():
            raise Exception(
                f'{where} is on a {base_currency()} split, which holds no '
                f'foreign currency for a cost basis to be about — state it on '
                f'the split that does')
        text = str(stated).strip()
        try:
            balance = Fraction(text)
        except (ValueError, ZeroDivisionError) as exc:
            raise Exception(f'{where} is not a number: {text!r}') from exc
        if balance < 0:
            raise Exception(
                f'{where} is negative: {text} — a balance falls only by what a '
                f'sale draws down, and rises only by what an undone sale puts '
                f'back, so it is never below nothing')

        # The same rule a stated `amount:` is held to, and for the same reason:
        # a balance is money, so it has to fit the currency as well as the
        # account. Judged against the account alone, `cost_basis_balance:
        # 100.001` was accepted on a `commodity_scu: 1000` account while
        # `amount: 100.001` was refused on that same account — one decision,
        # two answers, depending on which line of the block stated the figure.
        unit = account.GetCommoditySCU()
        account_commodity = account.GetCommodity()
        # Gated on the commodity being a currency, as the two other copies of
        # this rule are (`stated_money`, `string_to_gnc_numeric`). A security
        # is counted in units, not converted, so its account's own unit is the
        # only authority for how finely it divides — a fund declared
        # `fraction: 100` and kept to thousandths holds 12.345 units, and
        # taking the coarser of the two would call that unholdable. Nothing
        # reaches here with a security today, since a balance on one is
        # refused earlier; three copies of one rule that disagree is how the
        # odd one out drifts into being the reachable one.
        holdable = holdable_unit(account_commodity, unit)
        if (balance * holdable).denominator != 1:
            raise Exception(
                f'{where} states {text} {currency}, which this book cannot '
                f'hold — the smallest unit here is '
                f'{money_text(Fraction(1, holdable), holdable)}')

        amount_text = str(child.props.get('amount', '')).strip()
        if amount_text == RESIDUAL_AMOUNT:
            # What the other splits leave over. `$residual$` states no figure
            # and the split still brings one in, so read off the line's text
            # the check had nothing to compare: 1500.00 stated on a split
            # taking 1000.00 USD was stored, and `fx-balances` offered
            # 1,500.00 USD (measured on 5.10). A residual is in its account's
            # own currency or the transaction is refused, so that currency is
            # the one to resolve it in.
            amount_text = _resolve_residual(directive, account_commodity, root)
        try:
            acquired = abs(Fraction(amount_text))
        except (ValueError, ZeroDivisionError):
            continue        # the amount is checked, and refused, further in
        if balance > acquired:
            raise Exception(
                f'{where} states {money_text(balance, unit)} {currency}, but '
                f'that split brings in {money_text(acquired, unit)} — a cost basis '
                f'cannot have more available than it acquired, and the '
                f'difference would be sellable currency the book never held')


def _check_stated_costs(book, directive, existing_tx=None) -> None:
    """Read every `cost_basis_cost:` in this directive before anything is written.

    Both ways in go through here, or the same file means two things. The cost
    is read back after the commit — where a refusal can no longer undo an edit
    — so one missing its direction would otherwise leave a transaction
    rewritten and its cost basis unopened.

    A cost on a base-currency split is refused rather than stored, because
    nothing will ever read it: such a split establishes no cost basis, so the
    cost is never consulted, and it is almost always on the wrong one of the
    two lines. Checked on the update path alone, this was an error there and
    an inert KVP through `--new`.

    So is a cost on a split the transaction already prices. `cost_of` reads a
    stated cost before deriving one, so the file's figure wins over the
    book's: 9.99 stated beside 135.00 CAD for 100.00 USD is what `fx-balances`
    reports and what every later sale must be valued against. This tool never
    writes that second copy — `record_borrowed_basis` stores a cost only where
    the transaction cannot state one — and a file that writes it is refused
    for the same reason.
    """
    # The currency the transaction will actually be in, which is not always
    # the one the file names. An update states `currency.mnemonic:` only when
    # it means to change it, so a file that omits it leaves the transaction's
    # own — and reading the file alone answered "no base-currency side" for a
    # CAD transaction being edited, letting a stated cost through to be
    # written and then ignored.
    tx_currency = str(directive.metadata.get('currency.mnemonic', '') or '')
    if not tx_currency and existing_tx is not None:
        current = existing_tx.GetCurrency()
        tx_currency = current.get_mnemonic() if current is not None else ''
    root = book.get_root_account()

    def commodity_of(child):
        account = find_account(root, str(child.props.get('account', '')))
        if account is None or account.GetCommodity() is None:
            return None
        return account.GetCommodity().get_mnemonic()

    # What `cost_of` needs to derive a cost: a base-currency figure for the
    # split's own to be read against — either because the transaction is
    # stated in the book's currency, or because a split on a base-currency
    # account sets the rate. The split's figure itself is never missing: one
    # that states no `value:` is valued at its amount, so asking which keys
    # the file typed answered "not priced" for a split the transaction prices
    # at 1, and let a stated cost through to be written and then ignored.
    prices_in_base = tx_currency == base_currency() or any(
        child.type == DirectiveType.SPLIT and commodity_of(child) == base_currency()
        for child in directive.children)

    # Every child is a split: the parser refuses any other line under a
    # transaction.
    for child in directive.children:
        stated = child.metadata.get(COST_BASIS_COST_KEY)
        if stated is None or removes_the_key(stated):
            continue
        account_name = str(child.props.get('account', ''))
        currency = commodity_of(child)
        if currency is None:
            # The account check further in says so plainly, and still before
            # anything is written; guessing a currency here would report a
            # typo'd account as a malformed cost.
            continue
        if currency == base_currency():
            raise Exception(
                f'{COST_BASIS_COST_KEY} on split {account_name!r} is on a '
                f'{base_currency()} split, which holds no foreign currency to '
                f'have a cost — state it on the split that does')
        if prices_in_base:
            raise Exception(
                f'{COST_BASIS_COST_KEY} on split {account_name!r} states '
                f'{str(stated).strip()!r}, but this transaction already prices '
                f'that split — its value over its amount says what the '
                f'{currency} cost, and two answers would disagree. Drop the '
                f'line, or correct the split\'s own figures')
        parse_stated_cost(stated, currency, f'split {account_name!r}')


def _warn_of_a_price_other_than_value_over_amount(split_directive, amount, value,
                                                  where: str) -> None:
    """Say so where a split states a `share_price:` beside both amounts that is not its value divided by its amount.

    GnuCash's transfer dialog takes one amount and then either the rate or the
    other amount. A block may state all three, and every export does, writing
    the price as information. Where it does, the two amounts decide: the price
    held is the value over the amount. A stated price that differs is not
    refused, because the two amounts say what moved, but it is not what the
    book holds either, and the reader is told.
    """
    stated = numeric_to_fraction(_stated_rate(
        split_directive.metadata['share_price'], f'the share_price on split {where!r}'))
    amount_held, value_held = numeric_to_fraction(amount), numeric_to_fraction(value)
    if stated * amount_held == value_held:
        return
    quotient = exact_text(value_held / amount_held) if amount_held else 'no price'
    _echo_note(
        f'warning: the share_price on split {where!r} states '
        f'{split_directive.metadata["share_price"]}, and its value divided by '
        f'its amount is {quotient}: the price is that division')


def _stated_rate(text, what: str) -> GncNumeric:
    """A rate the file states, parsed exactly.

    A rate is not money: it has no smallest unit, and 1.405 CAD/USD is an
    ordinary rate rather than a figure that must reach the cent. Parsing it
    against the currency's fraction truncates it to 1.40, which then values
    45.00 USD at 63.00 CAD instead of 63.23 and leaves the entry short.

    Exact here means exact *as an input*. The rate does not come back as
    written: a split of 45.00 USD valued at 63.23 CAD exports its rate as
    6323/4500 — the value over the amount, 1.405 + 1/9000 — because the value
    had to reach the cent. Observed by importing
    `tests/fixtures/fx_sell_usd_half_cent_residual.txt` and exporting it. So a
    stated rate is what the value is computed from; nothing should expect it
    back verbatim.
    """
    # A point, never a comma, as `stated_money` reads a figure.
    raw = str(text).strip()
    try:
        rate = Fraction(raw)
    except (ValueError, ZeroDivisionError) as exc:
        raise Exception(f'{what} must be a number, got {text!r}') from exc
    return GncNumeric(rate.numerator, rate.denominator)


def _require_no_unplaced_payment_splits(pay_dir, kind, reason, remedy=None):
    """Refuse a payment whose split lines nothing in this path will place.

    A payment block's splits are placed by the cross-currency settlement, which
    is the path that has a realized difference for them to take. Every other
    payment returns before reading them, so a fee written on an ordinary
    same-currency payment — or on one attached with `txn_guid:` — would parse,
    vanish, and be reported as a successful import: a book holding less than
    the file stated, which is the failure this whole feature exists to end.
    """
    unplaced = [child for child in pay_dir.children
                if child.type == DirectiveType.SPLIT]
    if not unplaced:
        return
    accounts = ', '.join(str(child.props.get('account', '?')) for child in unplaced)
    if remedy is None:
        remedy = ('Write the payment as an ordinary transaction — where any '
                  'number of splits is ordinary — and attach it with '
                  '`txn_guid:` / `txn_split_guid:`, or drop the split line(s) '
                  'from the payment block.')
    raise Exception(
        f'this {kind} payment states {len(unplaced)} split line(s) ({accounts}), '
        f'but {reason}, so nothing would place them. {remedy}')


def _settlement_transaction_in(record, lot_before):
    """The transaction a payment just put in this record's lot, or None.

    Identified by not having been there before: `lot_before` is the set of
    transaction guids the lot held when the block started.
    """
    # Asked only after a payment is applied to a posted record, which always has
    # its lot; and a split is always in a transaction.
    for raw in record.GetPostedLot().get_split_list():
        parent = Split(instance=raw).GetParent()
        if parent.GetGUID().to_string() not in lot_before:
            return parent
    return None


def _refuse_a_payment_block_spending_a_cost_basis_balance(record, bank_account, kind, lot_before):
    """A payment block cannot spend foreign cash a cost basis still has a balance for.

    Cash leaving a foreign account is a disposal, and this tool measures every
    foreign disposal against a named cost basis. A payment block has nowhere
    to name one: GnuCash's `ApplyPayment` writes its bank split, so
    `cost_basis_split_guid:` cannot go on it the way an ordinary
    transaction's selling split states it.

    Left alone it goes wrong twice over. The cost basis keeps offering currency the
    account no longer holds — settle a USD invoice into an HKD bank and pay a
    USD bill back out of it, and the account is empty while `fx-balances`
    still reports 1,560.00 HKD available (measured). And the cash goes out
    valued at the payment day's rate rather than at what it cost, so an
    account holding no HKD is left holding a CAD figure whenever the two
    rates differ.

    Asked of every foreign bank, not only one in a third currency: paying a
    USD bill from a USD bank whose cost bases still have a balance goes wrong the
    same way, and that shape is the commoner one. It reaches none of the
    cross-currency arithmetic — `_book_payment_fx_difference` returns early
    when the record and the bank share a currency — so the question has to be
    asked before that.

    Allowed where the account's cost bases have nothing left: there is nothing to
    measure against, which is where every settlement into a fresh account
    starts. The way to spend a cost basis balance is the one every other foreign
    disposal uses — an ordinary transaction whose bank split states its cost basis's guid,
    attached with `txn_guid:` / `txn_split_guid:`.
    """
    # A payment's account always has a commodity:
    # `_refuse_a_payment_account_with_no_commodity` refuses one that has none
    # before anything is applied.
    bank_currency = bank_account.GetCommodity().get_mnemonic()
    if bank_currency == base_currency():
        return
    payment_txn = _settlement_transaction_in(record, lot_before)
    if payment_txn is None:
        # No settlement entry to judge. The callers that need one to exist
        # say so themselves, in their own words.
        return
    account_name = get_account_full_name(bank_account)
    # The bank split `ApplyPayment` wrote, which is always there. No
    # null-account guard. Nothing `ApplyPayment` writes lacks an account, and
    # nothing loaded from a book can either — GnuCash 5.x drops such a
    # transaction while reading the file and 4.x segfaults on it (CLAUDE.md
    # §12), so the guard was agreeing with its sibling about a state neither
    # can meet.
    split = next(split for split in payment_txn.GetSplitList()
                 if get_account_full_name(split.GetAccount()) == account_name)
    spent = numeric_to_fraction(split.GetAmount())
    if spent >= 0:
        # Cash arriving, which opens a cost basis rather than drawing one
        # down. `record_cost_bases` records a cost basis balance on it.
        return
    offered = total_cost_basis_balance_in(bank_account)
    if offered > 0:
        raise Exception(
            f'this {kind} pays '
            f'{_account_money_str(abs(spent), bank_account)} '
            f'{bank_currency} out of {account_name!r}, whose cost bases '
            f'still have {_account_money_str(offered, bank_account)} '
            f'{bank_currency} of balance between them, and spending that '
            f'has to say which cost basis it comes out of. A payment block '
            f'cannot — GnuCash writes its bank split. Write the settlement '
            f'as an ordinary transaction with `{COST_BASIS_SPLIT_KEY}:` on '
            f'the bank split and attach it with `txn_guid:` / '
            f'`txn_split_guid:`')


def _book_payment_fx_difference(record, book, pay_dir, bank_account, is_bill,
                                lot_before, fx_rates=None):
    """Book what a cross-currency settlement realized.

    A USD invoice recognises its revenue at the posting-date rate; settling it
    into CAD months later at another rate is a disposal of that receivable, and
    the difference between what the currency was booked at and its proceeds is
    realized on the settlement date.

    GnuCash values the A/R side of its payment at the settlement rate, so the
    entry balances and the difference disappears — 140.00 CAD of revenue
    against 137.00 CAD received, with nothing to explain the missing 3.00. Here
    the A/R side is valued at the cost basis it settles instead, and the
    difference goes on a split the payment block writes for itself, so the
    entry balances with the gain or loss stated.

    Same shape on the bill side, where settling a payable booked at 140.00 CAD
    for 137.00 CAD of cash is a gain.
    """
    kind = 'bill' if is_bill else 'invoice'
    record_commodity = record.GetCurrency()
    bank_commodity = bank_account.GetCommodity()
    # Above every return in this function, because it needs none of what they
    # bail out over: it reads the bank account's own commodity and the lot,
    # and asks its question of a same-currency settlement — which returns two
    # hundred lines below — as much as of a cross-currency one.
    _refuse_a_payment_block_spending_a_cost_basis_balance(record, bank_account, kind, lot_before)
    # Both are there: a posted record has its currency, and a payment's account
    # has its commodity (`_refuse_a_payment_account_with_no_commodity`).
    record_currency = record_commodity.get_mnemonic()
    bank_currency = bank_commodity.get_mnemonic()
    if record_currency == bank_currency:
        _require_no_unplaced_payment_splits(
            pay_dir, kind,
            f'it settles in the {kind}\'s own currency ({record_currency}) and '
            f'so realizes nothing')
        return

    # The settlement entry is denominated in the base currency, because the
    # realized difference is a figure in it and a split's value is stated in
    # its transaction's currency. Where the bank *is* the base currency its
    # split is free — amount and value are one number. Where it is not, the
    # cash has to be valued, and that needs a rate.
    #
    # `bank_rate` is that rate, or None for a base-currency bank. Refusing the
    # whole shape as "a gain between two foreign currencies is not supported"
    # was the wrong diagnosis: nothing about it is unsupportable, the tool
    # simply had no rate in scope to value the cash with. What it is short of
    # is a number, and it says which one.
    # A record already in the base currency realizes nothing to measure: its
    # receivable holds CAD, and CAD does not appreciate against itself. What
    # the cash cost is a question about the *bank*, not about this invoice,
    # and it is answered where currency is bought — not here.
    #
    # Refused rather than run through: the posting split is base-currency, so
    # `derived_cost_of` answers 1 rather than None and the cost basis bail-out
    # below does not catch it. Measured on a CAD invoice settled into an HKD
    # bank — it reached the drawdown and failed with "state
    # `cost_basis_balance:` on that split", which cannot be done: the
    # importer refuses that key on a CAD split, and the split is written by
    # the posting, so there is no directive to state it on. It had already
    # committed a `cost_basis_split:` pointing at a base-currency split by
    # then, which is itself a thing no file may state.
    if record_currency == base_currency() and bank_currency != base_currency():
        # Raised outright, not through `_require_no_unplaced_payment_splits`:
        # that only speaks when the block states split lines, so a file
        # without a `$residual$` — which is what a reader writes for a
        # settlement that realizes nothing — returned quietly here and skipped
        # everything below, leaving the incoming currency with no available
        # balance and the entry denominated by whatever `ApplyPayment` chose,
        # differently on 3.8 than on 4.x.
        raise Exception(
            f'{kind} {record.GetID()}: this payment settles a '
            f'{base_currency()} {kind} into a {bank_currency} account. Nothing '
            f'is realized — {base_currency()} does not move against itself — '
            f'and what the {bank_currency} cost belongs to that account, '
            f'recorded where the currency was bought, not to this {kind}. '
            f'Settle it from a {base_currency()} account, or record the '
            f'{bank_currency} purchase as its own transaction.')

    # Asked right after `ApplyPayment` on a posted record, which always has its
    # account and its posting.
    posted_account = record.GetPostedAcc()
    posting_txn = record.GetPostedTxn()

    # Posting puts a split on the account the record posts to, so the posting
    # always has one.
    basis_split = next(
        split for split in posting_txn.GetSplitList()
        if get_account_full_name(split.GetAccount()) == get_account_full_name(posted_account))
    basis_cost = cost_of(basis_split)
    if basis_cost is None:
        _require_no_unplaced_payment_splits(
            pay_dir, kind,
            f'the {kind} has no cost in {base_currency()} to measure a '
            f'realized difference against')
        return

    # `bank_rate` is the rate that values the cash, or None where the bank is
    # already the base currency and its split is free — amount and value one
    # number. Asked for *after* the bail-outs above, because a record with no
    # cost basis returns without ever valuing anything: a CAD invoice settled
    # into an HKD account was being refused for want of a rate it would then
    # have discarded.
    #
    # Refusing the whole shape as "a gain between two foreign currencies is
    # not supported" was the wrong diagnosis — nothing about it is
    # unsupportable, the rates simply were not in scope. What it is short of
    # is a number, and it says which one.
    bank_rate = None
    if bank_currency != base_currency():
        pay_date = datetime.strptime(
            pay_dir.metadata['date'], "%Y-%m-%d").date()
        if fx_rates is None:
            raise MissingFxRateError(
                f'this {kind} is in {record_currency} and settles into '
                f'{bank_currency}, so valuing the cash needs the '
                f'{bank_currency}/{base_currency()} rate on {pay_date} — pass '
                f'--fx-rates <file> with that rate in it')
        try:
            bank_rate = fx_rates.rate_fraction(bank_currency, pay_date)
        except MissingFxRateError as exc:
            raise MissingFxRateError(
                f'this {kind} is in {record_currency} and settles into '
                f'{bank_currency}, so valuing the cash needs the '
                f'{bank_currency}/{base_currency()} rate on {pay_date}: {exc}') from exc

    base_commodity = (bank_commodity if bank_rate is None
                      else book.get_table().lookup('CURRENCY', base_currency()))

    payment_txn = _settlement_transaction_in(record, lot_before)
    lot = record.GetPostedLot()
    if payment_txn is None:
        _require_no_unplaced_payment_splits(
            pay_dir, kind,
            f'the payment did not join the {kind}\'s lot, so there is no '
            f'settlement entry to place them on')
        return

    # The payment `ApplyPayment` just made: a split on the bank and one on the
    # posted account, which an overpayment divides into the part in the
    # record's lot and a credit in a lot of its own. Nothing else is on it —
    # the split lines this block states are placed further down — and
    # measured on 5.10 and 3.8, paying beside a credit the owner already held
    # left that credit in its own lot and out of this transaction.
    settled_splits = []
    bank_split = None
    for split in payment_txn.GetSplitList():
        if get_account_full_name(split.GetAccount()) == get_account_full_name(posted_account):
            settled_splits.append(split)
        else:
            bank_split = split

    settled_split = settled_splits[0] if len(settled_splits) == 1 else None
    overpaid_splits = []
    if len(settled_splits) > 1:
        # An overpayment lands two splits on the A/R or A/P account: the part
        # that settles the record, which the record's lot names, and the credit
        # left over, which it does not. Membership is the test — `GncLot`
        # exposes no guid accessor at all, so asking one for its guid raised
        # on every cross-currency overpayment.
        in_lot = ({split_guid(Split(instance=raw)) for raw in lot.get_split_list()}
                  if lot is not None else set())
        for split in settled_splits:
            if split_guid(split) not in in_lot:
                overpaid_splits.append(split)
            else:
                settled_split = split
    # Both are found: the payment joined the record's lot through its split
    # on the posted account, and `ApplyPayment` writes the bank's split beside
    # it.

    units = abs(numeric_to_fraction(settled_split.GetAmount()))

    # Money is held in the currency's smallest unit, so the cost reaches the
    # cent first — through GnuCash's own rounding — and the difference is
    # derived from that rounded figure, which is what lets the entry balance
    # exactly even when the cost basis cost does not divide into cents.
    scu = base_commodity.get_fraction()
    cost_value = numeric_to_fraction(to_money(units * basis_cost, scu))

    # Everything the block says about its own split lines is judged first,
    # because the next thing this does is lower a cost basis. A refusal after
    # that point would leave the cost basis lower than it should be by what the
    # settlement drew, and
    # nothing on this path puts it back — the transaction path pairs its
    # drawdown with `put_back_on_cost_bases`, and here the answer is to have
    # nothing to put back. The checks need only the block and the account
    # tree, so there is no reason for them to run later.
    # Judged against the entry's own currency, which is the base one — a
    # split's value is stated in its transaction's currency, and that is what
    # a `$residual$` line has to be denominated in. Asking for the *bank's*
    # currency was the same thing while the bank was required to be the base
    # currency, and refused a correct CAD residual the moment it was not.
    prepared = _check_payment_split_lines(book, pay_dir, kind, base_currency())

    # Spending a cost basis balance was refused before any of this ran — see
    # `_refuse_a_payment_block_spending_a_cost_basis_balance`, called at the
    # top so the same-currency settlements that return long before here are
    # asked too.

    # The currency has been converted whether or not the rate moved, so the
    # basis is drawn down and the settlement tagged either way. Settling at
    # exactly the booked rate realizes nothing, and only the gain split is
    # skipped — leaving the cost basis untouched there would keep offering USD that
    # is now CAD, and a later sale would book a gain against currency the book
    # no longer holds.
    payment_txn.BeginEdit()
    set_custom_metadata(
        settled_split, {COST_BASIS_SPLIT_KEY: split_guid(basis_split)})
    payment_txn.CommitEdit()
    _draw_down_settled_basis(basis_split, units, kind, record_currency)

    # An invoice settles a receivable, so its side is a credit; a bill settles
    # a payable, so its side is a debit.
    settled_value = -cost_value if not is_bill else cost_value
    bank_value = Fraction(bank_split.GetAmount().num(),
                          bank_split.GetAmount().denom())
    if bank_rate is not None:
        # The cash is not in the entry's currency, so its value is what the
        # rate says it is worth — the one place a non-base bank differs from
        # a base one, which is why everything below reads the same either way.
        bank_value = numeric_to_fraction(
            to_money(bank_value * bank_rate, scu))

    # What the payment overpaid by was received at the rate the payment
    # converted at — the bank's own figure over everything it paid for — not
    # at the rate the record was booked at. Its value counts in the entry like
    # any other: left out, the residual absorbed it and GnuCash scrubbed in an
    # imbalance for the difference.
    #
    # The divisor is every receivable split the payment wrote, and it is not
    # guarded against zero: for it to be zero each of them would have to be,
    # the excess included, and the excess is why there is an overpayment at
    # all. Neither way of driving one to zero reaches here. A 0.00 posting
    # has no cost to measure against, and a payment of nothing joins no
    # lot; both return two guards above — loudly when the block states split
    # lines nothing would then place, silently when it states none and there
    # is nothing to place. Skipping the arithmetic when the sum came out zero
    # would instead leave `overpaid_values` empty and the entry missing the
    # credit, which is the one outcome worth avoiding here.
    overpaid_values = []
    if overpaid_splits:
        total_units = sum((abs(numeric_to_fraction(split.GetAmount()))
                           for split in settled_splits), Fraction(0))
        # The bank split is the whole conversion, because a payment block
        # states nothing else that moved money: a fee is its own transaction,
        # so nothing has been taken out of this figure. That is what keeps a
        # charge out of the rate — 272.00 credited after a 2.00 fee would
        # otherwise price the currency at 272/200 and put a dollar of bank
        # charge into the cost basis of the credit left over.
        received_rate = abs(bank_value) / total_units
        for split in overpaid_splits:
            # Its own name: `units` above is what the settlement drew from the
            # basis, and `_draw_down_settled_basis` is the next thing to use it.
            overpaid_units = abs(numeric_to_fraction(split.GetAmount()))
            value = numeric_to_fraction(
                to_money(overpaid_units * received_rate, scu))
            signed = -value if not is_bill else value
            overpaid_values.append((split, signed))

    # Everything in the entry but the residual itself: the bank, what the
    # settlement consumed at the record's cost, and any credit left over at
    # the rate the payment converted at. Nothing else can be here to add.
    leftover = -(bank_value + settled_value
                 + sum((value for _split, value in overpaid_values), Fraction(0)))
    # `prepared` is the residual and nothing else now, so its emptiness is the
    # question both of these ask: was a residual written, and is there
    # anything for it to take.
    if prepared and leftover == 0:
        raise Exception(
            f'{RESIDUAL_AMOUNT} on this {kind} payment has nothing to take — '
            f'the settlement leaves nothing over')
    if not prepared and leftover != 0:
        raise Exception(
            f'settling this {record_currency} {kind} into {bank_currency} '
            f'realizes '
            f'{_money_str(abs(leftover), base_commodity)} '
            f'{base_currency()} against the '
            f'{exact_text(basis_cost)} '
            f'{base_currency()}/{record_currency} it was '
            f'booked at — add a split to the payment block saying where that '
            f'belongs, e.g. `Income:FX Gain {RESIDUAL_AMOUNT} '
            f'{base_currency()}`')
    # No early return when nothing was realized. There is no gain split to
    # place, but the entry still needs denominating in the base currency and
    # its values restating — and the cash still arrived, so the currency the
    # book now holds still needs a cost basis. Returning here skipped all three
    # exactly when the settlement came out at the rate it was booked at: the
    # one case a reader would least expect to leave money unsellable, and the
    # one shape left denominated differently on 3.8 than on 4.x, which the
    # explicit restatement below exists to prevent.
    settled_amount_numeric = settled_split.GetAmount()
    bank_amount_numeric = bank_split.GetAmount()

    payment_txn.BeginEdit()
    # The realized difference is a figure in the book's currency, so the entry
    # has to be denominated in it: a split's value is stated in its
    # transaction's currency, and GnuCash 3.8 writes the payment in the
    # record's currency (4.x and later use the transfer account's). Left in
    # USD, setting the A/R side's value to a CAD figure rewrites its *amount*
    # instead — the account's commodity being the transaction currency — and
    # the remainder lands in Imbalance-USD. Every value is then restated
    # explicitly, so the entry reads the same on every supported version.
    payment_txn.SetCurrency(base_commodity)
    bank_split.SetAmount(bank_amount_numeric)
    # Amount and value are one number only while the bank *is* the entry's
    # currency. Where the cash is in a third currency its value is what the
    # rate makes it, and writing the amount here instead left GnuCash to
    # scrub in an Imbalance split for the difference — 780.00 HKD entered as
    # 780.00 CAD, against 134.16 of actual value.
    bank_split.SetValue(bank_amount_numeric if bank_rate is None
                        else to_money(bank_value, scu))
    settled_split.SetAmount(settled_amount_numeric)
    # Through GnuCash, not `int(x * scu)`: truncation toward zero puts a
    # half-cent on the wrong side, and the residual is derived from these same
    # figures, so a cent lost here is a cent the entry no longer balances by.
    settled_split.SetValue(to_money(settled_value, scu))
    for split, value in overpaid_values:
        # Valued at what it was received for, so its cost reads back off the
        # split itself — the credit was acquired at the payment's rate, not at
        # the one the record was recorded at.
        split.SetValue(to_money(value, scu))
    for account in prepared:
        # Every one of these is a `$residual$` line, so each takes what the
        # entry has left over. A payment block may state no other split — a
        # figure that moved money is a bank debit and is imported as its own
        # transaction, so that it cannot quietly change the rate the settlement
        # converted at — and `_check_payment_split_lines` returns the accounts
        # to write after refusing everything else.
        numeric = to_money(leftover, scu)
        extra_split = Split(book)
        extra_split.SetParent(payment_txn)
        extra_split.SetAccount(account)
        extra_split.SetAmount(numeric)
        extra_split.SetValue(numeric)
        extra_split.SetMemo(pay_dir.metadata.get('memo', ''))
        # Q-043's `realized_gains_fx` is the sum of the splits that took a
        # residual, and nothing in the saved entry would tell them apart.
        mark_as_having_taken_the_residual(extra_split)
    payment_txn.CommitEdit()

    # Currency this settlement brought in gets a cost basis, exactly as it would
    # arriving by any other route. Settling a USD receivable into an HKD bank
    # puts 780.00 HKD in the book at a cost of 0.172 CAD/HKD, and without this
    # the split established a cost with no balance: `fx-balances` listed it as
    # empty and a later sale naming it was refused for having nothing left —
    # while the same 780 HKD entered as an
    # ordinary transaction was sellable. How the money arrived decided
    # whether the book would let go of it.
    #
    # Nothing to do where the bank is the base currency, which is why this
    # never showed before: `establishes_cost_basis` wants a non-base
    # commodity, so a CAD bank split is not a cost basis at all.
    record_cost_bases(book, payment_txn)


def _draw_down_settled_basis(basis_split, units, kind, record_currency):
    """Take what a settlement converted out of the cost basis's balance.

    Refused rather than driven negative when the cost basis has less left than the
    settlement converts — that state means the same currency was already sold
    elsewhere, which no amount of bookkeeping here can reconcile.
    """
    available = cost_basis_balance_of(basis_split)
    if available is None:
        raise Exception(
            f'cost basis {split_guid(basis_split)} has no balance recorded, '
            f'so settling this {kind} cannot draw it down — to record one, '
            f'state `{COST_BASIS_BALANCE_KEY}:` on that split in an import file')
    if units > available:
        basis_currency = basis_split.GetAccount().GetCommodity()
        raise Exception(
            f'settling this {kind} converts '
            f'{_money_str(units, basis_currency)} '
            f'{record_currency} but cost basis {split_guid(basis_split)} has '
            f'only {_money_str(available, basis_currency)} '
            f'left — that {record_currency} has already been sold against it')
    lower_cost_basis_balance(basis_split, units)


def _payment_exchange_rate(record, bank_account, pay_dir, is_bill):
    """The rate `ApplyPayment` settles this payment at.

    A payment states its `amount:` in the record's own currency, so when the
    money lands in another currency something has to say what that side
    received — 100 USD into a CAD bank could be 137.00 CAD or 139.00. Either
    half may be written:

    - `settled_amount: 137.00` — what actually arrived in (or left) the
      account. This is the figure a bank statement shows, and the rate is
      derived from it;
    - `share_price: "1.37"` — the rate itself, meaning what it means on an
      ordinary split: one unit of the record's currency is worth this many
      units of the account's.

    Both may be stated only if they agree. One of them is required when the
    currencies differ, and both are rejected when they match, where neither
    could mean anything. There is deliberately no fallback to a published rate:
    a payment records what actually happened, and only the payer knows what
    their money converted at. Substituting a mid-market rate would book a
    plausible-but-wrong bank balance and invent a gain that never occurred —
    the same quiet wrongness as the 1:1 default it replaces.
    """
    kind = 'bill' if is_bill else 'invoice'
    record_commodity = record.GetCurrency()
    record_currency = record_commodity.get_mnemonic() if record_commodity else '?'
    bank_commodity = bank_account.GetCommodity()
    # Asked without a fallback, as `stated_money` asks it — this commodity is
    # handed straight to that function, so a `'?'` here only postponed the
    # dereference to somewhere with a worse message.
    bank_currency = bank_commodity.get_mnemonic()
    account_label = get_account_full_name(bank_account)

    raw_rate = pay_dir.metadata.get('share_price')
    declared_rate = '' if raw_rate is None else str(raw_rate).strip()
    raw_settled = pay_dir.metadata.get('settled_amount')
    declared_settled = '' if raw_settled is None else str(raw_settled).strip()

    if record_currency == bank_currency:
        if declared_rate or declared_settled:
            field = 'share_price' if declared_rate else 'settled_amount'
            raise Exception(
                f'payment declares {field}: '
                f'{declared_rate or declared_settled} but the {kind} and '
                f'{account_label!r} are both in {record_currency} — there is '
                f'nothing to convert')
        return GncNumeric(1, 1)

    if not declared_rate and not declared_settled:
        raise Exception(
            f'this {kind} is in {record_currency} but the payment settles into '
            f'{account_label!r}, which is in {bank_currency} — add '
            f'`settled_amount:` to the payment block stating how much '
            f'{bank_currency} actually moved (or `share_price:` if you would '
            f'rather state the rate). Neither is looked up: only the payer '
            f'knows what the payment actually converted at.')

    # The three figures are numbers: `_refuse_a_payment_figure_nothing_can_read`
    # refused anything else before the record was compared.
    amount_str = str(pay_dir.metadata.get('amount', '0')).strip()
    paid_units = Fraction(amount_str)

    rate = None
    if declared_settled:
        settled = Fraction(declared_settled)
        if settled <= 0:
            raise Exception(
                f'payment settled_amount {declared_settled!r} must be positive '
                f'— it is how much {bank_currency} moved, and the direction '
                f'comes from the {kind}, not from a sign')
        # And judged against the bank's currency, because it is a booked
        # amount too: this is the cash that lands on the bank split. Checked
        # only for "parses" and "positive", `137.005` into a CAD bank produced a
        # rate of 137.005/100, the split rounded to 137.00, and the residual
        # was computed from that rounded figure — so the entry balanced and
        # the run said `Errors: 0` about a payment the file did not describe.
        stated_money(declared_settled, bank_commodity,
                      f'the settled_amount on this {kind}',
                      scu=bank_account.GetCommoditySCU())
        if paid_units == 0:
            raise Exception('payment amount must not be zero')
        rate = settled / paid_units

    if declared_rate:
        stated = Fraction(declared_rate)
        if stated <= 0:
            raise Exception(f'payment share_price {declared_rate!r} must be positive')
        if rate is not None and stated != rate:
            raise Exception(
                f'payment declares settled_amount: {declared_settled} and '
                f'share_price: {declared_rate}, but {amount_str} '
                f'{record_currency} at {declared_rate} is '
                f'{_money_str(paid_units * stated, bank_account.GetCommodity())} '
                f'{bank_currency}, not '
                f'{declared_settled} — they must agree')
        # What the rate *reaches* is judged the same way the figure itself is,
        # because it is the same figure: `settled_amount:` and `share_price:`
        # are the two documented spellings of how much of the bank's currency
        # moved, and a rule on one of them is a rule a file walks past by
        # writing the other word. 100 USD at 7.80005 is 780.005 HKD — the
        # split rounded to 780.00 while the residual was computed from the
        # rounded figure, so the entry balanced and the run said `Errors: 0`
        # about a payment the file did not describe.
        #
        # Worse than under the other spelling, because nothing matched it
        # afterwards either: the comparison reads what the file says against
        # what the book holds, 780.005 against 780.00, so the record was
        # judged changed on every import — and a posted one judged
        # changed is unposted, its posting destroyed and its payments
        # orphaned, then rebuilt to be judged again on the next run.
        # Through `exact_text`, because `_money_str` writes at the currency's
        # own places and would hand the check a figure already rounded to the
        # thing being checked for — 780.005 arriving as "780.00", which passes.
        #
        # A rate may be written as a fraction (README's own `10000/14000`), so
        # what it reaches may have no exact decimal either and `exact_text`
        # answers `100/7`. That is the right figure to quote and the refusal
        # reads correctly around it — the label is a noun phrase because the
        # sentence continues "states <figure>", and one ending in a verb printed
        # "which reaches states 100/7 HKD".
        stated_money(exact_text(paid_units * stated), bank_commodity,
                     f"the cash this {kind}'s share_price reaches",
                     scu=bank_account.GetCommoditySCU())
        rate = stated

    # Exact: `1.37` is 137/100, not the nearest binary float.
    return GncNumeric(rate.numerator, rate.denominator)


def _payments_only_added_diff(record, payment_dirs, asked_for_credit=False):
    """Q-015 classifier helper.

    Return (True, added_directives) iff every payment the record already
    holds is one the directive states, and the directive states more besides
    — those are what is being added. Matched by searching rather than by
    position or order: the lot holds cash before credit however a file writes
    them, and a payment may be added anywhere in the file rather than only at
    the end.

    Return (False, []) for any other shape — equal count, directive has
    fewer payments, or any in-place modification of an existing payment.
    """
    pay_splits = _lot_payment_splits(record, asked_for_credit)
    # A credit the file asks for and the record has not taken is one of
    # the things being added, so it counts here rather than in a case of
    # its own: `payment: none` with `auto_apply_credit: true` states no
    # block at all, and read as "nothing added" it fell to the rebuild —
    # measured, the posting went from 27d566ba… to 42d731b8… while every
    # balance came out right.
    # Slots rather than blocks, as the strict comparison counts them: one
    # payment made of several splits accounts for several settlements — and
    # with the book, since names the book cannot resolve account for the one
    # payment recorded from the block instead.
    book = record.GetBook()
    if (len(pay_splits) >= len(payment_slots(payment_dirs, book))
            and not _a_credit_is_being_added(record, asked_for_credit)):
        return False, []

    # Each payment the record already holds must be one the file states,
    # and what the file states beyond them is what is being added. Matched by
    # searching rather than by position: the lot holds cash before credit and
    # a file may write them either way round, so an invoice already settled
    # in part by a credit, with the cash appended below it, had its one
    # credit split compared against the file's cash block — and an ordinary
    # append became an unpost and rebuild.
    claimed, unclaimed = _pair_off_payments(pay_splits, payment_dirs, book)
    if claimed != len(pay_splits):
        return False, []
    # Returned in the order they must be applied — cash first, credit after —
    # so a caller cannot apply them in the order the file happened to write
    # them. Ordering here rather than at each call site: a second caller that
    # forgot would settle the record differently for no reason it states.
    return True, _cash_before_credit(unclaimed)


def _record_consumed_credit(record) -> bool:
    """Q-015: True iff a credit settled part or all of this record.

    Read from what the application wrote on the splits it moved into the
    record's lot, which is the same fact the exporter reads. Worked out from
    the lots instead — a payment touching both another record's lot and a
    leftover credit lot — it was right only while a residual survived, and
    said no for a credit consumed to the last cent.
    """
    return bool(_credit_splits_in_lot(record))


def _invoice_non_payment_matches(invoice, directive: 'PlaintextDirective',
                                 counting_a_credit_request: bool = True) -> bool:
    """True iff every non-payment field of an existing customer invoice
    matches the directive: date_opened, billing_id, notes, custom KVP,
    entries (positional by field), and the posted block (or its absence).
    Used by both the strict-equality classifier and the Q-015 add-only
    classifier — payments are checked separately."""
    md = directive.metadata
    if invoice.GetDateOpened().strftime("%Y-%m-%d") != md['date_opened']:
        return False
    # Which way it posts. Left out of the comparison, a ledger that
    # turned an invoice into a credit note imported as `unchanged` and the
    # book kept posting it the other way round.
    if bool(invoice.GetIsCreditNote()) != _is_a_credit_note(md):
        return False
    if not _record_text_matches(invoice, md):
        return False
    if not _named_custom_metadata_matches(invoice, md, KNOWN_INVOICE_METADATA_KEYS):
        return False

    # Q-015: a file asking for the owner's credit describes a book where it
    # has been applied. The reverse is not a difference: an export of that
    # same book states no flag and states the credit in a payment block
    # instead, which the payment comparison below matches split for split.
    #
    # `counting_a_credit_request` is what tells the two questions apart.
    # Deciding whether a record is *unchanged*, asking for a credit it
    # has not consumed is a difference. Deciding whether a posted invoice
    # may be edited at all, it is not: settling from the owner's credit is
    # a payment, which is the one edit a posted one takes, and read
    # as an ordinary edit it refused `auto_apply_credit: true` on the file
    # that asks for it.
    if counting_a_credit_request and _a_credit_is_being_added(
            invoice, _asks_for_credit(directive)):
        return False

    entry_dirs = [c for c in directive.children if c.type == DirectiveType.INVOICE_ENTRY]
    if not _lines_match_their_blocks(invoice, entry_dirs, is_bill=False):
        return False

    posted_dirs = [c for c in directive.children if c.type == DirectiveType.POSTED]
    has_posted_none = md.get('posted') == 'none'
    is_posted = invoice.GetPostedTxn() is not None
    if has_posted_none and is_posted:
        return False
    if posted_dirs and not is_posted:
        return False
    return not (posted_dirs and is_posted and not _posted_matches_directive(invoice, posted_dirs[0], 'ar_account'))


def _invoice_matches_directive(invoice, directive: 'PlaintextDirective', book) -> bool:
    """Return True iff an existing customer invoice equals the directive (Q-010).

    Compared fields: date_opened, billing_id, notes, custom KVP, entries
    (positional, by field), the posted block (or absence thereof), and
    payments (count + per-payment fields). Mismatch on ANY field returns
    False so the importer falls through to the rebuild + repost path.
    """
    if not _invoice_non_payment_matches(invoice, directive):
        return False
    payment_dirs = [c for c in directive.children if c.type == DirectiveType.PAYMENT]
    return _payments_match_directive(invoice, payment_dirs, _asks_for_credit(directive))


def _is_only_added_payment_diff_invoice(invoice, directive):
    """Q-015 classifier for customer invoices.

    Return (True, added_directives) iff the only difference between the
    existing posted invoice and the directive is `payment:` blocks the
    directive states and the invoice does not yet hold — wherever in the
    file they are written (entries + posted + metadata all match, and every
    payment the invoice holds is one the directive states).

    When True, the caller can apply just the additional payments via
    `ApplyPayment` on the still-posted invoice — no Unpost, no rebuild,
    posting/entry/existing-payment GUIDs preserved.

    Return (False, []) for any other shape — falls through to the
    destructive rebuild path the test suite already covers.
    """
    if invoice.GetPostedTxn() is None:
        return False, []
    # A credit request is not an ordinary edit here either: settling from
    # the owner's credit is a payment, and this is the path that records a
    # payment against an invoice the book has booked. Counted as a
    # difference, `auto_apply_credit: true` failed this classifier and fell
    # to the rebuild — measured, the posting went from 27d566ba… to
    # 42d731b8… while every balance stayed right, which is the harm this
    # release exists to end, reached by the one file that asks for it.
    if not _invoice_non_payment_matches(invoice, directive,
                                        counting_a_credit_request=False):
        return False, []
    payment_dirs = [c for c in directive.children if c.type == DirectiveType.PAYMENT]
    return _payments_only_added_diff(invoice, payment_dirs,
                                     _asks_for_credit(directive))


def _is_only_unpost_diff(invoice_or_bill, directive: 'PlaintextDirective',
                         is_bill: bool) -> bool:
    """Return True iff the *only* difference between the existing record and
    the directive is that existing is posted and the directive says
    `posted: none` — entries, payments, and the rest of the metadata are
    otherwise identical.

    When this holds, the importer can call `Unpost(False)` and stop, instead
    of running the full destroy-and-rebuild path. The win:
    **entry GUIDs are preserved**. A cross-tool external reference to an
    entry by GUID still resolves after the re-import; with the rebuild path
    the entry is destroyed and a brand-new one created.

    Any other field difference returns False, and the caller falls through
    to the full unpost-rebuild-repost path. A `posted:` block or a `payment:`
    block beside `posted: none` never gets here: `import_invoice` and
    `import_bill` refuse either pairing before they ask.
    """
    md = directive.metadata
    is_posted = invoice_or_bill.GetPostedTxn() is not None
    if not is_posted:
        return False
    if md.get('posted') != 'none':
        return False

    # Compare every non-posted field: entries, date_opened, billing_id (inv
    # only), notes, custom KVP. We skip the actual posted/payment portion of
    # the comparison since we already know those differ in the expected way.
    if invoice_or_bill.GetDateOpened().strftime("%Y-%m-%d") != md['date_opened']:
        return False
    # Which way it posts, as the two `*_non_payment_matches`
    # comparisons read it. This path unposts and returns without rebuilding,
    # so a flag it does not compare is a flag it never writes: a file saying
    # "unpost this, and it is an ordinary invoice" was answered `updated`
    # with the book still holding a credit note, and the next export
    # contradicted the file just imported.
    if bool(invoice_or_bill.GetIsCreditNote()) != _is_a_credit_note(md):
        return False
    # Presence, and named keys only — the same rule the two
    # `*_non_payment_matches` comparisons keep, because this one decides
    # whether a `posted: none` edit can take the fast path that preserves the
    # entry guids. Reading an absent key as the empty string, and the slot
    # wholesale, made it permanently false for any record whose block names
    # less than the book holds — so the edit fell through to the full destroy
    # and rebuild, losing the guids this path exists to keep.
    if not _record_text_matches(invoice_or_bill, md):
        return False
    known_keys = _known_bill_keys(directive) if is_bill else KNOWN_INVOICE_METADATA_KEYS
    if not _named_custom_metadata_matches(invoice_or_bill, md, known_keys):
        return False

    entry_type = DirectiveType.BILL_ENTRY if is_bill else DirectiveType.INVOICE_ENTRY
    entry_dirs = [c for c in directive.children if c.type == entry_type]
    return _lines_match_their_blocks(invoice_or_bill, entry_dirs, is_bill)


def _bill_non_payment_matches(bill, directive: 'PlaintextDirective',
                              counting_a_credit_request: bool = True) -> bool:
    """Bill-side counterpart of `_invoice_non_payment_matches` — same
    shape, uses the bill entry getters and AP account."""
    md = directive.metadata
    if bill.GetDateOpened().strftime("%Y-%m-%d") != md['date_opened']:
        return False
    if bool(bill.GetIsCreditNote()) != _is_a_credit_note(md):  # as an invoice
        return False
    if not _record_text_matches(bill, md):
        return False
    if not _named_custom_metadata_matches(bill, md, _known_bill_keys(directive)):
        return False

    # As the invoice side, and for the reason it states.
    if counting_a_credit_request and _a_credit_is_being_added(
            bill, _asks_for_credit(directive)):
        return False

    entry_dirs = [c for c in directive.children if c.type == DirectiveType.BILL_ENTRY]
    if not _lines_match_their_blocks(bill, entry_dirs, is_bill=True):
        return False

    posted_dirs = [c for c in directive.children if c.type == DirectiveType.POSTED]
    has_posted_none = md.get('posted') == 'none'
    is_posted = bill.GetPostedTxn() is not None
    if has_posted_none and is_posted:
        return False
    if posted_dirs and not is_posted:
        return False
    return not (posted_dirs and is_posted and not _posted_matches_directive(bill, posted_dirs[0], 'ap_account'))


def _bill_matches_directive(bill, directive: 'PlaintextDirective', book) -> bool:
    """Return True iff an existing vendor bill equals the directive (Q-010).

    Same shape as `_invoice_matches_directive` but uses the bill-side
    entry getters and AP account.
    """
    if not _bill_non_payment_matches(bill, directive):
        return False
    payment_dirs = [c for c in directive.children if c.type == DirectiveType.PAYMENT]
    return _payments_match_directive(bill, payment_dirs, _asks_for_credit(directive))


def _is_only_added_payment_diff_bill(bill, directive):
    """Q-015 classifier for vendor bills. Symmetric to
    `_is_only_added_payment_diff_invoice`."""
    if bill.GetPostedTxn() is None:
        return False, []
    if not _bill_non_payment_matches(bill, directive,
                                     counting_a_credit_request=False):
        return False, []
    payment_dirs = [c for c in directive.children if c.type == DirectiveType.PAYMENT]
    return _payments_only_added_diff(bill, payment_dirs,
                                     _asks_for_credit(directive))


def _the_residual_states_an_exchange_difference(book, directive, currency) -> bool:
    """Whether a transaction's `$residual$` split states the exchange difference a disposal realized.

    Only in a transaction stated in the book's own currency. In a book keeping
    cost bases, where a split states the cost basis it draws on: that is what
    makes a split a disposal. A book keeping none (Q-049) states none, and there
    a residual beside a split in anything but the book's own currency, another
    currency or a security, is the difference that holding realized, which the
    balance sheet's realized gains are read from, `realized_gains_fx` or
    `realized_gains_other` by what was disposed of.
    """
    if currency is None or currency.get_mnemonic() != base_currency():
        return False
    splits = [child for child in directive.children if child.type == DirectiveType.SPLIT]
    if book_keeps_cost_bases(book):
        return any(_the_pick_a_block_states(child) for child in splits)
    # An account the book has not got is the split's own refusal, further on.
    # Whichever way the split moves: the realized difference is what the file
    # states, and no cost basis decides it.
    root = book.get_root_account()
    accounts = [find_account(root, str(child.props['account'])) for child in splits]
    return any(account is not None and not is_the_books_own_currency(account.GetCommodity())
               for account in accounts)


def _say_what_turning_cost_bases_off_cleared(book) -> bool:
    """Clear every cost basis key of a book the `company` block has just turned to keep none, and say how many splits held one; whether any did (Q-049)."""
    if book_keeps_cost_bases(book):
        return False
    cleared = clear_every_cost_basis(book)
    if cleared:
        _echo_note(
            f'this book keeps no cost bases now (`cost_bases: "off"`), so '
            f'the cost basis keys of {cleared} split(s) were cleared. '
            f'Realized gains stay as the transactions record them.')
    return bool(cleared)


def _echo_note(message: str) -> None:
    """A note to the reader from inside the importer.

    The importer is a service and does not own the terminal, so this is the
    one place that reaches for it — through click if the command line is what
    is running, and silently otherwise.
    """
    try:
        import click
        click.echo(f'  {message}', err=True)
    except Exception:
        pass


#: The transaction's document link: `DocLink` from GnuCash 4.x, `Association` before.
_DOC_LINK_FIELD = 'DocLink' if hasattr(Transaction, 'SetDocLink') else 'Association'


_AS_STATED = object()


def _set_the_doc_link(transaction, value, where: str) -> None:
    """Set a transaction's doc link, and set it to `#None` by handing GnuCash `""`.

    GnuCash's doc link setter ignores `None` and stores `None` for `""`, so
    `#None`, and `$None$` read as `#None`, reach it as `""`.
    """
    _set_a_field(transaction, _DOC_LINK_FIELD, value, where, 'doc_link',
                 setting='' if value is None else _AS_STATED)


def _set_a_field(obj, field: str, value, where: str, key: str, setting=_AS_STATED) -> None:
    """Set a GnuCash field, read it back, and warn where GnuCash keeps something else.

    GnuCash's setters differ in what they do with a value, `None` above all.
    Measured after a save (`tests/research/what_a_gnucash_field_reads_before_it_is_set_probe.py`):
    most ignore `None` and keep the value they had, an account's code and an
    invoice's billing id store `""`, and a transaction's doc link stores `None`
    only for `""`. So what a field holds is what GnuCash kept, and where that
    is not what the block stated, the import says so.

    `where` is the block's line, `key` the key the block states it under.
    `setting` is what GnuCash is handed, where that is not `value` itself.
    """
    getattr(obj, f'Set{field}')(value if setting is _AS_STATED else setting)
    held = getattr(obj, f'Get{field}')()
    if held != value:
        _echo_note(f'⚠ {where}: `{key}: {encode_value_as_string(value)}` was stated, '
                   f'and GnuCash keeps `{key}: {encode_value_as_string(held)}`.')


#: The keys a block is read for outright, so a `KeyError` naming one of them
#: really is a line the writer left out. Collected from the `metadata['…']`
#: reads in this module.
_BLOCK_FIELDS = frozenset({
    'account', 'accumulate', 'action', 'active', 'amount', 'ap_account',
    'ar_account', 'billing_id', 'commodity', 'commodity_scu', 'currency',
    'date', 'date_opened', 'description', 'doc_link', 'due', 'fraction',
    'fullname', 'memo', 'mnemonic', 'name', 'namespace', 'notes', 'price',
    'quantity', 'rate', 'share_price', 'tax_included', 'tax_table', 'taxable',
    'txn_guid', 'type', 'value',
})


def _said_plainly(error: Exception) -> str:
    """An error as a sentence, where the exception alone is not one.

    A required key read outright raises `KeyError`, and a `KeyError` renders
    as the key's own name: the reader was told `invoice "INV-1": 'due'`, which
    says neither that the field is required, nor which block wanted it, nor
    what to write. Every business-object failure passes through here on its
    way to the reader, so the one shape that is not a sentence becomes one.

    Only for a key a block is actually read for. Any `KeyError` at all became
    a claim about the reader's file, so an internal lookup that raised one —
    a guid missing from a map, a currency missing from a rates dict — would
    tell them to add a line their file has no place for. A `KeyError` on
    something else is left as it is: unhelpful, and honestly so.
    """
    if (isinstance(error, KeyError) and error.args
            and error.args[0] in _BLOCK_FIELDS):
        return (f'is missing the required field {error.args[0]!r} — every key '
                f'in the block it belongs to has to be stated')
    return str(error)


class GnuCashImporter:
    """Service for importing plaintext directives to GnuCash"""

    @staticmethod
    def create_commodity(directive: PlaintextDirective, book: Book):
        """
        Create commodity from directive.

        Args:
            directive: PlaintextDirective of type CREATE_COMMODITY
            book: GnuCash book
        """
        if directive.type != DirectiveType.CREATE_COMMODITY:
            raise ValueError(f"Expected CREATE_COMMODITY but got {directive.type}")

        mnemonic = directive.metadata['mnemonic']
        fullname = directive.metadata['fullname']
        namespace = directive.metadata['namespace']
        fraction = int(directive.metadata['fraction'])

        commodity_table = book.get_table()
        commodity = commodity_table.lookup(namespace, mnemonic)
        if commodity is None:
            if namespace.upper() == 'CURRENCY':
                # GnuCash fills the CURRENCY namespace from its own ISO 4217
                # table and serialises a currency *without* `<cmdty:name>` or
                # `<cmdty:fraction>`, expecting to look both up when the file
                # is read back. A code the table does not have leaves it
                # nothing to look up: the book saves, and reloading it reports
                # `Syntax error in Xml File` and yields an empty book.
                #
                # Refused here rather than at save, because by then the
                # accounts and transactions are built and the summary has
                # counted them — measured on GnuCash 5.10, an import of such a
                # file reported `Errors: 0`, said "Changes saved", and left a
                # file that every later command read as empty.
                raise Exception(
                    f'commodity {mnemonic!r} is in the CURRENCY namespace but '
                    f'is not an ISO 4217 code. GnuCash has no such thing as a '
                    f'non-ISO currency: it writes currencies without a name or '
                    f'a fraction and looks them up by code when reading the '
                    f'book back, so this one would save and then fail to load. '
                    f'Anything that is not an ISO currency is a security — a '
                    f'stock or a fund — and lives in a namespace of its own '
                    f'(`namespace: "FUND"`, an exchange like `"NASDAQ"`, or '
                    f'any name you choose), where GnuCash writes the name and '
                    f'the fraction into the file and can read them back.')
            commodity = GncCommodity(book, fullname, namespace, mnemonic, f'{namespace}.{mnemonic}', fraction)
            commodity_table.insert(commodity)
            logging.debug(f"Created commodity {namespace}.{mnemonic}")
            # What the book did about it: `'created'`, `'updated'`, or `None`
            # for nothing. Counted rather than the declarations, because every
            # re-imported export declares every commodity it holds and most of
            # them are already there — and told apart from an update, because
            # GnuCash disagrees with itself about ISO fractions across
            # versions (KRW is 100 before 5.15 and 1 after), so a book moved
            # between two supported distros changes a fraction on every run,
            # forever. Reported as a creation that reads as a book gaining a
            # commodity it already had. Both are changes, so both still say
            # there is something to save.
            return 'created'
        else:
            # Honor the user's declared fraction even when the commodity is
            # already in the book. This matters for non-CURRENCY commodities
            # the user has fully under their control (stocks, points, custom
            # units) and for re-imports that adjust the fraction. For ISO
            # 4217 CURRENCY commodities, GnuCash 5.15+ subsequently
            # normalises the fraction back to its ISO value on save (e.g.
            # KRW → 1) — that is upstream behaviour, not ours; the in-memory
            # value still matches the user during the import session.
            if commodity.get_fraction() != fraction:
                # What the book will still hold after this session, remembered
                # before it is overwritten. A declared fraction is applied so a
                # book moved between two GnuCash versions stays the book it
                # was — the yen and the won are shipped differently across
                # supported distros — but for an ISO currency GnuCash writes
                # the code and looks the fraction up again on the way back in,
                # so a *finer* one lives only as long as the import.
                #
                # While it lived it was also what the amount rule read, which
                # made it a rule a file could widen its way past: `fraction:
                # 1000` for CAD beside `Expenses:Fuel 1.819 CAD` imported with
                # `Errors: 0` and saved, and the reopened book — CAD a
                # hundredth again, the split sub-cent — was refused by `export`
                # with nothing inside this tool able to correct it. Measured:
                # import exited 0, export of what it wrote exited 1.
                #
                # So the declaration still applies, and `stated_money` judges
                # against this instead.
                #
                # First value wins. One file declares a commodity once, so
                # this normally records once — but a run may import more than
                # one file into a book, and by the second the commodity
                # already holds what the first restated it to. Recording
                # again would remember that as the book's own.
                if (namespace or '').upper() == 'CURRENCY':
                    _PERSISTED_CURRENCY_FRACTION.setdefault(
                        mnemonic, commodity.get_fraction())
                commodity.set_fraction(fraction)
                logging.debug(
                    f"Commodity {namespace}.{mnemonic} exists; fraction set "
                    f"to {fraction}")
                # Said apart, because the two questions have different
                # answers here: what the run changed, and whether the book
                # needs writing. GnuCash writes an ISO currency without a
                # fraction and looks it up by code when reading the book back
                # — the paragraph above says so — so this fraction is a
                # session value the file never keeps, and saving cannot make
                # the mismatch go away. Counted as a reason to save, an
                # unchanged ledger rewrote the book on every run and left a
                # timestamped backup each time, forever, because the next run
                # found exactly the same difference. A book moved between
                # two supported distros meets that by itself, since GnuCash
                # disagrees with itself about KRW.
                #
                # Still reported, because it is what the run did and a reader
                # moving a file between versions needs to see it.
                # Cased the way the ISO refusal above cases it, so the two
                # tests of the same namespace cannot disagree.
                return ('updated' if (namespace or '').upper() != 'CURRENCY'
                        else 'updated-in-session')
            logging.debug(f"Commodity {namespace}.{mnemonic} already exists")
        return None

    @staticmethod
    def create_account(directive: PlaintextDirective, book: Book) -> bool:
        """
        Create account from directive.

        Args:
            directive: PlaintextDirective of type OPEN_ACCOUNT
            book: GnuCash book

        Returns:
            Whether the book gained an account. An `open` for one it already
            holds changes nothing, and counting it as created said the run had
            done something it had not: re-importing an unchanged ledger
            reported every account in the file, and the caller reads that
            count to decide whether to save, so it saved.
        """
        root_account = book.get_root_account()
        account = Account(book)
        account_fullname = directive.props['account']
        # Every part of the path is an account, and an account needs a name.
        # `open ""` was created as a nameless account under the root and
        # counted like any other, and `open Assets::Savings` was refused for a
        # parent account it could not find, which sends a reader looking in
        # the book for what is missing from the line.
        parts = account_fullname.split(':')
        if all(not part.strip() for part in parts):
            raise ValueError(
                f"an account needs a name, and {account_fullname!r} has none")
        if any(not part.strip() for part in parts):
            raise ValueError(
                f"an account needs a name, and {account_fullname!r} has an empty part")
        account_type_str = directive.metadata['type']
        # Resolve the type up front: an unrecognised string fails clearly here,
        # before the account is attached to the tree, instead of leaving a
        # half-created INVALID-typed account (which silently drops off reports).
        if account_type_str not in ACCT_TYPE_MAP:
            raise ValueError(
                f"Unknown account type {account_type_str!r} for {account_fullname!r}. "
                f"Supported types: {', '.join(sorted(ACCT_TYPE_MAP))}.")
        account_type = ACCT_TYPE_MAP[account_type_str]
        account_names = account_fullname.split(':')
        account_name = account_names[-1]
        parent_account_names = account_names[0:-1]

        commodity_table = book.get_table()

        # Read as words, like every other flag a ledger states. The exporter
        # writes `#True`/`#False`, which `decode_value_from_string` knows; a
        # person writes `true`/`false`, which it does not, so a bare `false`
        # arrived as the *string* `'false'` and SWIG refused the account
        # outright — "Python object passed to a gboolean argument was not
        # True or False", with the account then missing from the book and
        # everything naming it failing after it.
        placeholder = _a_yes_or_no(
            directive.metadata.get('placeholder', 'false'),
            'placeholder', 'an open block')
        code = directive.metadata.get('code', "")
        description = directive.metadata.get('description', "")
        tax_related = _a_yes_or_no(
            directive.metadata.get('tax_related', 'false'),
            'tax_related', 'an open block')
        namespace = directive.metadata['commodity.namespace']
        mnemonic = directive.metadata['commodity.mnemonic']

        commodity = commodity_table.lookup(namespace, mnemonic)
        if commodity is None:
            raise Exception(f'Cannot find commodity ({namespace}, {mnemonic}) '
                          f'when trying to create account {account_fullname}')
        account.SetCommodity(commodity)

        parent = root_account
        for name in parent_account_names:
            parent = parent.lookup_by_name(name)
            if parent is None:
                raise Exception(f'Cannot find parent account {name} of {account_fullname}')

        # An `open` for an account the book already has is a no-op — found by
        # name under the same parent, and the block never read. That is what
        # README states beside the set/clear/absent rule, and what
        # `test_an_empty_key_on_an_account.py` pins: an `open` creates an
        # account or does nothing, so nothing in it can change one.
        if parent.lookup_by_name(account_name) is not None:
            logging.debug(f"Account {account_fullname} already exists, skipping")
            return False

        # Built first and attached last, so a refusal leaves the book as it
        # found it. An account is refused for things only knowable while it is
        # being built — a `guid:` another object already holds, a guid that is
        # not one, a `commodity_scu:` the setter will not take — and attached
        # before those were applied it stayed in the tree without them.
        #
        # On the `--include-business-objects` path that was silent as well as
        # wrong: the pre-pass leaves reporting to the transaction pass, and the
        # transaction pass found the account already there and had nothing to
        # report. `Errors: 0`, exit 0, and a book holding an account that had
        # been refused — where the same file without the flag said so and
        # exited 1.
        account.SetName(account_name)
        account.SetType(account_type)
        account.SetPlaceholder(placeholder)
        _set_a_field(account, 'Code', code, repr(directive.line.strip()), 'code')
        _set_a_field(account, 'Description', description, repr(directive.line.strip()),
                     'description')
        account.SetTaxRelated(tax_related)

        # Through the same filter every other block uses. Read as "not None",
        # `department: ""` was stored on an account as an empty key and
        # written back out by the exporter for good — one spelling meaning
        # "remove this" on six kinds of block and "store an empty string" on
        # the seventh, with no spelling at all that took a custom key off an
        # account. README states the rule once, for the whole format.
        custom_meta = _custom_keys_to_store(
            directive.metadata, KNOWN_ACCOUNT_METADATA_KEYS)
        if custom_meta:
            set_custom_metadata(account, custom_meta)

        if 'commodity_scu' in directive.metadata:
            commodity_scu = directive.metadata['commodity_scu']
            account.SetCommoditySCU(commodity_scu)

        # Last but for the attach, because claiming a guid registers the
        # account in the book's collection whether or not it is ever attached.
        # Claimed before the rest of the build, a refusal further down left the
        # guid taken, and the pass that retried the same directive reported a
        # collision with an account the book does not contain — quoting a guid,
        # where the line at fault was the one the setter refused.
        #
        # The exporter emits `guid:` on every `open` so an account keeps its
        # identity across a round trip; without honouring it the importer would
        # mint a fresh one and the guids would drift on every trip.
        declared_guid = directive.metadata.get('guid')
        if _states_a_guid(declared_guid):
            _set_object_guid(book, account, 'account', account_fullname,
                             _normalise_guid(declared_guid))

        parent.append_child(account)
        logging.debug(f"Created account {account_fullname}")
        return True

    @staticmethod
    def create_transaction(directive: PlaintextDirective, book: Book,
                           entered: Optional[datetime] = None) -> 'Transaction':
        """
        Create transaction from directive.

        Args:
            directive: PlaintextDirective of type TRANSACTION
            book: GnuCash book
            entered: the moment the transaction is entered at, which GnuCash
                orders a day's transactions by after `num`; the current time
                when it is None

        Returns:
            The newly created GnuCash Transaction object (after CommitEdit).
            Raises on any error (e.g. missing account) — never returns None.
        """
        # Before the transaction exists, so a figure or a character that cannot
        # be used refuses the file rather than the book — the same checks, and
        # the same answers, as the update path makes.
        _refuse_a_split_on_an_account_with_no_commodity(book, directive)
        refuse_a_cost_basis_key_where_none_is_kept(book, directive)
        _check_stated_costs(book, directive)
        _check_stated_balances(book, directive)
        _refuse_a_lot_owner_naming_no_customer_or_vendor(directive)
        _stated_txn_type(directive)
        # Every split rather than each in its turn: a split further down the
        # list can have opened an owner lot by the time a later one is refused
        # (`gnc_lot_new` + `xaccAccountInsertLot`, which the transaction's
        # rollback does not undo), leaving an empty lot behind on a file that
        # landed nothing. Beside the others here, so a file this refuses has
        # not so much as had a transaction allocated for it. The update arm
        # scans in the same place for the same reasons.
        refuse_a_stated_orphan_mark(
            directive.metadata,
            f'the transaction dated {directive.props.get("date", "?")}')
        refuse_a_stated_brought_in(
            directive.metadata,
            f'the transaction dated {directive.props.get("date", "?")}')
        for split_directive in directive.children:
            refuse_a_stated_orphan_mark(
                split_directive.metadata,
                f'the split on {split_directive.props.get("account", "?")!r}')
            refuse_a_stated_brought_in(
                split_directive.metadata,
                f'the split on {split_directive.props.get("account", "?")!r}')

        root_account = book.get_root_account()
        stated_balance_splits = []
        # Everything the build can refuse takes the transaction with it: an
        # account that is not there, a commodity the book does not have, a
        # `split_guid:` by its old name, and every figure `stated_money`
        # judges. Splits are attached one at a time, so a refusal on the
        # second line lands with the first already on the transaction — and
        # abandoning it there leaves that entry in the open book for
        # duplicate matching, balances and cost bases to find. Measured: the
        # phantom is in the session's query results, and absent from the file
        # it saves, because GnuCash writes no transaction whose edit was
        # never committed.
        with transaction_under_construction(book) as transaction:
            commodity_table = book.get_table()

            # Get transaction currency
            namespace = directive.metadata.get('currency.namespace', 'CURRENCY')
            if 'currency.mnemonic' in directive.metadata:
                mnemonic = directive.metadata['currency.mnemonic']
                commodity = commodity_table.lookup(namespace, mnemonic)
            else:
                # Get currency from first split account
                split_directive: PlaintextDirective = directive.children[0]
                split_account_name = split_directive.props['account']
                split_account = find_account(root_account, split_account_name)
                if split_account is None:
                    raise Exception(f'Account {split_account_name!r} not found '
                                  f'when trying to determine currency for transaction {directive.line}')
                commodity = split_account.GetCommodity()
                mnemonic = commodity.get_mnemonic()

            if commodity is None:
                raise Exception(f'Cannot find commodity ({namespace}, {mnemonic}) '
                              f'when trying to create transaction {directive.line}')
            transaction.SetCurrency(commodity)

            date_str = directive.props['date']
            tx_num = directive.props['tx_num']
            tx_desc = directive.props['tx_desc']

            if tx_num is not None:
                transaction.SetNum(tx_num)
            if tx_desc is not None:
                transaction.SetDescription(tx_desc)

            if 'doc_link' in directive.metadata:
                _set_the_doc_link(transaction, directive.metadata['doc_link'],
                                  repr(directive.line.strip()))

            if 'notes' in directive.metadata:
                notes = directive.metadata['notes']
                transaction.SetNotes(notes)

            # Q-032: re-apply the book-closing flag so a roundtrip doesn't
            # un-close the books (the exporter emits `closing: #True` on
            # closing entries).
            _closing = directive.metadata.get('closing')
            if _closing is not None and _a_yes_or_no(
                    _closing, 'closing', 'a transaction block'):
                xaccTransSetIsClosingTxn(transaction.instance, True)

            _restore_txn_type(transaction, directive)

            transaction.SetDateEnteredSecs(entered or datetime.now())
            date = datetime.strptime(date_str, '%Y-%m-%d')
            transaction.SetDatePostedSecsNormalized(date)

            # Q-035: a split may write `$residual$` in place of an amount and
            # take what the others leave over — how an FX gain or loss is
            # stated.
            residual_amount_str = _resolve_residual(
                directive, commodity, root_account)

            # One exchange difference per transaction, however the file claims
            # it. Asked after `_resolve_residual` so that two `$residual$`
            # splits keep the refusal that says they cannot be resolved; what
            # is left for this are the spellings that resolve and are not both
            # true — two stated keys, or a key stated beside a token.
            refuse_two_splits_taking_the_residual(directive, root_account)

            # `$residual$` is available on any transaction, not only a currency
            # disposal: one split may write it in place of an amount and take
            # what the others leave over, wherever it is written. Only the ones
            # standing for an exchange difference belong in `realized_gains_fx`,
            # so the mark below goes on a residual split only where this
            # transaction disposes of foreign currency against a cost basis and
            # is stated in the book's own currency. Marking every residual put a
            # Canadian rent line on the sheet as an exchange loss, and in a
            # transaction stated in US dollars it added a US dollar figure in and
            # labelled it Canadian.
            residual_states_an_fx_difference = _the_residual_states_an_exchange_difference(
                book, directive, commodity)

            # Create splits, kept in the order the block writes them, which is
            # what a position in the file counts (Q-050).
            made = []
            for child in directive.children:
                split_directive: PlaintextDirective = child
                split_account_str = split_directive.props['account']
                split_account = find_account(root_account, split_account_str)

                if split_account is None:
                    raise Exception(f'Account {split_account_str!r} not found '
                                  f'when trying to create transaction split {directive.line}')

                split_account_currency = split_account.GetCommodity()

                split_amount_str = split_directive.props['amount']
                if str(split_amount_str) == RESIDUAL_AMOUNT:
                    # Computed, not stated — and exact by construction, since
                    # it is the difference between figures the currency already
                    # holds (see `_resolve_residual`). It never reaches the
                    # stated-amount check, which would otherwise blame the
                    # writer for a figure they never wrote.
                    amount = to_money(Fraction(str(residual_amount_str)),
                                      split_account_currency.get_fraction())
                else:
                    amount = stated_money(
                        split_amount_str, split_account_currency,
                        f'the amount on split {split_account_str!r}',
                        scu=split_account.GetCommoditySCU())

                split = Split(book)
                made.append(split)
                split.SetParent(transaction)
                split.SetAccount(split_account)
                split.SetAmount(amount)
                if 'share_price' in split_directive.metadata:
                    share_price = _stated_rate(
                        split_directive.metadata['share_price'],
                        f'the share_price on split {split_account_str!r}')
                    split.SetSharePrice(share_price)

                if 'value' in split_directive.metadata:
                    value_str = split_directive.metadata['value']
                    value = stated_money(
                        value_str, commodity,
                        f'the value on split {split_account_str!r}')
                    split.SetValue(value)
                    if 'share_price' in split_directive.metadata:
                        _warn_of_a_price_other_than_value_over_amount(
                            split_directive, amount, value, split_account_str)
                elif 'share_price' not in split_directive.metadata:
                    split.SetValue(amount)
                # else: `SetSharePrice` above already valued the split at
                # amount × price, rounded by the engine to the transaction
                # currency's smallest unit. Overwriting that with the amount
                # would value 45.00 USD at 45.00 CAD and leave the rate
                # reading 1.

                if 'action' in split_directive.metadata:
                    _set_a_field(split, 'Action', split_directive.metadata['action'],
                                 repr(split_directive.line.strip()), 'action')

                if 'memo' in split_directive.metadata:
                    split.SetMemo(split_directive.metadata['memo'])

                # Q-016: a split that declares its own GUID uses `guid:`
                # (the same convention used at the transaction, customer,
                # invoice, vendor, and taxtable level). The previous Q-016
                # prerelease used `split_guid:` here; reject the legacy name
                # loudly rather than let it silently become a custom KVP slot
                # while the split is auto-assigned a fresh GUID.
                if split_directive.metadata.get('split_guid'):
                    raise Exception(
                        'split_guid: is no longer accepted on a split — '
                        'rename to guid: (a split identifies itself with '
                        '`guid:`, matching the transaction-level `guid:`)'
                    )

                # Q-016: honour declared `guid:` on the split so business-
                # object payment blocks (or any other downstream reference)
                # can look this split up by GUID — critical for the
                # multi-invoice-1-bank-tx case.
                # A guid nothing can parse refuses, as it does on the update
                # path and on every other block that states one. Dropped,
                # the split was created under a guid GnuCash minted and the
                # export then contradicted the file that made it — and the
                # spelling that gets here is an all-digit guid with its
                # quotes off, which the parser hands over as a number.
                split_declared_guid = split_directive.metadata.get('guid')
                if _states_a_guid(split_declared_guid):
                    _set_object_guid(book, split, 'split',
                                     split_account_str,
                                     _normalise_guid(split_declared_guid))


                # Per-split owner KVP `lot_owner: kind:id[:guid]`. An AR/AP
                # split sitting in an owner's business lot (no invoice) holds
                # it. On import we JOIN the owner's open lot this split reduces
                # (a credit clearing — refund / vendor bad debt / customer
                # forfeit, decided by the counter split's account) or CREATE a
                # new lot (an orphan payment reconstructed — restoring the
                # GnuCash txn-type heuristic's 'P' arm of "lot with owner, no
                # invoice" — or a fresh credit origin). The trailing guid, when
                # present, is authoritative: a mismatch is a hard error. Runs
                # before CommitEdit; the lot only needs the split parented +
                # valued, both already done above. See
                # _attach_lot_owner_split / _parse_lot_owner.
                _lot_owner_str = split_directive.metadata.get('lot_owner', '')
                # Read whether or not there is an owner beside it, so a
                # `lot_guid:` on its own is refused rather than ignored.
                _lot_guid = _the_lot_guid_stated(split_directive.metadata)
                if _lot_owner_str:
                    # A customer or a vendor: any other `lot_owner:` was
                    # refused before the transaction was built.
                    _lo_kind, _lo_id, _lo_guid = _parse_lot_owner(_lot_owner_str)
                    _attach_lot_owner_split(
                        book, split, split_account,
                        _lo_kind, _lo_id, _lo_guid, _lot_guid)

                # Store any non-standard split metadata as KVP slots
                custom_split_meta = _custom_keys_to_store(
                    split_directive.metadata, KNOWN_SPLIT_METADATA_KEYS)
                if custom_split_meta:
                    set_custom_metadata(split, custom_split_meta)

                # Which split took the residual is the one thing a saved
                # transaction cannot be asked again, and Q-043's
                # `realized_gains_fx` is the sum of these. Income and expense
                # only: a residual balancing onto a bank moved money rather
                # than measuring a difference.
                #
                # **Marked after the slot write above, never before it.**
                # `set_custom_metadata` replaces the whole `plaintext_metadata`
                # slot, and the mark lives in that slot, so a residual line
                # holding a custom key of its own — `department: "ops"` under
                # `Income:FX Gain $residual$ CAD` — had its mark written and
                # then overwritten by the very next statement. Measured: that
                # sale stated `realized_gains_fx: 0.00 CAD` with a working of
                # `nothing`, where the same sale without the key states 100.00
                # and lists it. Nothing reported it, and the export writes the
                # figure the residual resolved to rather than the token, so the
                # ledger that book writes could not put the mark back either.
                # Marking here merges into what was just stored,
                # `mark_as_having_taken_the_residual` reading the slot before
                # it writes.
                if (str(split_amount_str) == RESIDUAL_AMOUNT
                        and residual_states_an_fx_difference
                        and takes_an_exchange_difference(split_account)):
                    mark_as_having_taken_the_residual(split)

                # Q-035: a file that states a cost basis's balance is
                # stating it net of every sale in that file, so those sales must
                # not lower it again on re-import. Collected here and noted only
                # once the transaction is committed — the note is module state
                # that no rollback undoes, and it should not outlive the cost basis
                # it describes. No file can be written that tells the two
                # orderings apart: a lost transaction takes its splits' guids
                # with it, so the sales below it are refused for stating a cost basis
                # the book does not have
                # (test_a_balance_stated_on_a_lost_transaction_reaches_no_later_sale).
                #
                # A figure that will not read is refused earlier, by
                # `_check_stated_balances`, so nothing malformed reaches this
                # — `60,00` for `60.00` never gets as far as being noted.
                #
                # What is asked here is the other half: the file must have
                # stated it. A split can hold a balance the *book* recorded on it,
                # and noting that would tell the sales below to leave a cost basis
                # alone on the strength of a figure the file never mentioned.
                if (COST_BASIS_BALANCE_KEY in split_directive.metadata
                        and has_cost_basis_balance(split)):
                    stated_balance_splits.append(split)

            # Once every split has its guid: a position may point at a split
            # written below it in the same block.
            replace_the_positions_with_their_guids(directive, made)

            # Store any non-standard metadata as KVP slots
            custom_tx_meta = _custom_keys_to_store(
                directive.metadata, KNOWN_TX_METADATA_KEYS)
            if custom_tx_meta:
                set_custom_metadata(transaction, custom_tx_meta)

        for split in stated_balance_splits:
            note_stated_balance(split)

        # Q-016: honour the declared `guid:` on a standalone tx so a
        # subsequent invoice/bill `payment: txn_guid:` block can find
        # this tx by GUID. Without this, GnuCash auto-assigns a fresh
        # GUID and roundtrip-into-fresh-book is broken.
        # Refused rather than dropped, as a split's is one line down and a
        # line's is in the invoice and bill blocks: a transaction created under a
        # guid GnuCash minted is the one the next export names, and a
        # transaction's guid is what `txn_guid:` and `posted_txn_guid:`
        # resolve against, so losing it costs more than losing a split's.
        declared_guid = directive.metadata.get('guid')
        if _states_a_guid(declared_guid):
            _set_object_guid(book, transaction, 'transaction',
                             directive.metadata.get('tx_desc', '<tx>'),
                             _normalise_guid(declared_guid))

        # Q-035: a split that picks another split's cost basis is checked
        # against that cost basis's balance and lowers it; a split that
        # brings foreign currency in opens a cost basis of its own. Both run after
        # CommitEdit, where the splits are readable as book state — so a sale
        # this refuses is undone here rather than left in the book: the import
        # reports the error per transaction and goes on with the rest of the
        # file, which would otherwise save a sale the ledger just rejected.
        # What the picks drew is put back with the transaction. Nothing the
        # file can state reaches this point unchecked — a stated cost is parsed
        # before the transaction is created and every pick is validated before
        # the first balance moves — so what is left to fail in `record_cost_bases`
        # is the engine itself: the lot query behind `_is_prepayment`, and the
        # KVP writes that open a cost basis. A drawdown outliving its transaction
        # would leave a cost basis reading 60.00 USD available with nothing in the
        # book that took the other 40, so the two are undone together.
        # `apply_cost_basis_picks` checks every balance before it lowers the
        # first, so its own loop cannot stop part-way; putting back what it
        # drew is tested in
        # tests/unit/services/test_cost_basis_drawdown_is_reversible.py.
        #
        # None of it in a book that keeps no cost bases (Q-049): no disposal
        # is asked which cost basis it draws on, no refusal built on them
        # runs, and nothing is recorded.
        if not book_keeps_cost_bases(book):
            logging.debug(f"Created transaction on {date_str}")
            return transaction
        taken = {}
        try:
            # First, because every check below reads what each split moves on
            # each side, and a split whose account crosses zero moves both.
            mark_what_arrives_past_zero(transaction)
            refuse_a_transfer_sharing_a_transaction(transaction)
            refuse_a_disposal_that_states_no_cost_basis(book, transaction)
            refuse_a_disposal_of_two_kinds_at_once(transaction)
            # Before the draws are checked, so a split drawing on the
            # currency its own transaction brings in finds that cost basis
            # open (Q-050).
            open_the_cost_bases_its_own_splits_draw_on(transaction)
            taken = apply_cost_basis_picks(book, transaction)
            refuse_a_difference_no_split_can_state(book, transaction)
            move_the_cost_to_what_it_bought(book, transaction)
            record_cost_bases(book, transaction)
        except Exception as refused:
            message = None
            try:
                # Read while the splits still exist: the ways to write a spend
                # that stated no cost basis are written in the file's own positions.
                if isinstance(refused, SpendStatingNoCostBasisError):
                    message = the_ways_to_write_it(refused, directive, made, book)
            finally:
                # Whatever reading them does, the transaction goes. An error
                # working them out is a defect in that code, and is raised as
                # itself rather than hidden behind the refusal it was reading.
                transaction.BeginEdit()
                transaction.Destroy()
                transaction.CommitEdit()
                # A cost basis this transaction opened goes with it, and
                # destroying it writes no balance.
                cost_bases_changed()
                put_back_on_cost_bases(book, taken)
            if message:
                raise Exception(message) from refused
            raise

        logging.debug(f"Created transaction on {date_str}")
        return transaction

    @staticmethod
    def update_transaction(existing_tx, directive: PlaintextDirective, book: Book) -> None:
        """
        Update an existing GnuCash transaction in-place from a plaintext directive.

        The transaction's GUID is preserved — the transaction object is modified,
        not replaced. This makes the export→edit-plaintext→re-import cycle stable
        across multiple runs: the same GUID is always present, so subsequent imports
        with UPDATE strategy will keep updating the same transaction instead of
        creating duplicates.

        All scalar fields (description, date, num, doc_link, notes, currency)
        and splits are updated to match the directive.

        **A block updates the split its `guid:` matches.** A block stating one
        the transaction holds on another account moves that split to the
        account the block states, keeping its identity; position decides
        only among the blocks that state no guid, within one account — which
        is what tells a meal from a tip when both are on `Expenses:Dining`
        and neither block states its split. Splits no block states are
        removed, and blocks stating no existing split are created; a split
        in a lot is refused rather than moved or removed either way, being
        an invoice's or bill's settlement or an owner's credit.

        Args:
            existing_tx: GnuCash Transaction object to update
            directive:   PlaintextDirective of type TRANSACTION containing new values
            book:        GnuCash Book (required to create new Split objects)

        Raises:
            ValueError: If a split account named in the directive cannot be found
        """
        if directive.type != DirectiveType.TRANSACTION:
            raise ValueError(f"Expected TRANSACTION but got {directive.type}")

        # An edit can remove a split that was a cost basis, and removing one
        # writes no balance.
        cost_bases_changed()

        # An account the book has not got, before anything is asked about the
        # transaction. The cost basis refusal below reads a block's figures as
        # an edit, so a misspelled account on a transaction holding a cost basis
        # was told to delete the transaction and import it again, and the fresh
        # import then said the account was not found.
        for child in directive.children:
            if find_account(book.get_root_account(), child.props['account']) is None:
                raise ValueError(f"Account not found: {child.props['account']}")

        # Q-035: a transaction that touches a cost basis is not edited in
        # place. The checks that govern a sale — that a cost basis has the currency
        # it is being sold, that the cost basis is lowered by what the sale takes —
        # run over a transaction's splits once they are book state, and an
        # in-place edit has already overwritten what the old amounts drew
        # before anything can be re-checked. Editing this way accepted a sale
        # of 400.00 USD against a cost basis holding 60.00, reported `Updated: 1`,
        # and left the cost basis still reading 60.00.
        #
        # Deleting the transaction and importing it afresh is the supported
        # route and reaches the same end state: deleting a sale puts back on the
        # cost basis exactly what that sale drew, and the new import runs every
        # check. That is what this refusal points at.
        _refuse_a_split_on_an_account_with_no_commodity(book, directive)
        refuse_a_cost_basis_key_where_none_is_kept(book, directive)
        # Under `--atomic`, a payment the file states the book no longer
        # holds is taken off before anything below reads what the
        # transaction settles and draws (Q-053), and after the checks above,
        # which read the block alone. A refusal still to come leaves it taken
        # off in memory: that is safe only because `--atomic` saves nothing
        # while a refusal stands at the end, and a later pass finds the split
        # already out of the lot.
        if running_atomic():
            _take_off_the_records_the_file_no_longer_pays_with_it(book, existing_tx, directive)
        # A book that keeps no cost bases asks an edit nothing about them
        # (Q-049): it holds none to compare, and none to move.
        keeps_cost_bases = book_keeps_cost_bases(book)
        to_compare = (_require_no_cost_basis_edit(existing_tx, directive)
                      if keeps_cost_bases else None)
        currency_moved = ('currency.mnemonic' in directive.metadata
                          and str(directive.metadata['currency.mnemonic'])
                          != transaction_currency(existing_tx))
        # A transaction touching a cost basis whose splits move is read as a
        # new transaction would be (Q-051), meeting every check a disposal
        # meets; this guard stands in for them only where that reading does
        # not happen.
        splits_move = (keeps_cost_bases and not deferring_edits_in_place()
                       and _a_split_moves(existing_tx, directive))
        if keeps_cost_bases and not (splits_move and cost_basis_facts(existing_tx)):
            _refuse_an_edit_that_adds_a_disposal(existing_tx, directive, book)
        # Where a figure a cost basis is read from has moved, the cost bases
        # themselves are compared once the edit is applied, before it is
        # committed. Read here, before the transaction is opened: what each
        # account held without it has to be read while GnuCash still counts
        # its splits where they are.
        as_it_was = {split_guid(split): (get_account_full_name(split.GetAccount()),
                                         numeric_to_fraction(split.GetAmount()),
                                         existing_tx.GetDate().date())
                     for split in existing_tx.GetSplitList()}
        # A split whose `$pending$` the edit clears is read again, as a new
        # split is: it was imported as a disposal of what the book held then,
        # and the user clearing its pick is saying what it is now. A sale of
        # dollars whose payment was deleted since takes the bank below zero,
        # and opens a liability cost basis (Q-054). Split by split: only a
        # block stating `cost_basis_split_guid:` other than `$pending$` clears
        # it, and a block with no such line says nothing about it.
        for split in existing_tx.GetSplitList():
            if not is_pending(split):
                continue
            block = _the_block_stating(directive, existing_tx, split)
            if (block is not None and COST_BASIS_SPLIT_KEY in block.metadata
                    and str(block.metadata[COST_BASIS_SPLIT_KEY]) != PENDING):
                as_it_was.pop(split_guid(split), None)
        # And where the date moves: a cost basis's date is when its currency
        # arrived, and a disposal's when it drew one down, so a date is part of
        # both (`cost_basis_facts`).
        # Only on a transaction touching a cost basis: one touching none may be
        # edited into one that opens a cost basis, which
        # `open_what_an_edit_made_a_basis` opens after the commit.
        when = datetime.strptime(str(directive.props['date']), '%Y-%m-%d').date()
        date_moves = when != existing_tx.GetDate().date()
        facts_before = cost_basis_facts(existing_tx) if keeps_cost_bases else []
        # And wherever a split's account or amount moves on a transaction
        # touching a cost basis, though no figure a cost basis is read from
        # moved: read as new, what the transaction's foreign currency does can
        # change with it. A fee read as owed while it sat against a holding
        # account, booked as a bank charge, spends dollars held (Q-051).
        # Not under `--atomic`, which defers what an edit does to a cost basis
        # to the finished book, as it always has.
        compare = (to_compare is not None
                   or (bool(facts_before) and (date_moves or splits_move)))
        # What the old version took from each cost basis, and the transaction
        # as it stands, read before anything moves. An edit that changes a
        # cost basis is read as the transaction would be read if it were new
        # (Q-051): what the old version drew is put back first, and where
        # the new version is refused, the old one is restored from this.
        # Read only where the edit can be read as new, the one path that
        # puts back and clears: an edit compared with nothing returns right
        # after its commit, and read for it they were thrown away.
        taken_before = amounts_by_cost_basis(existing_tx) if compare and facts_before else {}
        apart = (_what_the_book_holds_apart(existing_tx, taken_before)
                 if compare and facts_before else {})
        as_it_stood = _the_transaction_as_it_stands(existing_tx)
        # What draws on its cost bases, down the chain, read before the edit
        # opens: those came after it, and are what a refused edit lists to
        # delete first. After the commit, what each account held before the
        # transaction is read in GnuCash's order, less these where GnuCash
        # orders one before it: read without them, a fee drawn on the arrival
        # the same day was counted as though it came before it, and the
        # arrival recorded 2,719.28 brought in where it was 2,720.00.
        came_after = frozenset()
        if compare or facts_before:
            drawing = transactions_drawing_on(
                book, existing_tx, {fact[1] for fact in facts_before if fact[0] == 'basis'})
            came_after = frozenset({guid for guid, _label in drawing}
                                   | _the_transactions_the_file_draws_on_it_with(directive))
            # How finely the book's values are kept: read now, because an
            # edit may restate the currency, and yen divide into 1.
            booked_unit = existing_tx.GetCurrency().get_fraction()

        # A block with no splits, against a transaction that has some. The
        # block is the source of truth for the splits — one absent from it is
        # removed, which is what lets a person delete a split by deleting a
        # line — and nothing told that apart from a file that stops here. A
        # transaction block needs only its date, flag and description to
        # parse, so a file cut short by a failed write still reads as one, and
        # rebuilding from it left the transaction with no splits at all:
        # measured, the transaction was then gone from the book entirely.
        #
        # Only when there is something to lose, as the invoice and bill blocks are
        # guarded: a transaction with no splits can still be created, since
        # nothing is destroyed by it.
        if (not any(c.type == DirectiveType.SPLIT for c in directive.children)
                and existing_tx.GetSplitList()):
            raise Exception(
                f'the transaction {existing_tx.GetDescription()!r} has no '
                f'splits in this file and '
                f'{len(existing_tx.GetSplitList())} in the book. A '
                f'transaction is rebuilt from its block, so importing this '
                f'would leave it with no money in it — which is what a file '
                f'cut short looks like. State the splits, or remove the block '
                f'to leave the transaction alone.')

        stated_balance_splits = []

        # Which splits were already cost bases, for
        # `open_what_an_edit_made_a_basis` after the commit.
        splits_before = the_bases_a_transaction_has(existing_tx)

        # All before `BeginEdit`, so a file this refuses has moved nothing.
        # `_restore_txn_type` re-reads the character below, where it is applied;
        # by then splits have been rewritten and attached to owner lots, and a
        # lot is engine state the transaction's own rollback does not obviously
        # undo.
        #
        # The cost check is passed the transaction as well, because an update
        # that does not restate `currency.mnemonic:` keeps the currency the
        # book already holds — and whether the transaction can price a split
        # is the whole question that check asks.
        _check_stated_costs(book, directive, existing_tx)
        _check_stated_balances(book, directive)
        _refuse_a_lot_owner_naming_no_customer_or_vendor(directive)
        _stated_txn_type(directive)
        refuse_a_stated_orphan_mark(
            directive.metadata,
            f'the transaction dated {directive.props.get("date", "?")}')
        refuse_a_stated_brought_in(
            directive.metadata,
            f'the transaction dated {directive.props.get("date", "?")}')
        for split_directive in directive.children:
            refuse_a_stated_orphan_mark(
                split_directive.metadata,
                f'the split on {split_directive.props.get("account", "?")!r}')
            refuse_a_stated_brought_in(
                split_directive.metadata,
                f'the split on {split_directive.props.get("account", "?")!r}')
            # As the create path reads it, and here rather than beside the
            # attach below: that runs only for a split in no lot, so a
            # `lot_guid:` with no `lot_owner:` beside it reached no reader at
            # all and the run answered `unchanged` to a file asking for
            # something. A `lot_owner:` stating no customer or vendor was
            # refused above, beside the stated figures.
            _the_lot_guid_stated(split_directive.metadata)

        root_account = book.get_root_account()
        commodity_table = book.get_table()

        # What each block's `guid:` names, settled across the whole
        # transaction: a guid two blocks name, or one the book holds on
        # something that is not a split of this transaction, is refused
        # here — before `BeginEdit`, with everything else that can refuse.
        # What it works out is which splits their blocks move to another
        # account; those moves are made inside the edit below.
        accounts_the_blocks_state = _splits_and_the_accounts_their_blocks_state(
            book, existing_tx, directive, root_account)

        # Which block describes which split, and which splits the file
        # leaves out — the whole plan, settled here rather than as the
        # rebuild goes, because the rebuild's first act is to move a split
        # and its later ones can still refuse. A file that refuses has
        # moved nothing only if every refusal it can raise comes first.
        desired_by_account: dict[str, list] = {}
        for child in directive.children:
            desired_by_account.setdefault(
                child.props['account'], []).append(child)

        grouped_splits = _splits_grouped_by_the_account_each_block_states(
            existing_tx, accounts_the_blocks_state)
        pairings = {
            acct_name: _splits_paired_with_blocks(
                blocks, grouped_splits.get(acct_name, []))
            for acct_name, blocks in desired_by_account.items()
        }

        # Every split the file would destroy, and none of them in a lot:
        # destroying one that is takes a settlement out of the lot it was
        # settling while the account's balance stays put, so nothing looks
        # wrong and the invoice reads unpaid. A file that stops naming an
        # account altogether loses its splits by the first of these; a
        # block whose guid is mistyped by one hex digit leaves the split it
        # meant unnamed, and that is the second.
        for acct_name, splits in grouped_splits.items():
            if acct_name not in desired_by_account:
                for split in splits:
                    _refuse_to_destroy_a_split_in_a_lot(split)
        for _, orphaned in pairings.values():
            for split in orphaned:
                _refuse_to_destroy_a_split_in_a_lot(split)
        # And a `lot_guid:` that would put a split in a different lot from the
        # one it is in — refused here rather than beside the attach that reads
        # it, because that runs inside the edit, after a split has been moved
        # to another account and a surplus one destroyed. A file that refuses has
        # changed nothing only if every refusal it can raise comes first.
        for acct_name, blocks in desired_by_account.items():
            chosen, _ = pairings[acct_name]
            for block, split in zip(blocks, chosen):
                if split is None:
                    continue
                if block.metadata.get('lot_owner') and split.GetLot() is None:
                    continue
                _refuse_to_move_a_split_between_lots(split, block.metadata)
                _refuse_to_move_a_split_to_another_owner(book, split, block.metadata)

        # One exchange difference per transaction, asked of the transaction as
        # this edit will leave it: a block stating the key decides its own
        # split, and a block silent about it leaves the mark already there. The
        # create path asks the same of a file's own blocks.
        refuse_an_update_leaving_two_splits_taking_the_residual(
            desired_by_account, pairings, root_account)

        # The currency the block quotes it in, looked up here for the same
        # reason: before anything is edited. A currency GnuCash does not have
        # is refused, as creating the transaction refuses it; read inside the
        # edit and passed over, the transaction kept its old currency and the
        # run reported it updated.
        if 'currency.mnemonic' in directive.metadata:
            stated_namespace = directive.metadata.get('currency.namespace', 'CURRENCY')
            stated_mnemonic = directive.metadata['currency.mnemonic']
            if book.get_table().lookup(stated_namespace, stated_mnemonic) is None:
                raise Exception(
                    f'Cannot find commodity ({stated_namespace}, {stated_mnemonic}) '
                    f'when trying to update transaction {directive.line}')

        # `$residual$` as the create path reads it: what the other splits
        # leave over, in the currency the transaction will be stated in, and
        # the split taking it marked where it states an exchange difference.
        # An edit is how a statement line is booked into what it was, and
        # what that booking realizes is stated this way (Q-051).
        edit_currency = (commodity_table.lookup(
                             directive.metadata.get('currency.namespace', 'CURRENCY'),
                             directive.metadata['currency.mnemonic'])
                         if 'currency.mnemonic' in directive.metadata
                         else existing_tx.GetCurrency())
        residual_amount_str = _resolve_residual(directive, edit_currency, root_account)
        residual_states_an_fx_difference = _the_residual_states_an_exchange_difference(
            book, directive, edit_currency)

        existing_tx.BeginEdit()
        try:
            # Update transaction-level scalar fields
            date_str = directive.props['date']
            date = datetime.strptime(date_str, '%Y-%m-%d')
            # Only where the day moves. A file writes a day, and the book
            # holds a moment: GnuCash 3.8 posts an invoice at midnight, the
            # GUI enters at other times, and normalizing puts every one at
            # 10:59 UTC. Moved on an edit that kept the day, a transaction
            # changed places among the day's others, since GnuCash orders
            # them by the moment, and the export changed order with it.
            if date_moves:
                existing_tx.SetDatePostedSecsNormalized(date)

            tx_num = directive.props.get('tx_num')
            tx_desc = directive.props.get('tx_desc')
            if tx_num is not None:
                existing_tx.SetNum(tx_num)
            if tx_desc is not None:
                existing_tx.SetDescription(tx_desc)

            if 'doc_link' in directive.metadata:
                _set_the_doc_link(existing_tx, directive.metadata['doc_link'],
                                  repr(directive.line.strip()))

            if 'notes' in directive.metadata:
                existing_tx.SetNotes(directive.metadata['notes'])

            # Update currency if specified. It is one GnuCash has: a currency
            # it does not have was refused before the edit began.
            namespace = directive.metadata.get('currency.namespace', 'CURRENCY')
            if 'currency.mnemonic' in directive.metadata:
                mnemonic = directive.metadata['currency.mnemonic']
                existing_tx.SetCurrency(commodity_table.lookup(namespace, mnemonic))

            # Through the same merge the owner, invoice and bill blocks use, so
            # `key: ""` means one thing in this format rather than two: a key
            # the block does not name is left alone, and a key named empty is
            # removed. Merged with `update` and only the `None` filter, an
            # empty value set the key to the empty string and there was no
            # spelling that took it off.
            _merge_custom_metadata(existing_tx, directive.metadata,
                                   KNOWN_TX_METADATA_KEYS)

            tx_currency = existing_tx.GetCurrency()

            # A split whose block states another account is moved there
            # before the splits are grouped, so it is its own group's to
            # pair and keeps its guid. Left to the per-account pairing,
            # that block found an empty group and built a new split. Every
            # refusal is behind us by here, which is why this is the first
            # thing the edit does.
            _set_the_account_each_block_states(accounts_the_blocks_state)

            # The splits this edit destroys. GnuCash lists a destroyed split
            # in its transaction, account and figures as they were, until the
            # commit, so the cost bases read before the commit leave them out:
            # read with them, an arrival rebooked into a Canadian dollar bank
            # still showed the US dollar cost basis it had just removed.
            destroyed: set = set()

            # Splits for accounts the file no longer names. Refused above
            # where one is in a lot — nothing here decides anything, it
            # performs the plan.
            for acct_name, splits in grouped_splits.items():
                if acct_name not in desired_by_account:
                    for split in splits:
                        destroyed.add(split_guid(split))
                        split.Destroy()

            # Update existing splits or create new ones. Each block updates
            # the split its `guid:` names; position decides only for a block
            # that names none — see `_splits_paired_with_blocks`.
            for acct_name, split_directives in desired_by_account.items():
                split_account = find_account(root_account, acct_name)
                split_account_currency = split_account.GetCommodity()
                chosen, orphaned = pairings[acct_name]

                # Every split no block named — the file is the whole truth
                # about a transaction's splits, as it always was. One in a
                # lot was refused above, before anything moved.
                for surplus in orphaned:
                    destroyed.add(split_guid(surplus))
                    surplus.Destroy()

                for i, split_directive in enumerate(split_directives):
                    takes_the_residual = (
                        str(split_directive.props['amount']) == RESIDUAL_AMOUNT)
                    if takes_the_residual:
                        amount = to_money(Fraction(str(residual_amount_str)),
                                          split_account_currency.get_fraction())
                    else:
                        amount = stated_money(
                            split_directive.props['amount'], split_account_currency,
                            f'the amount on split {acct_name!r}',
                            scu=split_account.GetCommoditySCU())

                    if 'value' in split_directive.metadata:
                        value = stated_money(
                            split_directive.metadata['value'], tx_currency,
                            f'the value on split {acct_name!r}')
                    else:
                        value = amount

                    split = chosen[i]
                    if split is None:
                        split = Split(book)
                        split.SetParent(existing_tx)
                        split.SetAccount(split_account)
                        # Under the guid its block asks for, as a line
                        # created by an invoice's block is. The guid is
                        # free — `_splits_and_the_accounts_their_blocks_state`
                        # refused it otherwise — and without this the
                        # block's `guid:` decided which split it matched
                        # and then named nothing in the book it made.
                        _the_new_splits_guid(book, split, split_directive,
                                             acct_name)

                    split.SetAmount(amount)
                    split.SetValue(value)

                    # Where the block states both amounts they decide the
                    # price, as on the create path. Set after the value,
                    # `SetSharePrice` revalued the split at amount × price:
                    # 45.00 USD stated at 63.23 with `share_price: "1.5"`
                    # became 67.50, and GnuCash parked 4.27 in `Imbalance-CAD`
                    # under `Errors: 0` (measured on 5.10).
                    if ('share_price' in split_directive.metadata
                            and 'value' in split_directive.metadata):
                        _warn_of_a_price_other_than_value_over_amount(
                            split_directive, amount, value, acct_name)
                    elif 'share_price' in split_directive.metadata:
                        share_price = _stated_rate(
                            split_directive.metadata['share_price'],
                            f'the share_price on split {acct_name!r}')
                        split.SetSharePrice(share_price)

                    if 'action' in split_directive.metadata:
                        _set_a_field(split, 'Action', split_directive.metadata['action'],
                                     repr(split_directive.line.strip()), 'action')

                    if 'memo' in split_directive.metadata:
                        split.SetMemo(split_directive.metadata['memo'])

                    # `lot_owner:` on the create path's terms — an AR/AP split
                    # in an owner's business lot — for a split this edit
                    # writes. An update can put one in the book as readily as
                    # a fresh transaction can: a CAD receipt corrected into a
                    # customer's USD prepayment is the credit that says the
                    # currency is owed back, and it is only a prepayment
                    # because it is in that lot. Acted on by the create path
                    # alone, the line was dropped in silence and the split
                    # read as a settlement.
                    #
                    # Only when the split is in no lot yet. An exported
                    # prepayment states `lot_owner:` and is already in its
                    # owner's lot, so re-importing it over itself must leave
                    # that lot alone rather than open a second one.
                    # The refusal that goes with this — a `lot_guid:` moving
                    # a split from one lot to another — is raised before
                    # `BeginEdit`, with the rest of them.
                    _lot_owner_str = split_directive.metadata.get('lot_owner', '')
                    if _lot_owner_str and split.GetLot() is None:
                        # A customer or a vendor: any other `lot_owner:` was
                        # refused before the edit began.
                        _lo_kind, _lo_id, _lo_guid = _parse_lot_owner(_lot_owner_str)
                        _attach_lot_owner_split(
                            book, split, split_account,
                            _lo_kind, _lo_id, _lo_guid,
                            _the_lot_guid_stated(split_directive.metadata))
                    elif _lot_owner_str:
                        # In a lot already. One with no owner takes this
                        # one; one of another owner's was refused before the
                        # edit began; one of this owner's is left alone.
                        _attach_the_owner_to_a_lot_with_none(book, split, _lot_owner_str)

                    # Update split-level custom metadata: a key the block names
                    # wins, a key named empty comes off, and a key the block
                    # does not mention is left alone.
                    # A `cost_basis_balance:` restating what the book held when
                    # the run started states nothing, and is not written: an
                    # export restates every balance, and a block earlier in
                    # the file may have drawn on this one since. Compared as
                    # the book holds it, text and all: a balance that will not
                    # parse is compared as written, not read.
                    stated = dict(split_directive.metadata)
                    if (COST_BASIS_BALANCE_KEY in stated
                            and str(stated[COST_BASIS_BALANCE_KEY]) == str(balance_the_run_found(split))):
                        del stated[COST_BASIS_BALANCE_KEY]
                    _merge_slot_keys_named(split, stated, KNOWN_SPLIT_METADATA_KEYS)
                    if (takes_the_residual and residual_states_an_fx_difference
                            and takes_an_exchange_difference(split_account)):
                        mark_as_having_taken_the_residual(split)

                    # Q-035: as on the create path — a file stating a cost basis's
                    # basis balance is stating it net of every sale in that
                    # file, so those sales must not lower it again. Noted after
                    # the commit for the same reason: the note is module state
                    # that a rollback cannot undo. Unobservable from here too,
                    # and for its own reason: this path is only reached with
                    # `--strategy update`, which requires a `guid:` on every
                    # transaction in the file, so a failing edit and a freshly
                    # written sale cannot arrive together. And as there, a
                    # balance that does not parse states nothing and is not
                    # noted.
                    #
                    # The key must be in the *file*, which matters more here
                    # than on the create path: an updated split usually
                    # holds a balance already, from the book, and noting
                    # that would mark a cost basis as spoken for by a file that
                    # never mentioned it.
                    #
                    # And the figure must be one the file changes: a restated
                    # one was taken out above. An export writes every cost
                    # basis's balance, so an owner editing one transaction of
                    # it restates the rest as the book holds them; noted,
                    # those figures told a fee the edit now draws on an
                    # invoice's cost basis to leave the balance alone, and the
                    # book went on offering the 0.72 the fee took (Q-051).
                    if COST_BASIS_BALANCE_KEY in stated and has_cost_basis_balance(split):
                        stated_balance_splits.append(split)

            _restore_txn_type(existing_tx, directive)
            # Before the commit, so the rollback below undoes it all: a new
            # version touching a cost basis that does not balance is not a
            # correct transaction, and GnuCash would balance it on commit.
            if compare:
                _refuse_a_new_version_that_does_not_balance(existing_tx, destroyed)
            existing_tx.CommitEdit()
            logging.debug(f"Updated transaction on {date_str}")

        except Exception:
            existing_tx.RollbackEdit()
            # The rollback puts back each split's KVPs, and the picks among
            # them, with nothing logged: the index of what draws on each
            # cost basis kept the refused block's picks, and a later block
            # in the file read the cost basis the refused block had moved
            # away from as drawn on by nothing. Forgotten, the index is
            # built from the book again the next time it is asked.
            forget_custom_key_changes()
            raise

        # After the commit, and outside the block that rolls back — a rollback
        # cannot undo a committed edit, so a failure in here reported an error
        # while the rewritten transaction stayed on disk, which is how a
        # malformed `cost_basis_cost:` left a split changed and with no cost basis.
        # An update can bring foreign currency into the book (a CAD placeholder
        # corrected into `Assets:Bank:USD 100.00 USD`), and that currency needs
        # a cost basis like any other. Which splits get one, and why not the rest,
        # is `open_what_an_edit_made_a_basis` — the same rule every writer that
        # edits a transaction asks.
        for split in stated_balance_splits:
            note_stated_balance(split)

        # What each split brought in is read again, because an edit can turn
        # which way a split moves (Q-047), from what each account held before
        # the transaction where that was read.
        # Every edit of a book that keeps no cost bases returns here: it asked
        # nothing before the commit, so it reads nothing after it (Q-049).
        if not compare:
            mark_what_arrives_past_zero(existing_tx, came_after, as_it_was=as_it_was)
            open_what_an_edit_made_a_basis(existing_tx, splits_before)
            return

        # Read after the commit, and afresh, as a new transaction would be.
        # Before it, GnuCash lists a destroyed split in its transaction with
        # its figures, and a cost read then counted it: the fee's two splits
        # taken off a purchase a sale drew on read as leaving the cost basis
        # as it was, and the edit re-priced it under the sale. Kept from the
        # old reading, a fee read as owed out of an empty account compared
        # equal once booked as a bank charge, though read now it spends
        # dollars held (Q-051).
        #
        # Everything from here on is after the commit, so whatever fails in
        # it, a refusal or an error reading the new version, puts the old
        # version back as it stood, with what it drew. Otherwise the new
        # version stays in the book, and without `--atomic` it is saved.
        put_back: dict = {}
        taken_after: dict = {}
        try:
            mark_what_arrives_past_zero(existing_tx, came_after)
            facts_after = _with_values_the_import_requires(
                book, existing_tx, facts_before, cost_basis_facts(existing_tx))
            if facts_after == facts_before and not splits_move:
                open_what_an_edit_made_a_basis(existing_tx, splits_before)
                return
            # Read as a new transaction would be read, unless another
            # transaction draws on a cost basis of this one that the new
            # version would not establish, or at other figures: that
            # transaction would be left drawing on nothing, or valued at a
            # cost that is no longer this one's.
            if _cost_bases_moved_under_other_transactions(
                    book, existing_tx, facts_before, facts_after):
                # A date is not deferred: no question asked of the finished
                # book reads what a cost basis held on each day in between,
                # which is what a date moves. Refused for it, the refusal
                # states the date and not a figure the run would have deferred.
                deferrable = _the_figures_can_be_deferred(facts_before, facts_after,
                                                          currency_moved)
                if date_moves or not deferrable:
                    raise Exception(_an_edit_moving_a_cost_basis(
                        book, existing_tx, None if deferrable else to_compare,
                        facts_before, facts_after, booked_unit, drawing))
                _defer_to_the_finished_book(book, existing_tx)
                open_what_an_edit_made_a_basis(existing_tx, splits_before)
                return
            # Every check a new transaction meets, and its cost bases opened
            # and drawn as a new transaction's are, in the order
            # `create_transaction` runs them, once what the old version drew
            # is put back.
            _put_back_what_the_old_version_drew(book, taken_before, put_back)
            cleared = _clear_what_the_old_version_opened(
                book, existing_tx, facts_before, apart)
            refuse_a_transfer_sharing_a_transaction(existing_tx)
            refuse_a_disposal_that_states_no_cost_basis(book, existing_tx)
            refuse_a_disposal_of_two_kinds_at_once(existing_tx)
            open_the_cost_bases_its_own_splits_draw_on(existing_tx)
            taken_after = apply_cost_basis_picks(book, existing_tx)
            refuse_a_difference_no_split_can_state(book, existing_tx)
            move_the_cost_to_what_it_bought(book, existing_tx)
            record_cost_bases(book, existing_tx)
            _keep_what_the_book_held_apart(book, existing_tx, apart, cleared)
        except Exception:
            _put_the_old_version_back(book, existing_tx, as_it_stood,
                                      put_back, taken_after)
            raise

    @staticmethod
    def import_company(directive: PlaintextDirective, book: Book):
        """Q-028: write the book-level `company` directive to the Business
        options. The directive is the source of truth for the fields it
        names; only those slots are touched (an absent field is left as-is).
        GST/PST land in the custom `Company GST Number` / `Company PST Number`
        slots; `pst` may hold several numbers in one string (split for
        rendering, stored verbatim).

        Q-029: any key that is not a known Business field or address line is
        kept as book-level custom metadata (e.g. `fiscal_year_end`, `province`,
        `entity_type`) — serialised together as one JSON blob in a dedicated
        book option slot. These round-trip but are not rendered.

        Status compares each field to the book's current value so a no-op
        re-import reports 'unchanged'. 'created' when the book had no company
        options before, else 'updated'."""
        md = directive.metadata
        changed = False
        had_any = False
        # Before anything is written, as every refusal of a block is.
        if COST_BASES_KEY in md:
            refuse_a_cost_bases_setting_it_cannot_read(md[COST_BASES_KEY])
            refuse_turning_cost_bases_on_in_place(book, md[COST_BASES_KEY])
        # Q-057: the currencies the book keeps a balance in on every account.
        turns_balances_on = False
        if CURRENCY_BALANCES_KEY in md:
            from services.book_currency import BASE_CURRENCY_KEY
            from services.currency_balances import (
                refuse_a_selection_it_cannot_keep,
                selected_currencies,
            )
            stated = md[CURRENCY_BALANCES_KEY]
            stated = '' if stated is None or removes_the_key(stated) else stated
            refuse_a_selection_it_cannot_keep(
                book, stated, str(md.get(BASE_CURRENCY_KEY) or base_currency()))
            turns_balances_on = bool(stated) and not selected_currencies(book)

        for key, slot in COMPANY_FIELD_TO_SLOT.items():
            if key not in md:
                continue
            val = '' if md[key] is None else str(md[key])
            current = get_book_string_option(book, 'Business', slot) or ''
            if current:
                had_any = True
            if current != val:
                set_book_string_option(book, 'Business', slot, val)
                changed = True

        # Address lines → the single multi-line `Company Address` slot, the
        # inverse of the `read_book_company_info` split-on-newline. As many
        # lines as the block names: the slot is free text, and File →
        # Properties → Business takes as many as are typed into it, so an
        # address with a unit, a country and an "attention" line has six
        # without being unusual.
        #
        # Only the lines the block names, the rest left where they are. It
        # used to rewrite the whole slot from whatever the block named, so a
        # block correcting the street deleted the postcode — an address of
        # four lines cut to one by a block that named `addr[0]`. Every other
        # key in this format leaves what it does not mention alone, the
        # customer address included, and there was no reason for the book's
        # own address to be the exception.
        # A book written before the company block had address lines keeps them
        # in the custom blob and has nothing on the option, so on such a book
        # the blob **is** the address — and the lines the block names are
        # written on top of it, not instead of it. Editing the street of a
        # four-line address stated that way otherwise left the option holding
        # the street alone: the other three were superseded out of the blob,
        # the option never learnt them, and the export — which falls back to
        # the blob only when the book has no address at all — then wrote a
        # one-line address. A block that said nothing kept all four, so the
        # loss came of asking to change one of them.
        held = get_book_custom_metadata(book) or {}
        lines_from_the_slot = {address_line_index(k): str(v)
                         for k, v in held.items()
                         if is_address_key(k) and v is not None and str(v)}

        named_lines = named_address_lines(md)
        current = get_book_string_option(book, 'Business',
                                         'Company Address') or ''
        migrating = bool(lines_from_the_slot)
        if named_lines or migrating:
            # The option is the address as far as it goes, and the slot
            # supplies what lies past the end of it. A book can hold both —
            # type an address into File → Properties → Business on a book
            # whose address was still in the slot, and it does — and reading
            # only one of them lost the other's tail: a four-line slot behind
            # a two-line option had lines three and four in no export and in
            # no book rebuilt from one, permanently, since no import merged
            # them either.
            base = address_lines_beyond(
                current.split('\n') if current else [], lines_from_the_slot)
            addr_val = '\n'.join(address_lines_from(base, named_lines))
            if current:
                had_any = True
            # Every line's blob copy goes once the option holds the address,
            # not only the copies of the lines the block named — and only once
            # the option write has reported success, because until then the
            # blob is the sole copy of whatever it held.
            # `set_book_string_option` swallows its exception and returns
            # False, so an unguarded delete would lose the address on exactly
            # the run that failed to write it.
            wrote = current != addr_val and set_book_string_option(
                book, 'Business', 'Company Address', addr_val)
            if wrote:
                changed = True
            # `current == addr_val` is the option already holding everything
            # the blob had — nothing to write, and the copies are stale all
            # the same. Left behind they are kept by every later run of
            # this book for no reader at all.
            if (migrating and (wrote or current == addr_val)
                    and merge_book_custom_metadata(
                        book, {k: REMOVE_THE_KEY for k in held if is_address_key(k)})):
                changed = True

        # Q-029 (fixed): any key that is not a known Business field or an address
        # line is book-level custom metadata. The directive is a partial UPSERT,
        # consistent with the known-field tier above and with the documented
        # contract that an absent field is left as-is — keys named here are set,
        # keys NOT named are preserved, and a key stated `$None$` is removed.
        # `#None` is the null value, and is stored. It used to replace the whole blob, so a
        # partial company directive silently deleted any custom key it didn't
        # repeat; merge is shared with `set-book-key` so both behave the same.
        known = set(COMPANY_FIELD_TO_SLOT)
        _refuse_bracketed_keys(md, known | {k for k in md
                                            if is_address_key(k)})
        custom = {k: v for k, v in md.items()
                  if k not in known and not is_address_key(k)}

        # A key that has since become a field of its own leaves the slot —
        # **but only once the block has stated it**, which is the rule
        # `_merge_custom_metadata` follows for the per-object slots and for
        # the same reason: until the block states it, the slot is the only
        # copy the book has. A book written before `date_format` was a
        # Business option keeps it there and has nothing on the option;
        # dropping it unasked loses the format outright.
        #
        # Stated, the loop above has just written the option, so the slot's
        # copy is the stale one and goes. (CLAUDE.md finding 11.)
        held = get_book_custom_metadata(book) or {}
        superseded = {k: REMOVE_THE_KEY for k in held if k in known and k in md}
        # The address's own copies are dealt with where it is written, above:
        # migrating takes every line, since the option then holds the whole
        # address, and that has to happen before this reads the blob back.
        # An address line's stale copy goes by the line it names rather than
        # by the key, because the two spellings name the same line: a block
        # saying `addr[0]` supersedes a blob holding `addr1`, and a book that
        # kept both would export the line twice with the stale copy second.
        superseded.update({k: REMOVE_THE_KEY for k in held
                           if is_address_key(k)
                           and address_line_index(k) in named_lines})
        if superseded and merge_book_custom_metadata(book, superseded):
            changed = True

        # And the option is written from the slot when the block says nothing
        # and the option has nothing — the migration itself, rather than a
        # tidy-up of one. Without it a book whose only copy is in the slot
        # keeps a `date_format` that no report reads and no printed invoice shows: the
        # value is there, and everything that looks for it looks at the
        # option.
        #
        # Either way the slot's copy goes, and that second half is what keeps
        # the first honest. A book can hold both — a legacy slot copy and an
        # option written in GnuCash — and while the slot kept its copy, a
        # reader who then cleared that option in the GUI had the stale value
        # written back onto it by the next import that said nothing about the
        # key. The option is the book's answer once it has one, so a slot copy
        # beside it is stale by definition, whatever it says. This is the
        # address's rule for the fields that are not the address.
        #
        # The copy is dropped only if the option write reported success.
        # `set_book_string_option` swallows its exception and returns False,
        # and that write happens precisely when the slot is the only copy the
        # book has — so deleting it regardless of whether the value landed
        # anywhere would lose it outright, on the one path whose whole purpose
        # is not to.
        for key, slot in COMPANY_FIELD_TO_SLOT.items():
            if key in md or key not in held:
                continue
            in_the_slot = '' if held[key] is None else str(held[key])
            option = get_book_string_option(book, 'Business', slot) or ''
            if option:
                # Said out loud, because this is the arm that ends a value.
                # These names were ordinary custom keys on every release
                # before this one, so a book may hold one for something of its
                # own — `name` as an internal codename beside a Company Name
                # — and it is dropped here without the block having asked, on
                # a run whose summary says `updated` and nothing else. Nor
                # could the reader have got it out of the last export: the
                # writers prefer the option and skip this copy.
                # The key is in the slot — the loop skips one that is not — so
                # taking it out always changes the slot.
                merge_book_custom_metadata(book, {key: REMOVE_THE_KEY})
                changed = True
                if in_the_slot:
                    _echo_note(
                        f'⚠ dropped the book\'s custom {key!r} key '
                        f'({in_the_slot!r}) — that name belongs to the '
                        f'`company` block now, and GnuCash\'s own '
                        f'{slot} already holds {option!r}. Rename the '
                        f'key in an earlier export if you need it back.')
            elif in_the_slot and set_book_string_option(book, 'Business', slot,
                                                        in_the_slot):
                merge_book_custom_metadata(book, {key: REMOVE_THE_KEY})
                changed = True

        if custom:
            if get_book_custom_metadata(book):
                had_any = True
            if merge_book_custom_metadata(book, custom):
                changed = True

        # A book turned to keep no cost bases holds none of their keys
        # (Q-049), so the ones earlier imports wrote go now, once the answer
        # each book was asked for is forgotten.
        if COST_BASES_KEY in md:
            forget_whether_books_keep_cost_bases()
            if _say_what_turning_cost_bases_off_cleared(book):
                changed = True
        if CURRENCY_BALANCES_KEY in md:
            forget_whether_books_keep_cost_bases()
            from services.foreign_currency import iter_splits
            if turns_balances_on and any(
                    any(key in get_custom_metadata(split) for key in COST_BASIS_KEYS)
                    for split in iter_splits(book)):
                _echo_note(
                    f'this book kept cost bases, and from now on it keeps a '
                    f'balance in each of {md[CURRENCY_BALANCES_KEY]} on every '
                    f'account instead. The cost bases it recorded stay in it. '
                    f'A book migrated away from cost bases cannot be migrated '
                    f'back to them.')

        if not changed:
            return 'unchanged'
        return 'updated' if had_any else 'created'

    @staticmethod
    def import_customer(directive: PlaintextDirective, book: Book):
        cid = directive.props['id']
        guid_str = directive.metadata.get('guid')
        existing, must_set_guid = _resolve_existing_or_none(
            'customer', cid, guid_str,
            lambda i: _find_customers_by_id(book, i),
            lambda g: _find_customer_by_guid(book, g),
        )

        # Before the short-circuit below, which does not read `currency:`
        # and would answer 'unchanged' to a file that changed it.
        _refuse_a_changed_currency(existing, directive, 'customer', cid)

        # Q-010: short-circuit if the existing record is already byte-equal
        # to the directive. Reports 'unchanged' so users see clearly that
        # no mutation was applied (vs 'updated' which implies a write).
        if existing is not None and _customer_matches_directive(existing, directive):
            logging.debug(f"Customer {cid} already matches directive; unchanged")
            return 'unchanged'

        currency = book.get_table().lookup("CURRENCY", directive.metadata['currency'])
        if existing is None:
            customer = Customer(book, cid, currency)
            if must_set_guid is not None:
                _set_object_guid(book, customer, 'customer', cid, must_set_guid)
        else:
            customer = existing

        customer.BeginEdit()
        customer.SetName(directive.metadata['name'])
        _write_named_address(customer, directive.metadata)
        customer.CommitEdit()

        # Named or not at all: a block that does not mention `active:` is not
        # asking for a retired owner to be brought back, which a default of
        # true did on every partial block.
        #
        # The export writes the key only for a retired owner, so rebuilding an
        # export into a book that has since retired one leaves it retired —
        # the file says nothing about it. Into a fresh book, which is what a
        # rebuild is, every owner starts active and the two agree.
        if 'active' in directive.metadata:
            customer.SetActive(_is_active(directive.metadata,
                                          'a customer block'))

        _merge_custom_metadata(customer, directive.metadata,
                               KNOWN_CUSTOMER_METADATA_KEYS)
        logging.debug(f"{'Updated' if existing else 'Created'} customer {cid}")
        return 'updated' if existing else 'created'

    @staticmethod
    def import_vendor(directive: PlaintextDirective, book: Book):
        vid = directive.props['id']
        guid_str = directive.metadata.get('guid')
        existing, must_set_guid = _resolve_existing_or_none(
            'vendor', vid, guid_str,
            lambda i: _find_vendors_by_id(book, i),
            lambda g: _find_vendor_by_guid(book, g),
        )

        # Before the short-circuit below, which does not read `currency:`
        # and would answer 'unchanged' to a file that changed it.
        _refuse_a_changed_currency(existing, directive, 'vendor', vid)

        # Q-010: short-circuit when existing matches directive byte-for-byte.
        if existing is not None and _vendor_matches_directive(existing, directive):
            logging.debug(f"Vendor {vid} already matches directive; unchanged")
            return 'unchanged'

        currency = book.get_table().lookup("CURRENCY", directive.metadata['currency'])
        if existing is None:
            vendor = Vendor(book, vid, currency)
            if must_set_guid is not None:
                _set_object_guid(book, vendor, 'vendor', vid, must_set_guid)
        else:
            vendor = existing

        vendor.BeginEdit()
        vendor.SetName(directive.metadata['name'])
        # As the customer block has always done. Without this the address keys
        # had no setter behind them and were kept as custom metadata, so a
        # book rebuilt from an export rendered its bills with the vendor's
        # address lines blank.
        _write_named_address(vendor, directive.metadata)
        vendor.CommitEdit()

        if 'active' in directive.metadata:
            vendor.SetActive(_is_active(directive.metadata, 'a vendor block'))

        _merge_custom_metadata(vendor, directive.metadata,
                               KNOWN_VENDOR_METADATA_KEYS)
        logging.debug(f"{'Updated' if existing else 'Created'} vendor {vid}")
        return 'updated' if existing else 'created'

    @staticmethod
    def import_employee(directive: PlaintextDirective, book: Book):
        """An `employee` block (Q-060), read as a `vendor` block is read.

        Beside a vendor's fields, GnuCash's employee dialog has a username, an
        hourly rate, the hours of a workday and the credit card account a
        line paid by card posts to. Each is written only where the block
        states it: an absent key is not an instruction (CLAUDE.md finding 11).
        """
        eid = directive.props['id']
        existing, must_set_guid = _resolve_existing_or_none(
            'employee', eid, directive.metadata.get('guid'),
            lambda i: _find_employees_by_id(book, i),
            lambda g: _find_employee_by_guid(book, g),
        )
        _refuse_a_changed_currency(existing, directive, 'employee', eid)
        md = directive.metadata
        # Resolved before anything is written, so a block stating an account
        # the book has not got leaves no employee half-made.
        card = None
        if 'credit_card_account' in md:
            card = find_account(book.get_root_account(), md['credit_card_account'])
            if card is None:
                raise ValueError(
                    f"credit_card_account {md['credit_card_account']!r} is not "
                    f"an account of this book")
        if existing is not None and _employee_matches_directive(existing, directive):
            return 'unchanged'

        if existing is None:
            currency = book.get_table().lookup("CURRENCY", md['currency'])
            employee = Employee(book, eid, currency, md['name'])
            if must_set_guid is not None:
                _set_object_guid(book, employee, 'employee', eid, must_set_guid)
        else:
            employee = existing

        employee.BeginEdit()
        employee.SetName(md['name'])
        if 'username' in md:
            employee.SetUsername(str(md['username']))
        if 'rate' in md:
            employee.SetRate(string_to_gnc_numeric_quantity(str(md['rate'])))
        if 'workday' in md:
            employee.SetWorkday(string_to_gnc_numeric_quantity(str(md['workday'])))
        if 'credit_card_account' in md:
            employee.SetCCard(card)
        _write_named_address(employee, md)
        employee.CommitEdit()

        if 'active' in md:
            employee.SetActive(_is_active(md, 'an employee block'))

        _merge_custom_metadata(employee, md, KNOWN_EMPLOYEE_METADATA_KEYS)
        return 'updated' if existing else 'created'

    @staticmethod
    def import_taxtable(directive: PlaintextDirective, book: Book):
        tt_name = directive.props['name']
        # A tax table is found by its name, and a line states the one it uses
        # by that name. `taxtable ""` was created, and the export then wrote
        # no `tax_table:` on a line using it, so re-importing changed the line.
        if not tt_name.strip():
            raise ValueError('a tax table needs a name')
        # Read whole, or refused. A block nothing reads under a tax table went
        # missing with nothing said, and the entries were read as every block
        # after the first, so with a `breakdown:` written first the one entry
        # was added to the table twice. A table with no entry has nothing to
        # charge; it was answered `skipped`, which says the book already holds
        # it, and GnuCash's own dialog will not save one.
        for child in directive.children:
            if child.type != DirectiveType.TAXTABLE_ENTRY:
                raise ValueError(
                    f'a `{child.line.strip()}` block is not read under a tax '
                    f'table, only `entry:` blocks are')
        if not directive.children:
            raise ValueError('a tax table needs at least one `entry:` block')

        # Resolve identity (Q-008): apply id ⇔ guid agreement rules and
        # detect pre-existing duplicates. On a hit we SKIP rather than
        # update — tax tables are referenced by stored pointers from posted
        # invoices/bills, and mutating their entries would silently change
        # accounting on past posted invoices.
        existing, must_set_guid = _resolve_existing_or_none(
            'taxtable', tt_name, directive.metadata.get('guid'),
            lambda n: _find_taxtables_by_name(book, n),
            lambda g: _find_taxtable_by_guid(book, g),
            get_guid_str=_taxtable_guid_str,
            get_id_str=_taxtable_name_str,
        )
        if existing is not None:
            logging.debug(f"Tax table {tt_name!r} already exists, skipping")
            return 'skipped'

        first_entry_directive = directive.children[0]
        acct_name = first_entry_directive.metadata['account']
        account = find_account(book.get_root_account(), acct_name)
        if account is None:
            raise Exception(f'Account {acct_name!r} not found when creating tax table {tt_name}')
        rate_str = first_entry_directive.metadata['rate']
        # The rate the file states, exactly: `5.375%` is 43/8, not the nearest
        # binary float, and it is stored to five decimals from there.
        rate = Fraction(str(rate_str).replace("%", "").strip())
        first_entry = create_tax_table_entry(book, account, rate)

        taxtable = TaxTable(book, tt_name, first_entry)
        if must_set_guid is not None:
            _set_object_guid(book, taxtable, 'taxtable', tt_name, must_set_guid)

        # Every one an `entry:` block: anything else was refused above.
        for entry_directive in directive.children[1:]:
            acct_name = entry_directive.metadata['account']
            account = find_account(book.get_root_account(), acct_name)
            if account is None:
                raise Exception(f'Account {acct_name!r} not found when creating tax table {tt_name}')
            rate_str = entry_directive.metadata['rate']
            rate = Fraction(str(rate_str).replace("%", "").strip())
            entry = create_tax_table_entry(book, account, rate)
            taxtable.AddEntry(entry)

        logging.debug(f"Created taxtable {directive.props['name']}")
        return 'created'

    @staticmethod
    def import_invoice(directive: PlaintextDirective, book: Book,
                       on_orphan_warning=None, fx_rates=None):
        inv_id = directive.props['id']

        # Resolve identity (Q-007): id ⇔ guid agreement, duplicate detection.
        existing, must_set_guid = _resolve_existing_or_none(
            'invoice', inv_id, directive.metadata.get('guid'),
            lambda i: _find_invoices_by_id(book, i),
            lambda g: _find_invoice_by_guid(book, g),
            get_guid_str=_swig_invoice_guid_str,
        )
        _refuse_a_changed_currency(existing, directive, 'invoice', inv_id)
        _refuse_a_record_that_would_lose_its_lines(
            existing, directive, DirectiveType.INVOICE_ENTRY, 'invoice', inv_id)
        # Asked before anything unposts: `gncInvoiceUnpost` destroys the
        # posting transaction, so afterwards a guid naming this book's own
        # posting names nothing, and the note below could not tell a
        # rebuild here from a printed invoice read into a book that never held it.
        posting_was_this_books = _the_file_states_a_posting_this_book_has(
            book, directive)
        # For an invoice being created as much as one being edited: the
        # readers below take a guid they cannot parse as a block stating
        # none, and a payment block's guids are read late or not at all.
        _refuse_a_payment_guid_nothing_can_parse(directive)
        _refuse_one_split_stated_by_two_payment_blocks(directive)
        _refuse_a_payment_figure_nothing_can_read(directive)
        _refuse_a_credit_block_stating_a_transaction(directive)
        _refuse_a_credit_block_stating_an_account_or_a_date(directive)
        _refuse_a_payment_stating_a_posting(book, directive, existing)
        _refuse_a_payment_block_that_cannot_settle_its_record(book, directive, existing)
        _refuse_a_payment_account_its_transaction_did_not_use(book, directive)
        _refuse_a_payment_account_with_no_commodity(book, directive)
        _refuse_a_stated_amount_the_applied_splits_contradict(
            book, directive, _the_account_the_file_posts_to(book, directive))

        _refuse_a_block_nothing_reads_under_the_record(directive, 'invoice')
        _refuse_blocks_out_of_their_order(directive, 'invoice')

        # Validate: posted: none and a real posted: block are contradictory
        has_posted_none = directive.metadata.get('posted') == 'none'
        posted_children = [c for c in directive.children if c.type == DirectiveType.POSTED]
        if has_posted_none and posted_children:
            raise ValueError(f'Invoice {inv_id}: contradictory "posted: none" and posted: block')
        if len(posted_children) > 1:
            raise ValueError(f'Invoice {inv_id}: multiple posted: blocks are not allowed')

        # Validate: payment: none and a real payment: block are contradictory;
        # also, an unposted invoice cannot have payments
        has_payment_none = directive.metadata.get('payment') == 'none'
        payment_children = [c for c in directive.children if c.type == DirectiveType.PAYMENT]
        if has_payment_none and payment_children:
            raise ValueError(f'Invoice {inv_id}: contradictory "payment: none" and payment: block')
        if has_posted_none and payment_children:
            raise ValueError(f'Invoice {inv_id}: cannot have payment: blocks on an unposted invoice (posted: none)')

        # Q-010 / Q-015: classify the existing record before any mutation.
        #   - matches directive byte-for-byte → 'unchanged' (no-op)
        #   - only difference is `posted → posted: none` → minimal Unpost,
        #     skip the destroy-and-rebuild (preserves entry GUIDs)
        #   - only difference is payment(s) the directive states and the
        #     invoice does not hold → apply just those via ApplyPayment on
        #     the still-posted invoice (preserves posting/entry GUIDs and
        #     does NOT orphan existing payment bank txs)
        #   - existing is posted, directive differs in other ways
        #     → full Unpost-rebuild-repost cycle (mirrors GnuCash UI)
        #   - existing is unposted → fall through to rebuild
        # Q-007's old behaviour ("posted is immutable, return skipped")
        # is gone — that left a permanent dead-end that contradicted the
        # GnuCash UI itself.
        status_on_success = 'created'
        inv_entry_blocks = [child for child in directive.children
                            if child.type == DirectiveType.INVOICE_ENTRY]
        paired_lines = [None] * len(inv_entry_blocks)
        orphaned_lines = []
        if existing is not None:
            # Which line each block edits, before anything is written and
            # before the invoice is compared to the file: a file naming the
            # same line twice, or a line that is another record's, is a
            # file to refuse, and every one of the paths below either writes
            # to the book or answers `unchanged` and returns.
            paired_lines, orphaned_lines = _entries_paired_with_blocks(
                book, inv_entry_blocks, list(existing.GetEntries()))
            # No slot keys to move onto fields, as the bill side has: an
            # invoice's `notes:` and `billing_id:` have been fields since
            # invoices were first imported, and were never written to its slot.
            # A payment block's memo belongs to the payment transaction, so
            # it is written there and is not a difference in the invoice.
            _correct_payment_memos(existing, directive, book)
            if _invoice_matches_directive(existing, directive, book):
                # Matching on every field it is compared by does not make the
                # amounts a printed invoice states right — they are derived, and nothing
                # above reads them.
                _refuse_figures_that_are_not_the_books(
                    existing, directive, is_bill=False)
                logging.debug(f"Invoice {inv_id} already matches directive; unchanged")
                return 'unchanged'
            if _is_only_unpost_diff(existing, directive, is_bill=False):
                logging.debug(
                    f"Invoice {inv_id}: only difference is posted→posted:none; "
                    f"minimal unpost (entry GUIDs preserved)"
                )
                # Checked here too: these two paths take a record whose
                # lines the file agrees with and change one thing about it,
                # so a printed invoice stating amounts the book contradicts would go
                # through on the strength of the payment it also appended.
                _refuse_figures_that_are_not_the_books(
                    existing, directive, is_bill=False)
                _make_pending_before_unpost(book, existing, 'invoice', inv_id)
                _emit_orphan_warning_before_unpost(
                    existing, 'invoice', inv_id, on_orphan_warning)
                existing.Unpost(False)
                return 'updated'
            added, added_pays = _is_only_added_payment_diff_invoice(existing, directive)
            if added:
                logging.debug(
                    f"Invoice {inv_id}: only difference is +{len(added_pays)} "
                    f"appended payment(s); applying incrementally (posting/entry/"
                    f"existing-payment GUIDs preserved)"
                )
                _refuse_figures_that_are_not_the_books(
                    existing, directive, is_bill=False)
                _apply_what_the_file_adds(
                    existing, added_pays, _asks_for_credit(directive),
                    book, is_bill=False, fx_rates=fx_rates)
                # Again, now the payments are in the lot: a block stating a
                # transaction the invoice did not settle yet is not this
                # record's to rename, so the pass at the top skipped the
                # one this run has just attached.
                _correct_payment_memos(existing, directive, book)
                return 'updated'
            status_on_success = 'updated'
            if existing.GetPostedTxn() is not None:
                # A payment is the edit a posted invoice takes; every
                # other change is the one that cannot be done quietly,
                # because it destroys the posting the book was booked
                # through and mints another.
                #
                # Quietly is the whole of it: a file that says `posted:
                # none` has asked for the unpost out loud, which is what
                # the refusal would tell its writer to go and do. So such a
                # file changes the lines and unposts in one step, and the
                # payments it orphans are warned about as any unpost's are.
                # Anything but a payment, asked as one question — the same
                # predicate the `unchanged` comparison and the add-a-payment
                # classifier use, so the three cannot drift apart. Named
                # field by field instead, the gate listed the lines, the
                # `posted:` block, the notes and the billing id, and let
                # `date_opened:`, `credit_note:` and a custom key through to
                # the rebuild — `credit_note:` deciding which way it
                # posts, so flipping it re-booked the posting the
                # other way round and reported `updated`.
                if not has_posted_none and not _invoice_non_payment_matches(
                        existing, directive,
                        counting_a_credit_request=False):
                    _refuse_editing_a_posted_record('invoice', inv_id)
                # What drew on the invoice's cost basis is made pending, as
                # `unpost-invoices` makes it, since the rebuild destroys that
                # cost basis.
                _make_pending_before_unpost(book, existing, 'invoice', inv_id)
                logging.debug(f"Invoice {inv_id} is posted but differs; unposting for rebuild")
                _emit_orphan_warning_before_unpost(
                    existing, 'invoice', inv_id, on_orphan_warning)
                existing.Unpost(False)

        if existing is None:
            customer = _resolve_cross_reference(
                'customer',
                directive.metadata.get('customer_id'),
                directive.metadata.get('customer_guid'),
                lambda i: _find_customers_by_id(book, i),
                lambda g: _find_customer_by_guid(book, g),
            )
            invoice = Invoice(book, inv_id, book.get_table().lookup("CURRENCY", directive.metadata['currency']), customer)
            if must_set_guid is not None:
                _set_object_guid(book, invoice, 'invoice', inv_id, must_set_guid)
        else:
            # Existing invoice (unposted now, after the Unpost above if
            # needed): reuse it, and edit the line each block named — paired
            # at the top, while the invoice was still whole.
            invoice = existing
            # A line no block named is gone from it. RemoveEntry is
            # essential before Destroy: gncEntryDestroy only sets the do_free
            # flag and drops the entry from the QofCollection — it does NOT
            # detach the entry from the invoice's internal entry list. Without
            # RemoveEntry, `gncInvoicePostToAccount` later iterates a list
            # that still contains the now-dangling pointer and segfaults
            # (reproduced on GnuCash 3.8 / ubuntu20).
            for old_entry in orphaned_lines:
                invoice.RemoveEntry(old_entry)
                old_entry.Destroy()
        invoice.BeginEdit()
        invoice.SetDateOpened(datetime.strptime(directive.metadata['date_opened'], "%Y-%m-%d"))
        # Before the entries and well before the posting, which is what reads
        # it: `gncInvoicePostToAccount` decides the splits' direction from
        # the flag, so one that becomes a credit note afterwards keeps
        # an invoice's posting.
        invoice.SetIsCreditNote(_is_a_credit_note(directive.metadata))

        if 'billing_id' in directive.metadata:
            _set_a_field(invoice, 'BillingID', directive.metadata['billing_id'],
                         repr(directive.line.strip()), 'billing_id')
        if 'notes' in directive.metadata:
            _set_a_field(invoice, 'Notes', directive.metadata['notes'],
                         repr(directive.line.strip()), 'notes')

        credit_blocks = []
        line_index = 0
        for entry_directive in directive.children:
            if entry_directive.type == DirectiveType.INVOICE_ENTRY:
                # Everything that can refuse the line is resolved before the
                # entry exists, so a refusal leaves no half-built `GncEntry`
                # in an open edit, attached to nothing — the shape
                # `transaction_under_construction` exists to keep out of the
                # book. Both of these raise: an account the book has not got,
                # and a tax table it has not got.
                inv_acct_name = entry_directive.metadata['account']
                inv_acct = find_account(book.get_root_account(), inv_acct_name)
                if inv_acct is None:
                    raise Exception(f'Account {inv_acct_name!r} not found when creating invoice entry')
                inv_tax_table = (
                    _the_tax_table_named(
                        book, entry_directive.metadata['tax_table'],
                        'invoice', directive.props['id'])
                    if 'tax_table' in entry_directive.metadata else None)
                # And these three: a discount that is not a number, a word
                # GnuCash has no name for, and a key belonging to a bill.
                inv_fields = _entry_fields_named(
                    entry_directive.metadata, 'invoice')

                entry = paired_lines[line_index]
                line_index += 1
                is_a_new_line = entry is None
                if is_a_new_line:
                    entry = Entry(book)
                    # The guid the file names, so a book rebuilt from an
                    # export holds the same lines it came from and anything
                    # referring to one still resolves. As a split's `guid:`
                    # is honoured, and for the same reason.
                    _set_the_entry_guid(book, entry, entry_directive.metadata)
                entry.BeginEdit()
                entry.SetDate(datetime.strptime(entry_directive.metadata['date'], "%Y-%m-%d"))
                _set_a_field(entry, 'Description', entry_directive.metadata['description'],
                             repr(entry_directive.line.strip()), 'description')
                # Q-011: `action` is optional. Omitting the directive line
                # is equivalent to `action: ""` — the entry's action is set
                # to empty. To preserve a non-empty action across re-imports
                # the user must include `action: "<value>"` explicitly; the
                # importer treats each directive as the full source of truth
                # for its fields, not a partial patch.
                _set_a_field(entry, 'Action', entry_directive.metadata.get('action', ''),
                             repr(entry_directive.line.strip()), 'action')
                entry.SetInvAccount(inv_acct)
                entry.SetQuantity(string_to_gnc_numeric_quantity(entry_directive.metadata['quantity']))
                entry.SetInvPrice(string_to_gnc_numeric_quantity(entry_directive.metadata['price']))
                # `taxable:` and `tax_included:` are set with the rest of the
                # fields below, having been read there as words rather than
                # compared against the string `true`.
                # Written whether the block states one or not: a line being
                # edited keeps whatever its block does not state, and a block
                # with no `tax_table:` is a line with none — as it is on a line
                # this file is creating. `None` is a value the setter takes,
                # measured on 3.8, 4.4, 5.10 and 5.15.
                entry.SetInvTaxTable(inv_tax_table)
                _apply_entry_fields(entry, inv_fields, 'invoice')
                if is_a_new_line:
                    invoice.AddEntry(entry)
                entry.CommitEdit()

                # Q-017's informational fields — `entry_amount:`,
                # `entry_tax:` and the `breakdown:` blocks — are checked once
                # the invoice is whole, below: a line's tax is fitted to the
                # whole invoice's, so what it states cannot be judged while
                # the lines after it do not exist yet.
            elif entry_directive.type == DirectiveType.POSTED:
                ar_acct_name = entry_directive.metadata['ar_account']
                ar_account = find_account(book.get_root_account(), ar_acct_name)
                if ar_account is None:
                    raise Exception(f'AR account {ar_acct_name!r} not found when posting invoice {directive.props["id"]}')
                _require_posting_currency_match(
                    directive.metadata['currency'], ar_account,
                    'invoice', inv_id, ar_acct_name)
                post_date = datetime.strptime(entry_directive.metadata['date'], "%Y-%m-%d")
                due_date = datetime.strptime(entry_directive.metadata['due'], "%Y-%m-%d")
                memo = entry_directive.metadata['memo']
                # Read as a word, as the entry flags are: compared against the
                # string `true`, `accumulate: True` posted with its splits
                # unaccumulated — one invoice answering the same spelling two
                # ways on adjacent blocks.
                accumulate = _a_yes_or_no(
                    entry_directive.metadata['accumulate'], 'accumulate',
                    'a posted block')

                # If the directive links an existing tx as the posted tx
                # (mirrors Q-016's payment `txn_guid:` linkage), attach
                # it instead of calling PostToAccount — PostToAccount
                # always mints a fresh tx, so calling both would leave
                # the standalone-imported tx orphan with no lot and the
                # AR account double-counted.
                declared_posted_guid = entry_directive.metadata.get('posted_txn_guid')
                linked_tx = None
                if _states_a_guid(declared_posted_guid):
                    guid_norm = _normalise_guid(declared_posted_guid)
                    linked_tx = _find_transaction_by_guid(book, guid_norm)
                if linked_tx is not None:
                    _attach_existing_tx_as_posted(
                        invoice, linked_tx, ar_account,
                        post_date, due_date, memo, accumulate,
                        book, 'invoice', inv_id,
                    )
                else:
                    _note_a_posting_guid_this_book_has_not_got(
                        declared_posted_guid, 'invoice', inv_id,
                        posting_was_this_books)
                    _attach_posting_rate(
                        invoice, book, directive, DirectiveType.INVOICE_ENTRY,
                        post_date, fx_rates, 'invoice', inv_id)
                    _require_the_account_can_hold_the_total(
                        invoice, ar_account, 'invoice', inv_id, ar_acct_name)
                    invoice.PostToAccount(ar_account, post_date, due_date, memo, accumulate, False)
                    # Override the transaction description GnuCash set automatically,
                    # so the roundtrip preserves the memo field exactly. Always a
                    # posting: `gncInvoicePostToAccount` returns none only for no
                    # invoice, no account or an invoice already posted, and this one
                    # is unposted with its account found above.
                    posting_txn = invoice.GetPostedTxn()
                    posting_txn.BeginEdit()
                    posting_txn.SetDescription(memo)
                    set_custom_metadata(posting_txn, _BUSINESS_GENERATED_META)
                    posting_txn.CommitEdit()
                    # Q-035: a foreign-currency A/R split is a cost basis —
                    # this many units at what the income was booked at.
                    record_cost_bases(book, posting_txn)
            else:
                # A payment: the only block left, any other refused before
                # anything was written.
                # Credit blocks wait for the rest. What a credit may take is
                # what the invoice still owes, and that depends on the cash
                # beside it — applied where its own line falls, a credit
                # written above a cash block took the whole of it and the
                # cash below it landed as a prepayment nobody asked for. The
                # file says the same thing whichever order it is written in.
                if _paid_from_credit(entry_directive.metadata):
                    credit_blocks.append(entry_directive)
                else:
                    _apply_payment_directive(invoice, entry_directive, book,
                                             is_bill=False, fx_rates=fx_rates)

        for credit_block in credit_blocks:
            _apply_payment_directive(invoice, credit_block, book, is_bill=False,
                                     fx_rates=fx_rates)

        # Q-015: auto_apply_credit consumes the customer's open prepayment
        # lots toward this invoice via gncInvoiceAutoApplyPayments. Cash
        # payments above are applied first; auto-apply then fills any
        # remaining balance from existing credit. A `from_credit:` block does
        # not come through here: it states the credit to spend and divides
        # that one itself.
        if _asks_for_credit(directive):
            if invoice.GetPostedTxn() is None:
                raise Exception(
                    f'Invoice {inv_id}: auto_apply_credit requires a posted: '
                    f'block (cannot apply credit to an unposted invoice)'
                )
            _apply_owner_credit(invoice)

        # And once the payments are in the lot, as the appended-payment path
        # does it: a transaction this run attached was not the invoice's
        # when the pass at the top ran, so its memo was not written then.
        _correct_payment_memos(invoice, directive, book)

        invoice.CommitEdit()

        # Q-017: every amount the printed invoice states — each line's `entry_amount:`,
        # `entry_tax:` and `breakdown:` blocks, and the three totals
        # — against the invoice that now exists. One call for the whole of
        # it, because a line's tax is fitted to the invoice's and cannot be
        # judged before its siblings exist. The same check runs on the paths
        # that change nothing, where a stale printed invoice used to walk straight past.
        _refuse_figures_that_are_not_the_books(invoice, directive,
                                               is_bill=False)

        _merge_custom_metadata(invoice, directive.metadata,
                               KNOWN_INVOICE_METADATA_KEYS)
        logging.debug(
            f"{'Updated' if status_on_success == 'updated' else 'Created'} "
            f"invoice {directive.props['id']}"
        )
        return status_on_success

    @staticmethod
    def import_bill(directive: PlaintextDirective, book: Book,
                    on_orphan_warning=None, fx_rates=None):
        bill_id = directive.props['id']
        # An expense voucher is a bill owned by an employee (Q-060), read by
        # this same code. Its `remittance:` blocks are put in place as the
        # lines they are stored as, before anything reads the block.
        owner_type = _owner_type_of(directive)
        known_keys = _known_bill_keys(directive)
        remittances = _expand_remittances(directive)
        _refuse_a_remittance_owed_in_another_currency(book, directive, remittances)

        # Resolve identity (Q-007): id ⇔ guid agreement, duplicate detection.
        # `book.InvoiceLookupByID` is unsuitable here: it returns None for
        # vendor bills (only customer invoices), so we use a Query filtered
        # by owner type — see _find_bills_by_id.
        existing, must_set_guid = _resolve_existing_or_none(
            _record_word(directive), bill_id, directive.metadata.get('guid'),
            lambda i: _find_bills_by_id(book, i, owner_type),
            lambda g: _find_bill_by_guid(book, g, owner_type),
            get_guid_str=_swig_invoice_guid_str,
        )
        _refuse_a_changed_currency(existing, directive, 'bill', bill_id)
        _refuse_a_record_that_would_lose_its_lines(
            existing, directive, DirectiveType.BILL_ENTRY, 'bill', bill_id)
        # Before anything unposts, as the invoice side asks it.
        posting_was_this_books = _the_file_states_a_posting_this_book_has(
            book, directive)
        _refuse_a_payment_guid_nothing_can_parse(directive)
        _refuse_one_split_stated_by_two_payment_blocks(directive)
        _refuse_a_payment_figure_nothing_can_read(directive)
        _refuse_a_credit_block_stating_a_transaction(directive)
        _refuse_a_credit_block_stating_an_account_or_a_date(directive)
        _refuse_a_payment_stating_a_posting(book, directive, existing)
        _refuse_a_payment_block_that_cannot_settle_its_record(book, directive, existing)
        _refuse_a_payment_account_its_transaction_did_not_use(book, directive)
        _refuse_a_payment_account_with_no_commodity(book, directive)
        _refuse_a_stated_amount_the_applied_splits_contradict(
            book, directive, _the_account_the_file_posts_to(book, directive))

        _refuse_a_block_nothing_reads_under_the_record(directive, 'bill')
        _refuse_blocks_out_of_their_order(directive, 'bill')

        # Validate: posted: none and a real posted: block are contradictory
        has_posted_none = directive.metadata.get('posted') == 'none'
        posted_children = [c for c in directive.children if c.type == DirectiveType.POSTED]
        if has_posted_none and posted_children:
            raise ValueError(f'Bill {bill_id}: contradictory "posted: none" and posted: block')
        if len(posted_children) > 1:
            raise ValueError(f'Bill {bill_id}: multiple posted: blocks are not allowed')

        # Validate: payment: none and a real payment: block are contradictory;
        # also, an unposted bill cannot have payments
        has_payment_none = directive.metadata.get('payment') == 'none'
        payment_children = [c for c in directive.children if c.type == DirectiveType.PAYMENT]
        if has_payment_none and payment_children:
            raise ValueError(f'Bill {bill_id}: contradictory "payment: none" and payment: block')
        if has_posted_none and payment_children:
            raise ValueError(f'Bill {bill_id}: cannot have payment: blocks on an unposted bill (posted: none)')

        # Q-010 / Q-015: same classification as import_invoice. Posted
        # bills are mutable via Unpost-edit-repost; identical re-imports
        # are unchanged; bare unpost (posted → posted: none, no other
        # change) skips the destroy-and-rebuild and preserves entry
        # GUIDs; appended payments hit the Q-015 fast path.
        status_on_success = 'created'
        bill_entry_blocks = [child for child in directive.children
                             if child.type == DirectiveType.BILL_ENTRY]
        paired_lines = [None] * len(bill_entry_blocks)
        orphaned_lines = []
        if existing is not None:
            # As the invoice side pairs them, and for the same reason: the
            # refusals land before the book is written to or the file is
            # answered `unchanged`.
            paired_lines, orphaned_lines = _entries_paired_with_blocks(
                book, bill_entry_blocks, list(existing.GetEntries()))
            migrated = _move_slot_keys_that_became_fields(existing, known_keys)
            # As the invoice side: the memo is the payment transaction's.
            _correct_payment_memos(existing, directive, book)
            if _bill_matches_directive(existing, directive, book):
                # As the invoice side, and for the same reason.
                _refuse_figures_that_are_not_the_books(
                    existing, directive, is_bill=True)
                # A remittance's two lines are the lines the book holds, and
                # what is said about them is a change of its own: a
                # `txn_guid:` added to a voucher already imported.
                if _write_remittance_keys(remittances, {
                        id(block): line for block, line
                        in zip(bill_entry_blocks, paired_lines)}):
                    migrated = True
                # As the invoice side: a migration is a change to save for.
                if migrated:
                    logging.debug(f"Bill {bill_id}: slot keys migrated to fields")
                    return 'updated'
                logging.debug(f"Bill {bill_id} already matches directive; unchanged")
                return 'unchanged'
            if _is_only_unpost_diff(existing, directive, is_bill=True):
                logging.debug(
                    f"Bill {bill_id}: only difference is posted→posted:none; "
                    f"minimal unpost (entry GUIDs preserved)"
                )
                # As on the invoice side: a printed bill changing one thing still has
                # to state the figures the book holds for everything else.
                _refuse_figures_that_are_not_the_books(
                    existing, directive, is_bill=True)
                _make_pending_before_unpost(book, existing, _record_word(directive), bill_id)
                _emit_orphan_warning_before_unpost(
                    existing, _record_word(directive), bill_id, on_orphan_warning)
                existing.Unpost(False)
                return 'updated'
            added, added_pays = _is_only_added_payment_diff_bill(existing, directive)
            if added:
                logging.debug(
                    f"Bill {bill_id}: only difference is +{len(added_pays)} "
                    f"appended payment(s); applying incrementally (posting/entry/"
                    f"existing-payment GUIDs preserved)"
                )
                _refuse_figures_that_are_not_the_books(
                    existing, directive, is_bill=True)
                _apply_what_the_file_adds(
                    existing, added_pays, _asks_for_credit(directive),
                    book, is_bill=True, fx_rates=fx_rates)
                # As the invoice side: again, now they are in the lot.
                _correct_payment_memos(existing, directive, book)
                _write_remittance_keys(remittances, {
                    id(block): line for block, line
                    in zip(bill_entry_blocks, paired_lines)})
                return 'updated'
            status_on_success = 'updated'
            if existing.GetPostedTxn() is not None:
                # As the invoice side: a file saying `posted: none` has asked
                # for the unpost out loud and is not refused for it.
                # As the invoice side asks it: anything but a payment.
                if not has_posted_none and not _bill_non_payment_matches(
                        existing, directive,
                        counting_a_credit_request=False):
                    _refuse_editing_a_posted_record(_record_word(directive), bill_id)
                # As the invoice side: what drew on the bill's cost basis is
                # made pending.
                _make_pending_before_unpost(book, existing, _record_word(directive), bill_id)
                logging.debug(f"Bill {bill_id} is posted but differs; unposting for rebuild")
                _emit_orphan_warning_before_unpost(
                    existing, _record_word(directive), bill_id, on_orphan_warning)
                existing.Unpost(False)

        if existing is None:
            # A vendor bill is a gncInvoice with a Vendor owner; the SWIG
            # `Bill` class (a subclass of Invoice) is what makes AddEntry /
            # RemoveEntry dispatch to the gncBill* functions, so we construct
            # it as Bill rather than Invoice.
            if _is_a_voucher(directive):
                # An expense voucher's owner is the employee (Q-060).
                vendor = _resolve_cross_reference(
                    'employee',
                    directive.metadata.get('employee_id'),
                    directive.metadata.get('employee_guid'),
                    lambda i: _find_employees_by_id(book, i),
                    lambda g: _find_employee_by_guid(book, g),
                )
            else:
                vendor = _resolve_cross_reference(
                    'vendor',
                    directive.metadata.get('vendor_id'),
                    directive.metadata.get('vendor_guid'),
                    lambda i: _find_vendors_by_id(book, i),
                    lambda g: _find_vendor_by_guid(book, g),
                )
            bill = Bill(book, bill_id, book.get_table().lookup("CURRENCY", directive.metadata['currency']), vendor)
            if must_set_guid is not None:
                _set_object_guid(book, bill, 'bill', bill_id, must_set_guid)
        else:
            # Existing bill (unposted now, after the Unpost above if needed):
            # reuse it, and edit the line each block named, as the invoice
            # side does it. `_find_bills_by_id` / `_find_bill_by_guid` return
            # a Bill, so RemoveEntry dispatches to gncBillRemoveEntry
            # (correctly clearing the bill's entry list).
            bill = existing
            for old_entry in orphaned_lines:
                bill.RemoveEntry(old_entry)
                old_entry.Destroy()
        bill.BeginEdit()
        bill.SetDateOpened(datetime.strptime(directive.metadata['date_opened'], "%Y-%m-%d"))
        bill.SetIsCreditNote(   # before the posting, as the invoice sets it
            _is_a_credit_note(directive.metadata))

        # As the invoice writes them. Read and compared but never written,
        # `notes:` went to the slot, `GetNotes()` stayed empty, and the
        # comparison that reads it could never answer `unchanged` — so every
        # re-import of an unchanged ledger unposted the bill and built it
        # again, destroying the posting and orphaning its payments each time.
        if 'billing_id' in directive.metadata:
            _set_a_field(bill, 'BillingID', directive.metadata['billing_id'],
                         repr(directive.line.strip()), 'billing_id')
        if 'notes' in directive.metadata:
            _set_a_field(bill, 'Notes', directive.metadata['notes'],
                         repr(directive.line.strip()), 'notes')
        credit_blocks = []
        line_index = 0
        made_lines = {}

        for entry_directive in directive.children:
            if entry_directive.type == DirectiveType.BILL_ENTRY:
                # Resolved before the entry exists, as the invoice side does
                # it: a refusal after `Entry(book)` leaves a half-built entry
                # in an open edit, attached to nothing.
                bill_acct_name = entry_directive.metadata['account']
                bill_acct = find_account(book.get_root_account(), bill_acct_name)
                if bill_acct is None:
                    raise Exception(f'Account {bill_acct_name!r} not found when creating bill entry')
                bill_tax_table = (
                    _the_tax_table_named(
                        book, entry_directive.metadata['tax_table'],
                        'bill', directive.props['id'])
                    if 'tax_table' in entry_directive.metadata else None)
                # And these three: a word GnuCash has no name for, and a key
                # belonging to an invoice.
                bill_fields = _entry_fields_named(
                    entry_directive.metadata, 'bill')
                # Before `Entry(book)`, with the account and the tax table,
                # so a chargeback customer the book has not got leaves no
                # half-built entry behind.
                billed_to = _the_customer_billed(
                    book, bill_fields['billable_to'], directive.props['id'])

                entry = paired_lines[line_index]
                line_index += 1
                is_a_new_line = entry is None
                if is_a_new_line:
                    entry = Entry(book)
                    # The guid the file names, so a book rebuilt from an
                    # export holds the same lines it came from and anything
                    # referring to one still resolves. As a split's `guid:`
                    # is honoured, and for the same reason.
                    _set_the_entry_guid(book, entry, entry_directive.metadata)
                entry.BeginEdit()
                entry.SetDate(datetime.strptime(entry_directive.metadata['date'], "%Y-%m-%d"))
                _set_a_field(entry, 'Description', entry_directive.metadata['description'],
                             repr(entry_directive.line.strip()), 'description')
                # One action field on a `GncEntry`, shown in the Action column
                # of the bill window as well as the invoice window — measured
                # on 5.10, `Material` written, saved and read back. Left
                # unwritten for a long time on the belief that bills had none,
                # which dropped it from every bill this tool imported.
                _set_a_field(entry, 'Action', entry_directive.metadata.get('action', ''),
                             repr(entry_directive.line.strip()), 'action')
                entry.SetBillAccount(bill_acct)
                entry.SetQuantity(string_to_gnc_numeric_quantity(entry_directive.metadata['quantity']))
                entry.SetBillPrice(string_to_gnc_numeric_quantity(entry_directive.metadata['price']))
                # `taxable:` and `tax_included:` are set with the rest of the
                # fields below. A bill entry's `tax_included: true` means the
                # entered price already contains the tax, so GnuCash backs the
                # net out at post time (net = gross / (1 + total_rate)); the
                # key is optional here and defaults to false, tax on top.
                # Written whether the block states one or not, as the invoice
                # side writes it: a line being edited keeps whatever its block
                # does not state, and a block with no `tax_table:` is a line
                # with none.
                entry.SetBillTaxTable(bill_tax_table)
                _apply_entry_fields(entry, bill_fields, 'bill', billed_to)
                # `bill` is a Bill, so AddEntry dispatches to gncBillAddEntry,
                # which sets the entry's bill-side owner pointer. GnuCash then
                # persists the bill-side tax flags (b-taxable / b-taxincluded);
                # the customer-invoice Invoice.AddEntry would drop them on save
                # and over-tax the bill.
                if is_a_new_line:
                    bill.AddEntry(entry)
                else:
                    _set_the_lines_bill_pointer(entry, bill)
                entry.CommitEdit()
                made_lines[id(entry_directive)] = entry

                # `entry_amount:`, `entry_tax:` and the `breakdown:` blocks
                # are checked below, once every line of the bill exists — a
                # line's tax is fitted to the bill's, so it cannot
                # be judged a line at a time. Nothing read them at all until
                # now: a bill printed by an earlier release, whose amounts
                # were quantity × price, re-imported reporting `unchanged`
                # against a book that posts something else.
            elif entry_directive.type == DirectiveType.POSTED:
                ap_acct_name = entry_directive.metadata['ap_account']
                ap_account = find_account(book.get_root_account(), ap_acct_name)
                if ap_account is None:
                    raise Exception(f'AP account {ap_acct_name!r} not found when posting bill {directive.props["id"]}')
                _require_posting_currency_match(
                    directive.metadata['currency'], ap_account,
                    'bill', bill_id, ap_acct_name)
                post_date = datetime.strptime(entry_directive.metadata['date'], "%Y-%m-%d")
                due_date = datetime.strptime(entry_directive.metadata['due'], "%Y-%m-%d")
                memo = entry_directive.metadata['memo']
                accumulate = _a_yes_or_no(   # a word, as on the invoice side
                    entry_directive.metadata['accumulate'], 'accumulate',
                    'a posted block')

                declared_posted_guid = entry_directive.metadata.get('posted_txn_guid')
                linked_tx = None
                if _states_a_guid(declared_posted_guid):
                    guid_norm = _normalise_guid(declared_posted_guid)
                    linked_tx = _find_transaction_by_guid(book, guid_norm)
                if linked_tx is not None:
                    _attach_existing_tx_as_posted(
                        bill, linked_tx, ap_account,
                        post_date, due_date, memo, accumulate,
                        book, 'bill', bill_id,
                    )
                else:
                    _note_a_posting_guid_this_book_has_not_got(
                        declared_posted_guid, 'bill', bill_id,
                        posting_was_this_books)
                    _attach_posting_rate(
                        bill, book, directive, DirectiveType.BILL_ENTRY,
                        post_date, fx_rates, 'bill', bill_id)
                    _require_the_account_can_hold_the_total(
                        bill, ap_account, 'bill', bill_id, ap_acct_name)
                    bill.PostToAccount(ap_account, post_date, due_date, memo, accumulate, False)
                    # Override the transaction description GnuCash set automatically,
                    # so the roundtrip preserves the memo field exactly. Always a
                    # posting, for the reason the invoice side states.
                    posting_txn = bill.GetPostedTxn()
                    posting_txn.BeginEdit()
                    posting_txn.SetDescription(memo)
                    set_custom_metadata(posting_txn, _BUSINESS_GENERATED_META)
                    posting_txn.CommitEdit()
                    # Q-035: a foreign-currency A/P split is a cost basis —
                    # this many units at what the expense was booked at.
                    record_cost_bases(book, posting_txn)
            else:
                # A payment, as on the invoice side.
                # After the cash, for the reason stated on the invoice side.
                if _paid_from_credit(entry_directive.metadata):
                    credit_blocks.append(entry_directive)
                else:
                    _apply_payment_directive(bill, entry_directive, book,
                                             is_bill=True, fx_rates=fx_rates)

        for credit_block in credit_blocks:
            _apply_payment_directive(bill, credit_block, book, is_bill=True,
                                     fx_rates=fx_rates)

        # Q-015: symmetric to the invoice side — consume vendor credit lots.
        # A `from_credit:` block does not come through here: it names the
        # credit to spend and divides that one itself.
        if _asks_for_credit(directive):
            if bill.GetPostedTxn() is None:
                raise Exception(
                    f'Bill {bill_id}: auto_apply_credit requires a posted: '
                    f'block (cannot apply credit to an unposted bill)'
                )
            # Q-035: what the book overpaid a vendor is currency it has a claim
            # on, at the cost it was sent at, and applying part of that claim
            # carves the split it lives on — so the cost basis follows what is left,
            # exactly as it does on the receivable side.
            _apply_owner_credit(bill)

        # As the invoice side: once the payments are in the lot.
        _correct_payment_memos(bill, directive, book)

        bill.CommitEdit()

        # Every amount the printed bill states, as on the invoice side. Unread until
        # now: a printed bill saying `bill_total: 300.00` imported quietly against an
        # A/P split of 300.01.
        _refuse_figures_that_are_not_the_books(bill, directive, is_bill=True)

        _merge_custom_metadata(bill, directive.metadata, known_keys)
        _write_remittance_keys(remittances, made_lines)
        logging.debug(
            f"{'Updated' if status_on_success == 'updated' else 'Created'} "
            f"bill {directive.props['id']}"
        )
        return status_on_success

    def import_business_objects(self, directives: List[PlaintextDirective], book: Book,
                                 on_directive_status=None,
                                 on_orphan_warning=None,
                                 fx_rates=None):
        """Import every business-object directive and report per-record status.

        `on_directive_status(kind, id, status)` is invoked once per directive
        with kind ∈ {'customer','vendor','taxtable','invoice','bill'} and
        status ∈ {'created','updated','unchanged','skipped'} (Q-010).
        Default is no-op for library callers; the CLI passes a callback
        that prints '<kind> "<id>": <status>' lines so the user sees
        activity inline.

        `on_orphan_warning(kind, id, orphans)` is invoked when a re-import
        of a *paid* invoice/bill is about to call `Unpost(False)`
        (Q-015): the helper captures the still-attached payment-class
        transactions before the unpost destroys the lot, and the callback
        gets the list so the CLI can render the same orphan-payment
        warning block that `unpost-invoices` / `unpost-bills` emit.
        `orphans` is a `List[OrphanPayment]`.

        Returns a `BusinessObjectImportResult` with per-type counts so the
        caller can render an aggregate summary at the end of the import.
        """
        cb = on_directive_status or (lambda *_: None)
        result = BusinessObjectImportResult()

        # Book-level company identity first — independent of everything else.
        for directive in directives:
            if directive.type == DirectiveType.COMPANY:
                cname = directive.metadata.get('name', '?')
                try:
                    status = self.import_company(directive, book)
                except Exception as e:
                    raise ValueError(f'company "{cname}": {_said_plainly(e)}') from e
                result.tally('company', status)
                cb('company', cname, status)

        # Customers and vendors first (invoices/bills depend on them)
        for directive in directives:
            if directive.type == DirectiveType.CUSTOMER:
                cid = directive.props.get('id', '?')
                try:
                    status = self.import_customer(directive, book)
                except Exception as e:
                    raise ValueError(f'customer "{cid}": {_said_plainly(e)}') from e
                result.tally('customer', status)
                cb('customer', cid, status)
            elif directive.type == DirectiveType.VENDOR:
                vid = directive.props.get('id', '?')
                try:
                    status = self.import_vendor(directive, book)
                except Exception as e:
                    raise ValueError(f'vendor "{vid}": {_said_plainly(e)}') from e
                result.tally('vendor', status)
                cb('vendor', vid, status)
            elif directive.type == DirectiveType.EMPLOYEE:
                eid = directive.props.get('id', '?')
                try:
                    status = self.import_employee(directive, book)
                except Exception as e:
                    raise ValueError(f'employee "{eid}": {_said_plainly(e)}') from e
                result.tally('employee', status)
                cb('employee', eid, status)

        # Then tax tables
        for directive in directives:
            if directive.type == DirectiveType.TAXTABLE:
                tname = directive.props.get('name', '?')
                try:
                    status = self.import_taxtable(directive, book)
                except Exception as e:
                    raise ValueError(f'taxtable "{tname}": {_said_plainly(e)}') from e
                result.tally('taxtable', status)
                cb('taxtable', tname, status)

        # Finally, invoices and bills
        for directive in directives:
            if directive.type == DirectiveType.INVOICE:
                iid = directive.props.get('id', '?')
                try:
                    status = self.import_invoice(directive, book,
                                                 on_orphan_warning=on_orphan_warning,
                                                 fx_rates=fx_rates)
                except Exception as e:
                    raise ValueError(f'invoice "{iid}": {_said_plainly(e)}') from e
                result.tally('invoice', status)
                cb('invoice', iid, status)
            elif directive.type == DirectiveType.BILL:
                bid = directive.props.get('id', '?')
                kind = 'expense_voucher' if _is_a_voucher(directive) else 'bill'
                try:
                    status = self.import_bill(directive, book,
                                              on_orphan_warning=on_orphan_warning,
                                              fx_rates=fx_rates)
                except Exception as e:
                    raise ValueError(f'{kind} "{bid}": {_said_plainly(e)}') from e
                result.tally(kind, status)
                cb(kind, bid, status)

        # Then the bank transactions the vouchers' remittances state, once
        # every voucher of the file is in: one transaction pays the
        # remittances of every employee it covers (Q-060).
        for guid, status in _link_remittance_transactions(directives, book):
            result.tally('remittance', 'updated' if status == 'linked' else status)
            cb('remittance transaction', guid, status)

        return result
