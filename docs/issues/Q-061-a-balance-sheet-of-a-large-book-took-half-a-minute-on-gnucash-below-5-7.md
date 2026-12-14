---
id: Q-061
title: "A balance sheet of a book of 36,500 transactions took 28 s on GnuCash 5.5: opening and freeing the book searched an account's whole list of splits for every split, and each balance sheet worked out every gain from the whole book again"
category: quality
severity: enhancement
status: open
---

## What was reported

Another project builds a report from several read commands run against one book of 36,500 transactions, in one `batch`. It measured a balance sheet taking 9 s inside the batch, and a run of balance sheets taking more than 60 s. Its own reading of the measurements:

- a balance sheet as of 2016-12-31 took 9.0 s, and one as of the day of the run took 9.3 s, so the date does not change the cost;
- `--no-itemize` took 9.3 s and the itemized sheet 12.6 s, so printing the itemized entries is not most of it;
- three balance sheets in one batch cost about three times one.

It suggested drawing several dates in one pass, keeping work between the commands of a batch, and five other approaches, and said none of them had been measured. The author asked for the slowness to be reproduced in gnucash-plaintext, and then for what was found to be built.

## The book it was reproduced on

The other project's book was not used. A book of the same size was built for this: ten transactions a day from 2016-01-01 to 2025-12-31, 36,500 in all.

- 8 a day in Canadian dollars only, office supplies and sales through `Assets:Chequing`;
- 1 a day buying 100.00 USD into `Assets:Wise USD` from `Assets:Chequing`, each opening a cost basis;
- 1 a day selling 50.00 USD drawing on the purchase 30 days earlier, its difference on `Income:FX gain` through `$residual$`;
- a USD/CAD price on the first of every month.

`Assets:Chequing` holds a split of every transaction, 36,500 splits. The book is 3.4 MB compressed. `import --new` took 1,508 s to build it on GnuCash 5.10.

The other project runs gnucash-plaintext in an Ubuntu 24.04 image, which holds GnuCash 5.5.

## Where the time went

One balance sheet as of 2025-12-31, each a process of its own, measured on 2026-12-14:

| | GnuCash 5.5 (Ubuntu 24.04) | GnuCash 5.10 (Debian 13) |
|---|---|---|
| `balance-sheet --no-itemize` | 28.7 s | 5.0 s |
| `balance-sheet`, itemized | 29.4 s | 6.3 s |
| three dates, three processes | 84 s | 15.3 s |
| three dates, one `batch` | 33.8 s | 9.8 s |

Profiled on 5.5, with cProfile, which slows the Python part:

- GnuCash's `qof_session_load` took 16.8 s;
- GnuCash's `qof_session_destroy` took 7.2 s;
- the balance sheet itself took about 4 s.

Profiled on 5.10, drawing the balance sheet took 9.0 s under cProfile. 6.6 s of it was `cost_basis_items_by_currency_and_side`, 1.6 s the realized items, and 0.7 s GnuCash's report (1.9 s itemized).

### Opening and freeing the book on GnuCash below 5.7

Sampled with gdb about three times a second while the book was opened and freed:

| | GnuCash 5.5 | GnuCash 5.10 |
|---|---|---|
| samples in `g_list_find` | 64 of 74 | 0 of 4 |
| under `gnc_account_insert_split`, while the book loaded | 42 | 0 |
| under `gnc_account_remove_split`, while it was freed | 22 | 0 |

Up to GnuCash 5.6 an account keeps its splits in a `GList`. `Account.cpp` at the 5.5 tag:

```c
gboolean
gnc_account_insert_split (Account *acc, Split *s)
{
    ...
    node = g_list_find(priv->splits, s);
    if (node)
        return FALSE;
```

and `gnc_account_remove_split` searches the list the same way. While a book is read, every split is new to its account, so each search walks the whole list and finds nothing: the time to open a book grows with the square of its largest account's splits. Freeing the book walks the transactions in the order of a hash table (`qof_book_destroy` → `qof_object_book_end` → `qof_collection_foreach`), so each split removed is somewhere in the middle of its account's list.

At the 5.7 tag, `AccountP.hpp` declares `std::vector<Split*> splits` beside `GHashTable* splits_hash`, and both functions ask the hash table. The 5.6 tag still declares `GList *splits`. So the builds holding 3.4, 3.8, 4.4, 4.8, 4.13 and 5.5 are slow to open such a book, and those holding 5.10 and later are not.

Q-058 found the same cause on a book of 18,000 transactions and said nothing in this tool could avoid it.

### Every balance sheet worked out every gain again

`cost_basis_items_by_currency_and_side` walked every split of the book three times for each balance sheet, and `_realized_items_up_to` once for each kind of gain. Each walk then left out what came after the sheet's date, so a sheet as of 2016 cost as much as one as of 2025.

Most of that work gives the same answer whatever the date. A cost basis's cost, its balance today, and the two questions asked of each disposal — whether it was valued against another cost, and what it drew at the basis's cost less what the book recorded — are all asked of the book as it stands. Only which cost bases and disposals come before the date, and what was drawn after it, depend on the date.

## What was built

### Several balance sheets of one open book walk it once

On a book open only to read, what the date does not change is worked out once and kept, in the stores `kept_while_reading` already empties whenever a book is opened or closed. Each balance sheet then takes what comes before its date. While a book that may change is open in the process, nothing is kept, and each balance sheet works its figures out afresh, as `iter_splits` already does.

What a disposal took and the two questions asked of it are each asked the first time a balance sheet needs the answer, which is when they were asked before, and the answer is kept from then on. A question that raises keeps nothing, and the exception reaches the balance sheet that asked. So a book holding an unreadable stored figure, such as `cost_basis_brought_in: "oops"` on a sale, stops the balance sheet of every date as it did before. `tests/integration/test_balance_sheets_of_several_dates_drawn_from_one_open_book.py` passes unchanged against the code before this change.

Measured with a prototype of this, on the same book, three dates in one `batch` took 9.3 s before and 5.7 s after on 5.10 with `--no-itemize`, and 32.6 s and 28.9 s on 5.5. On 5.5 most of what was left was opening and freeing the book.

### Opening a book on GnuCash below 5.7

`infrastructure/gnucash/fast_open.c` defines `g_list_find`. Loaded before GnuCash with `RTLD_GLOBAL`, it comes before GLib in the order the dynamic linker searches, so GnuCash's engine calls it instead of GLib's. It keeps the set of splits that are in some account's list. Asked by `gnc_account_insert_split` about a split not in that set, it answers NULL without walking the list: the split is in no account's list, so it is not in this one. Every other question it answers by walking the list, as GLib does. So its answer is never different from GLib's.

It is loaded from `cli/__init__.py`, which Python runs before any other module of the CLI, and from `tests/conftest.py`. No `LD_PRELOAD` is needed: loaded with `ctypes.CDLL(..., RTLD_GLOBAL)` before `import gnucash`, it took opening the book on 5.5 from 16.7 s to 2.5 s.

The caller is read with `dladdr1`, and taken to be `gnc_account_insert_split` or `gnc_account_remove_split` only when the return address lies inside that function's own symbol. A build that compiled the function into its caller would show the library a caller it does not recognise, and every search would walk the list, as without it. The library counts the searches it answered without walking, and the tests read that count: opening a book of 300 transactions, two splits each, adds exactly 600 on 3.4 to 5.5 and 0 on 5.10.

The caller is looked up with no lock of the library's own held. `dladdr1` takes the dynamic linker's lock, and `dlopen` holds that lock while it runs a library's constructors. Looked up under the library's lock, a constructor calling `g_list_find` from inside `dlopen`, and another thread meeting a call site for the first time, each waited for the lock the other held. Measured with a constructor that sleeps a second inside `dlopen`: neither thread returned within 5 s with the caller looked up under the lock, and both returned with it looked up outside. And a split the set cannot record, for want of memory, goes into an account's list without being in the set, so from then on every insert-search walks the list. Opening the book on 5.5 took 2.5 to 2.6 s with the library and 17.1 to 18.4 s without, three runs each, after both changes.

On GnuCash 5.7 and later the library is loaded and GnuCash never asks it anything it answers differently. Each of GnuCash's other calls to `g_list_find` takes a lock and a lookup of its caller. Over nine runs each, alternating, a balance sheet of the book took a median of 4.72 s on 5.10 with the library loaded and 4.69 s with `GNUCASH_PLAINTEXT_FAST_OPEN=off`, which is within the spread of the runs.

### Closing a book a command only read

`gnucash-plaintext`, run as a process of its own, leaves a book it only read for the process's exit to free (`cli.main.main`, `leave_every_book_read_for_the_process_exit`). Freeing it is the other half of the list searches, and a process about to exit has no use for the memory.

- Only a book opened read-only: by a read command, or by an import's dry run, which changes the book in memory and never saves it. A read-only session holds no lock on the book on 4.8 and later, and below 4.8 the lock is on the private copy, which is deleted as before. A session that may write is destroyed as before, because it holds the book's lock until then.
- Nothing is ended. `end()` and then `destroy()` closes the lock file twice on 3.4, 3.8 and 4.4 (CLAUDE.md finding 26), and a session left alone is neither.
- Only in that process. The test suite runs commands in its own process, which opens about 12,000 books, and frees every one.

The SWIG `Session` class has no `__del__`, and no destructor is registered for a session or a book, so nothing frees the book while Python shuts down either. `test_a_command_run_as_a_process_of_its_own_leaves_a_book_it_only_read_for_the_exit.py` runs `python3 -m cli.main balance-sheet` as a real process and checks it exits 0 with the output the suite gets.

## What it saves, measured on every build

Measured on 2026-12-14, one build at a time with nothing else running, on the book of 36,500 transactions. Each command is a process of its own, and `main` is the code before this change, run in the same container. "One" is `balance-sheet --as-of 2025-12-31 --no-itemize`. "Three" is a `batch` of three itemized balance sheets, as of 2023-12-31, 2024-12-31 and 2025-12-31.

| build | GnuCash | one, `main` | one, now | one, now, library off | three, `main` | three, now |
|---|---|---|---|---|---|---|
| Debian 10 | 3.4 | 27.9 s | 9.3 s | 20.8 s | 43.5 s | 15.7 s |
| Ubuntu 20.04 | 3.8 | 25.4 s | 8.5 s | 19.7 s | 35.0 s | 14.3 s |
| Debian 11 | 4.4 | 26.9 s | 8.0 s | 19.5 s | 34.1 s | 12.3 s |
| Ubuntu 22.04 | 4.8 | 23.3 s | 6.8 s | 17.4 s | 31.9 s | 11.1 s |
| Debian 12 | 4.13 | 22.5 s | 5.9 s | 17.5 s | 30.0 s | 10.0 s |
| Ubuntu 24.04 | 5.5 | 27.9 s | 6.2 s | 22.0 s | 38.2 s | 10.2 s |
| Fedora 40, release repository | 5.5 | 27.3 s | 6.8 s | 21.4 s | 36.9 s | 10.7 s |
| Debian 13 | 5.10 | 5.0 s | 4.8 s | 4.7 s | 11.8 s | 8.5 s |
| Fedora 41 | 5.13 | 5.6 s | 5.5 s | 5.3 s | 13.2 s | 9.4 s |
| Ubuntu 26.04 | 5.14 | 5.1 s | 4.8 s | 4.6 s | 11.7 s | 8.5 s |
| openSUSE Tumbleweed | 5.16 | 5.9 s | 5.9 s | 5.7 s | 14.2 s | 9.4 s |
| Arch | 5.17 | 5.1 s | 5.3 s | 5.0 s | 12.2 s | 8.0 s |

"Library off" still leaves the book for the exit, so the difference between it and `main` is the freeing, and between it and "now" the opening. On 5.10 and later one balance sheet costs what it did: the book opens quickly there with or without the library, and the work saved is shared between dates. The run with the library off came second on every build; alternated, the two differ by 0.03 s on 5.10 (above).

The table was measured with every question about a disposal asked at once, the first time any balance sheet was drawn. With each asked when a balance sheet first needs it, as built, 5.10 and 5.5 were measured again: one balance sheet took 4.6 s and 6.0 s, and three took 8.5 s and 10.1 s.

Every output was the same as `main`'s, byte for byte, on all twelve: the `--no-itemize` balance sheet with the library loaded and with it off, and each of the three itemized balance sheets, 5.8 to 7.2 MB each.

The Arch image, rebuilt for this change to add a C compiler, now holds GnuCash 5.17. Every image's version was read again from its own package database on 2026-12-14; the other ten were as listed, and the list in CLAUDE.md, the README's table, `scripts/build.sh` and `Dockerfile.arch` say 5.17 for Arch.

## Turning the library off

The library is optional, and gnucash-plaintext does everything without it. Only opening a large book on GnuCash below 5.7 takes longer.

- `GNUCASH_PLAINTEXT_FAST_OPEN=off` while the package is installed builds no library.
- `GNUCASH_PLAINTEXT_FAST_OPEN=off` when a command runs keeps the library from being loaded.
- A system with no C compiler installs the package without it: the build is optional, and a failed build is reported and the install goes on.
- It is built on Linux only.

It is an environment variable rather than an option of the command, because the library has to be loaded before `import gnucash`, and that happens before the command line is read.

Measured on Debian 13 by installing the package three ways, each from a clean source into a directory of its own (`pip install --target`):

| install | installed | library built | library loaded | `balance-sheet` printed |
|---|---|---|---|---|
| as it is | yes | yes | yes | yes |
| `GNUCASH_PLAINTEXT_FAST_OPEN=off` | yes | no | no | yes |
| a compiler that fails, `CC=/bin/false` | yes | no | no | yes |

`fast_open.c` is shipped in all three. A first try reused the `build/` directory an earlier install had left in the source, and the failing compiler then appeared to have built the library; a clean source each time is what the table measures.

**The library is a module of its own, `_gnucash_plaintext_fast_open`, outside every package the wheel ships.** It was first built inside `infrastructure/gnucash`, and an editable install, which is how the suite installs the project, builds it into the source tree, one file per Python version. A file there has to be declared as package data, and package data is copied into a wheel whether the library is built or not. Measured on Debian 13, from a worktree holding four such files: installed with `GNUCASH_PLAINTEXT_FAST_OPEN=off`, the package received all four and loaded one. Built as a module of its own, at the top of the source tree, an editable install builds it there, the CLI finds it from any directory, and a wheel built with the switch off from that same tree installs none; measured on Debian 13 and Debian 10.

**A file that will not load as the library counts as none.** One built against another C library, or cut short, made `import cli` raise `OSError: file too short` before, so every command failed. Now the library is not loaded and every command runs, measured on Debian 13 and Debian 10.

## Where it was tested

The library is compiled code that depends on how GnuCash's engine was built and linked. Built with link-time optimisation, `gnc_account_insert_split` could be compiled into its caller, and the library would then not recognise its caller and walk the list, as GLib does. So it was tested beyond the eleven builds in CI.

Which distributions ship a GnuCash below 5.7 that this tool can run on, read from each one's own package repositories on 2026-12-14:

| distribution | GnuCash | can this tool run there |
|---|---|---|
| Fedora 40 | 5.5 in its release repository, 5.11 in its updates | yes, with 5.5 installed from the release repository: the bindings are in the main package, Python 3.12, glibc 2.39 |
| Fedora 39 | 5.4 in its release repository, 5.9 in its updates | the same case as Fedora 40, one GnuCash older |
| openSUSE Leap 15.6 | 5.5 | no: no Python bindings are packaged |
| openSUSE Leap 15.5 | 4.13 | no: bindings for Python 3.6 only, below this tool's 3.7 |
| AlmaLinux 8 with EPEL | 4.9 | no: bindings for Python 3.6 only |
| Rocky Linux 9 with EPEL | 5.9 | not affected |
| Alpine | 5.11, in 3.22 only | not affected |
| Linux Mint, Pop!_OS | Ubuntu's packages | the same binaries as CI's Ubuntu images |

An up-to-date Fedora 40 has 5.11 and is not affected, but Fedora's own build of 5.5 is the one GnuCash below 5.7 built with Fedora's toolchain that this tool can run on. Fedora 40 is past its end of life, so it was tested once, with 5.5 from the release repository (`gnucash-5.5-6.fc40`), and is not added to CI.

Fedora built that GnuCash with `-O2 -flto=auto -fcf-protection`. The library still recognised `gnc_account_insert_split` as its caller: one balance sheet took 27.3 s before and 6.8 s with it (the table above), and the library's tests, `test_balance_sheets_of_several_dates_drawn_from_one_open_book.py` and `test_a_command_run_as_a_process_of_its_own_leaves_a_book_it_only_read_for_the_exit.py`, 16 tests in all, passed there.

arm64 compiles the library for another processor. CI ran one arm64 build, `ubuntu24-arm`. It now runs every build the library speeds up on arm64 as well, and Debian 13, where the library is loaded and never used. This machine runs no arm64 containers, so those runs happen in CI only.

The first of them stopped `ubuntu20-arm` before any test, at installing the project. Ubuntu 20.04's own lxml is 4.5.0, below the 4.6 `pyproject.toml` asked for, so pip installed one from PyPI. For Python 3.8 it chose lxml 6.2.1, which publishes 3.8 wheels for x86_64 and none for aarch64, and its source stopped with "Cython requires Python 3.9+".

**Nothing in gnucash-plaintext uses lxml**, so it is no longer a dependency. It came in with the XSLT that drew invoices (#11), and #93 deleted the last `from lxml import etree` when invoices came to be printed by GnuCash's own report. The dependency, the `invoice` extra's one entry, and the packages the Dockerfiles installed for it (`python3-lxml`, `libxml2-dev`, `libxslt-dev`, and `libxslt1-dev` on Debian 10) stayed. They are gone now, and the eleven images built without them run the suite with no lxml in them at all.

## What this does not change

`import --new` of the 36,500 transactions took 1,508 s on GnuCash 5.10, where the list search does not happen. Where that time goes was not measured.
