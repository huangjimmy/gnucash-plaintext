# What the commands cost, and how the GnuCash version changes it

Every figure here was measured on 2026-09-16, on one 8-core host, in the project's own Docker images, with the versions CLAUDE.md lists. They are single runs rather than averages, so read them as shapes rather than benchmarks: the differences below are large enough to act on, and a 10% difference in any row is not.

Reproduce them with the probes in this repository's scratchpad pattern — a container per build, the package installed with `pip install -e '.[dev]'`, and the timings taken with `time.perf_counter()` around `GnuCashRepository` calls and around `CliRunner().invoke(cli, ...)`.

## The short of it

**Newer GnuCash reads faster and writes slower.** Reading a book, comparing a ledger against it and reporting on it all get quicker with every version. Writing a book of a few thousand transactions gets slower: the same 2,000-transaction import takes 2.8 s on GnuCash 3.4 and 5.2 s on 5.16.

**Nothing here is the Python version.** The interpreters differ across the images — 3.7 on Debian 10 through 3.14 on Arch — and a fixed arithmetic loop takes 0.08 s on 3.7 against 0.10 s on 3.14. The differences below are GnuCash's, not Python's.

## The commands, on 2,000 transactions

A 217 KB ledger of 2,000 two-split transactions, imported into a fresh book of 183 KB, then read again, exported, and reported on:

| command | GnuCash 3.4 | GnuCash 4.8 | GnuCash 5.16 |
|---|---|---|---|
| `import --new` | 2.8 s | 3.6 s | 5.2 s |
| `import` again, nothing changed | 1.1 s | 0.9 s | 0.6 s |
| `export` | 1.3 s | 1.1 s | 1.0 s |
| `fx-balances --verify-costs` | 0.8 s | 0.5 s | 0.4 s |
| `find-transactions --amount` | 0.3 s | 0.2 s | 0.1 s |

The first row is the one to plan around. An import that creates transactions writes the whole book, and that write is where the newer engine costs more. Everything that only reads — a re-import that finds nothing changed, an export, a cost basis report, a search — is faster on the newer engine, by roughly two to three times between 3.4 and 5.16.

## The operations underneath

300 rounds against a small book (about 1 KB), so these are the fixed costs of getting at a book at all:

| operation | GnuCash 3.4 | GnuCash 4.8 | GnuCash 5.16 |
|---|---|---|---|
| open read-only, then close | 2.0 ms | 1.4 ms | 1.1 ms |
| open, save, close | 1.9 ms | 1.4 ms | 1.2 ms |
| copy the book file | 0.2 ms | 0.2 ms | 0.2 ms |

Below GnuCash 4.8 this tool copies a book into a private directory before opening it to read, because on 3.4, 3.8 and 4.4 a session that takes no lock closes a file descriptor of the process when it ends (CLAUDE.md finding 27). That copy is the third row: 0.2 ms, about a tenth of what an open costs there. It is a real cost and a small one.

**A compressed book is decompressed twice.** GnuCash writes books gzipped unless the preference is turned off, and before GnuCash is asked to parse one this tool reads its first and last kilobyte, to tell a whole book from one that stops partway through — a file GnuCash 4.4 and later open as an empty book with no error at all. A gzip stream cannot be seeked to its end, so that check walks the whole stream. Measured on 5.10, per open:

| the book | the check | a read-only open | the check's share |
|---|---|---|---|
| 500 transactions, 44 KB gzipped | 1.64 ms | 23.0 ms | 7.1% |
| 2,000 transactions, 171 KB gzipped | 2.61 ms | 93.7 ms | 2.8% |
| the same books uncompressed | 0.06 ms | 16.1 and 65.4 ms | 0.1–0.3% |

It is a few per cent of an open, and a smaller share the larger the book, because GnuCash's own parse grows faster than the decompression does.

## The test suite, for contributors

The suite is 4,091 tests, almost all of which open, change and re-read real books, so it magnifies the read-side costs above. One build at a time, from the union sweep of 2026-09-16:

| build | GnuCash | suite |
|---|---|---|
| ubuntu26 | 5.14 | 1:30 |
| arch | 5.15 | 1:34 |
| latest (debian13) | 5.10 | 1:59 |
| debian12 | 4.13 | 2:03 |
| ubuntu22 | 4.8 | 2:04 |
| fedora41 | 5.13 | 2:06 |
| opensuse | 5.16 | 2:08 |
| ubuntu24 | 5.5 | 2:17 |
| debian11 | 4.4 | 2:52 |
| ubuntu20 | 3.8 | 3:22 |
| debian10 | 3.4 | 3:31 |

Those runs share the host two at a time. Run alone, the same suite takes 183.5 s on 3.4 and 96.6 s on 4.8, and the slowest twenty tests are the same tests on both, each about 1.5 to 2 times slower on 3.4. They account for around 20 s of the 87 s difference, so the rest is spread evenly across the other four thousand: it is the cost of every engine call, not one slow corner.

## What this means in practice

- **Importing a large ledger is the slow operation, and it is slowest on the newest GnuCash.** If a run imports tens of thousands of transactions, the engine version decides the wait more than anything this tool does.
- **Reporting, searching and re-importing an unchanged ledger are cheap**, and cheaper the newer the engine. A re-import that changes nothing costs about half an import that creates everything.
- **Up to GnuCash 5.6, opening a book takes time in the square of its largest account's splits**, because GnuCash searches the account's whole list of splits for each split it puts in (CLAUDE.md finding 32). A book of 36,500 transactions, with a bank account holding a split of each, took 16.7 s to open on GnuCash 5.5 and 7.6 s to free. gnucash-plaintext loads a small library before GnuCash that answers that search, and opening the book took 2.5 s with it. A command that only read the book then leaves it for the process's exit to free. On 5.10, where GnuCash asks a hash table instead, the book opens in 1.7 s, and a balance sheet of it took a median of 4.72 s with the library loaded and 4.69 s without, over nine runs each. The measurements are in `docs/issues/Q-061-a-balance-sheet-of-a-large-book-took-half-a-minute-on-gnucash-below-5-7.md`.
- **An account that holds nothing adds nothing to a balance sheet's time.** Up to GnuCash 5.16, GnuCash answers what one account's splits were recorded at with a query, and a query tests every split in the book (CLAUDE.md finding 33). The balance sheet used to ask that of every asset and liability account, so on a large book each one cost the same whatever it held. The same book of 36,500 transactions, with 709 accounts added that record nothing, took 9.8 s for one balance sheet on GnuCash 5.14 and 21.4 s for three in one `batch`. The balance sheet now reads those splits from each account, as GnuCash 5.17 does itself, and the two took 4.6 s and 5.7 s, what the book takes without the accounts. GnuCash's own Balance Sheet, which `--output-format html` and `pdf` print, still runs the query for every account up to 5.16: as HTML that book took 9.1 s on 5.14, 9.4 s on 5.16 and 2.5 s on 5.17. **So a large book is best read on GnuCash 5.17 or later**, the first release that neither searches an account's list of splits while opening a book nor queries the whole book for each account. The measurements are in Q-061.
- **Several reads of one large book cost less as one `batch`.** Each command opens the book in a process of its own, and opening a book of 18,000 transactions takes 3.46 s to 5.83 s on GnuCash 5.5 and below. `batch` opens it once, and what one command reads the next uses without reading it again. Two balance sheets, two income statements, an export and `verify-integrity` on that book took 48% to 74% less time as one batch than as six processes, measured on all eleven builds on 2026-10-31 (Q-058).
- **Debian 10 and Ubuntu 20.04 are the slow builds for contributors**, by about a factor of two on the suite. They are supported because they have GnuCash 3.4 and 3.8, which behave differently in ways this project measures (CLAUDE.md findings 19, 20, 22, 24, 26 and 27), not because anyone runs them for speed.
