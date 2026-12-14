"""Q-061's book of 36,500 transactions, and how long its balance sheet takes as accounts are added to it.

Q-061 measured every timing on this book, and this is how the book is made. The ledger is written the
same way every time, and the probe prints its size and sha256, so a book built again can be checked
against the one the timings were measured on: 4,965,814 bytes,
`024a6cb457b4b95fdd8c16e2b1bac3e2932800d02db38bcfc20e0cf76e11e852`.

From 2016-01-01 to 2025-12-31, 3,653 days, it states for each day:

- 8 transactions in Canadian dollars only, office supplies, travel and sales through
  `Assets:Chequing`;
- 1 purchase of 100.00 USD into `Assets:Wise USD` from `Assets:Chequing`, opening a cost basis;
- 1 sale of 50.00 USD into `Assets:Chequing`, from the 31st day on, drawing on the purchase 30 days
  earlier, its difference on `Income:FX gain` through `$residual$`;
- a USD/CAD price on the first of every month.

That is 36,500 transactions, and the opening balance makes 36,501, so `Assets:Chequing` holds 36,501
splits. The rate on day `d` is (125 + 7d mod 20)/100, between 1.25 and 1.44. `import --new` takes 1,508 s
to build the book on GnuCash 5.10.

Then the accounts. A chart of accounts is set up before a book records anything, and most of it stays
empty. Q-061 was reopened when another project measured its balance sheet doubling with 708 such
accounts added. So the probe adds 0, 100, 350 and 708 accounts that record no transaction to copies of
the book, with `Liabilities` itself above the liabilities among them, since the book has no such
account: 709 accounts at the most. It times one balance sheet and three in one `batch` on each. The accounts are shaped like a
small company's chart: Canadian dollars, under the five top-level accounts, most of them three levels
deep below a placeholder group, every tenth with one more level below it, one receivable and four
payables. Their names state only where each sits: `Assets:Group 02:Account 0042`, the 42nd account
under `Assets`, in its second group of 30.

Each command is a process of its own, as a person runs it. Every balance sheet it draws, the one and the
batch's three, all `--no-itemize`, is compared with the same balance sheet drawn without the accounts,
since an account that holds nothing changes no figure.

Run, with the project installed in the container as `scripts/test.sh` does, giving a work directory and,
to skip the 25 minutes of building, a book this probe built before:

    docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp/home \\
        -e PYTHONPATH=/workspace -v "$PWD:/workspace" -v /some/dir:/work -w /workspace \\
        gnucash-dev:<tag> sh -c 'python3 -m pip install -e ".[dev]" \\
            --break-system-packages --user -q && python3 -u \\
            tests/research/how_long_a_balance_sheet_of_36500_transactions_takes_as_accounts_are_added_probe.py \\
            /work [/work/book.gnucash]'
"""

import hashlib
import shutil
import subprocess
import sys
import time
from datetime import date, timedelta
from pathlib import Path

THE_LEDGER_Q_061_WAS_MEASURED_ON = '024a6cb457b4b95fdd8c16e2b1bac3e2932800d02db38bcfc20e0cf76e11e852'

ACCOUNTS_ADDED = (0, 100, 350, 708)

HEADER = '''2016-01-01 commodity CAD
\tmnemonic: "CAD"
\tfullname: "Canadian Dollar"
\tnamespace: "CURRENCY"
\tfraction: 100
2016-01-01 commodity USD
\tmnemonic: "USD"
\tfullname: "US Dollar"
\tnamespace: "CURRENCY"
\tfraction: 100
'''

ACCOUNTS = [
    ('Assets', 'Asset', 'CAD', True),
    ('Assets:Wise USD', 'Bank', 'USD', False),
    ('Assets:Chequing', 'Bank', 'CAD', False),
    ('Expenses', 'Expense', 'CAD', True),
    ('Expenses:Office', 'Expense', 'CAD', False),
    ('Expenses:Travel', 'Expense', 'CAD', False),
    ('Income', 'Income', 'CAD', True),
    ('Income:Sales', 'Income', 'CAD', False),
    ('Income:FX gain', 'Income', 'CAD', False),
    ('Equity', 'Equity', 'CAD', True),
    ('Equity:Opening Balances', 'Equity', 'CAD', False),
]

START = date(2016, 1, 1)
END = date(2025, 12, 31)


def rate(d: int) -> int:
    """USD/CAD in hundredths on day d: 1.25 to 1.44, moving with the day."""
    return 125 + (d * 7) % 20


def money(cents: int) -> str:
    sign = '-' if cents < 0 else ''
    cents = abs(cents)
    return f'{sign}{cents // 100}.{cents % 100:02d}'


def ledger() -> str:
    """The book Q-061 was measured on, as the plaintext `import --new` reads."""
    parts = [HEADER]
    for name, kind, commodity, placeholder in ACCOUNTS:
        parts.append(f'2016-01-01 open {name}\n\ttype: "{kind}"\n'
                     + ('\tplaceholder: #True\n' if placeholder else '')
                     + f'\tcommodity.namespace: "CURRENCY"\n'
                       f'\tcommodity.mnemonic: "{commodity}"\n')
    parts.append('2016-01-01 * "Opening balance"\n'
                 '\tcurrency.mnemonic: "CAD"\n'
                 '\tAssets:Chequing 10000000.00 CAD\n'
                 '\tEquity:Opening Balances -10000000.00 CAD\n')
    for d in range((END - START).days + 1):
        when = START + timedelta(days=d)
        if when.day == 1:
            parts.append('price\n'
                         '\tcommodity.namespace: "CURRENCY"\n'
                         '\tcommodity.mnemonic: "USD"\n'
                         '\tcurrency.mnemonic: "CAD"\n'
                         f'\ttime: "{when}"\n'
                         f'\tvalue: "{rate(d)}/100"\n'
                         '\tsource: "user:price"\n')
        for k in range(8):
            cents = 1000 + (d * 8 + k) % 50000
            if k % 2:
                parts.append(f'{when} * "Sale {d}-{k}"\n'
                             '\tcurrency.mnemonic: "CAD"\n'
                             f'\tAssets:Chequing {money(cents)} CAD\n'
                             f'\tIncome:Sales {money(-cents)} CAD\n')
            else:
                account = 'Expenses:Office' if k % 4 else 'Expenses:Travel'
                parts.append(f'{when} * "Expense {d}-{k}"\n'
                             '\tcurrency.mnemonic: "CAD"\n'
                             f'\t{account} {money(cents)} CAD\n'
                             f'\tAssets:Chequing {money(-cents)} CAD\n')
        parts.append(f'{when} * "Dollars bought {d}"\n'
                     '\tcurrency.mnemonic: "CAD"\n'
                     '\tAssets:Wise USD 100.00 USD\n'
                     f'\t\tguid: "1{d:031x}"\n'
                     '\t\taccount.commodity.mnemonic: "USD"\n'
                     f'\t\tvalue: "{money(100 * rate(d))}"\n'
                     f'\tAssets:Chequing {money(-100 * rate(d))} CAD\n')
        if d >= 30:
            bought = d - 30
            parts.append(f'{when} * "Dollars sold {d}"\n'
                         '\tcurrency.mnemonic: "CAD"\n'
                         '\tAssets:Wise USD -50.00 USD\n'
                         '\t\taccount.commodity.mnemonic: "USD"\n'
                         f'\t\tvalue: "{money(-50 * rate(bought))}"\n'
                         f'\t\tcost_basis_split_guid: "1{bought:031x}"\n'
                         f'\tAssets:Chequing {money(50 * rate(d))} CAD\n'
                         '\tIncome:FX gain $residual$ CAD\n')
    return '\n'.join(parts)


# (top-level account, its type, the type of an account below it, its share of the accounts added)
CHART = [
    ('Assets', 'Asset', 'Asset', 0.39),
    ('Liabilities', 'Liability', 'Liability', 0.14),
    ('Equity', 'Equity', 'Equity', 0.06),
    ('Income', 'Income', 'Income', 0.12),
    ('Expenses', 'Expense', 'Expense', 0.29),
]
PER_GROUP = 30


def _open(path, kind, placeholder):
    return (f'2016-01-01 open {path}\n'
            f'\ttype: "{kind}"\n'
            f'\tplaceholder: #{placeholder}\n'
            '\tcommodity.namespace: "CURRENCY"\n'
            '\tcommodity.mnemonic: "CAD"\n')


def accounts_holding_nothing(count: int) -> str:
    """`count` accounts that record no transaction, as `open` blocks for the book above.

    `Liabilities` is opened as well, since the book has no such account; the other four top-level
    accounts are the book's own.
    """
    blocks = []
    made = 0
    shares = [round(count * share) for *_, share in CHART]
    shares[-1] += count - sum(shares)
    first = {'Assets': ['A/Receivable'], 'Liabilities': ['A/Payable'] * 4}
    for (top, top_kind, kind, _share), share in zip(CHART, shares):
        if made >= count:
            break
        if top == 'Liabilities':
            blocks.append(_open(top, top_kind, True))
        kinds = (first.get(top, []) + [kind] * share)[:share]
        group = None
        for i, each in enumerate(kinds):
            if i % PER_GROUP == 0:
                group = f'{top}:Group {i // PER_GROUP + 1:02d}'
                blocks.append(_open(group, kind, True))
                made += 1
                if made >= count:
                    break
            path = f'{group}:Account {i + 1:04d}'
            blocks.append(_open(path, each, False))
            made += 1
            if made >= count:
                break
            if i % 10 == 9:
                blocks.append(_open(f'{path}:Detail', each, False))
                made += 1
                if made >= count:
                    break
    return '\n'.join(blocks)


def _gnucash_plaintext(*arguments):
    """One command as a process of its own, timed."""
    started = time.perf_counter()
    done = subprocess.run([sys.executable, '-m', 'cli.main', *arguments],
                          capture_output=True, text=True)
    took = time.perf_counter() - started
    if done.returncode != 0:
        raise SystemExit(f'{" ".join(arguments[:2])} exited {done.returncode}:\n{done.stderr[-2000:]}')
    return done.stdout, took


def main():
    work = Path(sys.argv[1])
    work.mkdir(parents=True, exist_ok=True)
    source = work / 'ledger.txt'
    source.write_text(ledger(), encoding='utf-8')
    written = source.read_bytes()
    digest = hashlib.sha256(written).hexdigest()
    print(f'ledger: {len(written)} bytes, sha256 {digest}, '
          + ('the ledger Q-061 was measured on' if digest == THE_LEDGER_Q_061_WAS_MEASURED_ON
             else 'NOT the ledger Q-061 was measured on'), flush=True)

    if len(sys.argv) > 2:
        book = Path(sys.argv[2])
    else:
        book = work / 'book.gnucash'
        _out, took = _gnucash_plaintext('import', '--new', str(book), str(source))
        print(f'import --new: {took:.1f} s', flush=True)

    dates = ('2023-12-31', '2024-12-31', '2025-12-31')
    batch = work / 'three.batch'
    batch.write_text(''.join(f'balance-sheet --as-of {d} --no-itemize\n{work / d}.txt\n'
                             for d in dates), encoding='utf-8')
    print(f'{"accounts added":>14} {"one balance sheet":>18} {"three in a batch":>17}  output')
    first = None
    for count in ACCOUNTS_ADDED:
        copy = work / f'book-with-{count}-accounts-added.gnucash'
        shutil.copyfile(book, copy)
        if count:
            chart = work / f'{count}-accounts.txt'
            chart.write_text(accounts_holding_nothing(count), encoding='utf-8')
            _gnucash_plaintext('import', str(copy), str(chart))
        sheet, one = _gnucash_plaintext('balance-sheet', str(copy), '--as-of', '2025-12-31',
                                        '--no-itemize')
        _out, three = _gnucash_plaintext('batch', str(copy), str(batch))
        # The one balance sheet and the batch's three, each as the command wrote it.
        sheets = [sheet] + [(work / f'{d}.txt').read_text(encoding='utf-8') for d in dates]
        first = sheets if first is None else first
        print(f'{count:>14} {one:>16.2f} s {three:>15.2f} s  '
              + ('all four the same' if sheets == first
                 else 'DIFFERS from the book without them'),
              flush=True)


if __name__ == '__main__':
    main()
