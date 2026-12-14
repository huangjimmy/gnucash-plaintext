"""The library that opens a book quickly on GnuCash below 5.7 is loaded before GnuCash, answers GnuCash's search while a book loads, and can be turned off (Q-061).

Up to GnuCash 5.6, `gnc_account_insert_split` searches the account's whole
list of splits before it puts a split in, so opening a book takes time in the
square of its largest account's splits. `infrastructure/gnucash/fast_open.c`
answers that search without walking the list for a split that is in no
account's list, and walks it, as GLib does, for every other question.

What a book reads back is the same with the library as without it: every
other test in the suite opens its books with the library loaded, on all eleven
builds. What these tests check is that it is in effect where it should be,
that it is not where GnuCash no longer searches, and that turning it off turns
it off. Whether it is in effect is read from the library's own count of the
searches it answered without walking, because the difference it makes is
time, and a test that measured time would fail on a busy machine.
"""

import os
import re
import subprocess
import sys
from importlib.machinery import EXTENSION_SUFFIXES
from pathlib import Path

from click.testing import CliRunner

from infrastructure.gnucash import engine
from infrastructure.gnucash.engine import (
    load_gnc_engine,
    load_the_fast_open_library,
    searches_answered_without_walking,
)
from repositories.gnucash_repository import GnuCashRepository, SessionMode
from tests.conftest import _run

REPO_ROOT = Path(__file__).resolve().parents[4]

#: Transactions in the book opened below, each with a split on
#: `Assets:Chequing` and one on `Expenses:Office`.
TRANSACTIONS = 300


def _gnucash_searches_the_split_list():
    """Whether this GnuCash searches an account's list of splits as a split is put in: below 5.7."""
    found = re.match(r'(\d+)\.(\d+)', load_gnc_engine().gnc_version().decode())
    return (int(found.group(1)), int(found.group(2))) < (5, 7)


def _a_book_of_transactions_on_one_account(tmp_path):
    parts = ['2025-01-01 commodity CAD\n\tmnemonic: "CAD"\n\tfullname: "Canadian Dollar"\n'
             '\tnamespace: "CURRENCY"\n\tfraction: 100\n']
    for name, kind in (('Assets', 'Asset'), ('Assets:Chequing', 'Bank'),
                       ('Expenses', 'Expense'), ('Expenses:Office', 'Expense')):
        parts.append(f'2025-01-01 open {name}\n\ttype: "{kind}"\n'
                     f'\tcommodity.namespace: "CURRENCY"\n\tcommodity.mnemonic: "CAD"\n')
    for i in range(TRANSACTIONS):
        parts.append(f'2025-01-{1 + i % 28:02d} * "Office supplies {i}"\n'
                     f'\tcurrency.mnemonic: "CAD"\n'
                     f'\tExpenses:Office {10 + i}.00 CAD\n'
                     f'\tAssets:Chequing -{10 + i}.00 CAD\n')
    ledger = tmp_path / 'ledger.txt'
    ledger.write_text('\n'.join(parts))
    book = tmp_path / 'book.gnucash'
    result = _run(CliRunner(), 'import', '--new', str(book), str(ledger))
    assert result.exit_code == 0, result.output
    return book


def test_the_suite_runs_with_the_library_loaded():
    """The suite installs the project editable, which builds the library, and `tests/conftest.py` loads it."""
    assert load_the_fast_open_library() is not None
    assert '_fast_open' in Path('/proc/self/maps').read_text()


def test_the_library_answers_gnucash_while_a_book_loads_below_5_7(tmp_path):
    """One answer for each split put in an account's list, below 5.7; none from 5.7, where GnuCash asks a hash table."""
    book = _a_book_of_transactions_on_one_account(tmp_path)
    before = searches_answered_without_walking()

    repo = GnuCashRepository(str(book))
    repo.open(SessionMode.READ_ONLY)
    try:
        chequing = repo.get_account('Assets:Chequing')
        assert len(chequing.GetSplitList()) == TRANSACTIONS
    finally:
        repo.close()

    answered = searches_answered_without_walking() - before
    assert answered == (2 * TRANSACTIONS if _gnucash_searches_the_split_list() else 0)


def test_off_keeps_the_library_from_being_loaded(monkeypatch):
    monkeypatch.setattr(engine, '_fast_open', None)
    monkeypatch.setenv('GNUCASH_PLAINTEXT_FAST_OPEN', 'off')

    assert load_the_fast_open_library() is None
    assert searches_answered_without_walking() is None


def test_a_package_installed_without_the_library_runs_without_it(monkeypatch):
    """Installed with no C compiler, with the switch off, or anywhere but Linux, the package holds no library to load."""
    monkeypatch.setattr(engine, '_fast_open', None)
    monkeypatch.delenv('GNUCASH_PLAINTEXT_FAST_OPEN', raising=False)
    monkeypatch.setattr(engine, 'FAST_OPEN_LIBRARY', 'infrastructure.gnucash._a_library_never_built')

    assert load_the_fast_open_library() is None


def test_a_file_that_will_not_load_as_the_library_counts_as_none(monkeypatch, tmp_path):
    """One built against another C library, or cut short, leaves every command working without it.

    The library is loaded as the CLI is imported, so an error raised there would
    stop every command, where the library is meant to be optional.
    """
    monkeypatch.setattr(engine, '_fast_open', None)
    monkeypatch.delenv('GNUCASH_PLAINTEXT_FAST_OPEN', raising=False)
    (tmp_path / f'{engine.FAST_OPEN_LIBRARY}{EXTENSION_SUFFIXES[0]}').write_text('not a library')
    monkeypatch.syspath_prepend(str(tmp_path))

    assert load_the_fast_open_library() is None
    assert searches_answered_without_walking() is None


def _whether_a_new_process_maps_the_library(**environment):
    """Start Python as `gnucash-plaintext` does, import the CLI, and say whether the library is mapped."""
    check = ('import cli, pathlib; '
             "print('_fast_open' in pathlib.Path('/proc/self/maps').read_text())")
    done = subprocess.run([sys.executable, '-c', check], cwd=REPO_ROOT,
                          capture_output=True, text=True,
                          env={**os.environ, **environment})
    assert done.returncode == 0, done.stderr
    return done.stdout.strip().splitlines()[-1]


def test_the_cli_loads_the_library_before_gnucash():
    assert _whether_a_new_process_maps_the_library() == 'True'


def test_the_cli_does_not_load_it_when_it_is_turned_off():
    assert _whether_a_new_process_maps_the_library(GNUCASH_PLAINTEXT_FAST_OPEN='off') == 'False'
