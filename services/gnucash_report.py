#!/usr/bin/env python
"""Render an invoice or a bill by asking GnuCash to render it.

The printed invoice is GnuCash's own — by default the **Printable Invoice** report, which
is what GnuCash's own Print Invoice button draws: `Invoice #<id>` at the top
left, the customer on one side and your company on the other, then Date /
Description / Action / Quantity / Unit Price / Discount / Taxable / Total, and
Net Price, Tax, Total Price and Amount Due beneath. Nothing here reimplements
a layout, a column rule or a total; this module hands GnuCash a guid and asks
it to draw.

Which report draws it is the caller's to choose — one of the five GnuCash
ships, or one the reader wrote — and that is the whole of this project's
customisation story, because a report is what a printed invoice here is. See
`render_invoice_html`.

**Guile runs inside this process.** `scm_init_guile()` on the already-loaded
libguile puts a Scheme interpreter in the same process that has the book open,
and because the Python bindings and Guile's are the same C library sharing the
same globals, `gnc-get-current-session` answers with the session Python
opened. Nothing is shelled out to and no book is opened twice.

That is what makes every supported build work, GnuCash 3.8 included. Driving
`gnucash-cli` would have left 3.8 out — it has none — and driving a standalone
Guile would have left every build out, because `qof-session-begin` is exposed
to Guile on no version. Both were tried; sharing the process is what works.

The two eras differ only in names, and the setup strings below hold them:
* 4.x/5.x load modules with `use-modules`; 3.8 needs `gnc:module-load` first;
* the report module is `(gnucash reports standard invoice)` on 4.x/5.x and
  `(gnucash report invoice)` on 3.8;
* the option API is `gnc-set-option` on 4.x/5.x, `gnc:option-set-value` on 3.8.

A stylesheet module is loaded on both, because a report is drawn through one
and a build with none registered fails inside `symbol->string` on a #f name —
which reads like a bug in the caller and is not.
"""
import contextlib
import ctypes
import html as html_escaping
import os
import re
import tempfile
from pathlib import Path
from typing import Optional

from infrastructure.guile import load_guile
from services.invoice_style import the_books_invoice_style

# GnuCash's "Printable Invoice", the report its own Print Invoice button
# uses.
PRINTABLE_INVOICE_GUID = '5123a759ceb9483abf2182d01c140e8d'

# Printable, Easy and Fancy Invoice are three `gnc:define-report` calls in one
# `invoice.scm`, differing only in their option defaults and sharing one
# `'renderer reg-renderer` — read out of the shipped file on 5.10 and 3.8,
# where the three guids are also identical.
#
# So they are one report as far as anything here needs to know, and both of the
# checks below belong to all three rather than to whichever one this tool
# picks by default:
#
#   * `reg-renderer` draws `gnc:html-make-generic-warning` — "No valid invoice
#     selected." — for a guid the book does not hold, with no `invoice-title`
#     div, which is what that check exists to catch;
#   * all three build their company and client blocks from the same
#     `make-company-table` / `make-client-table`, so a block missing from one
#     is a GnuCash this tool does not know rather than that report's design.
INVOICE_FAMILY_GUIDS = frozenset({
    PRINTABLE_INVOICE_GUID,
    '67112f318bef4fc496bdc27d106bbda4',   # Easy Invoice
    '3ce293441e894423a2425d7a22dd1ac6',   # Fancy Invoice
})

TAX_INVOICE_GUID = '0769e242be474010b4acf264a5512e6e'

# Loading Tax Invoice's module registers a second report beside it, measured
# on 5.10 and 3.8. It is reachable by name the moment the module is loaded, so
# it is checked and its options are set like the rest rather than being a
# report this tool made reachable and then left unguarded.
AUSTRALIAN_TAX_INVOICE_GUID = '3dbbc2584da64e7a8674355bc3fbfe3d'

# What each report this tool *advertises* writes for a real invoice or bill and
# not for its "no invoice selected" warning, so the warning GnuCash draws for
# a guid the open book does not hold can be told apart from a real invoice. Every one of these is a
# structure rather than a sentence, because the sentences are translated.
#
# Asked of the report that drew, so naming one changes nothing about whether
# it is checked. A report of the reader's own is deliberately absent: this
# project has no claim on someone else's markup, and what is asked of those is
# that something was drawn at all.
#
# Measured, per report, on GnuCash 5.10 and 3.8:
#
#   the invoice family  `reg-renderer` draws `gnc:html-make-generic-warning`
#                       with no heading div;
#   Tax Invoice         builds its HTML from an eguile template and writes
#                       neither that div nor that warning. Its HTML for no invoice is a
#                       232-byte fragment — a DOCTYPE, an `<h2>`, one `<p>`,
#                       and closing tags for elements it never opened — where
#                       a real one is ~4kB opening `<html dir='auto'>` with a
#                       `<title>`. So `<title` is the thing it writes for a
#                       real invoice or bill and not otherwise.
_DREW_A_REAL_ONE = {
    **dict.fromkeys(INVOICE_FAMILY_GUIDS, 'class="invoice-title"'),
    TAX_INVOICE_GUID: '<title',
    AUSTRALIAN_TAX_INVOICE_GUID: '<title',   # same eguile machinery
}


# The era's names, worked out once per process — see `_dialect`.
_dialect_cache = None

# `.scm` files already loaded into this interpreter, mapped to the template
# guids each one registered, so a run printing a whole book loads each file
# once rather than once per invoice and still knows whose reports those are
# for every invoice after the first.
_loaded_report_files = {}

#: Whether this process has read the reader's own GnuCash configuration.
#: Once, for the reason `_loaded_report_files` exists: a run printing a whole
#: book would otherwise re-read it per invoice, and re-registering a report
#: guid is refused by `gnc:define-report` as a duplicate.
_read_the_readers_gnucash = False

#: The files GnuCash reads at startup, and this did not. They hold what the
#: reader set in GnuCash's own dialogs, and an invoice printed without them is printed
#: at defaults the reader has already changed.
#:
#: Measured, on a printed invoice whose every table came out `border="0.0"`: the reader's
#: `Table border width` of 1 lives in `stylesheets-2.0`, so their invoice has
#: a box round every table and the same invoice printed here had none. Same
#: report, same stylesheet by name, same CSS — a setting of theirs we never
#: read.
#:
#: `saved-reports-*` are the same thing for a report configuration saved from
#: the report's own options dialog. Both are loaded by GnuCash's
#: `gnc_load_scm_config` when it starts, beside `config-user.scm`.
_THE_READERS_GNUCASH = ('stylesheets-2.0',
                        'saved-reports-2.4', 'saved-reports-2.8')


class ReportNotDrawnError(RuntimeError):
    """GnuCash's report did not draw the invoice, bill or statement, and why.

    Its own class rather than a bare `RuntimeError` so the commands can turn
    it into the sentence it is written as. A refusal a reader cannot read
    tells them nothing about what to do next, which is why `print-invoice`
    already translates `UnwritableFigureError` the same way.
    """

# Loading the modern names first: a 4.x/5.x build has none of the 3.8 ones, and
# a 3.8 build has none of the modern ones, so whichever loads is this build's.
_MODERN_SETUP = '''
(use-modules (gnucash engine) (gnucash app-utils) (gnucash report))
(use-modules (gnucash reports standard invoice))
(use-modules (gnucash report stylesheets plain))
;; `gnc-build-userdata-path`, for reading the reader's own GnuCash
;; configuration — in a `catch` and after the report modules, because a build
;; without it can still draw every invoice. Loaded first and bare, its
;; absence aborted the whole setup and the reader was told the Printable
;; Invoice report is not registered, which is not what went wrong. The one
;; place it is called is inside a `catch` of its own.
(catch #t (lambda () (use-modules (gnucash core-utils))) (lambda i #f))
;; The other stylesheets GnuCash ships, so a reader who set their invoice to
;; one of them gets it. `(gnucash report)` does not pull these in — its
;; `report-module-loader` is exported for the application to call, and this is
;; not the application — and a `stylesheets-2.0` entry names its template with
;; `gnc:html-style-sheet-template-find`, which answers #f for one that never
;; registered. The file's own `(if template …)` then drops that entry in
;; silence, so a reader who customised Easy or Technicolor would have had
;; their settings passed over with nothing said.
;;
;; Each in its own `catch`: a build missing one must not lose the others, and
;; the four are separate modules that have moved between releases.
(catch #t (lambda () (use-modules (gnucash report stylesheets footer)))
       (lambda i #f))
(catch #t (lambda () (use-modules (gnucash report stylesheets head-or-tail)))
       (lambda i #f))
(catch #t (lambda () (use-modules (gnucash report stylesheets css)))
       (lambda i #f))
'''

_LEGACY_SETUP = '''
(use-modules (gnucash gnc-module))
(gnc:module-system-init)
(gnc:module-load "gnucash/engine" 0)
(gnc:module-load "gnucash/app-utils" 0)
(gnc:module-load "gnucash/report/report-system" 0)
(use-modules (gnucash report report-system))
(use-modules (gnucash report invoice))
(use-modules (gnucash report stylesheet-plain))
;; And the rest of them — see `_MODERN_SETUP` for why. 3.8 spells each as its
;; own `stylesheet-<name>` module rather than a `stylesheets` package.
(catch #t (lambda () (use-modules (gnucash report stylesheet-footer)))
       (lambda i #f))
(catch #t (lambda () (use-modules (gnucash report stylesheet-head-or-tail)))
       (lambda i #f))
(catch #t (lambda () (use-modules (gnucash report stylesheet-css)))
       (lambda i #f))
;; `gnc-build-userdata-path` — see `_MODERN_SETUP` for why this is caught.
;; 3.8 keeps the module under the same name as 4.x/5.x, which nothing else
;; here does: `/usr/share/gnucash/scm/gnucash/core-utils.scm` re-exports it.
(catch #t (lambda () (use-modules (gnucash core-utils))) (lambda i #f))
;; The report registry — `gnc-report-add`, which `gnc:make-report` calls, and
;; `gnc-report-find`. On 3.8 they are not in the report-system module but in
;; its SWIG module, so without this `gnc:make-report` looks broken when it is
;; only missing an import.
(use-modules (sw_report_system))
(use-modules (srfi srfi-1))
'''


# The book's `date_format` written the way QOF's own setting spells it.
#
# `date_format` reaches the posted and due dates only; every other
# date on the printed invoice — each entry's, each payment's, "printed on" — is written
# by `qof-print-date`, which reads this process-wide setting. GnuCash's GUI
# writes it at startup from its preference; a process that only loaded the
# library leaves it at `QOF_DATE_FORMAT_LOCALE`, so those dates followed the
# locale of whoever ran the command while those two followed the book.
#
# Setting it from the book is what makes every date on one printed invoice read one way. QOF takes a
# style and not a format string — `qof_date_format_set` "checks to make sure
# it's a legal value" and `QOF_DATE_FORMAT_CUSTOM` is the check printer's —
# so only these four can be matched. Values from `QofDateFormat` in
# `gnc-date.h`; the strings are what each style prints.
_QOF_DATE_STYLES = {
    '%Y-%m-%d': 3,      # QOF_DATE_FORMAT_ISO
    '%m/%d/%Y': 0,      # QOF_DATE_FORMAT_US
    '%d/%m/%Y': 1,      # QOF_DATE_FORMAT_UK
    '%d.%m.%Y': 2,      # QOF_DATE_FORMAT_CE
}


def _say_nothing(*_args, **_kwargs) -> None:
    """The `warn` a library caller who passed none gets."""


def _write_every_date_the_books_way(book, warn, otherwise: Optional[str] = None):
    """Point QOF at the book's `date_format`, and say so when it cannot be.

    Returns what QOF held before, for the caller to put back: it is a global
    of the whole process, and a command that printed one invoice or statement
    should not leave every later one — or the next test in the file — reading
    its book's format.

    `otherwise` is the format to write where the book states none. A printed
    invoice passes nothing and keeps GnuCash's own default, which follows the
    locale of whoever ran the command (CLAUDE.md finding 15). A statement
    passes `%Y-%m-%d`, because every date gnucash-plaintext writes is ISO and a
    statement whose date order changed with the machine that drew it could not
    be compared with the same statement drawn anywhere else.
    """
    from infrastructure.gnucash.engine import load_gnc_engine
    from infrastructure.gnucash.kvp import get_book_string_option

    wanted = (get_book_string_option(book, 'Business',
                                     'Fancy Date Format/custom') or '').strip()
    if not wanted:
        wanted = (otherwise or '').strip()
    if not wanted:
        return None

    lib = load_gnc_engine()
    style = _QOF_DATE_STYLES.get(wanted)
    if style is None:
        # Settable, and said out loud. A format QOF has no style for is a
        # perfectly good thing to want on those two dates — it is
        # the reason `date_format` takes a format string at all — but the
        # other dates on the printed invoice cannot be made to match it, and a
        # reader who is not told will see two formats on one invoice and think
        # this broken.
        warn(f'the book\'s date_format is {wanted!r}, which GnuCash has '
             f'no date style for — the posted date and the due date '
             f'will read that way and every other date the report prints will '
             f'follow this machine\'s locale. For one format throughout, '
             f'use one of: '
             + ', '.join(sorted(_QOF_DATE_STYLES)),
             key=('date_format', wanted))
        return None

    before = lib.qof_date_format_get()
    lib.qof_date_format_set(style)
    return before


def _restore_the_date_style(before) -> None:
    """Put QOF back where it was, for the reason `_make_current(None)` exists."""
    if before is None:
        return
    from infrastructure.gnucash.engine import load_gnc_engine

    load_gnc_engine().qof_date_format_set(before)


def _under_a_utf8_ctype(scheme: str) -> str:
    """`scheme`, run with a UTF-8 character set and the old one put back.

    GnuCash 3.4 turns a book option's C string into a Scheme string through
    the locale's codeset, so under `LC_CTYPE=C` the company name reaches the
    printed invoice as one `?` per UTF-8 byte while the book still holds it intact.
    Telling the output port `UTF-8` does not help: the characters are already
    gone by the time anything is written.

    **`LC_CTYPE` and not `LC_ALL`.** The codeset is the only category in
    question — it is what `nl_langinfo(CODESET)` reads — and `LC_ALL` would
    take `LC_TIME`, `LC_NUMERIC` and `LC_MONETARY` with it on every build. A
    printed invoice whose dates have no book format follows the reader's locale through
    `qof-print-date`, and its amounts follow `gnc_localeconv` through
    `xaccPrintAmount`, so a reader in `de_DE.UTF-8` would have had their
    `1.234,56` turned into `1,234.56` and their dates into `C`'s. No test
    here could have caught that: every container runs `C.UTF-8` already, so
    the forced value equals the inherited one.

    Guile's own `setlocale` and not Python's `locale.setlocale`, which was
    tried and does not work: Guile settles its charset when it starts, so a
    change made underneath it from Python leaves the printed invoice still full of `?`.

    The locale is process-wide, like the date style, so it is restored for the
    same reason — the next invoice or statement in this process, and the next test in this
    pytest run, must not inherit it. `dynamic-wind` rather than a Python
    `finally` because the value never has to cross back: Guile's
    `(setlocale LC_CTYPE)` reads the current one, and only Guile can put it
    back in a way Guile itself notices.

    Every step is caught. A build with no `C.UTF-8` must still print the invoice or statement:
    a name that survives is worth having and not worth refusing over.
    """
    return (
        '(let ((was (catch #t (lambda () (setlocale LC_CTYPE))'
        ' (lambda ignored #f))))'
        '  (dynamic-wind'
        '    (lambda () (catch #t (lambda () (setlocale LC_CTYPE "C.UTF-8"))'
        ' (lambda ignored #f)))'
        f'    (lambda () {scheme})'
        '    (lambda () (catch #t (lambda () (if was (setlocale LC_CTYPE was)))'
        ' (lambda ignored #f)))))'
    )


def _make_current(session) -> None:
    """Tell GnuCash which book everything else is about.

    Declared in `infrastructure/gnucash/engine.py` with every other C call, so
    one place decides the signatures — the ratchet test enforces it.
    """
    from infrastructure.gnucash.engine import load_gnc_engine

    load_gnc_engine().gnc_set_current_session(
        int(session.instance) if session is not None else None)


def _party(doc):
    """The customer, the vendor or the employee — whoever this invoice's,
    bill's or expense voucher's owner is."""
    from gnucash.gnucash_business import GNC_OWNER_EMPLOYEE, GNC_OWNER_VENDOR

    owner = doc.GetOwner()
    if owner.GetType() == GNC_OWNER_VENDOR:
        return owner.GetVendor()
    if owner.GetType() == GNC_OWNER_EMPLOYEE:
        return owner.GetEmployee()
    return owner.GetCustomer()


def _extra_text(doc) -> tuple:
    """The two free-text blocks: the seller's, and this owner's.

    The seller's block states first what this format keeps and GnuCash's printed invoice
    has no row for — the GST and each PST registration number, which GnuCash
    has no field for at all and this tool writes into book options of its own.
    A Canadian invoice is required to state the GST/HST number, so leaving it
    to whatever the seller typed as free text would print an invoice that is
    not one. Then the free text itself.

    The owner's is a custom key on the customer or vendor, which the plaintext
    format already round-trips. Both print as they stand — no rule is inferred
    from them, which is what makes "a different website for this customer" a
    thing you write on the customer rather than a template you maintain.

    Only the `extra_text` keys are read out of either slot. The rest of what is
    in there is the book owner's own — a fiscal year end, a credit rating — and
    the printed invoice goes to the other party.
    """
    from infrastructure.gnucash.kvp import (
        get_book_custom_metadata,
        get_book_string_option,
        get_custom_metadata,
    )
    from services.invoice_renderer import split_pst_numbers

    book = doc.GetBook()
    lines = []
    gst = (get_book_string_option(book, 'Business',
                                  'Company GST Number') or '').strip()
    if gst:
        lines.append(f'GST: {gst}')
    for pst in split_pst_numbers(
            get_book_string_option(book, 'Business', 'Company PST Number')):
        lines.append(f'PST: {pst}')
    free = _free_text(get_book_custom_metadata(book))
    if free:
        lines.append(free)
    company = '\n'.join(lines)

    return company, _free_text(get_custom_metadata(_party(doc)) or {})


def _free_text(held: dict) -> str:
    """The `extra_text1:`, `extra_text2:` … lines a slot holds, in order.

    One key per line, for the reason an address is written that way: a value
    here is one line, there is no escape for a newline, and a quoted value
    does not span lines. So more lines is more keys.

    Numbered from one without brackets, unlike an address. These are ordinary
    custom keys — a name the book owner chose — and the brackets on an address
    mark a key the format itself owns.

    Ordered by the number and not by the key as text, which would put
    `extra_text10` between `extra_text1` and `extra_text2`.
    """
    numbered = []
    for key, value in held.items():
        found = re.fullmatch(r'extra_text(\d+)', str(key))
        if found and str(value):
            numbered.append((int(found.group(1)), str(value)))
    return '\n'.join(value for _, value in sorted(numbered))


def copy_slot_values_onto_the_fields(doc) -> None:
    """Put what the book holds where GnuCash's report reads it.

    A key that has since become a field of its own still sits in the slot of
    every book written before it was one — a bill's notes, a vendor's address.
    Every reader in this tool knows that and asks `held_value`; GnuCash's
    report does not and cannot, because it reads its own engine's fields. So a
    bill whose ledger states notes printed the line blank, and one whose
    vendor has an address printed none.

    Written onto the in-memory objects rather than into the file: printing
    opens the book read-only and never saves, so this is the same migration
    `held_value` performs for every other reader, done where the report can
    see it. A field that already says something is left alone — the field wins,
    as it does everywhere else.
    """
    from infrastructure.gnucash.kvp import get_custom_metadata, held_value

    held = get_custom_metadata(doc) or {}
    for key, current, setter in (('notes', doc.GetNotes(), doc.SetNotes),
                                 ('billing_id', doc.GetBillingID(),
                                  doc.SetBillingID)):
        value = held_value(doc, current, key, held)
        if value and value != current:
            doc.BeginEdit()
            setter(value)
            doc.CommitEdit()

    # Never None: both print commands hand over only a customer's invoice, a
    # vendor's bill or an employee's expense voucher.
    party = _party(doc)
    address = party.GetAddr()
    held = get_custom_metadata(party) or {}
    # Keyed `addr1`..`addr4` because that is what is *in* such a slot: this
    # reads the books written before these keys had setters, and those are the
    # names they used. Nothing writes an indexed key into a slot — a known key
    # goes to the field, and `set-book-key` refuses the name — so there is no
    # second spelling to look for here.
    for key, current, setter in (
            ('addr1', address.GetAddr1(), address.SetAddr1),
            ('addr2', address.GetAddr2(), address.SetAddr2),
            ('addr3', address.GetAddr3(), address.SetAddr3),
            ('addr4', address.GetAddr4(), address.SetAddr4),
            ('email', address.GetEmail(), address.SetEmail)):
        value = held_value(party, current, key, held)
        if value and value != current:
            party.BeginEdit()
            setter(value)
            party.CommitEdit()


def _the_report_this_book_prints_with(book):
    """`(guid, name)` the book names, or `(None, None)` when it names none.

    The name is the reader's own label for it — what the chooser in File →
    Properties showed them — and it is what anything said about this choice
    quotes, the guid being exact and telling them nothing. GnuCash writes
    both; a book holding only the guid returns `None` for the name.

    GnuCash keeps this in File → Properties → Business and reads it when its
    own Print Invoice button prints an invoice — including a configuration the
    reader saved, which is how a report of theirs becomes the one their book
    prints with. Asking the book is why nothing here has to be told a report
    on the command line.

    `None` for a book that has never had one set; GnuCash then draws with
    its own built-in default, and so does this.

    A guid the build has no report for is **not** an error here — see
    `_render`, which draws with the default and says so. The book is asked on
    every machine, and a configuration the reader saved lives on theirs.
    """
    from infrastructure.gnucash.engine import load_gnc_engine

    lib = load_gnc_engine()
    # The accessors arrived with GnuCash 5: absent on 3.8 and on the whole 4.x
    # line, measured from the exported symbols and from `qofbook.h` on 4.4 and
    # 4.13. A book on those builds holds no report guid here and its invoices print
    # with the default, which is what their own printing does.
    ask = getattr(lib, 'qof_book_get_default_invoice_report_guid', None)
    if ask is None:
        return None, None

    def taken(answer):
        """The string, copied out and freed.

        The caller frees the string — `gchar *`, not the `const char *` of
        `qof_book_get_string_option` beside it, and measurably a fresh
        pointer per call. Skipping the free leaks ~48 bytes per printed
        invoice, which a run printing a whole book does once per invoice.
        """
        if not answer:
            return None
        try:
            return ctypes.string_at(answer).decode('utf-8').strip() or None
        finally:
            free = getattr(lib, 'g_free', None)
            if free is not None:
                free(answer)

    guid = taken(ask(int(book.instance)))
    if guid is None:
        return None, None
    by_name = getattr(lib, 'qof_book_get_default_invoice_report_name', None)
    name = taken(by_name(int(book.instance))) if by_name is not None else None
    return guid, name


def render_invoice_html(session, guid: str, company_extra='',
                     owner_extra='', report=None, report_file=None,
                     warn=None) -> str:
    """The open book's invoice or bill `guid`, as HTML, rendered by GnuCash.

    `session` is the open GnuCash session — this book, in this process. It is
    registered as GnuCash's *current* session before rendering, because the
    report resolves it from a guid string against the current book:
    without it the option silently stays unset and GnuCash draws its "no
    invoice selected" warning. The Python bindings open a session but do not make
    it current, so we do.

    `report` is which of GnuCash's reports prints the invoice — by name, as the
    GUI lists it, or by its template guid. Five of GnuCash's own are
    registered and draw on every supported build: Printable Invoice, Fancy
    Invoice, Easy Invoice, Tax Invoice and Australian Tax Invoice — the last
    arriving with Tax Invoice's module rather than being asked for. The
    default is the Printable Invoice its own Print Invoice button uses.

    `report_file` is a Scheme file loaded before the report is looked up, so a
    report of your own — `gnc:define-report` in a `.scm` of your writing — is
    registered by the time it is asked for and can then be named in `report`.
    That is GnuCash's own extension point, and it is the answer to "I want my
    invoice laid out differently": a report written in the language the other reports are written
    in, drawn by the same machinery, rather than a second renderer living
    here.

    Every file this needs lives in one directory that is removed on the way
    out. Scheme is handed paths and not descriptors, so each of these would
    otherwise be a `mkstemp` whose fd nothing closes — five per invoice on
    4.x/5.x — and printing a whole book in one run is a documented flow
    (`print-invoice book '*' -o out/`), which would exhaust the descriptor
    limit partway through and fail as something unrelated.
    """
    if session is None:
        raise ReportNotDrawnError(
            'no open session was passed, so GnuCash cannot be told which book '
            'to draw from')
    # An empty string is nothing named, not a report called "". `--report
    # "$REPORT"` with the variable unset is how a shell script arrives here,
    # and the two readings disagreed: the lookup took the name branch and
    # matched nothing, while the refusal it produced filled the blank in with
    # the default's name — telling the reader that `Printable Invoice`, which
    # they had not typed and which is registered, is not registered. Settled
    # here, once, so everything downstream sees one answer.
    report = report or None
    report_file = report_file or None
    # Loading a report is not choosing one, so a file with nothing to name it
    # would be registered and then unused while GnuCash printed with its stock report.
    # Refused here as well as at the two commands, because everything below
    # asks `report is None` to mean "this is the report this tool chose" — and
    # with this pair allowed it would have meant that while drawing the
    # Printable Invoice with both of its guards switched off.
    if report_file and not report:
        raise ReportNotDrawnError(
            'a report file was passed without the report\'s name, so nothing would '
            'have printed the invoice but GnuCash\'s default — give the name of '
            'the report the file defines')
    # Which report, when the caller has not said: the book's own answer, from
    # File → Properties → Business, which is what GnuCash's own Print Invoice
    # button reads. A book set up to print with a particular report prints
    # with it here too, without anyone repeating that on the command line.
    from_the_book = book_calls_it = None
    if report is None and report_file is None:
        from_the_book, book_calls_it = \
            _the_report_this_book_prints_with(session.book)
        report = from_the_book or report

    # The two free-text boxes of a printed invoice — Display → Extra Notes
    # and Layout → CSS — as the book holds them, written by
    # `set-invoice-style`. Kept in the book so a script printing on a machine
    # that has never run GnuCash prints the invoice the way the reader configured it.
    css, note = the_books_invoice_style(session.book)

    lib = load_guile()
    # After `load_guile`, so a machine without an interpreter raises before the
    # global is set rather than leaving it naming a session the caller is about
    # to end — the state the `finally` below exists to avoid.
    _make_current(session)

    was = None
    try:
        # Inside the `try`, for the reason the comment above `_make_current`
        # states: anything that raises between setting the current session and
        # entering this block leaves the global naming a session the caller is
        # about to end, and skips the restore below. Every date on the printed invoice is
        # written the book's way where GnuCash has a style for it, and a
        # sentence goes to stderr where it has not — see
        # `_write_every_date_the_books_way`.
        # Normalised once here rather than checked at each place that reports
        # something: a caller inside this repo always has a way to reach the
        # reader, and the default exists for a library caller who has not.
        was = _write_every_date_the_books_way(session.book,
                                              warn or _say_nothing)
        with tempfile.TemporaryDirectory(prefix='gnucash-render-') as work:
            return _render(lib, Path(work), guid, company_extra, owner_extra,
                           report=report, report_file=report_file,
                           warn=warn or _say_nothing,
                           css=css, note=note, from_the_book=from_the_book,
                           book_calls_it=book_calls_it)
    finally:
        # Both of these put a process-wide global back, and the date style is
        # the one that must not be skipped: a session pointer left set is read
        # by the next thing that asks for a *session*, while a date format
        # left set silently changes how every later invoice in the process is
        # dated — including the next test in the same pytest run. So the
        # restore is nested rather than sequenced, and survives a throw from
        # the unset above. `LC_CTYPE` is the third such global and is put back
        # by `_under_a_utf8_ctype`, in Guile, where it was set.
        try:
            # Unset on the way out: the caller is about to end this session,
            # and a global still naming it is a pointer to a book that no
            # longer exists for whatever runs next in this process. NULL is
            # the state before the first render — `gnc_get_current_session`
            # makes an empty one of its own if something asks — where
            # `gnc_clear_current_session` would end and destroy the session
            # the repository is itself about to end.
            _make_current(None)
        finally:
            _restore_the_date_style(was)


def _dialect(run, work: Path) -> tuple:
    """`(setter, find_report)` — the two names that differ between eras.

    Loading the report modules and asking the build which names it has is done
    once per process and remembered. Nothing about the answer depends on the
    invoice, and `print-invoice book '*' -o out/` — a documented way to print
    a whole book — renders every one in a single run, so per invoice that is
    a module load and four probes each, for an answer that cannot have
    changed.

    Which call sets an option is asked of the build, not inferred from which
    modules loaded: GnuCash 4.13 loads the modern module names and still wants
    the *old* option API, so a single "era" flag gets it wrong on exactly that
    build.
    """
    global _dialect_cache
    if _dialect_cache is not None:
        return _dialect_cache

    # Nothing is `define`d at top level: every eval is a self-contained
    # expression, because a `define` inside the catch wrapper's lambda binds
    # locally and is gone by the next eval.
    with contextlib.suppress(ReportNotDrawnError):
        run(_MODERN_SETUP)
    # Whether the report is registered is the real test, not whether the eval
    # raised: a missing module leaves the report unregistered rather than
    # failing loudly.
    if not _registered(run, work):
        # Suppressed for the same reason the modern arm is. On a 4.x/5.x build
        # whose report modules are absent — a split package, a partial install
        # — `(use-modules (gnucash gnc-module))` is itself unbound, and letting
        # that out reports a missing `gnc:module-system-init`: a GnuCash 3.8
        # module name, on a build that never had one, in place of the sentence
        # below that says what is actually wrong.
        with contextlib.suppress(ReportNotDrawnError):
            run(_LEGACY_SETUP)
        if not _registered(run, work):
            raise ReportNotDrawnError(  # pragma: no cover - see below
                'GnuCash\'s Printable Invoice report is not registered on '
                'this build, so there is no report to print the invoice '
                'with')

    # Tax Invoice, which `--report` offers by name. Its siblings — Fancy and
    # Easy — live in the invoice module already loaded above and come with it;
    # this one is a module of its own and does not, so on 4.x and 5.x the name
    # named a report that was not in the registry. Measured: registered by the
    # stock setup on 3.8 alone, and absent on 5.10 and 4.13 until its module
    # is loaded.
    #
    # Both spellings tried, tolerantly and once per process. The era that owns
    # neither name is a build where Tax Invoice is refused, which is what it
    # already was — so a build without the report loses nothing, and no other
    # report's registration depends on this succeeding.
    for module in ('(gnucash reports standard taxinvoice)',
                   '(gnucash report taxinvoice)'):
        with contextlib.suppress(ReportNotDrawnError):
            run(f'(use-modules {module})')

    setter = ('(lambda (o p n v) (gnc-set-option (gnc:optiondb o) p n v))'
              if _defined(run, work, 'gnc-set-option')
              else '(lambda (o p n v) (gnc:option-set-value '
                   '(gnc:lookup-option o p n) v))')
    # `gnc:make-report` answers with an id and the renderer wants the report
    # itself, so the id is looked up — by whichever name this build has.
    find_report = ('gnc-report-find'
                   if _defined(run, work, 'gnc-report-find')
                   else 'gnc:find-report')
    _dialect_cache = (setter, find_report)
    return _dialect_cache


def _read_the_readers_own_gnucash(run, work: Path, warn) -> None:
    """Load what the reader set in GnuCash, before drawing anything.

    A printed invoice is decided by three things: the book, the report, and the
    reader's own GnuCash settings. This read the first two and never the
    third, so every invoice came out at defaults the reader may have changed
    years ago — and the difference is not subtle. Measured against a reader's
    own printout: their `Table border width` is 1, which puts a box round
    every table on the invoice, and the same invoice printed here had none,
    because that setting lives in `stylesheets-2.0` in GnuCash's user data
    directory and nothing here opened it.

    GnuCash reads the configuration files when starting, through
    `gnc_load_scm_config`. A process that only embeds the library does not,
    which is why the read below exists. No setting is invented here and no
    value is copied out of a configuration file: the files belong to the
    reader, and are read where GnuCash keeps them.

    `gnc-build-userdata-path` is how the directory is found, which is what
    GnuCash's own stylesheet code calls for the same purpose, and it is
    spelled that way on every supported build.

    A file that will not parse is passed over rather than raised: the reader
    may not know it exists, it is not this invoice's fault, and the invoice can
    still be printed from what did load.

    **`GNUCASH_PLAINTEXT_NO_USER_CONFIG=1` skips the whole read**, and the
    invoice is then printed at GnuCash's built-in defaults, as before any of this.
    Reading Scheme is evaluating it, which is what makes a saved
    configuration work at all — and the directory is chosen by environment
    variables, so on a shared build account whatever is in that account's
    home directory is what runs. A run that wants the old hermetic behaviour
    says so with one variable rather than by arranging an empty home.
    """
    global _read_the_readers_gnucash
    if _read_the_readers_gnucash:
        return
    _read_the_readers_gnucash = True
    if os.environ.get('GNUCASH_PLAINTEXT_NO_USER_CONFIG', '') not in ('', '0'):
        return
    for name in _THE_READERS_GNUCASH:
        # `%load-should-auto-compile` off around the load, because guile
        # announces every compilation on stderr — three lines per file, and a
        # fourth if it fails — and stderr is where a dropped GST number is
        # reported. That warning exists so a printed invoice does not leave silently
        # short of something a tax authority requires, and burying it under
        # guile's cache chatter is the same defect this module already has
        # a long comment about, from the last time something wrote there.
        #
        # The reader gains nothing from the cache either: these files are read
        # once per process and are a few lines long.
        #
        # Through `dynamic-wind`, so a file that throws puts it back: this
        # module restores the date style the same way, and for the same
        # reason — a global left as this run set it is the next command's
        # problem, not this one's.
        broke = work / f'{name}.failed'
        # Asked for before it is called, because a build without
        # `(gnucash core-utils)` is one this still prints invoices on — the
        # module is loaded in a `catch` of its own on exactly that ground.
        # Without the probe, the unbound variable lands in the `catch` below
        # and is reported as *the reader's file* being unreadable: three
        # lines per printed invoice, listing files that may not exist, on the
        # stream the dropped-GST-number warning is written to. The two
        # tolerances have to say the same thing about a missing module, and
        # what they say is nothing.
        run(f'(catch #t'
            f'  (lambda ()'
            f'   (if (defined? (quote gnc-build-userdata-path))'
            f'    (let ((path (gnc-build-userdata-path {_scheme_string(name)}))'
            f'          (was %load-should-auto-compile))'
            f'      (dynamic-wind'
            f'        (lambda () (set! %load-should-auto-compile #f))'
            f'        (lambda () (if (access? path R_OK) (load path)))'
            f'        (lambda () (set! %load-should-auto-compile was))))))'
            f'  (lambda (key . args)'
            f'    (call-with-output-file {_scheme_string(str(broke))}'
            f'      (lambda (port)'
            # Said, as on every other port here: Python reads the file back as
            # UTF-8, and a port left on the locale writes whatever the locale
            # can hold. What is thrown holds the path — from
            # `gnc-build-userdata-path`, so the reader's `$HOME` — and a home
            # directory with a non-ASCII character, under a locale that is not
            # UTF-8, wrote Latin-1 bytes that `read_text` then refused. The
            # warning about an unreadable configuration file would have become
            # the reason the invoice did not print, which is the inverse of
            # what the `catch` is for.
            f'        (set-port-encoding! port "UTF-8")'
            f'        (display (list key args) port)))))')
        # Said out loud, because the alternative is a refusal that blames the
        # reader. One bad entry aborts the whole file, so every configuration
        # in it goes unregistered — and `--report "My Invoice"` then fails
        # with "no report of that name is registered on this build", which
        # sends them to look at their locale for a problem in their own file.
        # `--report-file` already names its load failures for the same reason.
        if broke.exists():
            detail = broke.read_text(encoding='utf-8').strip()
            broke.unlink()
            warn(f'the GnuCash configuration file {name} could not be read, '
                 f'so the settings and saved reports the file holds were not '
                 f'applied: {detail[:300]}',
                 key=('unreadable-gnucash-config', name))


def _render(lib, work: Path, guid: str, company_extra, owner_extra,
            report=None, report_file=None, warn=None, css=None,
            note=None, from_the_book=None, book_calls_it=None) -> str:
    """The render itself, with `work` a directory to write through.

    `from_the_book` is the guid when `report` is the book's own answer rather
    than the caller's — which decides what happens if nothing is registered
    under it. A name the caller typed is refused, because they can retype it;
    a guid the *book* names is drawn with the default and said out loud,
    because the reader may be nowhere near the machine that saved it.

    `book_calls_it` is the label the book keeps beside that guid, and is what
    every sentence about the choice quotes: nobody typed the guid, so a
    message quoting it alone tells the reader nothing about which report it
    means.

    **The invoice's HTML crosses from Scheme to Python as UTF-8, said on both sides.**
    Guile picks a port's encoding from the locale and replaces anything the
    locale cannot hold with `?` — silently, with no error and a zero exit:
    measured in the C locale, `(display "a…¥b" port)` writes `a?????b`. That an
    invoice survives today is incidental, because CPython's PEP 538 coercion
    turns the container's `C` into `C.UTF-8` before Guile is initialised; with
    `PYTHONCOERCECLOCALE=0`, or any non-UTF-8 `LANG`, a customer's name or a
    line description would arrive as question marks on the printed invoice.
    So the port is told, and the read is told.
    """
    out = work / 'invoice.html'
    errors = work / 'errors.txt'
    # Which template actually drew, written by the Scheme that resolved it.
    # Asked of the render rather than inferred from the flags: `--report` may
    # name any of the three reports that share one renderer, and "did the
    # caller type a name" is not the same question as "which report drew this".
    drew = work / 'template.id'

    def run(scheme):
        """Evaluate, catching Scheme errors rather than letting them out.

        An uncaught Guile exception aborts the process it is embedded in —
        measured: a wrong argument inside the render took the whole `pytest`
        down with `guile: uncaught exception`. Caught here, a failure becomes
        a message this function can raise as a Python error.
        """
        # `#t` after the body because a lambda may not end on a definition,
        # and several of these evals define rather than compute.
        wrapped = (f'(catch #t (lambda () {scheme} #t)'
                   f' (lambda (key . args)'
                   f'   (call-with-output-file {_scheme_string(errors)}'
                   f'     (lambda (port)'
                   f'       (set-port-encoding! port "UTF-8")'
                   f'       (display (list key args) port)))))')
        # Said to be UTF-8 rather than left to the locale to guess — see
        # `infrastructure/guile.py`, where a report name came back with two
        # characters where one had been sent.
        lib.scm_eval_string(lib.scm_from_utf8_string(wrapped.encode('utf-8')))
        if errors.exists() and errors.read_text(encoding='utf-8').strip():
            message = errors.read_text(encoding='utf-8').strip()
            errors.unlink()
            raise ReportNotDrawnError(
                # Room for the message to finish. Several of these are
                # sentences this module wrote, and the ambiguity one ends in
                # the list of guids it tells the reader to choose between —
                # cut at 300 that list was what went missing.
                f'GnuCash could not print the invoice or bill: {message[:900]}')

    setter, find_report = _dialect(run, work)

    _read_the_readers_own_gnucash(run, work, warn or _say_nothing)

    # A report of the caller's own, registered before it is looked for. This is
    # GnuCash's extension point rather than one invented here: a `.scm` calling
    # `gnc:define-report` is what every report GnuCash ships is, and one loaded
    # now is indistinguishable from them by the time `report` is resolved.
    #
    # Once per file per process, not once per invoice: `print-invoice book '*'`
    # renders every one in a single run, and re-`load`ing the same file would
    # re-register the same report guid for each of them.
    # What *this call's* file registered, not every `.scm` the process has
    # loaded. The two are the same through either command — one `--report-file`
    # per invocation, one invocation per process — and differ only for a
    # library caller that loads file A, then names A's report while passing
    # file B: A's report then reads as GnuCash's and is treated as GnuCash's.
    # Keyed per call rather than accumulated because the question each guard
    # asks is "did the file passed to this run register this?", and a union
    # over the process would answer a different one as the session went on.
    # `from_this_file` answers "did the file passed to this run register
    # anything?", which is what the refusal below leans on. `readers_own`
    # answers "is the report that drew this invoice one a reader wrote?", which is a wider question —
    # see the union below.
    from_this_file = set()
    if report_file:
        resolved = Path(report_file).resolve()
        if resolved not in _loaded_report_files:
            # What the registry held before and after, so the guids this file
            # registered are known rather than guessed — a report of the
            # reader's keeps its own options and is never refused for lacking
            # a `div` nobody asked its author for, whatever guid it chose.
            #
            # A set difference is the whole of it because **GnuCash refuses a
            # duplicate guid**: `gnc:define-report` checks the registry and
            # logs "One of your reports has a report-guid that is a duplicate"
            # rather than replacing what is there. Measured on 5.10 and 3.8 by
            # re-registering `5123a759…` — the template came back byte for
            # byte the one `invoice.scm` had registered, the registry the same
            # size, and the reader's report simply absent. So re-using a
            # shipped guid does not silently take that report over, and an invoice
            # printed under one is GnuCash's own, which is what the difference
            # says. (README says to start from `invoice.scm`, so this is a
            # copy-paste away and worth knowing rather than assuming.)
            before = _registered_ids(run, work)
            try:
                run(f'(load {_scheme_string(resolved)})')
            except ReportNotDrawnError as exc:
                # Named, and named as a *load* failure. Every other first-run
                # mistake here earns a sentence, and this is the likeliest of
                # them — a `.scm` that does not parse otherwise reported
                # "GnuCash could not print the invoice or bill", pointing the reader
                # at their invoice instead of at their file.
                raise ReportNotDrawnError(
                    f'the report file {resolved} could not be loaded, so no '
                    f'report of yours was registered: {exc}') from exc
            _loaded_report_files[resolved] = _registered_ids(run, work) - before
        from_this_file = _loaded_report_files[resolved]

    # Every guid any file has registered into this interpreter, not only this
    # path's. The same report reached by a second path — a copy, a symlink, a
    # relative spelling — registers nothing the second time, because GnuCash
    # refuses the duplicate guid; the difference across *that* load is empty,
    # and the reader's own report would then read as GnuCash's and get GnuCash's
    # treatment, warned about by name for lacking a block nobody asked its
    # author for. One `--report-file` per process makes that unreachable from
    # either command, and a library caller or a test can do it in one line.
    #
    # Safe to union because these guids only ever arrive from a file the
    # caller named: nothing GnuCash registers itself is in here.
    readers_own = set()
    for registered in _loaded_report_files.values():
        readers_own = readers_own | registered

    # What to call this report in anything said to the reader. A guid out of
    # the book is nobody's typing, so it is quoted with the label the book
    # keeps beside it — the one the chooser in File → Properties showed them
    # — and a report they named on the command line is called what they wrote.
    called = report if report else 'Printable Invoice'
    if from_the_book:
        called = f'{book_calls_it} ({from_the_book})' if book_calls_it \
            else from_the_book

    wanted = _report_id_expression(report, from_this_file)
    # A report the *book* names and this build has never heard of is drawn
    # with the default rather than refused. The guid names a configuration the
    # reader saved, and a saved configuration lives in the GnuCash of whoever
    # saved it: their laptop has it, the build server printing the same book
    # does not, and neither does a colleague. Refusing there stops a book from
    # printing at all on every machine but one — for a setting the reader made
    # in GnuCash's own File → Properties, not on this command line, so the
    # refusal names a guid they never typed and asks them to type it.
    #
    # A name or guid the caller *did* type is still refused, unchanged: they
    # can see what they wrote and retype it, and silently drawing something
    # else would answer a different question than the one they asked.
    if from_the_book:
        # Caught as well as `or`ed, because the lookup has two ways to decline
        # and only one of them answers `#f`. Two templates matching one guid —
        # the registry compares case-sensitively while this lookup does not,
        # so a saved-reports file edited outside GnuCash can hold `7C7D…` beside `7c7d…`
        # — calls Scheme `error` instead, which would refuse the invoice over
        # a setting made in File → Properties, quoting a guid nobody typed.
        # That is the outcome the fallback exists to prevent, so both ways
        # down reach it.
        wanted = (f'(or (catch #t (lambda () {wanted}) (lambda ignored #f)) '
                  f'{_scheme_string(PRINTABLE_INVOICE_GUID)})')
    # The reports whose display options this tool sets — the same five it
    # advertises and checks, as they register themselves, sorted so the Scheme
    # it builds is the same string on every run.
    #
    # Nothing is subtracted for the reader's own reports because nothing can
    # collide: a `.scm` registering
    # one of these guids exactly is refused by GnuCash as a duplicate
    # (measured), and one registering a different case of it is a different
    # entry that is not in this list. Either way a report of theirs draws under
    # a guid that is not here, and none of these switches is set on it.
    advertised = ' '.join(_scheme_string(g) for g in sorted(_DREW_A_REAL_ONE))
    # What the book says these two boxes hold, or nothing at all where it says
    # nothing — an unset one leaves the report's own value, which is GnuCash's
    # default or whatever the reader configured in GnuCash.
    #
    # Every spelling the shipped reports use, read out of the shipped Scheme
    # on 5.10 and 3.8. The invoice family and the Tax Invoice family disagree
    # about both boxes, and the eras disagree about one of them:
    #
    #   report family    footer                    styling
    #   invoice.scm      Display / Extra Notes     Layout / CSS
    #   taxinvoice.scm   Notes   / Extra Notes     Notes  / Embedded CSS
    #   taxinvoice 3.8   Notes   / Extra notes     Notes  / Embedded CSS
    #
    # A spelling left out is not an error anywhere: `try-set` asks before it
    # writes, so the invoice prints and the setting silently does not arrive. The
    # styling had one spelling and the footer three, so `--css` reached the
    # invoice family and never Tax Invoice — `✓ Set css`, `--show` printing
    # the whole stylesheet, and a printed invoice with none of it.
    the_books = ''.join(
        f'\n    (try-set options {_scheme_string(section)} '
        f'{_scheme_string(name)} {_scheme_string(value)})'
        for value, section, name in ((css, 'Layout', 'CSS'),
                                     (css, 'Notes', 'Embedded CSS'),
                                     (note, 'Display', 'Extra Notes'),
                                     (note, 'Notes', 'Extra Notes'),
                                     (note, 'Notes', 'Extra notes'))
        if value is not None)
    # Three of the report's own switches, and nothing else. Each shows a field
    # **this format states and GnuCash ships hidden**, so an invoice printed
    # from a ledger states what the ledger says:
    #
    #   Display/Invoice Notes            the invoice's `notes:`
    #   Display/Company contact          the book's `contact:`, printed by
    #                                    GnuCash as "Please direct all
    #                                    enquiries to <name>"
    #   Display/Payments                 a row per payment applied, and an
    #                                    Amount Due that is what is still
    #                                    owed. GnuCash ships this on from 4.x
    #                                    and **off on 3.4** — read out of the
    #                                    shipped `invoice.scm`, `#t` on 5.10
    #                                    and `#f` there — so a paid invoice
    #                                    printed on Debian 10 showed its full
    #                                    total as due and no payment at all.
    #                                    Set rather than left to the build,
    #                                    because what a printed invoice says is owed is
    #                                    not a thing that should depend on
    #                                    which GnuCash drew it.
    #   Display/Use Detailed Tax Summary one row per tax account — `GST` and
    #                                    `PST` by name and by amount, rather
    #                                    than one combined `Tax` figure. A
    #                                    Canadian invoice has to state the
    #                                    GST/HST *amount*, and GST + PST added
    #                                    together does not state it. This
    #                                    format has always stated the
    #                                    breakdown per tax account, and the
    #                                    plaintext render still writes it.
    #
    # `Extra Notes` is **not** among them, and the difference is the point:
    # these three turn on the display of something the reader wrote, while
    # that one *holds* text — a sentence somebody chose, in the same dialog.
    # Whose sentence reaches the printed invoice is the reader's to say: a configuration
    # they saved in GnuCash, or `set-invoice-style` on the book, which is
    # applied further down. Where they have said neither, GnuCash's own
    # default prints — the literal "Thank you for your patronage!"
    # (`invoice.scm`, and `taxinvoice.scm` for the Tax Invoice family).
    #
    # `try-set` and not `set-opt` for every one, and it asks before it writes.
    #
    # A row missing on an older GnuCash, or on a report that spells it
    # differently, must not cost that build its printed invoice — and the two eras
    # fail differently, so catching is not enough on its own. On 3.8 the
    # legacy setter takes `#f` from the lookup and raises, which a `catch`
    # does hold. On 4.13 and 5.10 nothing raises: GnuCash writes "Attempt to
    # write non-existent option <section>/<name>" to fd 2 and goes on, so
    # the `catch` catches nothing and the line stands.
    #
    # Measured on 5.10 before this `if`: the *default* report logged two of them
    # per invoice — the two `Notes/` spellings, which no invoice-family
    # report has — so `print-invoice book '*'` over fifty invoices wrote a
    # hundred lines of GnuCash internals to the stream the dropped-block
    # warning is written to. That warning exists so a missing GST number does
    # not leave silently, and this buried it.
    #
    # `gnc:lookup-option` answers on all three eras, which the required write
    # above already depends on.
    # A report that is registered and prints no invoice or bill. The caller
    # typing one is told so; a *book* naming one is drawn with the Printable
    # Invoice, for the reason the guid fallback above exists — the setting was
    # made in File → Properties and the refusal would quote a guid nobody
    # typed on this command line. GnuCash's own chooser cannot offer such a
    # report (`gnc:report-is-invoice-report?` follows `'parent-type` to the
    # parent's `'invoice` hook, and every one of those has the option), so
    # a book reaching here was edited in the GnuCash GUI or by another program.
    #
    # The swap is written down as it happens, because afterwards it cannot be
    # told from the other two ways a book's report fails to draw: all three
    # end with the Printable Invoice's guid in `drew`, and the sentence for
    # each sends the reader somewhere different. This one is registered and
    # present — telling its reader that nothing answers to the guid, and to
    # go looking in the saved-report files, is a search for a file that is
    # there and is not the problem.
    swapped = work / 'drew-instead.id'
    draws_nothing = (
        f'(begin (call-with-output-file {_scheme_string(str(swapped))}'
        f'         (lambda (port) (display template-id port)))'
        f' (set! template-id '
        f'{_scheme_string(PRINTABLE_INVOICE_GUID)})'
        f' (set! options (gnc:make-report-options template-id)))'
        if from_the_book else
        f'(error (string-append'
        f' "that report prints no invoice or bill: "'
        f' {_scheme_string(called)}'
        f' " — it has no General / Invoice Number option, so there is no way"'
        f' " to tell it which invoice or bill to draw"))')

    drawing = f'''
(let* ((set-opt {setter})
       (try-set (lambda (o p n v)
                  (if (gnc:lookup-option o p n)
                      (catch #t (lambda () (set-opt o p n v))
                        (lambda ignored #f)))))
       (template-id {wanted}))
  (if (not template-id)
      (error (string-append
               "no report of that name is registered on this build: "
               {_scheme_string(called)}
               " — reports register their English names, so a localized "
               "GnuCash lists a translated one that is not this; naming the "
               "report by its guid works in every language")))
  (let ((options (gnc:make-report-options template-id)))
    ;; Which invoice or bill. Every report that prints one takes it here, so
    ;; this is the one write that is not optional — and a report without the
    ;; option cannot be told what to draw, which is said as a
    ;; sentence, or drawn with the default where the book chose the report.
    ;;
    ;; Asked before writing rather than caught after, because the two eras
    ;; fail differently and neither answer is one to hand a reader: on 3.8 the
    ;; legacy setter takes `#f` from the lookup and dies in `vector-ref`,
    ;; while 4.13 and 5.10 print "Attempt to write non-existent option" to
    ;; stderr and go on — so the invoice printed, exit 0, `✓ Wrote 1 invoice(s)`,
    ;; and what the reader named never reached the report at all.
    ;; `gnc:lookup-option` answers on all three, measured.
    (if (not (gnc:lookup-option options "General" "Invoice Number"))
        {draws_nothing})
    ;; Written here rather than above, so it names the report that *drew*
    ;; rather than the one first resolved: everything Python decides from this
    ;; file — whether a real one was drawn, and what to say about the book's
    ;; choice — is about the invoice in hand.
    (call-with-output-file {_scheme_string(drew)}
      (lambda (port)
        ;; Said, like every other port here: this is read back as UTF-8, and a
        ;; port left on the locale writes whatever the locale can hold.
        (set-port-encoding! port "UTF-8")
        (display template-id port)))
    (set-opt options "General" "Invoice Number" {_scheme_string(guid)})
    ;; The four display switches, and only for the reports `print-invoice`
    ;; and `print-bill` advertise. A report loaded with `--report-file` lays
    ;; out an invoice of the author's design: writing an option the `.scm` file
    ;; declares for a purpose of the author's is the same overreach as
    ;; demanding a `div` of the `.scm` file.
    ;;
    ;; A configuration saved in GnuCash registers under a guid of its own, so
    ;; it does not match here and is drawn with the options it was saved with
    ;; — the reader chose those in GnuCash's dialog, and they are the answer
    ;; for that invoice.
    (if (member template-id (list {advertised}))
        (begin
          (try-set options "Display" "Invoice Notes" #t)
          (try-set options "Display" "Company contact" #t)
          (try-set options "Display" "Use Detailed Tax Summary" #t)
          (try-set options "Display" "Payments" #t)))
    ;; The book's own Extra Notes and CSS, where it has them — set with
    ;; `set-invoice-style`, and on whatever report is drawing, because the
    ;; reader asked for them on their printed invoices rather than on one report.
    ;; The footer is written in all three spellings the reports use: the
    ;; invoice family keeps it under `Display`, Tax Invoice under `Notes`, and
    ;; 3.8 spells that one lowercase.{the_books}
    (let* ((report (gnc:make-report template-id options))
           (html (gnc:report-render-html ({find_report} report) #t)))
      (call-with-output-file {_scheme_string(out)}
        (lambda (port)
          ;; Not the locale's: see this function's docstring.
          (set-port-encoding! port "UTF-8")
          (display html port)))
      ;; The registry `gnc:make-report` added it to holds it for the life of
      ;; the process, and printing a whole book is one process making one
      ;; report per invoice. Removed where the build has a way to; `catch`
      ;; because the name differs and 3.8 has none, and a report left behind
      ;; costs memory rather than correctness.
      (catch #t (lambda () (gnc-report-remove-by-id report)) (lambda i #f)))))
'''
    try:
        run(_under_a_utf8_ctype(drawing))
    except ReportNotDrawnError as exc:
        # A file that registered nothing is the likely reason a name was not
        # found, and Python is holding the evidence that Scheme is not.
        # README says to start from GnuCash's `invoice.scm`, which has the
        # Printable Invoice's guid, and GnuCash declines a definition that
        # duplicates one already registered — so the reader's report is absent
        # and the name they chose for it matches nothing. Left to the Scheme's own
        # sentence they were told their English name might be a translation,
        # which sends them to look at their locale for a problem that is in
        # their `.scm`.
        # Onto the refusal it explains and no other. A `.scm` of shared
        # helpers that defines no report is a legitimate thing to load beside
        # `--report "Fancy Invoice"`, and `report_file and not readers_own` is
        # true of it — so attached to any failure this blamed a guid for a
        # render that went wrong somewhere else entirely.
        #
        # Both causes named, because from here they are the same fact. A file
        # that defines no report and a file whose report GnuCash declined look
        # identical: an empty difference. Asserting the second told the writer
        # of the first to go and change a guid they do not have.
        if (report_file and not from_this_file
                and 'no report of that name' in str(exc)):
            raise ReportNotDrawnError(
                f'{exc} — and {Path(report_file).name} registered no report '
                f'at all, so nothing in it can be named: either it defines '
                f'none, or its report-guid duplicates one GnuCash has '
                f'already registered, which GnuCash refuses. A file copied '
                f'from one of GnuCash\'s own reports needs a guid of its '
                f'own.') from exc
        raise

    text = out.read_text(encoding='utf-8') if out.exists() else ''
    if not text.strip():
        raise ReportNotDrawnError(
            f'GnuCash drew nothing at all for guid {guid}')

    # Asked for an invoice the current book does not hold, the Printable
    # Invoice draws HTML all the same: "No valid invoice selected. Click on
    # the Options button and select the invoice to use." Told apart by the
    # heading div, which that report writes for a real one on every
    # version and in every language, where the sentence is neither.
    #
    # Only for that report. A report of the reader's own writes whatever its
    # author decided, and this project has no business requiring a particular
    # `div` of it — an invoice it drew is the invoice they asked for. What is checked
    # for those is that something was drawn, above.
    # Which report drew, not whether one was given. `--report "Printable
    # Invoice"` is the same report as giving none, and Easy and Fancy are
    # that report's siblings from the same file and the same renderer — so all
    # three owe both of the checks below, and keying them on "did the caller
    # type a name" let `--report "Printable Invoice"` write GnuCash's "No
    # valid invoice selected" warning to a PDF and report success.
    #
    # The file exists by the time this runs: the Scheme writes it immediately
    # after resolving the template and before drawing anything, and a failure
    # anywhere in that expression raises out of `run` rather than arriving
    # here. Read without a fallback for that reason — a missing file would be
    # a state this function cannot reach, and inventing an answer for it would
    # only decide which guards a machine in that state silently loses.
    # Both spellings kept: the registry distinguishes case and the sets of
    # guids this module holds are written in lower case, so whose report it
    # is is asked of the id as registered, and which report it is of the id
    # folded.
    registered_as = drew.read_text(encoding='utf-8').strip()
    drawn_by = registered_as.lower()
    # A guid the reader's own `.scm` registered is theirs, whichever guid it
    # is — and that is a real question rather than a formality, because a
    # `.scm` can register a guid this module names. Not by taking one exactly:
    # GnuCash refuses that as a duplicate, measured, which is why
    # `a_report_reusing_a_shipped_guid.scm` prints with GnuCash's report and not its
    # own. By taking one in a different case: the registry compares with
    # `equal?`, so `5123A759…` is a second entry beside the Printable Invoice
    # — `a_report_reusing_a_shipped_guid_in_caps.scm` — and the id written out
    # above is that spelling, matching nothing in the lowercase sets below.
    #
    # So this decides whose report drew the invoice, and everything after it follows: their
    # report keeps its own options, is not refused for lacking a `div` its
    # author never wrote, and is never told the book does not hold an invoice
    # the book does hold.
    ours = registered_as not in readers_own
    of_the_invoice_family = ours and drawn_by in INVOICE_FAMILY_GUIDS

    # What the book asked for, and what it got. Nobody typed either, so both
    # are said once per run — this is the answer to "why does this book print
    # a different invoice here than it does on my laptop", which is otherwise
    # visible only by comparing two printed invoices side by side.
    if from_the_book:
        asked_for = from_the_book.replace('-', '').lower()
        if swapped.exists():
            # Registered, present, and unable to say what to draw.
            # Named as that, because the file the other sentence points at is
            # where this report is and is not what is wrong with it.
            warn(f'this book\'s Default Invoice Report is {called}, which '
                 f'prints no invoice or bill — the report has no General / '
                 f'Invoice Number option, so there is no way to tell it which '
                 f'one to draw, and the invoice was printed with the '
                 f'Printable Invoice instead',
                 key=('book-names-a-reportless-report', from_the_book))
        elif drawn_by.replace('-', '') != asked_for:
            # Both ways the lookup declines end here, so the sentence covers
            # both: nothing registered under the guid, and more than one
            # thing registered under it. Which of the two it was is not
            # asked — the answer is in the same place either way, the files
            # holding the reader's saved configurations.
            warn(f'this book\'s Default Invoice Report is {called}, and no '
                 f'one report on this GnuCash answers to that guid — either '
                 f'nothing is registered under it, or two configurations are '
                 f'— so the invoice was printed with the Printable Invoice. A '
                 f'configuration saved in GnuCash is a file in the GnuCash it '
                 f'was saved in: '
                 + ' and '.join(_THE_READERS_GNUCASH[1:])
                 + ' hold them, and a book set to one prints with it '
                   'only where that configuration is',
                 key=('book-names-no-such-report', from_the_book))
        elif not (ours and drawn_by in _DREW_A_REAL_ONE):
            # The same question the Scheme asks before setting the switches —
            # `_DREW_A_REAL_ONE`, the five reports `print-invoice` advertises
            # — rather than the invoice family, three of the five. Asked the
            # narrower way, a book naming Tax Invoice or Australian Tax
            # Invoice was told the invoice came from options somebody saved and
            # went without the switches, while the switches were being set on
            # a report GnuCash ships. GnuCash's own chooser offers Tax Invoice
            # and Australian Tax Invoice for the book option: `taxinvoice.scm`
            # declares `'hook 'invoice` for each, which is what
            # `gnc:report-is-invoice-report?` collects.
            warn(f'this book\'s Default Invoice Report is {called}, so the '
                 f'printed invoice takes the options saved in the configuration. The '
                 f'three display switches `print-invoice` sets on GnuCash\'s '
                 f'own invoice reports stay unset — the tax per account is '
                 f'one of the three, so an invoice stating one combined `Tax` '
                 f'amount is the saved configuration doing as saved',
                 key=('book-names-its-own-report', from_the_book))

    # The boundary here is "a report this tool knows", not "a report of
    # GnuCash's": a shipped report absent from `_DREW_A_REAL_ONE` gets no
    # check either, because there is nothing measured to check it against.
    # Nothing reaches that today — the five are every report a stock run has
    # registered — but `AUSTRALIAN_TAX_INVOICE_GUID` is here because loading
    # one module registered a report nobody asked for, so a GnuCash that adds
    # a sixth would land in this branch rather than being refused. What that
    # costs is this check, not the invoice: it prints, and its blocks are still
    # left alone as any unknown report's are.
    drew_a_real_one = _DREW_A_REAL_ONE.get(drawn_by) if ours else None
    if drew_a_real_one and drew_a_real_one not in text:
        raise ReportNotDrawnError(
            f'GnuCash printed no invoice or bill for guid {guid} — the open book '
            f'holds no invoice or bill with that guid')
    # Required of the family, which all build these two blocks from the same
    # `make-company-table` / `make-client-table`: a block missing from one of
    # them is a GnuCash this tool does not know, not that report's design, and
    # a Canadian invoice printed without its registration numbers is not an
    # invoice whichever of the three drew it.
    #
    # Any other report writes whatever its author decided, and this project
    # has no business refusing it for not having a `div` nobody asked its
    # author for. `company_extra` is non-empty for any book holding a GST or
    # PST number, so that refusal would have met the reader most likely to
    # want a report of their own on their first run. Where the blocks are there
    # the numbers still go in; see `_with_extra_row`.
    #
    # A report of GnuCash's that has nowhere to put them says so out loud.
    # Tax Invoice is the case: this tool names it in `--report`, loads its
    # module on purpose and README describes it, and it has neither block — so
    # a book holding a GST number prints an invoice stating none, exit 0, with only
    # README to have warned. That is the outcome `_with_extra_row`'s docstring
    # calls unacceptable, and refusing is not the answer either, since the
    # report is doing what it was written to do. Nothing is said for a report
    # of the reader's own: the numbers are on the book, and their invoice is
    # theirs to lay out.
    def dropped(block, missing, block_was_there):
        # An invoice with no such block at all is an invoice laid out some other way,
        # and for a report of the reader's own that is their business — the
        # numbers are on the book and their report can read them. An invoice that
        # *has* the block and cannot hold the row is a different thing: they
        # kept `class="company-table"`, which is the very signal README uses
        # to say the registration numbers come with you, and then restructured
        # what is inside it. Silence there drops a GST number from a reader
        # who has every reason to believe it is on the printed invoice.
        if not ours and not block_was_there:
            return
        lines = missing.splitlines()
        # Keyed on the report and the block, not on the sentence. The sentence
        # names what was dropped, and for the client block that is *this
        # owner's* text — so keying on it would say the same thing once per
        # customer, which is the flood the sink exists to stop.
        # "no invoice printed in this run", not "the printed invoice". It is said
        # once for the whole run, and the seller's block is the same on every
        # invoice — but the owner's is that owner's, so the line quoted is
        # the first one dropped and the others are not listed. A sentence about
        # one invoice would have read as though only that one lost anything.
        #
        # `called`, never `report`: a book naming Tax Invoice reaches here
        # with no flags typed at all — that report has neither block, and the
        # family check above is what makes its absence a warning rather than a
        # refusal — so the sentence would otherwise open with a bare guid out
        # of File → Properties, the one spelling of the report the reader
        # has never seen.
        warn(f'{called} has '
             + (f'a {block.split("-")[0]} block with no table in a closed '
                f'<div> to put this on' if block_was_there
                else f'no {block.split("-")[0]} block to put this on')
             + f', so no invoice printed in this run states it. '
             f'First dropped: {lines[0][:80]}'
             + (f' (and {len(lines) - 1} more on that invoice)'
                if len(lines) > 1 else ''),
             key=(called, block))

    text = _with_extra_row(text, 'company-table', company_extra,
                           required=of_the_invoice_family, on_drop=dropped)
    return _with_extra_row(text, 'client-table', owner_extra,
                           required=of_the_invoice_family, on_drop=dropped)


def _scheme_string(text) -> str:
    """A Python string as a Scheme literal, quotes and backslashes escaped.

    Everything interpolated into an eval goes through this. A report name or a
    path comes from the command line, and one holding a `"` would otherwise
    end the literal and leave the rest of it being read as code.

    A backslash costs more than a wrong answer. `--report 'back\\slash'`
    interpolated raw makes `"back\\slash"`, whose `\\s` is not an escape Guile
    knows, and that is a *reader* error rather than an evaluation one — so the
    `catch` in `_render`, which wraps the expression being read, never runs.
    Measured: the uncaught exception took the whole `pytest` process down
    mid-file, which is the same abort the module docstring describes and the
    reason nothing here lets a Guile error out.

    So both characters are escaped, and neither is exotic: `\\` is a directory
    separator on the platform this may yet run on, and a report named
    `Acme "Ltd" Invoice` is a name somebody types.
    """
    escaped = _as_text(text).replace('\\', '\\\\').replace('"', '\\"')
    return f'"{escaped}"'


def _as_text(value) -> str:
    """A string from the command line as text, whatever the locale made of it.

    Python decodes `sys.argv` with the filesystem encoding and the
    `surrogateescape` handler, so under a non-UTF-8 locale a byte it cannot
    decode becomes a lone surrogate rather than a character. `--report
    "Facture améliorée"` under `LC_ALL=C` is then a string that cannot be
    encoded at all: measured, `UnicodeEncodeError: surrogates not allowed`,
    as a traceback, from a reader typing the name their own GnuCash showed
    them.

    The bytes are still there — that is what `surrogateescape` is for — so
    they are taken back out and read as UTF-8, which is what a terminal sends
    whatever `LC_ALL` claims. `errors='replace'` for bytes that are not UTF-8
    either: a name that arrives as `?` is refused by a sentence naming what
    arrived, where raising here is a traceback for a name nobody can fix.
    """
    text = str(value)
    if any('\udc80' <= character <= '\udcff' for character in text):
        return os.fsencode(text).decode('utf-8', 'replace')
    return text


def _report_id_expression(report, from_this_file) -> str:
    """Scheme evaluating to the template id to draw, or `#f` if there is none.

    `from_this_file` is the guids the caller's `--report-file` registered, and
    is used only to say what to do about a guid two entries answer to — see
    `_guid_collision_remedy`. Empty is an ordinary value for it, being what a
    run with no `--report-file` passes; it is required rather than defaulted
    because the one caller always knows it, and a default would be a second
    way to say the same thing that no run takes.

    A guid is used as it stands. A name is looked up in the registry, so
    `--report "Fancy Invoice"` means what it reads as — and so does the name
    of a report the caller registered from a `.scm` of their own a moment
    earlier.

    **The name is the one the report registers itself under, which is
    English.** `gnc:define-report` stores `'name (N_ "Printable Invoice")`,
    and `N_` only marks the string for extraction — GnuCash applies `G_` when
    it draws its menus, so a localized GnuCash lists `Facture améliorée`
    while the registry still says `Fancy Invoice`. Whoever types what their
    GUI showed them gets the refusal below, so it says as much and points at
    the guid, which is the same on every build and in every language.

    Matched on the whole name and not a prefix: `Invoice` is a prefix of
    several of the reports GnuCash ships, and drawing with the wrong one of those
    prints a different invoice with nothing saying so.

    **A name two reports answer to is refused**, naming both ids, for the
    same reason. `gnc:report-templates-for-each` walks a hash, so keeping the
    first match hands the reader whichever the hash happened to yield — and
    the way to end up here is to write a `.scm` that calls its own report
    `Fancy Invoice`, which is a natural thing to do when the intent is to
    replace that report and leaves the two indistinguishable on the command
    line. A guid says which, and the refusal says so.
    """
    if report is None:
        return _scheme_string(PRINTABLE_INVOICE_GUID)
    # Dashes taken out before asking whether this is a guid, because that is
    # the shape `uuidgen` prints — `b0dcb0dc-b0dc-b0dc-b0dc-b0dcb0dcb0dc`,
    # 36 characters. Matched at 32 only, a reader who pasted what they
    # generated fell to the *name* branch and was told no report of that name
    # is registered and that a localized GnuCash lists translated names: an
    # answer about translation for something plainly a guid.
    #
    # What this can take for a guid is anything whose non-dash characters are
    # 32 hex digits, wherever the dashes fall — so a report *named*
    # `Deadbeef-Deadbeef-Deadbeef-Deadbeef` would be read as one and refused
    # for not being registered under that guid. Nothing shorter is safe
    # without deciding that only `uuidgen`'s exact 8-4-4-4-12 counts, and a
    # name of 32 hex letters is a stranger thing to have written than a guid
    # spaced some other way is to have pasted.
    typed = str(report)
    undashed = typed.replace('-', '')
    if re.fullmatch(r'[0-9a-fA-F]{32}', undashed):
        report = undashed
        # Matched without regard to case, and answering with the spelling the
        # report registered under — which is what everything downstream needs.
        #
        # `gnc:find-report-template` is a `hash-ref` compared with `equal?`,
        # so it takes only an exact match, and neither case is the safe guess:
        # GnuCash's own reports register lowercase guids, while a `.scm` of
        # the reader's registers whatever they wrote, and `uuidgen` on macOS
        # prints uppercase. Looking up what was typed refused `--report
        # 5123A759…` for the default report; lowercasing what was typed
        # refuses `'report-guid "B0DC…"` for theirs. A guid is hex, where case
        # has no meaning at all, so neither refusal is telling the reader
        # anything true.
        #
        # Through the registry either way, and not straight to
        # `gnc:make-report-options`: a guid returned as it stands makes this
        # branch always truthy, so one nothing is registered under skipped the
        # refusal below and died inside `set-opt` on a `#f` options object, as
        # a raw `wrong-type-arg` naming none of what the reader typed.
        #
        # Every match collected and more than one refused, exactly as the name
        # branch does, and for the reason the two comments above state: two
        # registry entries can differ only in the case of their guid, because
        # the registry compares with `equal?` and this lookup does not. Kept
        # to the first the hash yielded, `--report 5123a759…` beside a `.scm`
        # registering `5123A759…` resolved two ways — the same command
        # splicing the registration numbers in or not, and enforcing the
        # heading check or not, a different printed invoice each way with nothing
        # saying which.
        # Both sides, not just the one that was typed. The registry keeps an
        # id exactly as the report registered it — dashes as much as case,
        # for the same `equal?` reason `_registered_ids` states — so a `.scm`
        # saying `'report-guid "7cd07cd0-7cd0-…"` was unnameable by *either*
        # spelling: dashed, the comparison saw a stripped argument against a
        # dashed key; undashed, a stripped key was never made. Both refused,
        # and with the sentence about translated names, for a string plainly
        # a guid.
        # Compared stripped, quoted as typed. Every other refusal on this path
        # quotes what the reader wrote, and a message about the guid they wrote
        # should not show them a spelling they did not use.
        return _one_matching_template(
            f'(and (string? id)'
            f'     (string-ci=? {_without_dashes("id")} '
            f'                  {_scheme_string(report)}))',
            'the guid', typed,
            _guid_collision_remedy(from_this_file, undashed))
    # Every match collected rather than the first kept, so two reports of one
    # name is a sentence instead of a coin toss. Written with `set!`, `null?`
    # and a named `let` and nothing from SRFI-1 or `(ice-9 …)`: this evaluates
    # on GnuCash 3.8's Guile 2.2 as well as 3.0, and only the report modules
    # are known to be loaded.
    # `string?` before `string=?`, because a template's name need not be one.
    # `gnc:define-report` refuses a definition with no `report-guid` and
    # accepts one with no `'name`, so a `.scm` that forgot it registers a
    # template whose name is `#f` — a plausible first attempt from exactly the
    # reader this flag is for. `(string=? #f "…")` then raises, and because
    # the walk visits every template, *any* later `--report <name>` in that
    # process died as a raw `wrong-type-arg` rather than a sentence about the
    # name it was asked for.
    return _one_matching_template(
        f'(let ((nm (gnc:report-template-name template)))'
        f'  (and (string? nm) (string=? nm {_scheme_string(report)})))',
        'the name', report,
        # Where the second one comes from, because the reader typed a name
        # that worked yesterday. GnuCash pre-fills "Save Report Configuration
        # As…" with the name of the report being saved, so pressing Enter
        # leaves a configuration called `Printable Invoice` beside GnuCash's
        # own — registered here now that the saved-report files are read, and
        # invisible from the command line. The guid tells them apart, and the
        # files are named so the reader can go and rename one.
        'name the one you mean by its guid instead — a second report under '
        'one name is usually a configuration saved in GnuCash, whose name is '
        'pre-filled with the report it was saved from; '
        + ' and '.join(_THE_READERS_GNUCASH[1:])
        + ' in GnuCash\'s user data directory is where those live')


def _without_dashes(expression: str) -> str:
    """Scheme reducing the string `expression` to its non-dash characters.

    `string->list`, `list->string`, `reverse` and `char=?` and nothing else,
    so it evaluates on GnuCash 3.8's Guile 2.2 as well as 3.0 — `string-delete`
    is SRFI-13 and only the report modules are known to be loaded.
    """
    return (f'(let strip ((rest (string->list {expression})) (kept (list)))'
            f'  (if (null? rest)'
            f'      (list->string (reverse kept))'
            f'      (strip (cdr rest)'
            f'             (if (char=? (car rest) #\\-)'
            f'                 kept'
            f'                 (cons (car rest) kept)))))')


def _guid_collision_remedy(from_this_file, undashed: str) -> str:
    """What to do when two registry entries answer to one guid.

    Two escapes, and the message offers whichever it can name:

    * **by name**, when the two reports are named differently — which they
      usually are, since the collision is between spellings of a guid and not
      of a name. This is the cheap one, and it keeps the reader's report file
      loaded, which they presumably want;
    * **by not loading the file**, which is the only way out when the names
      collide too.

    The offending guid is named outright rather than described by position.
    `matches` is built by walking a hash, so "the second of these" is
    whichever the hash happened to yield — the exact non-determinism the
    ambiguity refusal exists to prevent, and on a build that ordered them the
    other way it would have pointed at GnuCash's own report, which there is
    no file to stop loading.

    Named from the file's registrations that actually collide, not from all
    of them. A `.scm` holding several reports is ordinary, and listing the
    innocent ones sends the reader looking at reports that have nothing to do
    with it — and puts an unbounded list ahead of the matched ids, which are
    what the message's length limit was widened to keep.

    And the *fix* is named beside the two escapes, because neither is one. A
    name gets today's invoice printed and leaves the guid ambiguous for
    every run after it; not loading the file throws the report away. What
    ends it is the reader setting a guid of its own in their report — always
    possible here by construction, since every guid named is one their `.scm`
    chose. `_render` offers the same advice on the sibling refusal, where a
    duplicate guid registered nothing at all.

    The sentence built when nothing of the file's collides is not reachable
    through either command: one `--report-file` per invocation and one
    invocation per process, so the file named is the only file loaded and a
    collision is necessarily with something in it. A library caller can reach
    it — load file A, then name A's colliding guid while passing file B — and
    the sentence is right for them too, being the half that holds in every
    case.
    """
    colliding = sorted(guid for guid in from_this_file
                       if guid.replace('-', '').lower() == undashed.lower())
    # "every one of them" and not "both": a `.scm` taking a shipped guid in
    # capitals *and* in dashes makes three entries one spelling matches, and
    # the list below would then name three under a sentence saying two.
    escape = ('they differ only in case or dashes, so every spelling of it '
              'matches every one of them — ask for the one you want by its '
              'name instead')
    if not colliding:
        return escape
    return (f'{escape}, or stop loading the report file that registered '
            f'{", ".join(colliding)}. A report copied from one of GnuCash\'s '
            f'own needs a guid of its own, not that one in another case')


def _one_matching_template(test: str, what: str, wanted, remedy: str) -> str:
    """Scheme evaluating to the one template id `test` matches.

    `#f` if none matches, and an `error` naming every id if more than one
    does — for a name and for a guid alike, since both are looked up by
    walking `gnc:report-templates-for-each`, which walks a hash. Keeping the
    first match hands back whichever the hash happened to yield, and the two
    candidates print two different invoices with nothing on either saying
    which report drew it.

    `remedy` is what to do about it, and the two branches do not share one.
    A name that two reports answer to is escaped by stating a guid instead.
    A *guid* that two answer to is not escaped that way: they collided
    because they are equal once case and dashes are set aside, so every
    spelling the reader could type — including either id quoted back at them
    — comes back here. Their names are the way out of that one, since a
    collision between guid spellings usually leaves the names distinct; where
    those collide too, only not loading the file does. See
    `_guid_collision_remedy`.

    Written with `set!`, `null?` and a named `let` and nothing from SRFI-1 or
    `(ice-9 …)`, so it evaluates on GnuCash 3.8's Guile 2.2 as well as 3.0,
    where only the report modules are known to be loaded.
    """
    # Through `_scheme_string` like everything else that reaches an eval,
    # `what` and `remedy` included. Both are call-site literals today, and the
    # invariant is what stops the next one that is not from putting a bare `"`
    # into a Scheme literal — a *reader* error, which the `catch` in `_render`
    # is not there for.
    opening = _scheme_string(f'more than one report is registered under '
                             f'{what} ')
    advice = _scheme_string(f' — {remedy}:')
    return (f'(let ((matches (list)))'
            f'  (gnc:report-templates-for-each'
            f'    (lambda (id template)'
            f'      (if {test} (set! matches (cons id matches)))))'
            f'  (cond ((null? matches) #f)'
            f'        ((null? (cdr matches)) (car matches))'
            f'        (else'
            f'         (error'
            f'           (string-append'
            f'             {opening}'
            f'             {_scheme_string(wanted)}'
            f'             {advice}'
            f'             (let loop ((rest matches) (acc ""))'
            f'               (if (null? rest)'
            f'                   acc'
            f'                   (loop (cdr rest)'
            f'                         (string-append acc " "'
            f'                           (object->string (car rest))))))))))) ')


def _block_span(invoice_html: str, block: str):
    """`(start, end)` of the `<div class="…">` holding `block`, or `None`.

    Found by counting `<div` against `</div>` from the opening tag, because
    these blocks contain divs of their own — the company name is one — so the
    first `</div>` after the anchor is not the block's. Well-formed markup is
    assumed, which is what GnuCash's own `html-document.scm` emits.

    It exists so that what is spliced into a block goes *into* it. Bounded
    only by the anchor, the search for a place to put a row runs off the end
    of the block and into whatever comes next.
    """
    at = invoice_html.find(f'class="{block}"')
    if at < 0:
        return None
    start = invoice_html.rfind('<div', 0, at)
    if start < 0:
        return None

    depth = 0
    where = start
    # Every pass moves `where` past a tag, and past the last `</div>` the next
    # search finds none, so the loop always ends in one of the two returns.
    while True:
        opening = invoice_html.find('<div', where)
        closing = invoice_html.find('</div>', where)
        if closing < 0:
            return None                     # unbalanced: no block to speak of
        if 0 <= opening < closing:
            depth += 1
            where = opening + len('<div')
        else:
            depth -= 1
            if depth == 0:
                return (start, closing)
            where = closing + len('</div>')


def _with_extra_row(invoice_html: str, block: str, text: str,
                    required: bool = True, on_drop=None) -> str:
    """`text` as one more row at the end of the report's `block`.

    The report builds its HTML in Scheme and has no template file to copy and
    edit, the way its Tax Invoice sibling does — so free text of ours is added
    to what it drew rather than woven into how it draws. It goes in as a row
    of the block it belongs beside: the seller's under the company's address,
    the owner's under theirs.

    The two blocks are `<div class="company-table">` and `class="client-table">`,
    each wrapping one table. Measured identical on GnuCash 3.8 and 5.10 —
    the whole invoice's HTML differs between them only in `cellspacing="0"` against
    `"0.0"` and an ellipsis spelled `...` against `…`.

    Nothing to add leaves the invoice alone.

    Something to add and nowhere to put it depends on whose layout it is,
    which is what `required` says.

    On the invoice this tool prints by default it **refuses to print**,
    because the seller's block states the GST and each PST registration
    number — a Canadian invoice is required to state them, and one printed
    without them is not an invoice. A GnuCash newer than this project supports
    could rename either div, and the choice there is between a message stating
    what is missing and an invoice that looks right, goes to a customer, and
    is quietly non-compliant. Every supported build has both blocks, so that
    is reachable only on an eleventh.

    On an invoice drawn by a report the reader asked for by name it leaves the invoice alone, because
    the absence is then the report's own design rather than a build this tool
    does not know. Measured on GnuCash 5.10 and 3.8, of the reports `--report`
    offers:

    | report | the two blocks |
    |---|---|
    | Printable Invoice (the default) | both, each with a `</tbody>` |
    | Fancy Invoice | both |
    | Easy Invoice | both |
    | Tax Invoice | neither |
    | Australian Tax Invoice | neither |

    So the numbers still reach Fancy and Easy — the same blocks drawn
    from the same `invoice.scm`, and a book holding a GST number would
    otherwise have lost it by choosing a different one of GnuCash's own. The
    two tax invoices build their HTML from an eguile template instead and
    state the seller's details their own way; a reader who chose one gets that
    report, and is told on stderr what it had nowhere to put.
    """
    if not text:
        return invoice_html
    # Inside the block's own `<div>`, not merely after it starts. The first
    # `</tbody>` following the anchor is the right one only while the block
    # wraps a table — true of every report GnuCash ships, and not obliged of
    # anyone else's. A reader who keeps `company-table` and writes the seller
    # as text, with the line items in a table below, has no `</tbody>` of
    # their own: the row went into the *line items*, and neither the refusal
    # nor the warning fired, because both ask whether the anchor was found.
    # Measured on 5.10 with such a report — the GST and PST numbers came out
    # as the last row of the invoice's lines.
    span = _block_span(invoice_html, block)
    close = invoice_html.find('</tbody>', *span) if span else -1
    if close < 0:
        if not required:
            # Not an error, and not silent either — see `_render`, which
            # decides what to say from whether the block was there at all.
            #
            # Whether the class is in the invoice's HTML, not whether a `<div>` of it was
            # read. A report of the reader's own may hand GnuCash its HTML as a
            # string, and GnuCash prints that as it is: the class can sit on a
            # `<p>`, or on a `<div>` nothing closes. Asked of the span, both
            # read as "no such block" and the GST number was dropped in
            # silence from a reader who kept the class.
            on_drop(block, text, f'class="{block}"' in invoice_html)
            return invoice_html
        raise ReportNotDrawnError(
            f'GnuCash drew the invoice with no `{block}` block able to hold '
            f'this, so it would have printed without it: {text[:120]!r}. This '
            f'build lays its invoice out differently from the ten this was '
            f'measured against.')

    body = '<br />'.join(html_escaping.escape(line)
                         for line in str(text).split('\n'))
    # `maybe-align-right`, the class the report puts on its own rows in these
    # two blocks: it is what right-aligns the company side and leaves the
    # client side alone, so our row sits where the rows above it do.
    row = (f'<tr><td><div class="maybe-align-right {block}-extra">'
           f'{body}</div></td></tr>\n')
    return invoice_html[:close] + row + invoice_html[close:]


def _defined(run, work: Path, symbol: str) -> bool:
    """Whether this build has `symbol`, asked of it rather than assumed.

    `defined?` answers for any symbol without raising, so the probe file is
    always written.
    """
    probe = work / f'{symbol}.flag'
    run(f"(call-with-output-file {_scheme_string(probe)} (lambda (port) "
        f"(display (if (defined? '{symbol}) \"y\" \"n\") port)))")
    return probe.read_text().strip() == 'y'


def _registered_ids(run, work: Path) -> set:
    """Every template guid the registry holds right now, as registered.

    Taken either side of a `(load …)` so the guids that file registered are
    the difference — known rather than guessed. Through a file for the reason
    `_registered` states, one id per line because a guid contains no newline.

    Not lowercased, unlike everything that *compares* a guid here: the
    registry is keyed by `equal?`, so `5123A759…` and `5123a759…` are two
    entries and a file registering the second spelling of a shipped guid
    really does add one. Folding case here would have hidden that addition in
    the difference and handed the reader's report GnuCash's treatment.
    """
    probe = work / 'registry.ids'
    if probe.exists():
        probe.unlink()
    run(f'(call-with-output-file {_scheme_string(probe)}'
        f'  (lambda (port)'
        f'    (set-port-encoding! port "UTF-8")'   # read back as UTF-8
        f'    (gnc:report-templates-for-each'
        f'      (lambda (id template)'
        f'        (if (string? id) (begin (display id port) (newline port)))))))')
    # Written whenever `run` returns: the port is opened before anything in it
    # can fail, and a failure raises.
    return {line.strip()
            for line in probe.read_text(encoding='utf-8').splitlines()
            if line.strip()}


def _registered(run, work: Path) -> bool:
    """Whether this build has the Printable Invoice report loaded.

    Answered through a file rather than the SCM ABI: a `SCM` is an opaque
    word, its truth test differs by Guile version, and a one-character file
    cannot be misread.
    """
    probe = work / 'registered.flag'
    try:
        run(f'(call-with-output-file {_scheme_string(probe)} (lambda (port) '
            f'(display (if (gnc:find-report-template '
            f'{_scheme_string(PRINTABLE_INVOICE_GUID)}) "y" "n") port)))')
    except ReportNotDrawnError:
        return False
    finally:
        answer = probe.read_text().strip() if probe.exists() else 'n'
    return answer == 'y'
