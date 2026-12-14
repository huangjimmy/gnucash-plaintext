"""`gnucash-plaintext`, run as a process of its own, leaves a book it only read for the process's exit to free (Q-061).

Freeing a book removes every split from its account's list, and up to GnuCash
5.6 each removal searches the list. A book of 36,500 transactions took 7.6 s
to free on GnuCash 5.5, in a process that was about to exit and give all its
memory back anyway. So the installed command, `cli.main.main`, closes a book it
only read without freeing it.

What must still hold:

- the command prints what it prints when the test suite runs it;
- the book is free to be written straight afterwards: a read-only session
  holds no lock on it, and below GnuCash 4.8 the private copy it was read from
  is deleted;
- a book the command may have written is freed as before, which is what
  releases its lock;
- the process ends cleanly with the book still in memory.

The suite runs `cli` in its own process, which goes on and opens about 12,000
books, so it never sets this, and the fixture below puts back what `main` set.
"""

import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from click.testing import CliRunner

import repositories.gnucash_repository as repository
from cli.main import main
from tests.conftest import _run
from tests.integration.plaintext_statements import FIXTURES, book_from

REPO_ROOT = Path(__file__).resolve().parents[2]
OPENS_WITH_USD = 'acmu_1_opens_with_1000_usd_that_cost_1298_80_cad_on_2020_01_01.txt'
AS_OF = '2020-12-31'


@pytest.fixture
def run_as_its_own_process(monkeypatch, capsys):
    """Run `main` as the installed command does, and put back what it set, because this process goes on.

    Answers the exit code, what the command printed, and the sessions left for
    the process's exit.
    """
    monkeypatch.setattr(repository, '_A_BOOK_READ_IS_FREED_BY_THE_PROCESS_EXIT', False)
    left = []
    monkeypatch.setattr(repository, '_LEFT_FOR_THE_PROCESS_EXIT', left)

    def run(*arguments):
        monkeypatch.setattr(sys, 'argv', ['gnucash-plaintext', *arguments])
        capsys.readouterr()
        with pytest.raises(SystemExit) as exited:
            main()
        return exited.value.code, capsys.readouterr().out, left

    return run


def _private_copies():
    return set(Path(tempfile.gettempdir()).glob('gnucash-read-only-*'))


class TestABookTheCommandOnlyRead:

    def test_is_left_for_the_exit_and_the_command_prints_what_it_prints_in_the_suite(
            self, tmp_path, run_as_its_own_process):
        book = book_from(tmp_path, OPENS_WITH_USD)
        in_the_suite = _run(CliRunner(), 'balance-sheet', str(book), '--as-of', AS_OF)

        code, printed, left = run_as_its_own_process('balance-sheet', str(book), '--as-of', AS_OF)

        assert code == 0, printed
        assert printed == in_the_suite.output
        assert len(left) == 1

    def test_the_book_can_be_written_straight_afterwards(self, tmp_path, run_as_its_own_process):
        book = book_from(tmp_path, OPENS_WITH_USD)
        copies_before = _private_copies()

        code, printed, _ = run_as_its_own_process('balance-sheet', str(book), '--as-of', AS_OF)

        assert code == 0, printed
        assert not Path(f'{book}.LCK').exists()
        assert _private_copies() == copies_before
        written = _run(CliRunner(), 'import', str(book), str(FIXTURES / OPENS_WITH_USD))
        assert written.exit_code == 0, written.output


class TestABookTheCommandMayHaveWritten:

    def test_is_freed_as_before_and_its_lock_released(self, tmp_path, run_as_its_own_process):
        book = book_from(tmp_path, OPENS_WITH_USD)

        code, printed, left = run_as_its_own_process('import', str(book),
                                                     str(FIXTURES / OPENS_WITH_USD))

        assert code == 0, printed
        assert left == []
        assert not Path(f'{book}.LCK').exists()


def test_the_process_ends_cleanly_with_the_book_unfreed(tmp_path):
    """Run as a real process: Python shuts down with the book still in memory, and nothing it runs on the way out frees it."""
    book = book_from(tmp_path, OPENS_WITH_USD)
    in_the_suite = _run(CliRunner(), 'balance-sheet', str(book), '--as-of', AS_OF)

    done = subprocess.run([sys.executable, '-m', 'cli.main', 'balance-sheet', str(book),
                           '--as-of', AS_OF], cwd=REPO_ROOT, capture_output=True, text=True)

    assert done.returncode == 0, done.stderr
    assert done.stdout == in_the_suite.output
