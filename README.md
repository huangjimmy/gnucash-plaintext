
# gnucash-plaintext

gnucash plaintext is an app that can

* load a .gnucash file and then export a [GnuCash](https://www.gnucash.org/) plaintext ledger file
* load [GnuCash](https://www.gnucash.org/) plaintext ledger file and export a [beancount](https://github.com/beancount/beancount) compatible .beancount file
* read from a [GnuCash](https://www.gnucash.org/) plaintext transaction file and create transaction in .gnucash file
* bidirectional conversion between GnuCash and [GnuCash-Beancount](docs/gnucash-beancount-format.md) format with zero data loss for accounts, transactions, splits, commodities, and prices (business objects and custom KVP slots are not preserved; see [Limitations](docs/gnucash-beancount-format.md#limitations))

## Motivation

### The everyday problem: GnuCash is great for entry, painful for bulk work

I have used GnuCash for decades to track expenses, income, and investments. The
GUI is excellent for the way most transactions actually arrive in your life —
you sit down, enter a few items, reconcile a statement. But the moment the work
is *bulk* or *programmatic*, the GUI becomes the bottleneck:

- Importing a month of QFX entries and re-categorising 80 of them
- Renaming an account that's used in thousands of splits
- Fixing a typo across every invoice from a single vendor
- Generating recurring bills from a spreadsheet
- Asking an AI to clean up memos, propose categorisations, or sanity-check a
  reconciliation

For all of these, you want **text**. You want grep, sed, scripts, diffs,
version control, and nowadays an LLM that can read and edit your ledger
directly. GnuCash's XML file is technically text, but it's not
human-editable — one wrong tag and the whole file is unusable.

### The fix: a stable Export → edit → Import cycle

`gnucash-plaintext` provides a round-trippable plaintext format for your
GnuCash file. The workflow is:

1. **Export** your `.gnucash` file to plaintext.
2. **Edit** the text however you like — in an editor, with a script, by piping it
   through an LLM, or as part of a larger tool chain.
3. **Import** back into GnuCash. Accounts, transactions, splits, commodities,
   prices (exported with `--include-prices`), customers, vendors, invoices,
   bills, and payments all round-trip without loss.

Because every object keeps its GnuCash GUID through the cycle, edits target
the *same* underlying objects on re-import — no duplicates, no orphaned
records. You keep using the GnuCash GUI for day-to-day entry, and reach for
plaintext only when the job is bigger than a few clicks.

### Bonus: Fava visualisation and long-term portability

Two further things fall out of this design almost for free:

- **Fava in your browser.** The same tool can export to a beancount-compatible
  format, so you can point [Fava](https://github.com/beancount/fava) at your
  GnuCash data and get a modern web UI for analysis and reporting without
  leaving GnuCash for entry.
- **A future-proof copy of your data.** GnuCash was first committed in 1997
  and is still actively developed, but if it ever did go away, a plaintext
  ledger remains readable by humans and by every accounting tool that supports
  beancount-like formats. The same cycle that powers your weekly bulk edits
  doubles as a long-term escape hatch.

### How this came about

I tried [ledger-cli](https://ledger-cli.org/doc/ledger3.html) and
[beancount](https://github.com/beancount/beancount) when I first wanted
plaintext accounting, but neither was a clean migration target. Beancount in
particular has gaps that matter for a GnuCash user: business objects
(customers, vendors, invoices, bills, payments) have no equivalent, GnuCash's
KVP slots and multi-namespace commodities don't map cleanly, and I have years
of GnuCash reports I'm unwilling to redo.

Account names with spaces and CJK characters used to be a hard blocker too —
beancount v2 rejects them — but that's no longer true in v3, which uses a
UTF-8-aware scanner ([beancount#398](https://github.com/beancount/beancount/issues/398)).
[rustledger](https://github.com/rustledger/rustledger), a Rust implementation
of beancount, has landed the same support
([rustledger#817](https://github.com/rustledger/rustledger/pull/817)). So if
your only need is "let me edit my ledger as text", a beancount-native workflow
is now genuinely viable.

What's still missing from a beancount-only setup is the GnuCash side itself:
the entry GUI, the business objects, the existing reports, the on-disk format
my partner and accountant already know. Instead of migrating *away* from
GnuCash, I built a plaintext layer *on top of* it — close enough to beancount
that Fava and related tooling still work, but lossless against GnuCash so the
GUI remains the source of truth.

## Concepts


| Concept                                             | Description                                                                                                    |
|-----------------------------------------------------|----------------------------------------------------------------------------------------------------------------|
| .gnucash file                                       | An XML file with extension .gnucash that GnuCash stores accounts and transactions information                  |
| GnuCash plaintext ledger file                       | Introduced by gnucash plaintext, It is a beancount-like bookkeeping language in a text file.                   |
| [beancount](https://github.com/beancount/beancount) | A double-entry bookkeeping computer language that lets you define financial transaction records in a text file |
| [GnuCash-Beancount](docs/gnucash-beancount-format.md) | A special beancount format with GnuCash metadata that enables bidirectional conversion with zero data loss |

## GnuCash plaintext

GnuCash plaintext is inspired by beancount, and it aims to be compatible with beancount as much as possible.

Right now, GnuCash plaintext supports GnuCash `Account`, `Commodity`, `Price`, `Transaction`, and `Split`.

| GnuCash concept supported by GnuCash plaintext    | beancount corresponding concept                   |
|---------------------------------------------------|---------------------------------------------------|
| Account                                           | Account                                           |
| Commodity / Currency                              | Commodities / Currencies                          |
| Price (an entry of the price database)            | Prices                                            |
| Transaction                                       | Transaction                                       |
| Split                                             | Posting (of Transaction)                          |
| Document Link (of a transaction)                  | N/A                                               |
| N/A                                               | Documents (attached to the journal of an account) |
| Properties of Account/Commodity/Transaction/Split | Metadata                                          |
| Custom metadata (KVP slots)                       | Metadata (open-ended key: value pairs)            |



### Accounts

Like beancount, you can `open` and account with open directive. 
You also open an account with `open` but in GnuCash plaintext, 
you need to specify additional attributes, a.k.a. metadata in beancount.

These attributes are required in GnuCash plaintext.

Unlike beancount, accounts are not inferred from its prefix to determine its type. 
You shall specify Account type in `type` attribute.

Also, GnuCash allow spaces, tabs and special chars in account names, so anything after the `open` directive will be considered
account name. You will not be able to use `USD` at the end of account name to define constraint currency of accounts
like you do in beancount `2014-05-01 open Liabilities:CreditCard:CapitalOne     USD`. This is still valid
in GnuCash plaintext, but it will be interpreted as you open account `Liabilities:CreditCard:CapitalOne     USD` on
2014-05-01.

Supported `type` values are the GnuCash account types (case-sensitive):

- Asset side: `Asset`, `Bank`, `Cash`, `Stock`, `Mutual Fund`, `Accounts Receivable`
- Liability side: `Liability`, `Credit Card`, `Accounts Payable`
- `Equity`, `Income`, `Expense`
- `Trading`, the accounts GnuCash keeps for a book with "Use Trading Accounts" on, which its export writes

`Accounts Receivable` and `Accounts Payable` also accept the GnuCash short forms `A/Receivable` / `A/Payable` and the bare `Receivable` / `Payable`. An unrecognised `type` is reported in the import summary (and the account is skipped), so a typo never silently lands an account with no type.

Every part of the name is an account, and each needs a name. `open ""` and `open Assets::Savings` are reported in the import summary the same way, and neither account is created.

Also, you cannot declare top level accounts such as `Expenses` in beancount, but you
need to `open` `Expenses` account first before you can open `Expenses:Groceries & Household` in GnuCash plaintext.

```
2012-11-02 open Expenses:Groceries & Household
	type: "Expense"
	placeholder: #False
	code: ""
	description: "Groceries"
	color: #None
	notes: #None
	tax_related: #False
	commodity.namespace: "CURRENCY"
	commodity.mnemonic: "CNY"
```

### Commodities and Currencies

You can also declare commodities similar to beancount, 
but you need to declare additional attributes.

Since GnuCash by default include many currencies, you do not need to declare
many currencies explicitly.

```
2010-06-30 commodity CNY
	mnemonic: "CNY"
	fullname: "Yuan Renminbi"
	namespace: "CURRENCY"
	fraction: 100
```

For `namespace: "CURRENCY"` commodities, the importer honors your declared `fraction` in memory, but GnuCash 5.15+ subsequently normalises ISO 4217 currencies to their official smallest-unit value on save. The most visible case is KRW (Korean Won): old GnuCash shipped it with `fraction: 100`, but [GnuCash 5.15 corrected it to `fraction: 1`](https://github.com/Gnucash/gnucash/releases/tag/5.15) (Bug 666536 — KRW has no sub-units per ISO 4217). On 5.15+, declaring `KRW fraction: 100` parses successfully but the saved book will hold `fraction: 1`. If you genuinely need a non-ISO precision (e.g. a points/rewards "currency"), use a custom `namespace:` (anything other than `CURRENCY`) — GnuCash never normalises user namespaces.

However, if you need to support Stocks, for example, 
your broker supports fractional trading of AMZN.

Below declaration support trading of AMZN stock at 0.000001 share.

```
1997-06-30 commodity AMZN
	mnemonic: "AMZN"
	fullname: "Amazon Inc"
	namespace: "NASDAQ"
	fraction: 100000
```

You may declare Bitcoin like below

```
2010-06-06 commodity BTC
	mnemonic: "BTC"
	fullname: "Bitcoin"
	namespace: "Crypto"
	fraction: 100000000
```

### Prices

GnuCash keeps a price database: what one unit of a currency, a stock or a fund was worth in another currency, at a moment in time. GnuCash's Price Editor, its transfer dialog, the register, the stock assistants, CSV price import and Finance::Quote all write to it, and GnuCash's reports value holdings from it.

A `price` block is one entry of that database. The price of one NASDAQ:AMZN share in USD, fetched by Finance::Quote:

```
price
	guid: "4a1a4c0c7328491fbde9f8099ba280c8"
	commodity.namespace: "NASDAQ"
	commodity.mnemonic: "AMZN"
	currency.mnemonic: "USD"
	time: "2026-01-06 21:00:00 +0000"
	value: "21845/100"
	source: "Finance::Quote"
	type: "last"
```

An exchange rate is the same block with `commodity.namespace: "CURRENCY"`. One USD in CAD on 2026-01-02:

```
price
	commodity.namespace: "CURRENCY"
	commodity.mnemonic: "USD"
	currency.mnemonic: "CAD"
	time: "2026-01-02"
	value: "1.3642"
	source: "user:price-editor"
	type: "last"
```

| key | what it says | needed to create a price |
|---|---|---|
| `guid` | the price's GnuCash guid. `export` always writes it, and `import` finds the price by it | no |
| `commodity.namespace`, `commodity.mnemonic` | what is priced. A commodity other than GnuCash's own currencies must be declared, in the same file or already in the book | yes |
| `currency.mnemonic` | the currency `value` is stated in | yes |
| `time` | when the price applies | yes |
| `value` | what one unit of the commodity is worth in the currency, as an exact fraction (`"21845/100"`) or a decimal (`"1.3642"`) | yes |
| `source` | what put the price in the book | no |
| `type` | the kind of price: `last`, `bid`, `ask`, `nav`, `transaction`, `unknown`, or any other word | no |

A block with any other key is refused, and the refusal lists the key. A price has no custom metadata to keep it in, so a key `import` does not read would be dropped, and a correction written as `valeu:` would be lost with the price reported `unchanged`.

`import` applies price blocks from any file, with no flag, and a file holding nothing but prices imports on its own. `export` leaves prices out unless asked; see [Export and import prices](#export-and-import-prices).

#### `time:` is a moment, not only a date

GnuCash stores a price's time to the second, and the different ways a price enters a book store different times: the Price Editor stores 10:59 UTC on the day typed (00:00 local before GnuCash 4.13), the stock transaction assistant 23:59:59 local, and Finance::Quote the moment it fetched a quote with no date. So `export` writes the time in full, in UTC, and a ledger reads the same whichever machine exported it: `time: "2026-01-06 21:00:00 +0000"`.

`import` takes a time with any offset. A bare date, `time: "2026-01-02"`, is stored at the time GnuCash's own transfer dialog and CSV price import store a date at: 10:59 UTC in most timezones. The measurements behind this, for every GnuCash path and every supported version, are in [Q-041](docs/issues/Q-041-a-price-cannot-be-recorded-for-a-past-date-or-kept-through-export-and-import.md).

#### One price a day

GnuCash keeps at most one price for a commodity in a currency on one day, and "day" is the local day of the machine the price is added on. The two count whichever way round a price is written: a price of USD in CAD and a price of CAD in USD share one day. So `import`:

- **edits the price in place** when the book holds a price with the block's `guid:` — the guid stays, even when `time:` moves the price to another day. A key the block leaves out changes nothing. The run reports it `updated`, or `unchanged` when nothing differs;
- **leaves the price as it is** when a block with no `guid:` states exactly a price the book holds — the same commodity, currency, time, value, source and type — and reports it `unchanged`, so a file imported twice changes nothing;
- **creates a price** otherwise, with the block's `guid:` when it has one, and reports it `created`;
- **refuses the block** when the book already holds another price for that commodity and currency on that day, either way round, or when an edit would move a price onto such a day. The refusal lists that price's guid, time and source; to change that price, state its guid;
- **refuses both blocks** when one file states two prices for the same commodity and currency on the same day, either way round;
- **refuses every block stating a `guid:` that another `price` block in the same file also states**, since a guid is one price: two new prices would both take it, and of two edits the later would win;
- **checks only a block that puts a price on a day**: a new price, or an edit that changes `time:`. A block that changes nothing, or an edit to `value:`, `source:` or `type:`, moves no price and is not refused for its day. A book can hold two prices of a pair on one day of the machine importing, when they were added on a machine where that day was two;
- **applies edits before new prices**, so one file may move a price off a day and state a new price for that day, in either order. An edit moving a price onto a day that another edit in the file frees waits for that edit, so the order of the blocks does not matter. Two edits that wait for each other, such as two prices swapping days, are both refused;
- **refuses a block whose `guid:` another kind of object in the book holds**, such as a transaction, an account or a customer, because GnuCash keeps each guid to one object. A block of another kind stating a price's guid is refused the same way;
- **refuses a block that would change an existing price's commodity or currency.** A price is of one commodity in one currency, and GnuCash files it under that pair; a price in another currency is recorded as a price of its own.

Adding a price through GnuCash's own call, or moving a price's time onto such a day, would quietly delete the other price instead, which is why the import refuses rather than let it.

#### `source:` and `type:` belong to the price

A price's source is what put it in the book, and GnuCash uses it to decide which of two prices on one day to keep when its own Price Editor or Finance::Quote adds one. `export` writes the source and type exactly as the book holds them, and `import` stores exactly what the block states. gnucash-plaintext never sets a source of its own on a price.

- A new price whose block has no `source:` gets GnuCash's own default, `invalid`, and the next export writes `source: "invalid"`. A block with no `type:` leaves the type empty, and the next export writes no `type:` line.
- GnuCash's sources, from the one it keeps first to the one it keeps last: `user:price-editor`, `Finance::Quote`, `user:price`, `user:xfer-dialog`, `user:split-register`, `user:split-import`, `user:stock-split`, `user:stock-transaction`, `user:invoice-post`, `temporary`, `invalid`.
- A source the running GnuCash cannot store is refused: GnuCash would silently store it as `invalid`, the source it keeps last. Any other word is refused on every version; `user:stock-transaction` is refused before GnuCash 4.13 and `user:split-import` before 4.8, because those versions do not have them.

### Transactions

A transaction is also declared similar to beancount, but with some differences.

* You need to use `*` to follow date, you will not be able to use `txn`.
* Beancount calls `Transaction Num` as `Payee`, `Transaction Description` as `Narration`
* You are required to specify `currency.mnemonic` as each GnuCash transaction has its `transaction currency`
* Each Split has its own `account.commodity.mnemonic`, `share_price`, `value`, etc. `account.commodity.mnemonic`, `share_price`, and `value` are optional if `account.commodity.mnemonic` is the same as `currency.mnemonic` and `share_price` equals 1
* Split action and memo are optional

```
2024-03-14 * "Transaction Num" "Transaction Description"
	currency.mnemonic: "CAD"
	notes: "Transaction Notes"
	Expenses-CAN:Groceries 29.27 CAD
		account.commodity.mnemonic: "CAD"
		share_price: "1"
		value: "29.27"
		action: "Split Action"
		memo:"Split Memo"
	Liabilities:Credit Card:PC-1010 -29.30 CAD
		account.commodity.mnemonic: "CAD"
		share_price: "1"
		value: "29.27"
		action: "Split Action"
		memo:"Transaction: Mar 14, 2024 9:34 PM Posted: Mar 15, 2024"
	Expenses-CAN:Sales Tax:GST 0.01 CAD
		account.commodity.mnemonic: "CAD"
		share_price: "1"
		value: "0.01"
	Expenses-CAN:Sales Tax:BC PST 0.02 CAD
		account.commodity.mnemonic: "CAD"
		share_price: "1"
		value: "0.02"
```

### Splits

A split is part of a transaction that associated with one account.
Please note that a transaction has its own currency and each split has its own currency too.

You are required to declare `currency`, `share_price` and `value`
in GnuCash plaintext, otherwise, GnuCash plaintext may not be able to correctly create transactions in GnuCash Xml File ( .gnucash )
You do not need to provide `account.currency` since it is inferred from the associated account.

There are two splits in the following transaction.

please note that share_price in first split "368/2170" means 

1 (share_price) `HKD` ( account.commodity.mnemonic ) = 368/2170 `CAD` ( currency.mnemonic )

The second split has the same account.currency CAD as currency, so

1 ( share_price ) `CAD` ( account.commodity.mnemonic ) = 1 `CAD` ( currency.mnemonic )

Formula `value` = `share_price` * Split_Amount, e.g., 3.68 = 368/2170 * 21.70

```
2023-06-30 * "CITYBUS 03700 HKG HKD 21.70"
	guid: "b1fd9fb8359043dc8802a5f6b530bd9c"
	currency.mnemonic: "CAD"
	Expenses-HK:Public Transportation 21.70 HKD
		guid: "90ed3907566242e6a06b711317e29e2b"
		account.commodity.mnemonic: "HKD"
		share_price: "368/2170"
		value: "3.68"
	Liabilities:Credit Card:HSBC-Premier -3.68 CAD
		guid: "094beddc459148d78a514c48b0c3a91b"
		account.commodity.mnemonic: "CAD"
		share_price: "1"
		value: "-3.68"
```

### Foreign currency

A book is measured in its **base currency**, which its `company` block states: `base_currency: "HKD"`. A book that states none is measured in CAD. Every other currency is foreign. Foreign currency is held at a **cost basis**: so many units, at what they cost in the base currency. Every split that brings foreign currency in establishes one — an invoice's A/R split, a bill's A/P split, currency bought or borrowed — and selling that currency is measured against the cost bases it came from. Realized and unrealized gains are measured in the base currency too, and a rates file passed to `import --fx-rates` quotes each currency in it.

The examples below are of a book measured in CAD. A book stating another base currency works the same way in that currency: a Hong Kong company stating `base_currency: "HKD"` holds its US dollars, yuan and euros at what they cost in HKD, and realizes its gains in HKD.

**Invoicing in USD.** An invoice posts only to an A/R account in its own currency (the rule GnuCash's own post dialog enforces); posting a USD invoice to a CAD A/R is refused, because the engine takes no exchange rate and would write an A/R split of zero whose lot closes on its own posting date. The revenue is still recognised in CAD, at the invoice's posting-date rate, which is what a CRA filing needs:

```
2026-01-05 * "INV-USD-001" "Invoice INV-USD-001"
	currency.mnemonic: "USD"
	Assets:Accounts Receivable USD 100.00 USD
		cost_basis_balance: "100.00"
	Income:Sales -140.00 CAD
		share_price: "10000/14000"
		value: "-100.00"
```

That rate comes from `--fx-rates` on `import`, and importing a foreign-currency invoice or bill without one is an error rather than a posting the engine silently abandons. Bills work the same way in mirror: a USD bill posts to a USD A/P account and books its expense in CAD.

**Paying across a currency boundary.** A payment states its `amount:` in the record's own currency, so when the money lands in another currency something must say what that side received. Write what your bank statement shows:

```
	payment:
		date: 2026-02-25
		amount: 100                         # 100.00 USD off the invoice
		account: "Assets:Bank"
		settled_amount: 137.00              # what actually landed in the CAD bank
		memo: "Payment for INV-USD-001"
		Income:FX Gain $residual$ CAD       # where the 3.00 CAD realized loss lands
```

`share_price: "1.37"` states the same thing as a rate, meaning what it means on any split — one unit of the record's currency in units of the account's. Either one is required when the two currencies differ, both are rejected when they match, and stating both is fine only if they agree. Nothing is looked up: a payment records what actually happened, and only the payer knows what their money converted at.

Settling at a rate other than the one the record was booked at **realizes a gain or loss**: revenue recognised at 1.40 against 137.00 CAD received is a 3.00 CAD loss on the settlement date. The A/R side of the payment is valued at the cost basis it settles, so the entry balances only once that difference is placed — which the block does with an ordinary **split line**, the same syntax a transaction uses, and `$residual$` works there exactly as it does anywhere else. No key states an account and nothing is configured. That line is the only one a payment block may state: the realized difference is the one figure in the entry that moved no money, and anything that did — a wire fee is a bank debit — is imported as its own transaction, so it cannot quietly change the rate the settlement converted at. `$residual$` must post to an income or expense account, since a realized difference is a gain or a loss; anywhere else absorbs it into the balance sheet. A settlement that realizes something without a split to take it is refused. The cost basis it settles drops to zero available — that currency has been converted and cannot be sold again. Settling in the record's own currency realizes nothing, and split lines belong to the cross-currency settlement alone: a payment that settles in its own currency is refused if it states them rather than accepting the file and dropping them. A payment attached to an existing transaction with `txn_guid:` states none either, with one exception: where it converts the record's currency, a USD invoice collected by a transaction into a Canadian dollar bank, the `$residual$` line takes the difference exactly as it does for a payment GnuCash writes. The settlement is restated at the record's cost, and a difference with no line to take it is refused. A transaction that already states its settlement at the record's cost, with `cost_basis_split_guid:` of the record's posting split and the difference on a split of its own, needs no line. That is how an export writes it. Otherwise, write the payment as an ordinary transaction, where any number of splits is ordinary, and attach it. On a transaction, where a split line does state an amount, one its currency cannot hold — `2.005 CAD`, half a cent — is refused rather than rounded on your behalf: a figure the file states is honoured or refused, which is the opposite side of the same rule that has GnuCash round a *computed* figure like 45.00 USD at 1.405 to the cent.

**Selling foreign currency.** The sale states the guid of the cost basis it is measured against, on its own foreign-currency split, and values what it sells at that cost basis's cost. What the currency was sold for is on the other splits, and `$residual$` takes the difference — the realized gain or loss:

```
2026-03-01 * "Sell 100 USD"
	currency.mnemonic: "CAD"
	Assets:Bank:USD -100.00 USD
		share_price: "1.40"                        # valued at what the cost basis cost
		value: "-140.00"
		cost_basis_split_guid: "c4ccb16d7be34e15a112d903319c5267"
	Assets:Bank 139.00 CAD                         # what the USD was sold for
	Income:FX Gain and Loss $residual$ CAD         # the 1.00 CAD loss falls out
```

A sale measured against two cost bases has two foreign-currency splits, each stating one of them, and each split's amount is how much of that cost basis it uses — 200 USD can be taken entirely from one cost basis, 100 from each of two, or 50 and 150. Selling more than a cost basis has available is refused on import, and so is selling against an **unpaid invoice**: an A/R split states what a customer owes, not currency the book holds, so it must be collected first (or state `cost_basis_force: #True`). Deleting a sale puts its currency straight back on the cost bases it measured against. Unposting a record destroys its cost basis, and every sale that measured against it is made pending its cost basis (below) rather than the unpost being refused.

**A disposal that does not say which cost basis it came out of is refused**, wherever the currency goes — a supplier paid, shares bought, a loan repaid, dollars sold for Canadian ones or for Hong Kong ones. Which cost basis a disposal drew on decides the gain it realized, so no rule picks one: not the oldest, not the largest, not the one that makes the figures come out flattest. A guessed cost basis would state a gain the file never stated, in a book that looked perfectly correct afterwards.

```
error: Buy 20 AMZN at 200.00 USD: this transaction is a purchase of 20.0000
AMZN with 4000.00 USD the book held: Assets:USD Bank, a Bank account in USD,
is credited 4000.00 USD; Assets:AMZN, a Stock account in AMZN, is debited
20.0000 AMZN. A purchase requires a consumption of one or more cost bases, but
no split says which. State `cost_basis_split_guid:` on the split that disposes
of it, with the guid of the cost basis the USD came out of — `fx-balances`
lists them.
```

The refusal says what kind of disposition the transaction is, read from the account types of its splits, and lists the splits it read that from, each debited or credited. There are only so many kinds: a purchase, where a security is debited; a repayment, where a balance owed in the same currency is reduced; a payment, where a receivable or a payable in the same currency is debited; a sale, where a balance-sheet account in another currency is debited, whether dollars sold for Canadian or Hong Kong ones or shares sold for dollars; an expense, where an expense account is debited; and a refund, where an income account is debited, as a refund to a customer debits the sale it returns. A US dollar bank credited and a Canadian dollar asset account debited is a sale, whatever the transaction's description says.

**When the cost basis of a disposal is not chosen yet, write `cost_basis_split_guid: $pending$`** on the split that disposes of the holding. Quotes around `$pending$` make no difference, because no split's guid is `$pending$`. On any other split the line is refused. The disposal is imported without drawing down any cost basis. Until it is resolved, the book's cost bases add up to more than its accounts hold, by the amount of the pending disposals. `fx-balances` lists each pending disposal and their total:

```
3 disposal(s) pending their cost basis: 2,720.00 USD. No cost basis is drawn down for them until an edit states the one each draws on.
2026-08-13   Assets:Wise USD   0.72 USD   Charges for the deposit
```

A pending disposal is counted, never reported as wrong: `fx-balances --verify-costs` ends with how many are pending, `--verify-integrity` compares the cost bases with the accounts net of what they took and says how many and how much, and the balance sheet takes them off the cost bases at what their transactions recorded, listing them with `--itemize` as `split_guid: $pending$`, so no gain is stated for a disposal whose cost is not decided.

To resolve a pending disposal, edit the same split to `cost_basis_split_guid: "<guid>"`, the guid of the cost basis it draws on. The import then draws that cost basis down, and runs every check a new transaction goes through. The export writes `$pending$` back unquoted, so a book holding one is rebuilt from its export.

**What a pending disposal draws on is the part it disposes of, never more than its side has left.** Every cost basis counts, whichever account its split is on: an invoice's on its receivable and a bill's on its payable as much as a purchase's on a bank. A split crossing zero disposes of the part up to zero: 1,000.00 USD bought at 1.20 into a bank owing 500.00 disposes of 500.00, pending at the 600.00 CAD the transaction records for it, and the other 500.00 opens an asset cost basis at 1.20. A pending disposal is refused where it, with the other pending disposals of its side, would take more than that side's cost bases have left: `the cost bases of USD the book held have 2720.00 USD left, and this split disposes of 3000.00 USD. A disposal cannot take a cost basis below nothing.`

**A command that destroys a cost basis makes what drew on it pending, rather than being refused.** `unpost-invoices`, `unpost-bills`, and an import that unposts a record to rebuild it destroy the record's posting, whose split is the record's cost basis. Each disposal that stated that cost basis's guid is written `cost_basis_split_guid: $pending$`, and the command lists them, so the user chooses the cost basis each draws on when they know it rather than before the command can run.

The message goes on to list each cost basis that split could draw on, written as the line to add: each one the book holds by its guid, with what it has left (not an invoice's or a bill's, which settling it draws down), and each arrival in the same transaction or in one above it in the file by its position (see "A file that opens a cost basis and spends it in one run" below). Where the currency held left an account the same transaction brings it into, it also shows the arrival written net of what was spent, which makes the spend part of what the currency cost and records no spend. It chooses none of them.

Three things are asked before that, and each is a case where nothing was disposed of:

- **what the side holds has to fall**, netted across the transaction, so 4,000.00 USD moved from one US dollar account to another is no disposal — the book holds every dollar it held before, and drawing a cost basis down there would destroy what it still owns;
- **an account below nothing holds nothing, it owes.** A clearing account taken from 0.00 to −100.00 US dollars has not spent a hundred dollars, it owes a hundred, which is the shape a parked settlement takes while it waits for a `payment:` block to place it on the receivable. What it owes is on the owed side of the book, with a cost basis there, as a loan's is;
- **a side the book keeps no cost basis for is left alone.** There is nothing there to draw down and nothing to state — a book whose dollars all arrived stated in dollars keeps none, and neither does a book whose accounts are all in one currency that is not the book's own.

**The part of a balance past zero is on the other side of the book.** An asset account below zero owes its currency, and a liability account above zero holds it, whatever the account's type. A split that takes an account across zero is read as two movements: the part up to zero moves the side the balance is leaving, and the part past zero moves the other side.

- 500.00 USD moved at 1.35 from a US dollar account holding nothing to another is a borrowing: it opens a cost basis of 500.00 held on the account it went into and one of 500.00 owed on the account it came out of. Moved out of an account holding 1,000.00, 1,200.00 is 1,000.00 moved, which opens nothing, and 200.00 borrowed, which opens a cost basis on each side.
- Money back into that account repays what it owes, and states the guid of the owed cost basis, as any repayment does. 1,000.00 USD of income at 1.40 into an account at −500.00 is one split that does both: it repays the 500.00 owed and brings in 500.00 held. It states the owed cost basis, and is valued at the 500.00 repaid at what it cost, 675.00, plus the 500.00 brought in at 1.40, 700.00, so 1,375.00 against the 1,400.00 of income. `$residual$` takes the 25.00 lost on repaying at 1.40 a debt taken on at 1.35, and the held cost basis opens at 1.40. Valued at 1,400.00, the day's rate throughout as GnuCash's own register writes it, the split is refused and the refusal states the 1,375.00, as it does for a sale valued at anything but its cost:

```
2034-02-01 * "1,000.00 USD of income paid into A"
	currency.mnemonic: "CAD"
	Assets:USD A 1000.00 USD
		share_price: "11/8"
		value: "1375.00"
		cost_basis_split_guid: "<A's owed cost basis>"
	Income:Consulting -1400.00 CAD
	Income:FX Gain $residual$ CAD
```

- A US dollar credit card paid past zero holds a credit. 200.00 charged to a card holding 200.00 spends that credit and draws down a cost basis of dollars held; it opens nothing owed.
- A balance transfer from one US dollar card to another moves what is owed within the owed side: no guid, nothing drawn down, nothing opened. Transferring 500.00 off a card that owes 300.00 takes it to a credit of 200.00, so 300.00 moves and 200.00 is a borrowing, owed on the card it went to and held on the card it came from, each opening a cost basis.
- Paying off more than is owed is the mirror. 500.00 from a US dollar bank onto a card owing 300.00 repays 300.00, stating the card's owed cost basis and the bank's held one, and moves 200.00 to the card's credit. The bank's cost basis falls by the 300.00 the held side lost, and the bank's split is valued at what all 500.00 cost.

`balance-sheet` counts each account on the side its balance is on, so an owed cost basis on a bank account is revalued with the loans. This is currency's rule: a share account below zero is shares sold that were never bought, not shares owed, and it opens nothing.

A book imported before a balance past zero had a side of its own has no owed cost basis for an account an earlier import took below zero, so the next money into that account repays a debt the cost bases never held. Bring it forward through its export, as a book whose disposals state no cost basis is: the rebuilt book opens the owed cost basis, and a later deposit repaying it is refused until it states that cost basis's guid. [Q-047](docs/issues/Q-047-record-a-cost-basis-on-the-other-side-for-the-part-of-a-balance-past-zero.md) works through each case.

**A repayment written wholly in the foreign currency is refused where it realizes a difference.** Repaying a US dollar loan out of US dollars the book holds draws a cost basis down on each side, and where the two cost different amounts a dollar, the difference is realized. `$residual$` states it, in the book's own currency, and a transaction with no split in that currency has nowhere to put it:

```
error: Repay the loan, written wholly in US dollars: this transaction pays off
1500.00 USD owed, which cost 1.35 CAD/USD, with 1500.00 USD held, which cost
1.3 CAD/USD, so it realizes a difference of 75.00 CAD. It is written wholly in
USD, so no split in it can state that figure. Write it in CAD, each USD split
valued at what its cost basis cost, and put the difference on a `$residual$`
split.
```

Where both sides cost the same a dollar nothing is realized, and the repayment is imported as written.

A share sale written wholly in the foreign currency is refused the same way, and always: the shares leave at what they cost in the book's own currency, the currency they were sold for arrives in another with no cost to open a cost basis at, and no split can state the gain between them. Write it in the base currency, the shares at what they cost and the currency they were sold for at what it is worth in the base currency, with a `$residual$` split. So is one currency held exchanged for another in a transaction stating no Canadian figure — US dollars for Hong Kong dollars, stated in Hong Kong dollars — for the same reason: what the US dollars cost leaves, and the Hong Kong dollars arrive with no cost to open a cost basis at.

**A transfer shares a transaction only with a fee written as a split of its own that states its cost basis.** 4,000.00 USD moved from one US dollar account to another draws down no cost basis and opens none. A fee paid out of those accounts in the same transaction, or more dollars bought into them, does, and one split cannot say both: 4,010.00 USD leaving the bank and 4,000.00 arriving in savings does not say which 10.00 was the fee. So that is refused, and written as the transfer and the fee, or the transfer and the purchase. Written as a bank writes it — 4,000.00 out of the bank, 4,000.00 into savings, and the 10.00 fee on a split of its own with `cost_basis_split_guid:` — the fee says it is what left, the rest is a transfer, and the transaction is imported, or an edit into it accepted: the fee draws its cost basis down by 10.00 and nothing else moves one. Two splits on one account are not a transfer: 100.00 USD bought with the bank keeping 1.00 of it as its fee is a purchase and a spend, and the fee states the purchase's position as the cost basis it draws on (below), which leaves 99.00. A fee stating no cost basis is refused, and the refusal shows the two ways to write it: the arrival net of the fee, so the fee is part of what the dollars cost and no fee is recorded, or the fee kept, with every cost basis it could draw on listed as the line to add.

**A book written before a disposal had to say which cost basis it came out of** — by GnuCash's own register, or by an earlier gnucash-plaintext — is read as it stands. Its export is a ledger like any other, and imported into a new book it meets the same rules, so each such disposal is refused and everything else is imported. The refusals list every one of them. For each:

- state `cost_basis_split_guid:` on the split that spent the currency — `fx-balances` on the book the import made lists the cost bases to choose from;
- state that split at what its cost basis cost, and put the difference on a `$residual$` split, as every disposal is written;
- and take off the `cost_basis_balance:` the export wrote on the cost basis it draws on. That figure is the old book's, which drew nothing down for the disposal, and a stated balance is taken as already net of every disposal.

An earlier release also stored a `cost_basis_balance` on the receiving split of a transfer between two accounts of one currency stated in Canadian dollars, reading it as dollars arriving. They arrived nowhere, so that split is no cost basis, and `fx-balances --verify-costs` reports the figure and says so. Take the `cost_basis_balance:` off that split in the export, and state on each disposal out of that account the guid of the cost basis the dollars came from.

A cost basis with no stored `cost_basis_balance` — one made in GnuCash's register — is read as holding nothing, as `fx-balances` lists it `none recorded`, so a disposal the book makes out of that currency is not asked for a guid on its account alone.

Run the import with `--verify-integrity`, and it says whether the cost bases then hold what the accounts hold. `tests/integration/test_a_book_whose_disposals_state_no_cost_basis_is_brought_forward.py` does it for a spend written in GnuCash's register.

**A file that opens a cost basis and spends it in one run states the arriving split by its position in the file.** `cost_basis_split_guid:` takes the guid of the split the cost basis sits on, and GnuCash assigns that guid as the file is read, so there is nothing to copy out of `fx-balances` yet. Write instead the variable `$transactions_to_import[n].splits[m].guid$`: the file's n-th transaction block and its m-th split line, each counted from 0 in the order the file writes them. `open`, `commodity`, `price`, `invoice`, `bill` and `company` blocks are not counted. Write it unquoted, as `$residual$` is written; in quotes it is a string, read as a guid, and matches no split. It is read only as `cost_basis_split_guid:` on a split of a transaction; written anywhere else, such as a payment block's `txn_split_guid:`, the file is refused before any of it is applied.

```
2026-08-13 * "Received money, less the transfer fee"
	currency.mnemonic: "CAD"
	Assets:Wise USD 2720.00 USD
		value: "3800.00"
	Assets:Wise USD -0.72 USD
		value: "-1.01"
		cost_basis_split_guid: $transactions_to_import[0].splits[0].guid$
	Income:Sales -3800.00 CAD
	Expenses:Bank charges 1.01 CAD
```

The arrival opens a cost basis of 2,720.00 USD costing 3,800.00, and the fee draws 0.72 of it, leaving 2,719.28. The position points at a split of the same transaction or of one above it. One below has not been imported when it is read, so the whole file is refused before any of it is applied, saying to move that block above. What the book keeps is the guid of the split it points at, exactly as though the file had written it, so `export` writes the guid. One transaction may mix the two: a split stating a guid draws on a cost basis the book already holds, and another stating a position draws on one the file brings in. Under `--strategy update`, and for a transaction the import passes over as already in the book, a position is the `guid:` on the line it points at, which an export writes on every split.

The other way is to write `guid:` on the arriving split yourself and state the same guid on the disposal below it:

```
2026-01-10 * "Buy 45 USD at 1.405"
	currency.mnemonic: "CAD"
	Assets:Bank:USD 45.00 USD
		guid: "0c0c0c0c0c0c0c0c0c0c0c0c0c0c0045"
		share_price: "1.405"
		value: "63.23"
	Assets:Bank -63.23 CAD

2026-03-01 * "Sell 45 USD for 62.00 CAD"
	currency.mnemonic: "CAD"
	Assets:Bank:USD -45.00 USD
		share_price: "1.405"
		cost_basis_split_guid: "0c0c0c0c0c0c0c0c0c0c0c0c0c0c0045"
	Assets:Bank 62.00 CAD
	Income:FX Gain $residual$ CAD
```

`cost_basis_balance:` on a split is how much of *that cost basis* has not yet been sold; it is not the balance of an account. One bank account can hold currency from several cost bases at different costs, and a paid invoice's cost basis keeps its balance after the money has moved to the bank. The KVP is the record of that balance: it opens at everything the split brought in, each sale lowers it, and deleting a sale raises it again. A file that states a balance is stating it net of that file's own sales, so re-importing an export never counts a sale twice. A cost basis holding no such KVP — one written in the GnuCash GUI, or predating this — reads as `none recorded` rather than as its full amount, because how much of it was already sold is not known. Writing `cost_basis_balance:` on that split in an import file is how it gets a balance — checked as it lands, since nothing after that questions it: it must be on a split that holds foreign currency, and then a number, not negative, no finer than the unit its own account is held to, and no more than that split brought in.

**USD in against CAD out is buying or borrowing USD, and gets a cost basis.** `Assets:Bank:USD 2720.00 USD / Assets:Due from director -3815.89 CAD` does not balance without a `share_price:` on the USD split, and that rate is what says what the USD cost — so importing it opens a cost basis of 2,720.00 USD. Correct for what the transaction says — a USD asset is debited and a CAD asset is credited, which is buying USD, and crediting a CAD liability instead is borrowing it. Nothing reads what the other account is *for*: GnuCash has no suspense or clearing account type, and a director who really owes you CAD and settles it in USD writes exactly these two lines. It is still a rate you may not have meant to pay, so book the other side to an account kept in USD and there is no rate to state, no cost, and no cost basis.

**A transaction that turns out to be paying an invoice is not a borrowing, and its cost basis is discarded.** Link it with a `payment:` block that states `txn_guid:` and the invoice is paid in full; the invoice's own posting split has had a cost basis for that same USD since it was posted, so keeping both would put two cost bases on one lot of USD. The link is refused while a disposal already draws on the cost basis being discarded, listing those disposals with their dates and amounts: the `share_price:` on the USD split and the rate the invoice was posted at need not agree, so a disposal valued against the first cannot be pointed at the second. Delete it, link, and import it again. A **bill** is the mirror and keeps its cost basis: USD drawn on a credit line to pay a supplier is still borrowed once the payable is paid, so the transaction is still a borrowing.

**The link is refused where the balance it would discard is below what the split brought in.** That difference is currency sold outside this book — a balance a file states is authoritative, and it is how a book holding sales this tool never saw gets one — so discarding it is the only record of that currency going, and taking the payment off later would open the split at its full amount. The refusal states both figures; write `cost_basis_balance: $None$` on that split first if the difference is not currency this book should account for.

**A book linked by an earlier version** still has that balance, on a split nothing reads. `fx-balances --verify-costs` finds it and prints the split's guid. If nothing drew on that cost basis, one `--strategy update` file with `cost_basis_balance: $None$` on the line removes it and the book is done. If something did — a fee spent out of the deposit — re-point that disposal at the invoice's cost basis with one `--strategy update` file: the edit is read as a new transaction would be, puts back on the deposit's cost basis what the fee drew from it, and draws it from the invoice's. Then clear the balance. [Multi-currency](docs/multi-currency.md) walks both.

**Paying out of a foreign account whose cost bases still have a balance.** Cash leaving a foreign account is a disposal like any other, so it has to say which cost basis it comes out of — and a `payment:` block has nowhere to say it, because GnuCash's own `ApplyPayment` writes the bank split and `cost_basis_split_guid:` cannot be put on it. Such a payment is therefore **refused**, and the message states the account's name, what the payment spends, and what balance its cost bases still have between them.

This is asked of every foreign bank, not only one in a third currency. Paying a USD bill out of a USD bank whose cost bases still have a balance is the commoner shape and goes wrong the same way — the cost basis goes on offering currency the account no longer holds, and the cash leaves valued at the payment day's rate instead of at what it cost — so the question is asked before the cross-currency arithmetic, which that case never reaches.

A foreign account has no cost basis on it until something opens one: currency bought or borrowed into it, or a settlement landing in it. Until then there is nothing to measure against and a payment out of it is ordinary. **A ledger that imported cleanly before may now be refused**, because settling into a foreign account is itself what opens the cost basis.

The way to spend a cost basis balance is the way every other foreign disposal is written — an ordinary transaction whose bank split states its cost basis's guid, attached to the invoice by `txn_guid:` / `txn_split_guid:`:

```
2026-03-01 * "Pay BILL-USD-001"
	currency.mnemonic: "CAD"
	Assets:Bank:USD -100.00 USD
		share_price: "1.40"
		value: "-140.00"
		cost_basis_split_guid: "c4ccb16d7be34e15a112d903319c5267"
	Liabilities:Accounts Payable USD 100.00 USD
		share_price: "1.40"
		value: "140.00"
```

`share_price:` values the sale at what the cost basis cost, and `cost_basis_split_guid:` states the guid of the cost basis this cash comes out of. Both lines state what their USD is worth in the book's currency, because a split that says nothing is valued at its own figure — 100.00 CAD against the 140.00 beside it, a rate of 1 — and GnuCash puts the 40.00 difference in `Imbalance-CAD`. Where the two rates differ the entry realizes a gain or a loss, and an `Income:FX Gain $residual$ CAD` line takes it, exactly as in the settlement examples above.

Then the bill's own block attaches that transaction — `txn_guid:` is the transaction above, `txn_split_guid:` its A/P split, and `account:` the bank it moved through:

```
	payment:
		date: 2026-03-01
		amount: 100
		account: "Assets:Bank:USD"
		txn_guid: "3f7b21c8de4a4f9e8a15b0c7d2e64913"
		txn_split_guid: "9f0a4c2e1b7d40a8b2c3d4e5f6a7b8c9"
```

Three different guids: the cost basis the cash comes out of, the transaction that spends it, and that transaction's payable split. `find-transactions` prints the first two and the export prints all three.

(Both blocks are written without trailing comments because the plaintext format has none: a comment opens a line and never follows a value, so anything after a value is read as part of it.)

**A comment line opens with `#`, `;` or `;;`**, and is passed over wherever it appears — between blocks, or indented among a transaction's splits. Three openings because this tool writes all three: `print-invoice --format plaintext` prepends its caveats with `#`, a beancount file keeps its notes with `;`, and the reconcile preview opens its sections with `;;`. A `;` after a value is part of that value, so a description reading `"paid; see note"` means what it says.

**`$residual$`** is available on any transaction, not only a currency sale: one split may write it in place of an amount and take what the others leave over, the way GnuCash's editor fills an Imbalance line once an account is chosen. It is a token rather than an omitted amount, so a truncated line cannot silently become a residual split. At most one per transaction; asking for one where the splits already balance is an error, and so is asking for one on an account whose commodity differs from the transaction currency — the residual is a transaction-currency figure, and writing it as an amount in another currency would invent a 1:1 rate.

#### A book that keeps no cost bases

Cost bases are gnucash-plaintext's, not GnuCash's: GnuCash asks no one which lot a dollar came out of. A book whose owner does not want them says so in its `company` block:

```
company
	name: "Example Books Inc"
	cost_bases: "off"
```

The switch belongs to the book, so every command reads the same answer. `"on"`, or no line, keeps cost bases; any other value is refused. `set-book-key` refuses the key and leaves it to the `company` block. A book that keeps none is not turned on in place: `"on"`, or the line cleared, is refused there (see below).

With cost bases off:

- **The import neither checks nor records them.** No disposal is asked which cost basis it draws on, no refusal built on cost bases runs, and no `cost_basis_*` key is written. A file stating one into such a book is refused, so a book is never half on.
- **Turning them off clears the keys earlier imports wrote**, and the import says how many splits held one.
- **Realized gains are what the transactions record.** A realized gain needs no cost basis: a `$residual$` split beside a split in another currency or a security, whichever way that split moves, is the difference the file states, and `realized_gains_fx` and `realized_gains_other` are read from those splits as in any book. The gain itself is the balance of the income or expense account the file posted it to, and it is in `retained_earnings`; the two keys list it by kind where the transaction disposes of one kind. A `$residual$` beside both a currency and a security is in that account and in `retained_earnings`, and on neither key, since one split cannot say how much of it is which. So a bank charge beside a split in another currency gets a line with its amount, not the `$residual$`: taken as the `$residual$`, it is stated as a realized difference.
- **Unrealized gains are measured from GnuCash's own revaluation.** The balance sheet writes `measured_from: gnucash_revaluation # this book keeps no cost bases` under each currency and security. The figures are then GnuCash's, not what the book's own costs would come to.
- `fx-balances` says the book keeps no cost bases and lists what the accounts hold, and `--verify-integrity` lists the cost basis checks as not checked, with the reason.

**Such a book's export rebuilds it** in a new book. Every import applies the `company` block, with or without `--include-business-objects`, and applies it before the transactions, so the disposals that state no cost basis meet a book that keeps none.

**Turning cost bases on later** is bringing the book forward through its export, as for a book an earlier release wrote: remove the `cost_bases:` line, import the export into a new book, and state on each disposal the cost basis it draws on.

#### A book that keeps a balance in each currency it selects

A book can keep, on every account, a balance in each of a set of currencies. **[docs/currency-balances.md](docs/currency-balances.md)** follows one company through a year of it, and a second through a migration from cost bases, with what each command prints. The book selects its currencies in its `company` block:

```
company
	name: "U's business"
	base_currency: "CAD"
	currency_balances: "CAD USD HKD CNY"
```

A book selects from USD, CAD, HKD, CNY, EUR, JPY, GBP and KRW. Each is listed once, and the base currency is among them. The setting is off unless the book states it, and `set-book-key` leaves it to the `company` block.

**Each account stores a balance in each selected currency beside its own.** A US dollar account holding 100.00 USD also stores 130.00 CAD, 780.00 HKD and 600.00 CNY, as if the bank held each of them. GnuCash keeps the 100.00 USD, and gnucash-plaintext keeps the other three. `fx-balances` lists them:

```
This book keeps a balance in each of CAD, USD, HKD, CNY on every account (`currency_balances:` in its company block).
Assets:USD_A: 90.00 USD, 117.00 CAD, 702.00 HKD, 540.00 CNY
Assets:USD_A1: 10.00 USD, 13.00 CAD, 78.00 HKD, 60.00 CNY
```

`fx-balances --as-of 2030-01-31` lists what each account held at the end of that day, in every selected currency. It adds up what the account's splits moved up to that day, and reads no price.

**Each split stores what it moved in each selected currency.** The export writes them on the split:

```
2030-02-01 * "Transfer 10.00 USD from USD_A to USD_A1"
	guid: "0d570000000000000000000000000002"
	Assets:USD_A1 10.00 USD
		guid: "0d570000000000000000000000000021"
		currency_amount.CAD: "13.00"
		currency_amount.CNY: "60.00"
		currency_amount.HKD: "78.00"
	Assets:USD_A -10.00 USD
		guid: "0d570000000000000000000000000022"
		currency_amount.CAD: "-13.00"
		currency_amount.CNY: "-60.00"
		currency_amount.HKD: "-78.00"
```

and each account's stored balances on its `open` block, as `currency_balance.CAD: "117.00"`. Importing the export back into the book finds every transaction up to date.

The import works these amounts out and a file does not have to state them:

- **A split lowering what its account holds** moves the same share of each balance the account stores: 10.00 USD of 100.00 USD moves 13.00 CAD of 130.00 CAD. A split emptying the account moves all of each.
- **A split of the same currency facing it** takes exactly those amounts, and nothing is realized.
- **A split bringing money into an account kept in another currency** takes the amounts of the day. 10.00 USD moved to a Canadian dollar account for 14.00 CAD, when the book's prices are 7.85 HKD/USD and 6.50 CNY/USD, arrives as 14.00 CAD, 10.00 USD, 78.50 HKD and 65.00 CNY. The prices are the book's own, the one nearest the transaction's date, and a pair the book has no price of is worked out through a selected currency it has a price of both in. A transaction the book has no price for is not saved, and the import says which pair is missing.
- **The `$residual$` split takes the difference in each currency**, which is the gain realized in that currency: 1.00 CAD on the income account, which also stores 0.50 HKD and 5.00 CNY. A transaction with no `$residual$` split realizes nothing in any currency: a currency or shares bought with no such split take what the account paying for them gave up, and no price is read.
- **US dollars paying for shares realize a gain on the US dollars where the file states one**, in a book whose base currency is not USD. 10.00 USD stored at 13.00 CAD buy 2 shares worth 14.00 CAD: the shares arrive at 14.00 CAD, 10.00 USD, 78.50 HKD and 65.00 CNY, at the day's prices of the US dollar and with no price of the shares read, and the `$residual$` split takes 1.00 CAD, 0.50 HKD and 5.00 CNY. The balance sheet states it under `realized_gains_fx`, because the US dollars were disposed of and the shares were not. Selling a share later states its gain under `realized_gains_other`. A currency and shares sold in one transaction state each its own gain from the one `$residual$` split: the currency's is what a sale of it alone would state, at the book's price of the day, and the rest is the shares'.
- **A book that uses GnuCash's trading accounts** selects its currencies like any other. GnuCash's trading splits store 0.00 in each currency, the other accounts store what they would without trading accounts, and a statement measures each gain from the stored balances.
- **In the transaction's own currency a split moves its value**, as the transaction states it.

**The average cost is one balance divided by another.** 117.00 CAD / 90.00 USD is 1.30 CAD/USD. No rate is stored.

**The balance sheet and the income statement are printed in any selected currency**, with `--currency`, and in no other. An income, expense or equity account is read at what its splits moved in that currency on their own days. An account holding or owing money is valued at the price of the statement's date, and its unrealized gain is that value less the balance it stores. The realized gain is what the `$residual$` splits took in that currency. That book, after the 10.00 USD moved to the Canadian dollar account, states in HKD 785.00 HKD of assets against 780.00 HKD of equity, 0.50 HKD realized and 4.50 HKD unrealized.

**Such a book records no cost basis.** No disposal states which cost basis it draws on, and `--verify-integrity` lists the cost basis checks as not checked, with the reason.

**A book with a history can turn the setting on**, a book that kept cost bases too. Importing the `company` block derives every amount and every balance from the book's first transaction, in the order GnuCash keeps its transactions. An invoice's posting and a payment are transactions like any other. The cost bases the book recorded stay in it and in its export, as its history. The import warns that a book migrated away from cost bases cannot be migrated back to them, and `currency_balances: $None$` on such a book is refused.

**A currency added to the selection later** has its balances worked out from the first transaction as well, and a currency left out of it is no longer kept.

Every command that saves the book derives the balances again first, so `delete-transactions`, `unpost-invoices` and the rest leave them right.

See **[Listing foreign-currency cost bases](#listing-foreign-currency-cost-bases-fx-balances)** for the command that shows every cost basis with its cost and cost basis balance, and **[docs/multi-currency.md](docs/multi-currency.md)** for the full reference — invoicing and billing side by side, buying, borrowing and selling, every error with what it means, and how the reports treat foreign currency.

### Custom Metadata

GnuCash supports arbitrary key-value pairs (KVP slots) on all its object types.
gnucash-plaintext exposes this as **custom metadata**: any field in a block that is
not a reserved field (see tables below) is automatically stored in the GnuCash KVP
layer and round-trips through export/import without loss.

This applies to **every object type** — transactions, splits, accounts, customers,
vendors, invoices, and bills — making the format directly comparable to beancount's
open-ended metadata model.

#### What a key says, and what leaving it out says

One rule, the same for reserved fields and custom metadata, on every block that is
read against something the book already holds — transactions and their splits,
customers and vendors, invoices and bills:

| In the block | What it means |
|---|---|
| `key: "value"` | set the field to that value |
| `key: $None$` | remove a custom key, unquoted, and the only way to remove one; a GnuCash field cannot be removed, so on one it is read as `#None` |
| `key: #None` | set a custom key to the null value, which the export writes back as `#None`; on a field, hand GnuCash's setter a null |
| `key: ""` | set the field, or a custom key, to the empty text; a custom key keeps it and the export writes it back as `""` |
| *(the line is absent)* | say nothing: the book keeps what it has |

A pick is removed the same way: `cost_basis_split_guid: $None$` on a split removes its `$pending$` or its guid, and the split is read again as a new one is.

**A custom key holds what the file states, as it states it.** `#True` and `#False` are `bool`; `1` is a number; `2026-01-31`, written without quotes, is a date; anything in quotes is text, so `"#True"`, `"yes"`, `"1"` and `"2026-01-31"` are text. Each is exported as it was stated. A word without quotes that is none of these, such as `yes`, is refused rather than guessed to be text or `#True`, and so is a date without quotes that the calendar does not have, such as `2026-13-45`:

```
'Asset:BankB -500.00 CAD': `bank_draft` is a key of your own, and `bank_draft: yes` states a word without quotes. Write `bank_draft: "yes"` for the text, or #True or #False.
```

**gnucash-plaintext's own keys hold one type each.** `took_the_residual`, `applied_from_credit`, `cost_basis_force`, `business_generated` and Q-018's `cash_basis` are `bool`: each is stored and exported as `#True` or `#False`, and a file may also write `#True` as `"true"`, `"yes"` or `1`, and `#False` as `"false"`, `"no"` or `0`. A word without quotes, `true` or `yes` included, is refused. Q-018's `due_date` is a date, and a date in quotes, `"2026-06-15"`, is read as the date and exported without them. `cost_basis_balance`, `cost_basis_cost` and `cost_basis_split_guid` hold a figure or a guid. `""` on any of these keys states nothing, and is refused:

```
'Income:FX Gain -100.00 CAD': `took_the_residual` is gnucash-plaintext's own key, so `took_the_residual: ""` is refused. It states nothing; to remove the key, write `took_the_residual: $None$`.
```

A book written before these keys were stored as `bool` holds the text `"true"` in them, reads it as `#True`, and exports it as `#True`. Such a book holds an invoice's or a bill's `due_date` as the text of a date, and exports it as a date without quotes.

**A field keeps what GnuCash keeps.** Each field a block states is set and read back, and where GnuCash keeps something other than what was stated, the import says so:

```
⚠ 'Assets:Bank 100.00 CAD': `action: #None` was stated, and GnuCash keeps `action: "Deposit"`.
```

Most text fields ignore a null and keep the value they had; an account's code and description, and an invoice's or a bill's billing id, keep `""`; a transaction's doc link ignores a null and keeps `#None` for `""`, so `#None` and `$None$` on it are handed to GnuCash as `""` and set it to `#None`, and `doc_link: ""` sets it to `#None` too, which the import says. A split's `memo:` and a transaction's `notes:` cannot be set to `#None` at all, so `#None` and `$None$` on them set them to `""`, and the import says so. An empty field is not written in the export, which does not mean it was removed.

**What a quoted value may hold.** Four characters are written with a backslash before
them: `\"` for a quote, `\\` for a backslash, `\n` for a newline and `\r` for a
carriage return. The first two would otherwise change the value — a line is read from
its first quote to its last, and the reader undoes escapes — and the last two would
break the *block*, since the reader takes one key per line and a raw newline would
offer the rest of the value to the parser as a key of its own. So a value may hold a
newline, and the line it is written on stays one line. A backslash before anything
else is left as it is, both characters kept.

**`open` is the exception, and it is not a partial-update rule at all.** An `open`
for an account the book already has is a no-op: the account is found by name and the
block is skipped whole, so neither `description: "…"` nor `description: ""` nor any
custom key changes anything. An `open` creates an account or does nothing. To change
one that exists, use `rename-account` or edit it in GnuCash.

Leaving a line out is not an instruction, because most blocks are partial. A person
editing a name writes the name; `print-invoice --format plaintext` writes one
block, not a transcript of the book; an export taken before a field existed has no
line for it. A block that named only what it was changing used to empty everything it
did not name.

Two consequences worth stating:

- To clear or remove something, say so: `addr[0]: ""` empties an address line, and
  `department: $None$` removes a custom key. `department: ""` does not remove it: the
  key holds the empty text. Nothing removes a key by omission, and nothing can,
  because omission is how a partial block stays safe.
- A comparison follows the same rule. A field the block does not name cannot make a
  re-import report `updated`, which is what keeps an unchanged ledger from rewriting
  the book on every run.

Blocks that hold *lines* — an invoice's or bill's `entry:` lines, a transaction's
splits — are different, and deliberately: the block is the whole truth about them, so
removing a line removes it from the book. A block with **no** lines at all is refused
rather than obeyed, because a file cut short by a failed write looks exactly like one
that meant it.

**`credit_note:` is the one key on an `invoice` or `bill` block that the table above
does not hold for.** It says which direction that block posts, and there is no third
state between an invoice and a credit note — so a block that leaves it out is an
ordinary invoice or bill, and a block on a credit note that leaves it out turns it
into one. That is a difference the comparison reports and the re-import acts on,
unlike every other unnamed key. It matters most for a ledger written before this
release, which states the key nowhere: re-importing one turns every credit note in it
into an ordinary invoice and reposts it the other way round. Export with this release
first.

**An `entry:` line applies that same rule to its keys**, which is the other
place the table does not hold. A re-imported invoice or bill has its entries
destroyed and rebuilt from the blocks, an entry having no identity in a ledger to
patch, so a key the line does not name has nothing to leave alone: it means the value
GnuCash sets on a fresh entry — an empty note, no discount, `percent`, `pretax`, not
billable, `cash`, and an empty `action:`. Editing one field of a line means writing
the rest of that line too, and an export writes every key for exactly that reason.
The keys and their defaults are listed under
[Print an invoice](#print-an-invoice-pdf-html-or-plaintext).

#### Reserved fields per object type

**Transaction** — reserved fields use dedicated GnuCash setters:

| Field | GnuCash field |
|-------|--------------|
| `guid` | Transaction GUID |
| `currency.namespace` | Transaction currency namespace |
| `currency.mnemonic` | Transaction currency mnemonic |
| `doc_link` | Document link / association |
| `notes` | Transaction notes |

**Split** — reserved fields use dedicated GnuCash setters:

| Field | GnuCash field |
|-------|--------------|
| `share_price` | Share price |
| `value` | Split value |
| `action` | Split action |
| `memo` | Split memo |
| `account.commodity.mnemonic` | Account commodity mnemonic |
| `account.commodity.namespace` | Account commodity namespace |

**Account** (`open` directive) — reserved fields:

| Field | GnuCash field |
|-------|--------------|
| `guid` | Account GUID |
| `type` | Account type |
| `placeholder` | Placeholder flag |
| `code` | Account code |
| `description` | Account description |
| `color` | Account color |
| `notes` | Account notes |
| `tax_related` | Tax-related flag |
| `commodity.namespace` | Commodity namespace |
| `commodity.mnemonic` | Commodity mnemonic |
| `commodity_scu` | Commodity smallest currency unit |

**Customer** — reserved fields:

| Field | GnuCash field |
|-------|--------------|
| `guid` | Customer GUID (32-char hex; emitted on export, optional on import) |
| `name` | Customer name |
| `currency` | Customer currency |
| `active` | Active flag (`true`/`false`; defaults `true`) |
| `addr[0]`–`addr[3]` | Billing address lines (see [An address](#an-address)) |
| `email` | Contact email |

**Vendor** — reserved fields:

| Field | GnuCash field |
|-------|--------------|
| `guid` | Vendor GUID (32-char hex; emitted on export, optional on import) |
| `name` | Vendor name |
| `currency` | Vendor currency |
| `active` | Active flag (`true`/`false`; defaults `true`) |
| `addr[0]`–`addr[3]` | Address lines (see [An address](#an-address)) |
| `email` | Contact email |

#### An address

An address is a list, and a list is written one line per key, with the line's number
in brackets, counting from zero. How many lines there are depends on whose address it
is — see below — but the syntax is the same either way:

```
customer "C-001"
  name: "Example Customer Inc."
  currency: CAD
  addr[0]: "2000 Example Ave"
  addr[1]: "Suite 900"
  addr[2]: "Springfield ON"
  addr[3]: "A1A 1A1"
```

The number is the line's **position**, so the lines a block does not name stay where
they are: `addr[0]: "9 New Road"` corrects the street and leaves the postcode alone,
and `addr[2]: ""` empties the third line without moving the fourth.

**How many lines you get depends on whose address it is.** A customer's or a vendor's
is a GnuCash `GncAddress`, which has exactly four fields, so `addr[4]` on one of those
blocks is refused — there is nowhere in the book to put it. The book's own address, in
the [`company`](#your-own-company-info-the-company-directive) block, is one free-text
field with newlines in it, and takes as many lines as you write.

**The index is in brackets so that it is an index.** `addr7` is an ordinary custom key
— a name you chose, round-tripping as what it is — while `addr[7]` is the eighth line
of the address. Nothing about a key that merely ends in a digit is reserved. (So if you
once wrote `addr5:` hoping for a fifth line, it is a custom key and always was: rename
it to `addr[4]:` to make it part of the address.)

An index has no leading zeros. `addr[07]` is refused, naming `addr[7]` as the line
it meant — one spelling per line, so a block cannot name the same line twice while
appearing to name two.

**Nothing caps how long the book's own address is.** (A customer's or a vendor's stops
at four, as above — that is GnuCash's `GncAddress`, not a rule of this format.) The
`company` box takes as many lines as you type, and a book it holds is exported in full —
every line, however many.

What *is* refused is a file naming a line absurdly far out. The index is a position, so
`addr[10000000]` asks for a ten-million-line address, built out of ten million empty
ones; taken at its word it wrote ten megabytes of newlines into the book. A stated index
past ten thousand is read as a typo and refused by name. That is a limit on what a file
may ask for, not on what a book may hold.

`addr1`–`addr4` are still read, since ledgers written before the index moved into
brackets exist. They mean what they always did: `addr1` is the first line, which is
`addr[0]`. Nothing writes them any more, and a block spelling one line both ways is
refused rather than resolved.

**Invoice** — reserved fields:

| Field | GnuCash field |
|-------|--------------|
| `guid` | Invoice GUID (32-char hex; emitted on export, optional on import) |
| `customer_id` | Customer reference (by user-facing customer number) |
| `customer_guid` | Customer reference (by GUID; must agree with `customer_id` when both present) |
| `currency` | Invoice currency |
| `date_opened` | Invoice open date |
| `billing_id` | Billing ID |
| `notes` | Invoice notes |
| `posted` | Posted block / sentinel |
| `payment` | Payment block / sentinel |

**Bill** — reserved fields:

| Field | GnuCash field |
|-------|--------------|
| `guid` | Bill GUID (32-char hex; emitted on export, optional on import) |
| `vendor_id` | Vendor reference (by user-facing vendor number) |
| `vendor_guid` | Vendor reference (by GUID; must agree with `vendor_id` when both present) |
| `currency` | Bill currency |
| `date_opened` | Bill open date |
| `posted` | Posted block / sentinel |
| `payment` | Payment block / sentinel |

**Tax table** — reserved fields:

| Field | GnuCash field |
|-------|--------------|
| `guid` | Tax-table GUID (32-char hex; emitted on export, optional on import) |

#### Any other key → KVP slot

Any key not in the tables above is stored in GnuCash's KVP slot system as a JSON
blob under the `plaintext_metadata` slot name. Multiple custom keys on the same
object are stored together in a single JSON object.

**Key naming rules:**
- Colons (`:`) are **not allowed** in custom metadata key names. The plaintext
  format uses `key: value` syntax, so a colon inside a key name would create
  parsing ambiguity. An error is raised at import time if a colon is found.
- Use **dots** for hierarchical keys (e.g. `tax.category`, `jw.country`).
  Dots are already used by convention in the reserved fields above.

**Transaction / split example:**

```
2024-06-15 * "Dinner with client"
	guid: "317c8ae6e0084c33951d052b9f1b9f23"
	notes: "Team dinner Q2"
	tax_category: "meals_entertainment"
	receipt_id: "RCP-2024-0615"
	Expenses:Dining 85.00 CAD
		vendor: "The Keg Steakhouse"
		approved_by: "Alice"
	Assets:Bank:Checking -85.00 CAD
```

- `guid`, `notes` → reserved fields, stored via dedicated GnuCash API
- `tax_category`, `receipt_id` → stored in the transaction's KVP slot
- `vendor`, `approved_by` → stored in the Dining split's KVP slot

**Customer / account example:**

```
customer "CUST-001"
  name: "Acme Logistics"
  currency: CAD
  addr[0]: "2000 McGill College Ave"
  addr[2]: "Montreal"
  addr[3]: "QC"
  jw.country: "CA"
  jw.postal_code: "H3A 3H3"

2024-01-01 open Assets:Bank:Checking
	type: "BANK"
	commodity.namespace: CURRENCY
	commodity.mnemonic: CAD
	erp.cost_centre: "DEPT-42"
```

- `name`, `currency`, `addr[0]`–`addr[3]` → reserved customer fields
- `jw.country`, `jw.postal_code` → stored in the customer's KVP slot
- `type`, `commodity.*` → reserved account fields
- `erp.cost_centre` → stored in the account's KVP slot

All custom keys are emitted after the standard fields on export, preserving the
round-trip exactly.

#### Update merges custom metadata

When using `--strategy update`, custom metadata is **merged** — new keys are added
and existing keys are overwritten, but keys not mentioned in the incoming directive
are preserved from the existing GnuCash object. This means you can add or update
custom tags without wiping out tags set in a previous pass.

```
# First import: stores receipt_id and tax_category
2024-06-15 * "Dinner"
	guid: "317c8ae6e0084c33951d052b9f1b9f23"
	receipt_id: "RCP-001"
	tax_category: "meals"
	Expenses:Dining 85.00 CAD

# Second import (--strategy update): adds approved_by, preserves receipt_id and tax_category
2024-06-15 * "Dinner"
	guid: "317c8ae6e0084c33951d052b9f1b9f23"
	approved_by: "Alice"
	Expenses:Dining 85.00 CAD
```

After the second import the transaction holds all three keys: `receipt_id`,
`tax_category`, and `approved_by`.

#### Cross-version compatibility

KVP metadata works on all supported GnuCash versions for all object types:

| GnuCash version | OS | API used |
|---|---|---|
| 4.x+ | Debian 11/12/13, Ubuntu 22/24 | SWIG `KvpFrame.set_slot_path` |
| 3.8 | Ubuntu 20.04 | ctypes `qof_instance_set_kvp` + GLib `GValue` |

## Usage

The gnucash-plaintext CLI provides commands to work with GnuCash files:

### Export GnuCash to plaintext format

Export all transactions, accounts, and commodities to a plaintext file:

```bash
gnucash-plaintext export mybook.gnucash transactions.txt
```

Export with filters:

```bash
# Export date range
gnucash-plaintext export mybook.gnucash transactions.txt \
  --date-from 2024-01-01 --date-to 2024-12-31

# Export specific account
gnucash-plaintext export mybook.gnucash transactions.txt \
  --account "Assets:Bank"
```

### Export account structure only

Export all accounts and commodities without loading any transactions.
Useful when you need the chart of accounts for reference or bootstrapping
another tool, and don't want to wait for a full transaction scan:

```bash
gnucash-plaintext export-accounts mybook.gnucash accounts.txt
```

By default the open date on each account/commodity declaration is taken from
the GnuCash file's modification time. Supply `--as-of` to use a specific date
instead:

```bash
gnucash-plaintext export-accounts mybook.gnucash accounts.txt --as-of 2024-01-01
```

### Export and import prices

A book's [prices](#prices) are left out of `export` unless asked for, as business objects are: a book that fetches quotes every day holds thousands of them. Ask with `--include-prices`, and the prices go into the same file as everything else:

```bash
# The whole book, prices included, in one file
gnucash-plaintext export mybook.gnucash ledger.txt --include-prices

# With business objects too
gnucash-plaintext export mybook.gnucash ledger.txt --include-business-objects --include-prices
```

The price blocks come after the commodities and accounts they refer to, and before business objects and transactions.

`--start-date` and `--end-date` keep only the prices dated inside the range, as they keep only the transactions dated inside it. Both days are included: `--start-date 2026-01-01 --end-date 2026-01-31` keeps a price or a transaction dated 2026-01-01 and one dated 2026-01-31. Each date also works on its own. A price belongs to no account, so `--account` does not affect which prices are written.

#### Only the prices: `export-prices`

`export-prices` writes a book's price blocks and nothing else, apart from the commodity declarations those prices use, so the file imports on its own into a book that lacks those commodities:

```bash
# Every price in the book
gnucash-plaintext export-prices mybook.gnucash prices.txt

# The current price of each commodity in each currency
gnucash-plaintext export-prices mybook.gnucash prices.txt --latest 1

# The last five prices of each, as they stood at the end of 2025
gnucash-plaintext export-prices mybook.gnucash prices.txt --latest 5 --end-date 2025-12-31

# Every price of 2025
gnucash-plaintext export-prices mybook.gnucash prices.txt --start-date 2025-01-01 --end-date 2025-12-31
```

Each option works on its own, none requires another, and any of them can be combined:

| option | what it keeps |
|---|---|
| `--start-date YYYY-MM-DD` | prices dated on or after that day; a price dated that day is kept |
| `--end-date YYYY-MM-DD` | prices dated on or before that day; a price dated that day is kept |
| `--latest N` | the N most recent prices of each commodity in each currency, counting back from `--end-date`, or from today without it. With `--start-date`, a commodity priced fewer than N times since that day is exported with the prices it has. N is 1 or more |

- A day is the day GnuCash shows for the price on the machine running the command, so a price stored at 23:59:59 local on 2025-12-31 is kept by `--end-date 2025-12-31` although its UTC time is on 2026-01-01.
- Each commodity in each currency is counted separately, and so is each direction: a book holding both USD in CAD and CAD in USD exports one of each for `--latest 1`.

#### Importing prices

`import` applies every price block a file holds, with no flag and no other command, so a file from `export-prices` imports as it is:

```bash
gnucash-plaintext import mybook.gnucash prices.txt
```

The import summary counts them, and each refused block is listed with the reason:

```
  Prices:       2 created, 1 updated, 40 unchanged, 1 refused
```

An unchanged file imported again changes nothing and does not save the book. What makes a block `updated`, `unchanged` or refused is set out under [One price a day](#one-price-a-day).

### Rename an account

Rename an account, identified by its GUID. `--to` is the account's new full
name, so a single rename can change the leaf, the parent, or both at once:

```bash
# New leaf, same parent: Assets:Bank:Checking → Assets:Bank:Chequing
gnucash-plaintext rename-account mybook.gnucash \
    --guid 51359958977a4ca88ec927c2958b3d8b --to "Chequing"

# New parent, same leaf → Assets:Checking
gnucash-plaintext rename-account mybook.gnucash \
    --guid 51359958977a4ca88ec927c2958b3d8b --to "Assets:Checking"

# New parent and new leaf together → Assets:Cash:Petty
gnucash-plaintext rename-account mybook.gnucash \
    --guid 51359958977a4ca88ec927c2958b3d8b --to "Assets:Cash:Petty"
```

This is a targeted operation, not something the full export/edit/import cycle can
do — every transaction names its account by full path, so renaming an account in
the text would mean rewriting every transaction that references it. GnuCash keeps
splits attached to accounts by reference, so after renaming the account in place
all its transactions are on the renamed account; the next export prints the new path everywhere
automatically. The account is found by GUID (run `export-accounts` to see each
account's `guid:`), never by its old name. Any named parent must already exist.
Renaming an account under itself or a descendant, a name collision under the
target parent, or an unknown GUID/parent are all refused with an explicit message
and leave the book untouched.

### Migrations: batch operations with `migrate`

Surgical commands (`rename-account`, …) each open the book, do one change, and
save. Because a GnuCash save writes a backup whose filename has a *second*
timestamp, two saves in the same second collide — so back-to-back operations
must be ≥1s apart, and renaming 200 accounts takes 200+ seconds. `migrate`
applies many operations to one open book and saves **once**.

A migration is a versioned file of **operation** lines. Each line uses CLI
syntax — an operation command and its arguments, minus the book (the book is
`migrate`'s target) — but a migration line is *not* "any CLI command": only the
mutating operations (`rename-account`, `set-book-key`) are allowed. Read/meta
commands (`export`, `import`, `print-invoice`, and `migrate` itself) are refused,
so a migration only changes the target book and **migrations cannot nest**.

```
# migrations/0002_restructure.txt
rename-account --guid 51359958977a4ca88ec927c2958b3d8b --to "Assets:Current:Chequing"
rename-account --guid 0409000f1f9c4374aa1651b6c42ed919 --to "Assets:Current:Savings"
set-book-key --key schema_version --value 2
```

```bash
gnucash-plaintext migrate mybook.gnucash migrations/
# applied 1 migration(s) in 1 save; head: 0002_restructure

gnucash-plaintext migrate mybook.gnucash migrations/ --status   # applied vs pending
gnucash-plaintext migrate mybook.gnucash migrations/ --dry-run  # show, change nothing
```

Files apply in filename order (the zero-padded prefix is the version). Each is
applied **atomically**: if any operation fails, `migrate` aborts before saving —
nothing persists and nothing is recorded — and the message names the migration,
the failing line, and that command's own error.

**History is tracked in two places.** The book itself records which migrations
were applied (in `options/Plaintext/Migrations`, the source of truth that travels
with the file). A cheap, readable sidecar — `mybook.gnucash.migrate-state.json` —
mirrors it and is stamped with the book's size+mtime, so a re-run with nothing
pending answers `up to date … book not opened` **without opening the (expensive)
GnuCash file** — safe to run on every deploy. Applied migrations are immutable:
editing one after it ran is rejected (write a new migration instead). `--verify`
ignores the sidecar and checks the book directly.

A migration can also stamp your **own** version key with `set-book-key`
(e.g. `--key schema_version --value 2`), stored as book metadata that round-trips
via the `company` directive — separate from the tool's automatic
applied-migrations log.

### Read commands against one open book: `batch`

Each command opens the book, reads it and closes it, in a process of its own. `batch` opens the book once and runs a list of read commands against it, each writing its output to a file of its own. Nothing in a batch writes to the book, and the book is never saved; commands that change the book are `migrate`'s.

The batch file lists each command as it is typed without the book, and on the next line the path its output is written to. Blank lines and lines starting with `#` are skipped.

```
# the year-end balance sheets
balance-sheet --as-of 2025-12-31
out/balance-sheet-2025.txt
balance-sheet --as-of 2024-12-31
out/balance-sheet-2024.txt
income-statement --start 2025-01-01 --end 2025-12-31
out/income-statement-2025.txt
export
out/ledger.txt
verify-integrity
out/integrity.txt
```

```bash
gnucash-plaintext batch mybook.gnucash year-end.txt
# ok      balance-sheet --as-of 2025-12-31 -> out/balance-sheet-2025.txt
# ...
# 5 commands: 5 succeeded, 0 failed
```

- A batch runs every command that only reads the book: `export`, `export-accounts`, `export-prices`, `export-beancount`, `export-transaction`, `balance-sheet`, `income-statement`, `report`, `print-invoice`, `print-bill`, `fx-balances`, `account-balance`, `verify-integrity`, `validate`, `find-transactions`, `find-prepayments` and `find-orphan-payments`.
- Each file holds what the command writes when it runs alone. A command that writes a file of its own is handed the path the way it takes one: after the book for the `export` commands but `export-transaction`, and as `--output` for that one, the statements and the printed invoices and bills, so a statement, invoice or bill in HTML or PDF is written as it is alone, and a path ending in `/` gives `print-invoice` and `print-bill` a directory with a file for each. Every other command's printed output is written to the path, what it prints to stderr included, so `find-transactions` finding nothing writes "No matching transactions found." there. A file already there is replaced.
- Before the book is opened, the batch refuses every line it cannot run, and lists them all: a command it does not run, an option the command does not take, a command stating a book or an output file of its own, `account-balance --fx-rates` (which saves its rates to the book), two commands writing to one path, a path in a directory that does not exist (so `out/` above must be made first), and a directory as the path of any command but `print-invoice` and `print-bill`, which take one ending in `/`.
- Every command's result is written to its path, whether it succeeded or not, because nothing in a batch changes the book. `verify-integrity` on a book with something wrong writes its list and exits 1; a balance sheet in a currency the book does not hold writes the refusal it prints alone. A directory holds no one file to write a refusal to, so `print-invoice` or `print-bill` refused for a directory says why on its console line. A command that exits other than 0 counts as failed, and its console line says so with the code it exited with: `failed  verify-integrity, it exited 1 -> out/integrity.txt`. The commands after it still run. The batch exits 1 if any command failed, and 0 only if every command succeeded.
- A rates file (`--fx-rates`, `--prices`) prices only its own line. Its prices are added to the open book for that command, as they are when it runs alone, and the book is read from disk again for the commands after it.

What it saves is the opens and the reads: a book is opened once instead of once a command, and what one command reads from it, the splits and each object's custom metadata, the next command uses without reading it again. Measured on a book of 18,000 transactions with two balance sheets, two income statements, an export and `verify-integrity`, `batch` took 48% to 74% less time than six processes on every supported build. On 3.8 it took 11.29 s against 41.62 s, and opening the book takes about 5 s there. On 5.10 it took 5.41 s against 11.82 s, and opening the book takes 0.75 s. On 3.4 it took 12.25 s against 43.26 s. The timings for every build are in `docs/issues/Q-058-run-a-batch-of-read-commands-against-one-open-book.md`.

Balance sheets of several dates in one batch also share the work of measuring their gains. What each cost basis cost, what it has left today, and whether each sale was valued at its basis's cost do not depend on the date, so they are worked out once for the open book. On a book of 36,500 transactions, three itemized balance sheets took 8.5 s in one batch on GnuCash 5.10, where working all of it out for each date took 11.8 s.

### A large book: run GnuCash 5.17 or later

**A large book reads fastest on GnuCash 5.17 or later.** Two things in GnuCash make a large book slow, and 5.17 is the first release with neither:

- **Up to 5.6, opening and freeing a book searches each account's whole list of splits for every split** it puts in or takes out. The next section covers it, and the library gnucash-plaintext loads to answer that search on those releases.
- **Up to 5.16, every account costs a balance sheet the same time, whether it records a transaction or not.** GnuCash's report code answers what one account's splits were recorded at with a query, and a query tests every split in the book. A balance sheet asks it of every asset and liability account, so a chart of accounts with hundreds of accounts nobody has used yet doubled the time of a balance sheet. From 5.17 GnuCash reads each account's own splits instead.

gnucash-plaintext's own balance sheet, the text one, reads those splits itself below 5.17, so the accounts cost it nothing on any release. GnuCash's own Balance Sheet, which `--output-format html` and `pdf` print, is GnuCash's report, and gnucash-plaintext runs it as GnuCash wrote it. Below 5.17 the accounts still cost it the time.

Measured on 2026-12-14, on a book of 36,500 transactions with 709 accounts added that record no transaction, one balance sheet each, `--no-itemize`:

| GnuCash | text | `--output-format html` | `--output-format pdf` |
|---|---|---|---|
| 5.14 (Ubuntu 26.04) | 4.6 s | 9.1 s | 10.0 s |
| 5.16 (openSUSE Tumbleweed) | 5.5 s | 9.4 s | 9.8 s |
| 5.17 (Arch) | 4.9 s | 2.5 s | 3.0 s |

Without the 709 accounts, the HTML balance sheet took 2.5 s, 2.8 s and 2.4 s on the same three. The text balance sheet takes longer than GnuCash's own because it also works out the realized and unrealized gains from the book's cost bases, which GnuCash's own report does not state. The measurements are in `docs/issues/Q-061-a-balance-sheet-of-a-large-book-took-half-a-minute-on-gnucash-below-5-7.md`.

This is about reading a book. Importing into one takes longer on newer GnuCash, which [docs/performance.md](docs/performance.md) measures.

#### Opening a large book on GnuCash below 5.7

Up to GnuCash 5.6, GnuCash searches an account's whole list of splits each time it puts a split in the account, and again each time it takes one out. Opening a book therefore takes time in the square of its largest account's splits, and so does freeing it. A balance sheet of a book of 36,500 transactions, with a bank account holding a split of each, took 28.7 s on GnuCash 5.5: 17 s opening the book and 7 s freeing it. GnuCash 5.7 asks a hash table instead, and the same book opens in 1.7 s on 5.10.

gnucash-plaintext answers that search itself, with a small library written in C, `infrastructure/gnucash/fast_open.c`. It is built when the package is installed and loaded before GnuCash is. A split GnuCash is about to put in an account and that is in no account's list yet is answered at once. Every other search is answered by walking the list, as GLib does, so the answer is always the one GnuCash would get.

And a command that opens a book read-only, to read it or for an import's `--dry-run`, leaves it in memory when it ends, instead of freeing it, because the process is about to exit and the operating system takes the memory back at once. A command that may write to the book frees it as before, which releases the book's lock.

With both, that balance sheet took 5.9 to 9.3 s on GnuCash 3.4 to 5.5, against 22.5 to 27.9 s before. On 5.10 and later it takes what it did, about 5 s.

The library is optional, and every command does the same without it:

- **`GNUCASH_PLAINTEXT_FAST_OPEN=off`** when a command runs keeps the library from being loaded.
- `GNUCASH_PLAINTEXT_FAST_OPEN=off` while installing (`GNUCASH_PLAINTEXT_FAST_OPEN=off pip install .`) builds no library.
- With no C compiler, the package installs without the library: the build is reported and the install goes on.
- It is built on Linux only.

The setting is an environment variable rather than an option of a command because the library has to be loaded before GnuCash, and GnuCash is loaded before the command line is read. The measurements are in `docs/issues/Q-061-a-balance-sheet-of-a-large-book-took-half-a-minute-on-gnucash-below-5-7.md`.

### Export transactions by GUID

Export one or more transactions to plaintext (useful for AI-assisted editing or review):

```bash
# Single transaction
gnucash-plaintext export-transaction mybook.gnucash --guid 317c8ae6e0084c33951d052b9f1b9f23

# Multiple transactions in one pass
gnucash-plaintext export-transaction mybook.gnucash \
    --guid 317c8ae6e0084c33951d052b9f1b9f23 \
    --guid a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4
```

The output is self-contained — it includes the commodity and account declarations needed to re-import or process the transactions independently. When several GUIDs are passed, shared commodities and accounts are emitted only once. Output goes to stdout by default; use `-o` to write to a file:

```bash
gnucash-plaintext export-transaction mybook.gnucash \
    --guid 317c8ae6e0084c33951d052b9f1b9f23 \
    --guid a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4 \
    -o batch.txt
```

At least one `--guid` is required. Omitting it prints an error with usage guidance.

### Delete transactions by GUID

Delete one or more transactions permanently. Each transaction is exported to plaintext **before** deletion so you always have a backup copy. `--by-guid` is required (it's the only addressing scheme currently supported for transactions; the flag is explicit for consistency with `delete-customers --by-guid`, `delete-invoices --by-guid`, etc.):

```bash
# Delete one and print backup to stdout
gnucash-plaintext delete-transactions mybook.gnucash --by-guid \
    317c8ae6e0084c33951d052b9f1b9f23

# Delete one, save backup to a file
gnucash-plaintext delete-transactions mybook.gnucash --by-guid \
    317c8ae6e0084c33951d052b9f1b9f23 -o backup.txt

# Delete several in one call, single concatenated backup
gnucash-plaintext delete-transactions mybook.gnucash --by-guid \
    317c8ae6e0084c33951d052b9f1b9f23 \
    589d2f1c7a1b4e5a803b1ce9a72f0344 \
    -o batch_backup.txt
```

Per-GUID status is reported on stderr; the overall exit code is 1 if any GUID failed (e.g. not found), and successfully-deleted transactions in the same batch are still saved.

The backup plaintext is self-contained (commodity + account declarations + transaction) and looks like this:

```
2024-06-15 commodity CAD
	mnemonic: "CAD"
	fullname: "Canadian Dollar"
	namespace: "CURRENCY"
	fraction: 100
2024-06-15 account Assets:Checking
	commodity: "CAD"
	type: "BANK"
2024-06-15 account Expenses:Dining
	commodity: "CAD"
	type: "EXPENSE"
2024-06-15 * "Dinner out"
	guid: "317c8ae6e0084c33951d052b9f1b9f23"
	Assets:Checking  -45.00 CAD
	Expenses:Dining  45.00 CAD
```

**Undo:** re-import the backup plaintext to restore the transaction:

```bash
gnucash-plaintext import mybook.gnucash -f backup.txt
```

Only transactions are deleted. Accounts and commodities are not affected.

### Export GnuCash to GnuCash-Beancount format

Export to [GnuCash-Beancount](docs/gnucash-beancount-format.md) format:

```bash
gnucash-plaintext export-beancount mybook.gnucash output.beancount
```

With filters:

```bash
# Export date range
gnucash-plaintext export-beancount mybook.gnucash output.beancount \
  --date-from 2024-01-01 --date-to 2024-12-31

# Export specific account
gnucash-plaintext export-beancount mybook.gnucash output.beancount \
  --account "Assets:Bank"
```

**Note:** The exported file is in [GnuCash-Beancount format](docs/gnucash-beancount-format.md), a special beancount format with GnuCash metadata that enables bidirectional conversion with zero data loss for accounts, transactions, splits, commodities, and prices. Business objects (customers, vendors, invoices, bills) and custom KVP slots are dropped during export — see [Limitations](docs/gnucash-beancount-format.md#limitations).

### View GnuCash data in Fava web UI

[Fava](https://github.com/beancount/fava) is a modern web interface for beancount files. The `examples/fava-viewer.sh` script exports your GnuCash file and launches Fava in one step:

```bash
./examples/fava-viewer.sh ~/finances/mybook.gnucash
```

Then open http://localhost:5000 in your browser (or whichever port you specified with `--port`).

Options:

```bash
# Use a different port
./examples/fava-viewer.sh ~/finances/mybook.gnucash --port 5001

# Filter by date range
./examples/fava-viewer.sh ~/finances/mybook.gnucash \
  --date-from 2024-01-01 --date-to 2024-12-31

# Filter by account
./examples/fava-viewer.sh ~/finances/mybook.gnucash --account "Assets"

# Use a specific Docker image tag
./examples/fava-viewer.sh ~/finances/mybook.gnucash --tag debian12
```

The script uses Docker — no local GnuCash or Fava installation required. The exported `.beancount` file is written alongside your `.gnucash` file.

### Import from GnuCash-Beancount format

Import from [GnuCash-Beancount](docs/gnucash-beancount-format.md) format:

```bash
gnucash-plaintext import-beancount output.gnucash input.beancount
```

Validate without importing (dry run):

```bash
gnucash-plaintext import-beancount output.gnucash input.beancount --dry-run
```

**Note:** Only GnuCash-Beancount files (with required metadata) can be imported. Standard beancount files will be rejected. See the [format documentation](docs/gnucash-beancount-format.md) for details.

### Import plaintext transactions to GnuCash

Import transactions from a plaintext file:

```bash
gnucash-plaintext import mybook.gnucash transactions.txt
```

Preview without making changes (dry run):

```bash
gnucash-plaintext import mybook.gnucash transactions.txt --dry-run
```

**`--atomic` applies the file the way a database applies a transaction**: it all commits or none of it does. Use it for a correction, whose blocks are parts of one change — half a correction applied leaves a book in a state nobody chose, and the reader then has to work out which half landed. It is the wrong flag for a bank feed, where a statement of two hundred lines should not be thrown away over one account nobody has opened yet.

**Under it the book is checked once the whole file is applied**, as a database with every constraint deferred checks them when the transaction commits. A block is not refused over where it sits in the file. Transactions are applied before invoices and bills, so, read one block at a time:

- a fee drawing on an invoice's cost basis is refused, because the invoice's `payment:` block has not collected it yet;
- a deposit is refused another account while its split still settles an invoice, whose `payment: none` comes after it.

No order of the blocks suits every file: a file booking a statement line wants the transactions first, and the file that undoes it wants the payment blocks first. So under `--atomic`:

- **A refused transaction block is applied again once the rest of the file is in the book**, and again for as long as another pass applies something, through the same checks as the first time.
- **What depends on another block is asked of the book the file leaves.** A split drawing on a cost basis draws on what the file's version of its transaction states, so a deposit whose fee the file moves onto the invoice's cost basis may stop establishing its own. A split settling an invoice or a bill, moved to another account, is taken off that record, as `unapply-payment` takes it off, where the file states the record and none of its `payment:` blocks states that transaction. A record the file does not state, one it still pays with that transaction, and an owner's credit are not taken off, and the edit is refused as it is without the flag.
- **What no order can apply is applied in place, and checked at the end.** That is two edits each refused while the other still reads as it was: a cost basis another transaction draws on, and that transaction's draw, restated together.

A block wrong in itself is still refused wherever it is: an account the book has not got, a guid nothing can parse, a transaction that does not balance.

**This is how a booking is undone.** Export the book before booking a statement line, keep the file, and import it with `--strategy update --include-business-objects --atomic` to go back to it. The deposit returns to the suspense account, the invoice to unpaid, and every cost basis to what it held. gnucash-plaintext keeps no history and does not know the file is an earlier state; it applies the file and checks the book it leaves. Importing the export taken after the booking books it again. One thing stays: the memo a `payment:` block wrote onto the settlement's splits. The earlier export has no `memo:` line there, and a line a file leaves out says nothing about it (see [What a key says, and what leaving it out says](#what-a-key-says-and-what-leaving-it-out-says)).

**Nor is an edit the finished book could not check.** The deferral rests on those questions being asked afterwards, and one of them — is a disposal still valued at what its cost basis cost — can only be asked of a disposal stated in the book's own currency, a transaction between two foreign currencies stating its values in neither. So an edit to a transaction whose cost basis has such a disposal drawing on it is refused as it lands, and the refusal says which disposal makes it so.

**A block restating what a disposal takes, re-pointing it, or clearing its pick is read as a new transaction would be**, whether the flag is passed or not: what it drew is put back, and it draws what it now states, meeting every check a new disposal meets. A 10.00 USD fee restated as 400.00 out of an account holding 100.00 draws all 100.00 and owes the other 300.00; re-pointed at another cost basis, it puts back on the first what it drew and draws on the second; with its `cost_basis_split_guid:` line cleared, it spends dollars the book holds without stating a cost basis, and is refused as a new spend is. A block moving the date of a transaction whose cost basis another transaction draws on is refused as it lands: no question asked of the finished book reads what a cost basis held on each day in between, which is what a date moves. The finished book is read once, before a byte is saved — every cost against the ledger it comes from, every balance within what its cost basis brought in, no figure stored where nothing reads it, every disposal drawing on something that is a cost basis in the book the file leaves, holding the currency that disposal sells, valued at what that cost basis cost, and against a receivable that has been collected. A file that leaves any of those wrong **that it introduced** is rolled back with all of them listed, and the book is untouched. The same questions are asked of the book before the file is read, and a fault already there is not this file's to answer for: refusing over one would leave a damaged book unable to accept any import, including the one repairing it. Such a fault is still reported by `fx-balances --verify-costs` afterwards, which is where a reader is meant to see it. The per-currency totals are not among them: `--verify-costs` prints those as a warning and says in it that nothing is refused over them, and a book with a divided credit cannot level them at all — the arrived side counts what the remainder holds while the sale that drew on the pool is still the size it was.

A stated `cost_basis_balance:` is what it should be **when the file has landed** — net of the file's own disposals — so a repair that moves a disposal onto another cost basis states that cost basis's balance after the move.

Exit code 1 if the run reported any error, whether or not the rest imported: what did import is saved first, and the exit code is how the run says the rest did not. `--atomic` also exits 1 when it rolls back, including where every block applied and only the finished book was wrong. A file the parser could not read at all imports nothing and is refused outright. A book `--new` created for a run that saved *nothing* is removed again, so a retry is not blocked by a file you never made — but a run that saved some of the file keeps its book, because that book now holds work, and the fix is to import the corrected ledger into it rather than to start again. Exit code 0 means nothing was reported as an error — read `Skipped:` for objects that matched an existing GUID and were left as they were, which under the default strategy includes a transaction you edited and re-imported without `--strategy update`.

#### Capturing GUIDs of newly imported transactions

When importing new transactions, GnuCash assigns a GUID to each one. Use
`--output-new` to capture those transaction blocks (with their `guid:` fields)
immediately after import — without a separate export step:

```bash
# Write new transactions to a file
gnucash-plaintext import mybook.gnucash transactions.txt --output-new new.txt

# Print to stdout
gnucash-plaintext import mybook.gnucash transactions.txt --output-new -
```

The output contains only the transaction blocks (no commodity or account
preamble). Each block includes the `guid:` field assigned by GnuCash, which
you can use later with `--strategy update` to edit those transactions
in-place, or with `get-transaction` / `delete-transactions --by-guid` to
look them up directly.

If all transactions in the file are duplicates and none are imported, no
output is written (the option is silently ignored).

### Import and export business objects

Customers, vendors, tax tables, invoices, and bills can be round-tripped
through plaintext alongside your accounts and transactions.

```bash
# Import a file that contains business objects as well as transactions
gnucash-plaintext import --new mybook.gnucash ledger.txt --include-business-objects

# Export everything — accounts, business objects, then transactions
gnucash-plaintext export mybook.gnucash ledger.txt --include-business-objects

# A foreign-currency invoice or bill needs the rate its revenue is booked at
gnucash-plaintext import mybook.gnucash ledger.txt --include-business-objects --fx-rates rates.yaml
```

An export with business objects emits the book's whole chart of accounts, so it is always re-importable: an invoice reaches accounts no transaction split touches — its entries' income accounts, its `posted:` block's A/R account, a tax table's tax account — and an unposted one has no posting transaction to drag them in.

`--fx-rates` on `import` takes a rates file in either form — flat, or a rate per day. `balance-sheet`, `income-statement` and `report` take a file of the same shape and add its rates to the book's price database for the run instead (see [Rates and prices for one run](#rates-and-prices-for-one-run---fx-rates---prices-and---price-source)):

```yaml
HKD: 0.172                  # 1 HKD = 0.172 CAD, undated
USD/CAD:
  2026-01-05: 1.35          # 1 USD = 1.35 CAD from that day
  2026-02-20: 1.37
```

A dated lookup takes the most recent quote on or before the date asked for; a date earlier than every quote is an error rather than an extrapolation. Rates are held as exact fractions, never rounded to a float.

The importer prints a per-directive status line as each business object
is processed, plus an aggregate summary at the end:

```
Importing business objects...
customer "C001": created
customer "C002": unchanged
vendor "V001": updated
taxtable "GST": skipped
invoice "INV-2026-001": unchanged
bill "BILL-2026-001": created

...

Business Objects:
  Customers:   1 created, 0 updated, 1 unchanged, 0 skipped
  Vendors:     0 created, 1 updated, 0 unchanged, 0 skipped
  Tax tables:  0 created, 0 updated, 0 unchanged, 1 skipped
  Invoices:    0 created, 0 updated, 1 unchanged, 0 skipped
  Bills:       1 created, 0 updated, 0 unchanged, 0 skipped
```

The four-status model:

| Status | Meaning |
|---|---|
| `created` | Fresh record created — no record with this id existed. |
| `updated` | Existing record had at least one mutable field changed. For posted invoices/bills this includes the unpost-edit-repost cycle (matches GnuCash's own UI behaviour). |
| `unchanged` | Existing record matches the directive byte-for-byte — no work performed. The happy path for an idempotent re-run. |
| `skipped` | Existing record is immutable for this directive; the importer refused to mutate it. Currently only **tax tables** report `skipped` — they're referenced by pointer from past posted invoices, so changing their entries would silently rewrite past accounting. |

See "Re-import semantics" below for the full state matrix.

Business objects use no date prefix — they are master data, not ledger
events. Dates that belong to a record (e.g. `date_opened` on an invoice) are
declared as fields inside the block:

```
customer "CUST-001"
  name: "Acme Corp"
  currency: CAD

customer "CUST-002"
  name: "Retired Client"
  currency: CAD
  active: false

vendor "VEND-001"
  name: "Office Supplies Co."
  currency: CAD

taxtable "GST"
  entry:
    account: "Liabilities:Tax:GST Collected"
    rate: 5.0%
    type: PERCENT

invoice "INV-2026-001"
  customer_id: "CUST-001"
  currency: CAD
  date_opened: 2026-01-15
  entry:
    date: 2026-01-15
    description: "Consulting services"
    account: "Income:Consulting"
    quantity: 10
    price: 150
    taxable: true
    tax_table: "GST"
  posted: none
  payment: none

invoice "INV-2026-002"
  customer_id: "CUST-001"
  currency: CAD
  date_opened: 2026-01-15
  entry:
    date: 2026-01-15
    description: "Consulting services"
    account: "Income:Consulting"
    quantity: 10
    price: 150
    taxable: true
    tax_table: "GST"
  posted:
    date: 2026-01-15
    due: 2026-02-14
    ar_account: "Assets:Accounts Receivable"
    memo: "Invoice INV-2026-002"
    accumulate: true
  payment: none

invoice "INV-2026-003"
  customer_id: "CUST-001"
  currency: CAD
  date_opened: 2026-01-15
  entry:
    date: 2026-01-15
    description: "Consulting services"
    account: "Income:Consulting"
    quantity: 10
    price: 150
    taxable: true
    tax_table: "GST"
  posted:
    date: 2026-01-15
    due: 2026-02-14
    ar_account: "Assets:Accounts Receivable"
    memo: "Invoice INV-2026-003"
    accumulate: true
  payment:
    date: 2026-01-30
    amount: 1575
    bank_account: "Assets:Bank"
    memo: "Payment received"

bill "BILL-2026-001"
  vendor_id: "VEND-001"
  currency: CAD
  date_opened: 2026-01-20
  entry:
    date: 2026-01-20
    description: "Office supplies"
    account: "Expenses:Office"
    quantity: 1
    price: 200
    taxable: false
  posted:
    date: 2026-01-20
    due: 2026-02-19
    ap_account: "Liabilities:Accounts Payable"
    memo: "Bill BILL-2026-001"
    accumulate: true
  payment:
    date: 2026-02-05
    amount: 200
    bank_account: "Assets:Bank"
    memo: "Payment for BILL-2026-001"
```

Inside an `invoice` or a `bill` the blocks come in one order: its `entry:` blocks, then `posted:`, then its `payment:` blocks. That is the order of the examples above and of every file `export` and `print-invoice` write. An invoice or bill whose blocks are written in any other order is refused, with the order they must take. The order matters: the import posts the record at `posted:` and pays it at each `payment:`, so a `posted:` written before an `entry:` would post the invoice before that line existed. Measured on GnuCash 5.10, a 100.00 invoice written that way put 0.00 on the receivable and reported no error. The `entry:` blocks among themselves are the record's lines, in the order written; how a re-import pairs them with the lines a book already holds is described under [A line's own `guid:`](#a-lines-own-guid).

A line's `quantity:` and `price:` are ratios, not money, and are held exactly as written: `price: 33.3333333` stays that figure, and a price no decimal states is written as the fraction it is, such as `price: 100/3`, which is also what `export` writes back for it. Three of that line total 100.00; written as `33.33` they would total 99.99. A figure GnuCash cannot hold exactly is refused rather than rounded to one it can: GnuCash keeps each as a whole number over a whole number, each at most 9223372036854775807, so `price: 0.1234567890123456789` is refused. An amount is another thing. A payment's `amount:` and a split's `amount:` and `value:` are money, held at the smallest unit of their currency, and a stated amount finer than that unit is refused. A split that states both its `amount:` and its `value:` has the price its value divided by its amount comes to: the export writes `share_price:` beside them as that price, and a file whose `share_price:` differs is imported with the two amounts deciding and a warning saying so (see [Money, to the smallest unit its currency has](docs/multi-currency.md#money-to-the-smallest-unit-its-currency-has)).

A bill entry's `taxable:` round-trips as written, `false` included. It once
did not, and the cause was this project's: a vendor bill was handled with the
customer-invoice class, so the entry held an invoice pointer and GnuCash
writes the bill-side flags only for an entry that has a bill. Handled as a
`Bill`, both flags survive a save — `tests/fixtures/business_objects_only.txt`
is an export stating `taxable: false` on every bill entry in it.

#### Your own company info: the `company` directive

A single book-level `company` directive round-trips the seller identity
`print-invoice` / `print-bill` head each invoice and bill with. These are GnuCash's own
**File → Properties → Business** options — they were rendered before but never
exported or imported, so a roundtrip into a fresh book used to lose them. The
directive has no id, no date and no `guid:`; it is master data for the whole
book. There is nothing for a guid to pick out: the block writes the book's own
Business options, a book holds one set of them, and the book is the one named
on the command line. A second `company` block in a file writes the same slots
again rather than describing a second company.

```
company
  name: "Maple Leaf Widgets Inc."
  contact: "Jane Doe"
  id: "123456789RT0001"
  gst: "123456789RT0001"
  pst: "BC PST-1234-5678; SK 9012-3456"
  addr[0]: "42 Example Street"
  addr[1]: "Unit 5"
  addr[2]: "Springfield ON"
  addr[3]: "A1A 1A1"
  addr[4]: "CANADA"
  phone: "+1-555-0100"
  fax: "+1-555-0199"
  email: "billing@example.com"
  url: "https://example.com"
  date_format: "%d %B %Y"
  base_currency: "CAD"
```

`name`, `contact`, `id`, `phone`, `fax`, `email`, `url`, and the address lines
map directly to GnuCash's native Business fields.

`base_currency` is the book's base currency. Cost bases, and realized and unrealized gains, are measured in it (see [Foreign currency](#foreign-currency)), and `balance-sheet`, `income-statement` and `report` put their reports in it. GnuCash keeps no currency for a book, so the block keeps this one in the book as a custom key. Every import applies the `company` block, with or without `--include-business-objects`, so a book imported from a file stating `base_currency:` stores it, and every later command on the book is measured in it. The import reads the file's `base_currency:` before it applies any part of the file, so a new book is measured in it from its first transaction. A book without it has its cost bases measured in CAD, and its reports put in the currency its top-level accounts hold (see [The currency a report is in](#the-currency-a-report-is-in)).

`cost_bases: "off"` keeps the book's foreign currency as GnuCash does, with no cost bases (see [A book that keeps no cost bases](#a-book-that-keeps-no-cost-bases)).

The address is stored in GnuCash's single multi-line `Company Address` slot, so
unlike a customer's it has **no limit of four**: File → Properties → Business is
one free-text box, and `addr[0]` upwards writes as many lines as you put in it.
The keys work as [An address](#an-address) describes — the number is the line's
position, a line you do not name is left alone, and `addr[4]: ""` empties one.

`date_format` **decides how the invoice's own dates are printed on an invoice or bill** — the posted date and the due date, the two at the top of the invoice. It is an `strftime` format: `%d %B %Y` prints `09 March 2026`, `%Y-%m-%d` prints `2026-03-09`, `%m/%d/%y` prints `03/09/26`. It is native too, and GnuCash calls it the **Fancy Date Format** — File → Properties → Business in the GUI, stored under that option's `custom` sub-key. GnuCash's own invoice reports read it when they draw (`gnc:options-fancy-date` in `options.scm` reads exactly that sub-key), so setting it here changes the invoices and bills `print-invoice` and `print-bill` produce. What GnuCash's *dialog* does with an option this tool wrote is not something the test suite can reach — the containers have no GUI — so it is not claimed here: if you set the format in GnuCash and want it to survive, put it in the ledger too.

**It applies to the printed invoice, not to the ledger.** `--format html` and `--format pdf` are the invoice a reader receives, and that is what `date_format` decides. `--format plaintext` writes dates as `YYYY-MM-DD` whatever the book says, because that output is this format — it has to be re-importable, and a date this tool cannot parse back is not a ledger. So a book set to `%d.%m.%Y` prints `09.03.2026` on the invoice and `2026-03-09` in the plaintext of the same invoice, on purpose.

**One invoice, one format.** An invoice has dates in two places — its own posted and due dates at the top, and then each entry's date, each payment's date, and "printed on". GnuCash writes the first pair from the book's format and the rest from a process-wide date setting, which its GUI fills in at startup from its preference. This tool fills it in from your `date_format`, so both halves agree and a printed invoice reads one way throughout.

**Four formats can be matched exactly**, because GnuCash's date setting takes a style rather than a format string:

| `date_format` | posted date | entry row | "printed on" |
|---|---|---|---|
| `%Y-%m-%d` | `2026-03-09` | `2026-03-09` | `2026-08-15` |
| `%m/%d/%Y` | `03/09/2026` | `03/09/2026` | `08/15/2026` |
| `%d/%m/%Y` | `09/03/2026` | `09/03/2026` | `15/08/2026` |
| `%d.%m.%Y` | `09.03.2026` | `09.03.2026` | `15.08.2026` |

**Any other format is still yours to set, and the run tells you what it cost.** `date_format: "%d %B %Y"` prints `09 March 2026` on the invoice's own dates — there is no style for it, so the entry rows keep following the locale of the machine printing, and you get an invoice with two formats on it. That is a legitimate thing to want and it is not silent:

```
⚠ the book's date_format is '%d %B %Y', which GnuCash has no date style for — the posted
  date and the due date will read that way and every other date the report prints will follow
  this machine's locale. For one format throughout, use one of: %Y-%m-%d, %d.%m.%Y, %d/%m/%Y, %m/%d/%Y
```

If you want a format outside those four on *every* date, write the report — a report of your own formats each date itself, so nothing is left to the machine. See "Changing a printed invoice means changing the report that draws it" below.

Note that GnuCash's **Edit → Preferences → Date/Time** does not affect this command: that preference is read by the GnuCash GUI at startup, and `print-invoice` is not the GUI. Measured on 5.10 — setting it changed nothing on the printed invoice. The book is what decides here.

Everything in this section was measured on GnuCash 5.10, 4.13 and 3.8. **[docs/dates-on-printed-invoices-and-statements.md](docs/dates-on-printed-invoices-and-statements.md)** is the worked guide: a complete ledger you can run, the invoice it prints, the export it round-trips through, what to do for a format outside the four, and the tests that prove each of it.

`gst` and `pst` are **registration numbers GnuCash has no field for** — there is
only one generic `Company ID`. This tool stores them as extra Business slots
alongside it, so you no longer have to cram a tax number into the company name
or address. `gst` is a single number; `pst` may hold **several** numbers (e.g.
for multiple provinces) in one value separated by `;` — each is rendered on its
own row in the invoice/bill. All of these are additive: `id` is preserved
unchanged.

Only non-empty fields are emitted on export. On import the directive is the
source of truth for the fields it names; it reports `created` / `updated` /
`unchanged` like other business objects.

Beyond the fields above, the `company` directive accepts **any key** — like
`customer`, `vendor`, and account `open` directives do. Keys it doesn't
recognise are kept as book-level data that round-trips but is **never rendered**
on an invoice or bill (it is private to you, not the recipient):

```
company
  name: "Acme Inc."
  id: "123456789RT0001"
  fiscal_year_end: "12-31"
  province: "British Columbia"
  entity_type: "T2 Corporation"
  ledger_locale: "en_CA"
```

This is the place for book-level facts GnuCash itself has no field for — a
fiscal year end, entity type, locale. (GnuCash's accounting-period dates, for
instance, are an application preference, not stored in the file, so there is no
native slot to map them to.) These custom keys are stored together in the book
and re-emitted on export; they never reach the rendered seller block.

Importing a `company` directive is a **partial update** — for the custom keys as
well as the known fields. Keys you list are set, keys you omit are **kept**, and
a key stated `$None$` is **removed**. `#None` sets the key to the null value:

```
company
  province: "Ontario"      # set/update province
  entity_type: $None$      # remove the entity_type key
  # any custom key not listed here is left untouched
```

So a small edit never wipes the rest of your book metadata. (`set-book-key`,
used in migrations, upserts the same way through the same code.)

**Invoice and bill status fields**

The `posted:` and `payment:` fields are always present in exported output.
`none` is an explicit sentinel meaning "not applicable":

| `posted:` value | `payment:` value | Meaning |
|---|---|---|
| `none` | `none` | Invoice/bill created but not yet posted to AR/AP |
| data block | `none` | Posted, no payments received/made yet |
| data block | data block(s) | Posted with one or more payments applied |

On **import**, `posted: none` and `payment: none` are no-ops — they produce the same result as omitting the field entirely. The following combinations are rejected with a clear error (for both invoices and bills):

- `posted: none` together with a `posted:` block (contradictory)
- More than one `posted:` block (can only be posted once)
- `payment: none` together with a `payment:` block (contradictory)
- A `payment:` block when `posted: none` (cannot pay an unposted invoice or bill)

#### Posted-tx linkage: `posted_txn_guid:`

Every exported `posted:` block states a `posted_txn_guid:` line — the GUID of the AR/AP posting transaction that GnuCash created. Two reasons it's there:

* **External cross-reference.** Scripts, bank-reconciliation tools, and audit pipelines that already track transactions by GUID get a stable handle from the invoice/bill block to "the transaction that recorded this posting". Edit the resulting tx directly in GnuCash and the same GUID survives.
* **Roundtrip integrity.** The exporter also emits the posting transaction as a normal `* "INV-NNN"` standalone block with the same GUID + `txn_type: I` + owner backref. On re-import, the standalone-tx pass creates that tx first; the invoice's `posted:` handler then finds it by `posted_txn_guid:` and *attaches* it (`gncInvoiceAttachToTxn` + lot creation) instead of calling `PostToAccount`. Without `posted_txn_guid:` the importer would call `PostToAccount`, which always mints a fresh tx — leaving the standalone-imported original orphan (AR/AP split with no lot) and doubling the AR/AP and income/expense balances on every roundtrip.

`posted_txn_guid:` is optional on hand-authored plaintext. When absent, the importer falls back to `PostToAccount` (the original code path) — fine for plaintext that doesn't also include a matching standalone `*` block for the posting tx.

#### Employees, their salary as expense vouchers, and remittances (Q-060)

An `employee` is an owner like a vendor. Each month's salary is accrued as the employee's `expense_voucher`, GnuCash's own record for it (Employee → New Expense Voucher), which is a bill owned by an employee: it posts to a payable, and its `payment:` blocks work as a bill's do.

```
employee "B01"
	name: "Employee B01"
	currency: HKD

expense_voucher "EXP-2027-01-B01"
	employee_id: "B01"
	currency: HKD
	date_opened: 2027-01-31
	entry:
		date: 2027-01-31
		description: "January salary, net pay"
		account: "Expenses:Salaries"
		quantity: 1
		price: 19000.00
		taxable: false
	remittance:
		description: "MPF, employee's contribution"
		amount: 1000.00
		expense_account: "Expenses:Salaries"
		liability_account: "Liabilities:MPF Payable"
		txn_guid: "<January's MPF transaction>"
	remittance:
		description: "MPF, employer's contribution"
		amount: 1000.00
		expense_account: "Expenses:MPF Employer Contribution"
		liability_account: "Liabilities:MPF Payable"
		txn_guid: "<January's MPF transaction>"
	posted:
		date: 2027-01-31
		due: 2027-01-31
		ap_account: "Liabilities:Salaries Payable"
		memo: "January salary: B01"
		accumulate: true
	payment:
		date: 2027-01-31
		amount: 19000.00
		bank_account: "Assets:Bank"
		txn_guid: "<B01's January net pay transaction>"
```

The `entry:` line is the net pay, which the company owes the employee. Each `remittance:` block is an amount the salary owes the CRA or the MPF trustee: a cost on `expense_account:`, owed on `liability_account:` until it is paid. An amount withheld from the employee's pay is part of the gross salary, so its expense account is the salary's; an amount the employer contributes is an expense of its own. Posting this salary accrual on 2027-01-31 puts Expenses:Salaries +20,000.00, Expenses:MPF Employer Contribution +1,000.00, MPF Payable −2,000.00, and Salaries Payable −19,000.00 owed to B01. A salary accrual's blocks come in this order: `entry:`, `remittance:`, `posted:`, `payment:`.

**Paying it.** Each employee's net pay is paid by a bank transaction of its own, which the `payment:` block states by `txn_guid:`, as a bill's does. The remittances of every employee are paid by one transaction to the CRA or the MPF trustee. Import it from the bank first, with its other split on a holding account such as `Assets:Suspense`, and state its guid in each `remittance:` block's `txn_guid:`. The import adds up every remittance the book holds stating that transaction, and they must come to its holding split; that split is then replaced by one split per liability account, of the total owed on it. The bank split is not touched. Ten employees' MPF at 2,000.00 HKD each, paid in one 20,000.00 HKD transaction, leaves that transaction as `Assets:Bank −20,000.00` and `Liabilities:MPF Payable +20,000.00`. Remittances that do not add up to the holding split, or a transaction already holding other amounts, are refused and nothing is changed. The import reports each one:

```
remittance transaction "a2000000000000000000000000000001": linked
...
  Remittance transactions: 1 linked, 0 unchanged
```

A bank that charges a fee for the transfer puts the fee in the same transaction: `Bank charges +1.00` beside the 20,000.00, and the bank −20,001.00 or two bank splits. The import cannot tell which of the two splits the remittances replace, so it refuses until each `remittance:` block has `txn_split_guid:`, the guid of the holding split, as a `payment:` block has for the split that pays the net pay. The fee split and the bank splits are not touched.

**A transfer holding the employees' contributions on one split and the employer's on another.** A book kept on the cash basis records a contribution the employer matches this way: an MPF contribution, a US 401(k) deferral and its match, a Canadian Group RRSP contribution and its DPSP match. The bank brings the transfer in as Bank −3,900.00, Staff salaries +1,950.00 for what was deducted from the salaries, and MPF contribution +1,950.00 for the employer's part. Each `remittance:` block gives in `txn_split_guid:` the split its remittance was paid from: the employee's contribution gives the Staff salaries split, the employer's the MPF contribution split. The remittances giving one split must add up to it, and that split becomes one split per liability account they are owed on: here MPF Payable +1,950.00 twice, the same two splits. The two sides may be linked in one import or in two. A split already on its remittances' liability account, from an earlier import or booked there by the bank feed, is left alone. Where some blocks give a split and others give none, and more than one split is given, the import is refused: which split a block giving none was paid from is not stated. ([Q-062](docs/issues/Q-062-a-remittance-transfer-holding-the-employees-and-the-employers-contributions-on-two-splits-could-not-be-linked.md))

**A payroll provider paid one amount for both** is one virtual employee standing for all the employees, whose salary accrual is the month's whole payroll and whose `payment:` block states the provider's transaction.

GnuCash's own expense voucher window takes the same two lines: its account column offers a liability account, and it keeps a negative price, on all eleven builds. A remittance entered there has no `remittance_partner` key on its lines, so the export writes it as two `entry:` lines, with the same amounts.

`employee` also takes GnuCash's other employee fields: `username:`, `rate:`, `workday:` and `credit_card_account:`, besides an address and custom keys. GnuCash has no remittance: each `remittance:` block is stored as two lines of the salary accrual, and the export writes them back as the block, with `txn_split_guid:` where the block had one, and with `expense_line_guid:` and `liability_line_guid:` so a re-import edits the lines it made.

A posted salary accrual a file changes is refused like a posted bill: `unpost-bills <book> <expense voucher id>` unposts it, and importing the file again puts it back on its posting and its payments.

**Paid too much.** E001 is owed 5,000.00 CAD of net pay for November and is paid 6,000.00 CAD on December 15 in error. The `payment:` block states the 5,000.00 that settles November's salary and the 1,000.00 paid past it, as a bill's overpayment does:

```
	payment:
		date: <December 15>
		amount: 5000.00
		bank_account: "Assets:Bank"
		txn_guid: "<the 6,000.00 CAD bank transaction>"
		prepayment: 1000.00
```

The 1,000.00 is E001's credit, in a lot of E001's on Salaries Payable, and `find-prepayments --employee E001` lists it. It is not salary: Expenses:Salaries holds only the accrued salaries, so a December overpayment does not raise the salary the year's T4 or IRD return reports. Either E001 returns it, with a transaction whose Salaries Payable split states `lot_owner: employee:E001`:

```
<January 10> * "E001 returns the 1,000.00 CAD paid in error"
	Assets:Bank 1000.00 CAD
	Liabilities:Salaries Payable -1000.00 CAD
		lot_owner: employee:E001
```

or it is deducted from December's net pay: December's salary accrual is still 5,000.00, and with `auto_apply_credit: true` in its header a `payment:` block of 4,000.00 from the bank and the 1,000.00 credit settle it. The export writes the credit as `lot_owner: employee:E001:<guid>` on its split and an `open_prepayment:` block with `employee:` on Salaries Payable, and a fresh book read from the export holds the same credit.

**The bill commands take an expense voucher.** `print-bill <book> <expense voucher id>`, or `--employee E001` for one employee's expense vouchers, prints it as GnuCash's Printable Invoice draws it, or with `--format plaintext` as the `employee` and `expense_voucher` blocks, each remittance as its `remittance:` block. GnuCash's report draws a remittance as its two lines, −3,000.00 and +3,000.00, and the expense voucher's total as the net pay. `delete-bills`, `unapply-payment --bill` and `unlink --bill` take an expense voucher's id: an id no vendor's bill has is looked for among the expense vouchers, as `unpost-bills` looks for one. `find-prepayments` and `find-orphan-payments` take `--employee`, and list an employee's credit and an unposted expense voucher's payment under the employee.

#### A payment's `memo:` belongs to its transaction

The `date:`, `amount:`, `bank_account:` and `memo:` of a `payment:` block are the payment **transaction's**, not the invoice's — GnuCash writes them onto the splits `ApplyPayment` makes, and nothing about the invoice or the bill holds them. So correcting one word of a memo and re-importing changes that transaction, and the run reports it under `Updated:` with the transactions while the invoice itself reads `unchanged`. The invoice has not moved: its posting transaction keeps its guid, its lines keep theirs, and the payment goes on settling the lot it was already in.

The memo is the **settling split's** — the receivable or payable split in this invoice's lot, the one `txn_split_guid:` states — and that is the split every writer reads it back from, so a correction lands where the next export looks for it. One block describes one settlement, so it states the memo of the one split that settlement is: a payment settling two invoices has a split for each, and each block states one of them; the bank split they share is neither block's. A block stating no split, which a file is free to write, states that same settling split's memo; only where the invoice has none in that transaction is it the split its `bank_account:` names.

**The bank split follows**, and only where it still holds what the settling split held: that is how `ApplyPayment` leaves the two sides of a payment, and keeping them together is the difference between correcting a memo and breaking one in half. It does not follow on a payment settling several records, whose bank split is shared and whose wording came from a bank feed. Everything else on the transaction — the other invoice's portion, a wire fee, the residue of an overpayment — is nobody's block to rewrite, whatever memo it happens to have.

**A payment is written out twice** — as its invoice's `payment:` block and as the transaction that block names — and where the two disagree about a split's memo, **the block wins**. It is the invoice's own statement about its own settlement, and it is the line a reader corrects. Two of them cannot state one split's memo between them: each names its own settlement with `txn_split_guid:`, and a block naming only the transaction on a payment that settles several is refused for that reason before any memo is read.

A ledger written by an earlier release is the one file whose halves disagree by construction — its block states the bank split's wording beside the receivable split's guid, which is what that release exported. Such a block is recognised by its memo being the one the file states on the bank split, and it changes nothing. The same recognition makes one deliberate edit a no-op: setting a settling split's memo to the words the bank split already holds is read as a block of that older shape, so say it on the transaction's own split instead. Written there, the first block would put its wording on it and the last would put its own over the top, and which survived would be decided by the order the invoices and bills appear in. Two `payment:` blocks stating the **same** split are refused before anything is compared, whatever their memos say: one split is one settlement, stated once.

Nothing wrote it before. A block naming `txn_guid:` matches its payment on that guid alone, so a corrected memo left the invoice matching, the run said `unchanged` and `Updated: 0`, and the correction was dropped without a word.

An invoice or bill with **multiple partial payments** can have multiple `payment:` blocks — one per payment transaction:

```
invoice "INV-2026-004"
  ...
  posted:
    date: 2026-02-01
    due: 2026-03-03
    ar_account: "Assets:Accounts Receivable"
    memo: "Invoice INV-2026-004"
    accumulate: true
  payment:
    date: 2026-02-10
    amount: 500
    bank_account: "Assets:Bank"
    memo: "First instalment"
  payment:
    date: 2026-02-20
    amount: 500
    bank_account: "Assets:Bank"
    memo: "Second instalment"
```

A **vendor bill** takes multiple `payment:` blocks the same way, on Accounts Payable with the signs flipped. A $100 bill paid in two instalments of $40 and $35 leaves one open AP lot for the $25 still owed:

```
bill "BILL-PARTIAL-100"
  ...
  posted:
    date: 2026-02-01
    due: 2026-03-03
    ap_account: "Liabilities:Accounts Payable"
    memo: "Bill BILL-PARTIAL-100"
    accumulate: true
  payment:
    date: 2026-02-10
    amount: 40
    bank_account: "Assets:Bank"
    memo: "First instalment"
  payment:
    date: 2026-02-20
    amount: 35
    bank_account: "Assets:Bank"
    memo: "Second instalment"
```

That bill's AP lot holds the posting (−$100) plus both payments (+$40, +$35) and stays open at a **−$25** balance — a still-owed liability. It is the sign-inverse of a partly-paid *invoice*, whose AR lot stays open at a **positive** balance (the receivable you're still owed). Each `amount:` in a bill's `payment:` block is written positive in plaintext; the importer records it as money leaving the bank (a debit to AP, a credit to Bank), the opposite direction to an invoice payment.

To find which bills are still outstanding, render a whole vendor at once with `print-bill <book> --vendor V001 --format plaintext -o -` and compare each bill's `bill_total:` to the sum of its `payment:` `amount:` lines — a shortfall is unpaid (its posted AP lot stays open at a negative balance). Overpayment credit is separate: it lives in its own AP lot attached to no bill, so surface it with `find-prepayments --vendor V001` (below), which totals a vendor's credit even when it accumulated across several bills. See **[docs/bill-payment-reconciliation.md § Detecting a vendor's bill payment state](docs/bill-payment-reconciliation.md#detecting-a-vendors-bill-payment-state-paid--partial--overpaid)** for the worked paid / partial / overpaid example.

**Adding a payment via re-import is incremental.** If a posted invoice is already in the book with one `payment:` block, editing the plaintext to append a second `payment:` block and re-importing applies *only* the new payment on the still-posted invoice. Two sub-paths, both incremental:

* The new payment block has no `txn_guid:` — the importer calls `ApplyPayment` to create a fresh bank-side transaction. Where the bank statement is imported too, link its line instead, as the next bullet does (see [Pay by linking the bank's own transaction, and import with `--atomic`](#pay-by-linking-the-banks-own-transaction-and-import-with---atomic)).
* The new payment block has `txn_guid: "..."` pointing at a pre-existing bank transaction (e.g. one already loaded from a QFX import) — the importer links that transaction's counter-split into the invoice's posted lot (the Q-004 mechanism), no new bank transaction created. Original tx GUID, notes, and KVP preserved. An exported payment block always names the money it refers to, so the same link is reproducible on a fresh re-import — with `txn_guid:` and `txn_split_guid:` for a payment of one settling split, and with `Transaction` / `PaymentSplit` for one made of several (see [One payment made of several splits](#one-payment-made-of-several-splits)); see [Reconciling invoice and bill payments with a bank feed](#reconciling-invoice-and-bill-payments-with-a-bank-feed) below for the multi-invoice variant.

Either way the posting transaction, every entry, and the original bank-side payment transactions already on the invoice's lot are left untouched (same GUIDs throughout) — no orphan is created and the bank balance reflects exactly the payments the user recorded. A payment field edited or removed takes the GnuCash-UI-equivalent unpost-rebuild-repost path, and any payment-side bank transactions that rebuild leaves orphaned are listed with the same warning block `unpost-invoices` / `unpost-bills` emit (see the unpost section below). The list is printed once the import is saved, for what the saved book still holds: a run that is refused, rolled back or dry saves nothing and lists nothing. A block whose date and amount still match its payment is that payment: the rebuild puts it back in the lot with the block's `memo:` and `num:`, and prints a note that it did. A block with a changed date or amount describes another movement, and the payment it had stays behind as the orphan the warning listed. A **changed line, or a changed `posted:` block, on a posted invoice or bill** is refused outright — see below.

#### Changing a posted invoice or bill is refused; recording a payment against it is not

A posted invoice or bill is one the book has already booked: its posting transaction is in the ledger, its A/R or A/P lot holds that posting, and whatever has settled it since sits in the same lot. Rebuilding the invoice from a file would unpost it, destroy and rebuild its lines, post it again under a **new** transaction, and leave those payments settling a transaction that no longer exists.

Which edits an invoice takes depends on whether it is posted, and the two states take opposite ones:

| the invoice or bill is | it takes |
|---|---|
| **posted** | a `payment:` block, and nothing else |
| **unposted** | its lines, its dates, its fields — and no payment at all |

So everything about a posted invoice or bill except its payments is refused: its lines (a description, a quantity, a price, a tax table, a line added or removed), its `posted:` block (the date, the due date, the memo, the A/R or A/P account), its `date_opened:`, its `credit_note:` flag, its `notes:`, its billing id and its custom keys. Each of those means unposting and posting again, and a line of prose that has nothing to do with the posting is no reason to destroy the transaction the book was booked through. The one question is asked with the same predicate that decides whether the invoice is `unchanged` at all, so the two cannot drift apart and let a field through. The message names the way through:

```
invoice "INV-2026-001": this invoice is posted, and this file changes it —
its lines, or what its `posted:` block says. […] Unpost it first —
`unpost-invoices <book> INV-2026-001` — and import this file after, which
puts it back on the posting it already had.
```

Two steps, and each one says what it is doing. **The two-step route also keeps more than the one-step rebuild did**: an export is the whole book, so the posting transaction is in its transaction section under the same guid and is restored before the invoices and bills are read — the invoice goes back on the posting it was booked through, rather than a new one nothing else in the world points at.

What still goes through untouched is a `payment:` block — recording money against an invoice the book has booked is what a posted invoice or bill is *for* — including `auto_apply_credit: true`, which asks for the owner's credit to settle it.

**A file that says `posted: none` may change the lines in the same step.** The refusal is about doing it *quietly*: such a file has asked for the unpost out loud, which is exactly what the message would send you away to do. The invoice is unposted, its lines rebuilt, and any payments the unpost orphans are warned about as they are for `unpost-invoices` itself.

#### Overpayment / pre-payment credit: `prepayment:`

When the customer pays more than the invoice total, GnuCash splits the single payment into two AR-side splits and routes them to two separate lots on the AR account, [exactly as the GnuCash manual describes](https://www.gnucash.org/docs/v5/C/gnucash-manual/busnss-ar-payment.html): the invoice lot (closes at $0) and a new pre-payment lot that stays open as a credit available against the next invoice.

For a $100 invoice paid $150 the plaintext is:

```
invoice "INV-2026-005"
  ...
  posted:
    date: 2026-03-01
    ar_account: "Assets:Accounts Receivable"
    memo: "Invoice INV-2026-005"
    accumulate: true
  payment:
    date: 2026-03-10
    amount: 150
    bank_account: "Assets:Bank"
    memo: "Overpaid by 50"
    prepayment: 50
```

What that creates in the book (one payment transaction, three splits across two accounts and two AR lots):

```
Transaction 2026-03-10 — "Acme Customer" (payment)
  Assets:Bank                    +$150.00   (the cash you received)
  Assets:Accounts Receivable     -$100.00   (in invoice lot — closes INV-2026-005)
  Assets:Accounts Receivable      -$50.00   (in NEW pre-payment lot — customer credit)
```

After the payment, `Assets:Accounts Receivable` shows a net **-$50** for this customer — that's the pre-payment credit. The invoice itself is marked paid (its lot's balance is zero). The next invoice you post for the same customer can consume the credit via Process Payment in GnuCash's UI, or via a `payment:` block on the next invoice that uses `txn_guid:` to link the customer's existing pre-payment bank tx into the new invoice's lot.

For the `txn_guid:` link path (Q-004), when the pre-existing bank transaction's counter-split is larger than the invoice's remaining balance, the `prepayment:` field is **required**. The importer splits the counter-split into the invoice-portion (closes the lot) and the residual (new pre-payment lot on AR/AP). Omitting `prepayment:` on an over-sized link is rejected with an explicit error that names the bank tx, the counter-split amount, the invoice's remaining, and the expected `prepayment` value.

**Vendor bills are the mirror image (Accounts Payable, opposite signs).** A bill posts as a *credit* to AP — a liability going up — which is the sign-inverse of an invoice's *debit* to AR (an asset going up), so every split below flips sign relative to the invoice case. Overpaying a $100 bill by $50 (one $150 payment *out* of the bank) creates one payment transaction with three splits across two accounts and two AP lots:

```
Transaction 2026-01-10 — payment on BILL-OVERPAY-100
  Assets:Bank                    -$150.00   (the cash you sent the vendor)
  Liabilities:Accounts Payable   +$100.00   (in bill lot — closes BILL-OVERPAY-100 at $0)
  Liabilities:Accounts Payable    +$50.00   (in NEW pre-payment lot — vendor credit)
```

The bill lot nets to zero (posting −$100 + payment +$100) and the $50 residual opens a second AP lot whose balance is **+$50** — a positive (debit) balance on a liability, i.e. a *vendor credit*: the supplier now owes you $50 toward a future bill. That is the exact inverse of a customer overpayment, where the residual AR lot holds **−$50** (money you owe the customer). The exported bill records the two allocations separately — `amount:` is the $100 that settled the bill lot and `prepayment:` is the $50 residual, and the two together account for the full $150 that left the bank:

```
bill "BILL-OVERPAY-100"
  ...
  posted:
    ap_account: "Liabilities:Accounts Payable"
    memo: "Bill BILL-OVERPAY-100"
    accumulate: true
  payment:
    date: 2026-01-10
    amount: 100
    bank_account: "Assets:Bank"
    memo: "Paid 150 on a 100 bill (overpaid 50)"
    prepayment: 50
```

Consume the credit on the next bill from `V001` with `auto_apply_credit: true` (below), or list it with `find-prepayments --vendor V001`.

#### Bad debt: writing off an uncollectable invoice via `payment:` to an expense

When an invoice will never be paid, write it off instead of receiving cash by stating an expense account on the `payment:` block. The transfer account is named by `account:` (the canonical key) or its alias `bank_account:` — despite the legacy name the account need not be a bank. For an **invoice** the account may be an asset (cash actually received), an owner's-equity deposit account ([below](#sole-proprietor-deposit-account-paying-into-owners-equity)), or an expense (the bad-debt write-off); the importer infers the intent from the account type, so no separate keyword is needed.

```
invoice "INV-2026-007"
  ...
  posted:
    date: 2026-06-01
    ar_account: "Assets:Accounts Receivable"
    memo: "Invoice INV-2026-007"
    accumulate: true
  payment:
    date: 2026-06-30
    amount: 100
    account: "Expenses:Bad Debt"
    memo: "Write off INV-2026-007 — uncollectable"
```

The AR lot closes (the invoice reads paid) and the $100 lands in the expense rather than a bank account. **Bills are different**: a bill payment must use an asset, owner's-equity or liability account, never an expense. A liability covers paying a supplier on the company card — the bill is settled and the company owes the card issuer instead, with no money passing through an asset. An unpaid bill *you* owe is debt forgiveness — a gain, not bad debt — which is out of scope, so an expense (or income) on a bill payment is rejected with a clear error. Bad debt only exists for money owed *to* you.

#### Sole-proprietor deposit account: paying into owner's equity

A Canadian sole proprietor often has no separate business bank account — the business tax return reports only income and expense, and money the owner receives or spends personally is tracked in owner's equity (drawings / contributions). So a customer's payment can land directly in an owner's-equity deposit account instead of a bank:

```
invoice "INV-2026-008"
  ...
  posted:
    ar_account: "Assets:Accounts Receivable"
  payment:
    date: 2026-02-01
    amount: 100
    account: "Equity:Owner equity:Owner's equity"
    memo: "Customer paid — deposited to owner's equity"
```

A vendor bill paid out of the owner's personal funds (an owner contribution) works the same way — state on the bill's `payment:` an `account:` on owner's equity. So a payment's transfer account may be an asset (bank / cash), owner's equity, or — for an invoice only — an expense (bad-debt write-off). Income is rejected (it would double-count the revenue already booked at posting), as is the AR/AP account itself. (A corporation that routes receipts through a shareholder loan models "due from director" as an *asset*, already covered by the asset case.)

#### Consuming an existing credit on the next invoice / bill: `auto_apply_credit:`

When the customer (or vendor) already has an open pre-payment credit on AR/AP, the *next* invoice or bill for that owner can consume the credit automatically — add `auto_apply_credit: true` to the invoice/bill header:

```
invoice "INV-2026-006"
  customer_id: "C001"
  currency: CAD
  date_opened: 2026-04-01
  auto_apply_credit: true
  entry:
    date: 2026-04-01
    description: "Service C"
    action: "Hours"
    account: "Income:Sales"
    quantity: 1
    price: 30
    taxable: false
    tax_included: false
  posted:
    date: 2026-04-01
    due: 2026-04-30
    ar_account: "Assets:Accounts Receivable"
    memo: "Invoice INV-2026-006"
    accumulate: true
```

On import the invoice is posted normally, then `gncInvoiceAutoApplyPayments` runs and takes from the open prepay lot(s) toward the invoice's outstanding balance. If credit ≥ invoice the lot closes via consumption; the residual stays open as a smaller credit (split in-place by GnuCash). If credit < invoice the full credit consumes; the invoice stays partially open. The flag composes with cash `payment:` blocks — cash goes first, credit auto-applies for any remainder.

A credit received in another currency is spent before GnuCash is asked, oldest first, the way a `from_credit:` block spends one. Its split holds an amount and a value that differ: 100.00 USD received from a CAD bank at 1.37 is valued at 137.00 CAD. GnuCash 3.8, 4.4 and 4.13 value such a credit at par when they apply it, so 40.00 USD taken from it left 97.00 USD of credit valued at 97.00 CAD, with no cost basis balance (measured on 4.13). Divided here instead, the value is divided with the amount, and the 60.00 USD left keeps its cost basis balance in a lot of its own. Every other credit is applied by GnuCash as above.

##### What the export says a credit settled: `from_credit:`

**You do not write this block.** `auto_apply_credit: true` on the header, above, is the whole of what a file needs to spend an owner's credit — nothing below names a guid, a split or a date. What follows is what comes back **out** of an export, so read it when you are reading an exported book (or re-importing one), not when you are writing an invoice.

`auto_apply_credit:` is a request — apply whatever credit this owner has — and what the book holds afterwards is an outcome: this much, out of that split. The export records the outcome, as a payment block stating `from_credit: true`:

```
  payment:
    amount: 30.00
    from_credit: true
    credit_dated: 2026-01-10
    memo: "Overpaid"
    txn_guid: "5ce645159f594b1cb9017df94fd8fd94"
    txn_split_guid: "f792882e159c4cb0b6bab44ec1479f51"
```

Which of an invoice's payments is a credit is **recorded when the credit is applied**, as `applied_from_credit: #True` on the split the application moves into the invoice's lot (visible on that split in the transaction section of an export). It cannot be worked out afterwards: a consumed credit's split sits in the lot exactly as a bank payment's split does, GnuCash keeps no record of the lot it came from, one payment commonly settles the invoice it was made against *and*, months later, a second invoice that took what it left over — and when a deposit is taken and an invoice posted against it the same day, even the dates agree. A split with nothing recorded on it, such as one written in the GnuCash GUI, reads as a payment. The invoice the bank really paid keeps its `bank_account:`, `date:` and `prepayment:` lines.

`prepayment:` on that bank-paid invoice is what the payment left over **when it was made**, not what is left today: a 150.00 payment against a 100.00 invoice writes `prepayment: 50.00` even after a later invoice has taken 30.00 of it, because a rebuild reaches that payment before the later invoice exists. It is decided by the same recorded fact, so the two cannot disagree.

A credit block states no account, because no bank moved anything: the currency was already in the book, on the split `txn_split_guid:` states. It has no date of its own either — GnuCash records none for applying a credit, writing no transaction for it — so `credit_dated:` states the date of the transaction the credit arrived in, which on a bill is the day the money was sent to the vendor. `amount:` is this invoice's own slice, not the credit's full size.

Importing one attaches that split to this invoice's lot, which is what settles it. A credit smaller than the invoice is an ordinary part-payment and leaves the rest owing. One larger is divided: attaching it whole would take the lot past zero — measured, a 50.00 credit applied to a 30.00 invoice leaves the lot at −20.00 with `IsPaid` false and the customer's 20.00 gone from `find-prepayments`, which lists only lots no invoice owns — so the block divides it, from the figures it states. This is the same thing that happens to a bank transfer bigger than the invoice it pays, and it is done the same way: the credit's split settles the invoice with 30.00, and 20.00 is parked as the customer's credit in a lot of its own. The export says `amount: 30.00`, which is what that split took. The engine is not asked to do it: `AutoApplyPayments` takes the owner's open credits in its own order — so a file that states one of two could have the other carved — and divides differently by version, carving the split on GnuCash 5.10 and moving it whole into the invoice's lot on 4.13 and 3.8.

A credit **in no lot** can be attached whole but not divided, and the refusal names `lot_owner:` as the remedy: parking what is left over means opening a credit in somebody's name, and a lot is the only thing that records whose a split is — a deposit paying several owners cannot be asked. Attaching such a split whole opens no new credit and stays ordinary. A block on an invoice that **owes nothing** — cash has already settled it in full — is refused for the same reason it cannot be attached: the lot would go past zero.

**Whose money it is is checked** too, and what is asked depends on what the file states. Where a block states a split, that split's **lot** must belong to this invoice's owner — one customer's credit cannot settle another's invoice. Where it names only `txn_guid:`, the link moves whichever counter split the transaction has, so the **transaction's** owner is asked instead. The two are deliberately not combined: one deposit can settle invoices and bills of several owners at once, each block naming its own portion, and the transaction reports whichever owner GnuCash recorded on it — asking it there would refuse the second invoice for the first one's owner. A split in no lot has no owner of its own; its transaction answers for it where that transaction has a single receivable or payable split — a payment GnuCash wrote for one owner — and where it has several, nothing is refused, because none of them can be shown to be the one. Nor is a transaction off a bank feed, which records no owner and is what the linking workflow exists to attach.

Nothing is re-decided: re-running the original request against a book that has moved on could apply a different credit, and re-applying an already-applied one leaves every invoice of that owner with a lot GnuCash discards on load (`invoice_postlot_handler: assertion 'lot' failed`), so a rebuilt book came back with nothing paid. Everything the block states is checked — the split must be on the named transaction and on this invoice's own posted account, hold the amount claimed with the sign a credit has on that side, and still be the owner's to spend — and a block that cannot be honoured is refused rather than half-applied. Writing `from_credit: true` beside a `bank_account:` or a `date:` is refused too, naming the key to drop.

**A foreign credit spent on an invoice posted at another rate realizes the difference.** C-US's 100.00 USD credit, received at 1.37 CAD/USD, is valued at 137.00 CAD. Spent on an invoice of 100.00 USD posted at 1.32 CAD/USD, it pays off a receivable valued at 132.00 CAD, and the book gains 5.00 CAD; posted at 1.42 CAD/USD, it loses 5.00 CAD. The block says where that goes with a split line, and gnucash-plaintext works out the figure, as for a payment converting the invoice's currency:

```
  payment:
    amount: 100.00
    from_credit: true
    credit_dated: 2026-02-25
    txn_guid: "…"
    txn_split_guid: "…"
    Income:FX Gain $residual$ CAD
```

The credit's split is the settlement, so its transaction is written as a converting payment's is: stated in the book's own currency, the credit's split valued at the invoice's cost, and a split on `Income:FX Gain`, marked `took_the_residual: #True`, taking what that leaves. The export writes that transaction as it stands, and a book rebuilt from it holds the same figures. A difference with no such line is refused, stating the two costs and the difference; the refusal comes once the credit has been applied, as a converting payment's does, so under `--atomic` the book file is left as it was. A credit spent at the invoice's own cost realizes nothing, and no split is written for it. `auto_apply_credit: true` has no line to state the account on, so it is refused where the credit it would spend realizes a difference; spend the credit with a `from_credit:` block instead.

A credit larger than one invoice is drawn down across several: mark each invoice/bill `auto_apply_credit: true` and GnuCash consumes the credit in **posting order** until it runs out. A $150 credit against two $100 invoices settles the first in full and leaves the second **$50 outstanding** (its lot open at +$50 for an invoice, −$50 for a bill), with the credit at $0. Because cash applies before credit on each invoice, that second invoice can also state a `payment: amount: 50` — the $50 cash plus the $50 of remaining credit close it. This works identically on the receivable (invoice) and payable (bill) sides, sign-flipped.

#### Listing open credits: `find-prepayments`

After a series of overpayments (or standalone pre-payments), the book may hold open AR / AP credit lots that aren't yet attached to any invoice or bill. `find-prepayments` walks the book and lists them — read-only, parallel to `find-orphan-payments`:

```bash
gnucash-plaintext find-prepayments ledger.gnucash
gnucash-plaintext find-prepayments ledger.gnucash --customer C001
gnucash-plaintext find-prepayments ledger.gnucash --vendor V001
gnucash-plaintext find-prepayments ledger.gnucash --employee E001
```

Example output for a book where Acme (C001) overpaid INV-001 by $50:

```
Found 1 open pre-payment credit.

  • customer C001 (Acme)  CAD 50.00  in Assets:Accounts Receivable
    source bank tx: 2026-01-10 on Assets:Bank  "Acme"
      memo: "Overpaid"
      guid: e9a2b1c4-3f6d-4a17-b218-c47e85d290f3
      NOTE: this is the parent bank tx of the credit lot's split.
      Deleting it via `delete-transactions --by-guid` may also remove other
      splits on the same tx (e.g. the original invoice payment if this credit
      came from an overpayment). Consuming via `auto_apply_credit` on the next
      invoice/bill is the non-destructive option.
    why classified as a pre-payment (AR credit):
      - the lot lives on an AR/AP account and is open (balance != 0),
      - gncInvoiceGetInvoiceFromLot returned NULL — no invoice / bill
        owns this lot, so the credit is unconsumed,
      - parent tx owner backref points at customer C001.

Total credit available: CAD 50.00 for customer C001 (Acme).
```

The `guid` field is the **source bank transaction** of the credit lot — i.e. the original payment that left the residual. For a customer overpayment, that's the same tx that paid the original invoice, so deleting it would also drop the invoice payment. For a standalone customer pre-payment (no invoice attached at the time the payment was recorded), the bank tx only holds this credit, so deleting it cleanly refunds.

The same shape applies to vendor credits (`AP credit`, account is `Liabilities:Accounts Payable`, owner is the vendor), and to an employee's (`AP credit`, on the payable the expense vouchers post to, owner is the employee). Per-owner totals at the end. Exit code is 0 whether or not any credits are found.

What to do with each credit:

  a) **Consume** against the next invoice/bill for that owner — add `auto_apply_credit: true` to that invoice/bill (above). Non-destructive; the only safe option for credits that came from invoice overpayment.
  b) **Refund, write off, or forfeit** — record a normal `transaction:` whose AR/AP split states a `lot_owner:` KVP for the owner; the counter account decides the intent (bank ⇒ refund, expense ⇒ vendor bad debt, income ⇒ customer forfeit). This is the canonical non-destructive disposal — see [Disposing of a credit](#disposing-of-a-credit-refund-write-off-or-forfeit-lot_owner) below. It never touches the original payment, and a partial amount leaves the residual credit open.
  c) **Delete the source bank tx** — only safe for standalone-payment credits (the source bank tx has just the bank-side split and the AR/AP credit split, nothing else). `delete-transactions --by-guid <source-bank-tx>` drops the tx and produces a plaintext backup. Not safe for overpayment-residual credits, where the source tx also holds the original invoice payment.

When the book and the plaintext have diverged (the user edited the `.gnucash` file in the GnuCash UI, or edited the `.txt` file before re-importing, or a third-party tool modified the book), the importer's recovery behaviour per scenario is documented in [`docs/payment-manual-edit-behavior.md`](docs/payment-manual-edit-behavior.md).

#### Listing foreign-currency cost bases: `fx-balances`

Every split that brought foreign currency into the book, with what one unit cost in CAD and how much of that cost basis is still available to sell. The split guid is what a sale names in `cost_basis_split_guid:` (see [Foreign currency](#foreign-currency)).

```bash
gnucash-plaintext fx-balances ledger.gnucash
gnucash-plaintext fx-balances ledger.gnucash --currency USD
gnucash-plaintext fx-balances ledger.gnucash --with-balance-only
gnucash-plaintext fx-balances ledger.gnucash --verify-costs
```

```
DATE         SPLIT GUID                         ACCOUNT                                      COST     BROUGHT IN COST BASIS BALANCE
-----------------------------------------------------------------------------------------------------------------------------------
2026-01-05   c4ccb16d7be34e15a112d903319c5267   Assets:Accounts Receivable USD        1.4 CAD/USD     100.00 USD         100.00 USD
             Invoice INV-USD-001
2026-01-10   a0941ac334c44a31ba0120a0493c931c   Assets:Bank:USD                      1.35 CAD/USD     100.00 USD          60.00 USD
             Buy 100 USD at 1.35

Total USD cost basis balance: 160.00 USD
```

Read-only. The cost is stated with its direction — CAD per unit of the currency held — and the cost basis balance shown is the cost basis's own, not any account's balance.

`--verify-costs` re-checks every cost against the ledger it is derived from: that no cost basis balance is above what its cost basis brought in or below zero, that any stored `cost_basis_cost` parses and agrees with the transaction, that no split stores a `cost_basis_balance:` while being no cost basis at all — a figure the listing cannot show you, which the export writes back out, so a book rebuilt from that ledger holds it in the same place and only `cost_basis_balance: $None$` removes it — that no sale states a `cost_basis_split_guid:` matching a split which is no cost basis, which is what is left once such a balance is cleared and the guid on the sale below it is not, and that every sale which does state one is still valued at what that cost basis cost and draws on a receivable that has been collected — the two questions the import asks of a sale in a file, asked here of the sales already in the book, which is the only way either reaches a sale nobody is importing. A cost basis re-priced *under* the sales measured against it is what the first catches. The first two say why the split is not a cost basis: its currency is the book's own, it spends rather than brings in, or nothing in its transaction says what its currency cost. A cost basis the book consumed is not reported — an owner's credit spent on their next invoice ends the pool it was, and the sale that drew on it beforehand still states its guid. It runs the whole book, prints each cost basis that disagrees with the full computation behind it — both guids, the amount and value, every factor multiplied, and both answers with the one used — and exits 1 at the end if anything did. A cost basis whose figures cannot be read is reported with its traceback rather than ending the run. Rates are not checked, because rates run forward only: a file states one, the amount is multiplied by it and rounded, and the effective rate the ledger is then left with — 45.00 USD at 1.405 books 63.23 CAD, a ratio of 6323/4500 — is that rounding rather than a discrepancy. Reading a figure back to ask which rate produced it has no answer. (Nor is a split's `share_price` checked against its value: GnuCash computes the rate *as* value over amount, so the comparison is one number against itself.)

```
Checked 2 cost basis(es), and found 1 thing(s) that do not hold:

2026-01-10  Assets:Bank:USD
    Buy 100 USD at 1.35
    split guid         31438b24314e495384989e74d13caa7f
    tx guid            9c0c4ce246794670856347aaf44cb69f
    amount             100.00 USD
    value              135.00 CAD   (the transaction's currency)
    cost basis balance 100.00 USD
    value / amount     1.35
    computed cost      1.35 CAD/USD
    stored cost        9.99 CAD/USD
    used               1.35 CAD/USD
    - cost_basis_cost says 9.99 CAD/USD, but the transaction says 1.35 — the transaction is what is used
```

#### Disposing of a credit: refund, write-off, or forfeit (`lot_owner:`)

A credit isn't attached to any invoice, so clearing one is just a normal ledger transaction: a counter account plus an AR/AP split that reduces the owner's open credit lot. Tag that AR/AP split with `lot_owner: kind:id[:guid]` and the importer joins it to the owner's oldest open credit lot. The counter account states the intent — no extra keyword:

| Owner + counter account | Operation |
|---|---|
| customer + bank/asset | refund the overpayment |
| customer + income | forfeit (customer abandons the credit) |
| vendor + bank/asset | vendor returns the overpayment |
| vendor + expense | vendor bad debt (overpayment you'll never get back) |
| employee + bank/asset | employee returns the overpaid salary |

Refund a customer's $50 credit:

```
2026-02-15 * "Refund of overpayment to Acme"
  currency.mnemonic: "CAD"
  Assets:Bank -50.00 CAD
  Assets:Accounts Receivable 50.00 CAD
    lot_owner: customer:C001:9f14a498cc894d50931f855a9a31d594
```

Write a vendor's $50 credit off as bad debt:

```
2026-02-15 * "Vendor bad debt — V001 overpayment not returned"
  currency.mnemonic: "CAD"
  Expenses:Bad Debt 50.00 CAD
  Liabilities:Accounts Payable -50.00 CAD
    lot_owner: vendor:V001:3f6d4a17b218c47e85d290f3e9a2b1c4
```

Details:

- The trailing guid is the **owner's** authoritative key; it is always emitted on export and optional in a file (`lot_owner: customer:C001` works). When present it must resolve to the same owner as the id — a mismatch is a hard error, never a warning.
- **`lot_guid:` says which of the owner's credits this is**, on the line below. An owner may hold several — a deposit in January and another in February — and without it the importer chooses: the oldest open lot the split would reduce. So a refund written against February's deposit came off January's, and the export then described two credits the ledger just imported did not.

  ```
  2026-03-05 * "Refund of the February deposit to Acme"
    currency.mnemonic: "CAD"
    Assets:Bank -40.00 CAD
    Assets:Accounts Receivable 40.00 CAD
      lot_owner: customer:C001:9f14a498cc894d50931f855a9a31d594
      lot_guid: "7c2f9a1b5e8d4c3a9016b7d2e4f80523"
  ```

  The export writes it under every split in a credit lot, the deposit that opened the credit as well as whatever settles it. A block stating none behaves exactly as before. A split **already** in a lot is left where it is — an exported credit re-imported over itself must not open a second one — so editing the line to point at a different credit is refused rather than quietly doing nothing; moving money between credits is what an invoice's `payment:` block does, with the split's guid in `txn_split_guid:`. The lot a `lot_guid:` states must be **this owner's**, on **this account**, **open**, and not a posted invoice or bill's — each refused in its own words, since every one of them is a settlement landing on money the file did not mean. And a `lot_guid:` the book has no lot for is the guid a *credit* opens with, so a book rebuilt from an export holds the credits it came from; on a clearing split it matches nothing, and creating the lot would be inventing a credit out of a typo, so it is refused.
- The `lot_owner:` split's own account fixes the owner type: a `customer` KVP must sit on an AR account and a `vendor` KVP on an AP account, and the importer rejects that mismatch (e.g. a `customer` KVP on an AP split). The counter account is not otherwise constrained on this path — it simply records which of the operations above this is.
- **Partial** is just a smaller amount — the residual credit stays open; an exact amount closes the lot.
- If the owner has no open credit to reduce and the split is itself credit-shaped (AR-negative / AP-positive), the importer instead **creates** a new credit lot and attaches the owner — this is how a *standalone* credit (money received with no invoice) is represented in plaintext. A clearing-shaped split with no credit to reduce is an error.
- This is the canonical, non-destructive way to dispose of a credit and works on every supported GnuCash version (it uses a primitive lot-split close, not the owner-level auto-apply that crashes on some builds).

#### Open-credit summary on AR/AP accounts: `open_prepayment:`

The export writes an `open_prepayment:` block under an AR or AP account for each open credit — the owner, owner guid, and amount — so the file shows each account's outstanding prepayments at a glance:

```
2026-01-01 open Assets:Accounts Receivable
  open_prepayment:
    customer: "C001"
    customer_guid: "9f14a498cc894d50931f855a9a31d594"
    amount: 50.00 CAD
```

It is informational and derived: the importer rebuilds the credits from the per-split `lot_owner:` KVPs, not from this summary, so the block is parsed and otherwise ignored. If an edited summary disagrees with the book's actual lots, import prints a warning to stderr and still succeeds — the next export rewrites the correct figure.

Under an `open` line, its keys and its `open_prepayment:` blocks are all that is read. Anything else written there, such as a `payment:` block, is refused with its line number, and nothing in the file is imported.

### Identity and round-trip: `guid:`, `customer_guid:`, `vendor_guid:`

Every business-object block (`customer`, `vendor`, `taxtable`, `invoice`,
`bill`) states a `guid:` field on export, and so does each of an invoice's
`entry:` lines ([below](#a-lines-own-guid)). The user-facing id (e.g.
`customer "C001"`) is the human handle; the guid is GnuCash's internal
primary key. Both are immutable once assigned.

```
customer "C001"
	guid: "9f14a498cc894d50931f855a9a31d594"
	name: "Acme Customer"
	currency: CAD

invoice "INV-001"
	guid: "b61b7b200f5b41ad97a8f775e8ef6156"
	customer_id: "C001"
	customer_guid: "9f14a498cc894d50931f855a9a31d594"
	currency: CAD
	date_opened: 2026-01-01
	...
```

**A file** can omit `guid:` entirely — GnuCash will assign a
fresh one on first import. On subsequent re-imports (after the first export
has put guids in the file) the importer uses the guid as the precise
identity key.

**Quoting a guid is optional.** `guid: "abcd…"` is what the exporter
writes, and unquoted works too, in both of its shapes: mixed hex
(`guid: b2b3…b4`), which the parser keeps as a string, and all digits
(`guid: 22222222222222222222222222222222`), which it reads as a number.
A number keeps none of what makes a guid — `00000000000000000000000000000022`
and `22` are both 22 — so a value decoded that way keeps the characters
it was written with, and the guid is the ones in the file.

**A guid nothing can parse is refused**, wherever it appears — `guid:
"hello"`, or `guid: 22`, which is two characters and not a guid. `guid: 0`
and `guid: 000` with it: a number of zero is the one value that reads as
*nothing* rather than as a bad guid, and it used to fall through as though
the block had named none while `guid: "0"` was refused.

Thirty-two zeros is refused too, though it parses: that is GnuCash's **null
guid**, the value the engine uses to mean *no* guid. Every writer here
already treats it as absent — an export drops a `lot_owner:` guid and a
`lot_guid:` that reads that way — so a file naming it asked for something
the format could take and could not write back: the lot came out of the
next export with no `lot_guid:` line at all, and the re-import fell back to
the owner's oldest open credit. It is not
read as a block without a guid: a block without one is matched by
position, so a guid the reader could not use would put the block's values on
whichever object of its kind was left over, and a block creating one would
get a guid GnuCash minted rather than the one the file asked for. The
message names the characters the file wrote.

**Cross-references** (`customer_guid:` on invoices, `vendor_guid:` on
bills) state the *referenced* object's guid. `customer_id`/`vendor_id`
keep the file readable; the guid is the authoritative key. When both are
present they must resolve to the same record — otherwise the importer
errors with the conflict spelled out.

#### A line's own `guid:`

An `entry:` line states one too, and it says **which line a block edits**:

```
invoice "INV-001"
	entry:
		guid: "3f7a1c9e5b2d4a08b6c1e0d3a9f45721"
		date: 2026-01-01
		description: "Design"
		...
```

Editing an invoice rewrites the lines its blocks state and leaves the rest of
the invoice alone. A line no block states is removed; a block stating a line
the invoice does not have adds it. So correcting one word of one description
changes that one line, and every other line keeps the guid the book assigned
it — which is what anything
holding a reference to a line needs, and what makes two consecutive exports of
an edited ledger comparable at all.

**A file stating no guids keeps working**: where a block has
no `guid:` it edits the line in the same position, so the second `entry:` block
of an invoice edits its second line. Guids come from an export, and a file
that mixes the two — some lines with a guid, some without — is read guid-first,
the blocks without one taking whichever lines are left over in order.

Two files are refused rather than guessed at:

* **the same guid on two lines of one invoice.** A guid is one line, so the
  second block would fall through to position and edit some other line, and
  the invoice would come out of the import stating something the file did
  not say.
* **a guid the book assigned to something else** — another invoice's line, an
  account, a transaction. Forcing it would leave two objects with one guid,
  and GnuCash finds an object by looking its guid up in a hash: the loser
  becomes unreachable. Remove the `guid:` line to add the block as a new line
  instead.

A guid that is well-formed and simply **not in the book** is neither of those:
it is the guid the new line asks for, and the line is created with it. That is
how an invoice is restored into a fresh book with the lines it had.

**The comparison that decides `unchanged` pairs the lines the same way**, so a
file whose `entry:` blocks were reordered — in an editor, by a merge — is the same
invoice and imports as `unchanged`, on a posted invoice or bill as on an unposted
one. Two lines that trade only their `guid:` values are a change, and are
reported as one: which line is which is what a guid says.

#### Re-import semantics: idempotent, per object type

Re-importing the same file is **idempotent** — and the importer
distinguishes between "no change needed" (`unchanged`) and "I refused
your change" (`skipped`) so a re-run reports something meaningful:

| Block | Directive matches existing | Directive differs from existing |
|---|---|---|
| `customer`, `vendor` | `unchanged` (no-op) | `updated` (mutable fields refreshed: name, address, active flag, custom KVP). |
| `taxtable` | `skipped` (refused) | `skipped` (refused). Tax tables are referenced by stored pointers from posted invoices/bills; mutating their entries would silently change accounting on past posted records. |
| `invoice`, `bill` (unposted) | `unchanged` | `updated` (entries rebuilt; if the directive states a real `posted:` block the record is posted in the same import). |
| `invoice`, `bill` (posted) | `unchanged` | `updated` via **unpost → rebuild → repost**. Mirrors what the GnuCash UI itself supports: opening a posted invoice, unposting, editing, and reposting. The directive is the source of truth for the new posted state. As an optimisation: when the *only* difference is `posted: { ... }` → `posted: none` (entries and payments otherwise match), the importer takes a minimal-unpost path that preserves entry GUIDs (no destroy + recreate). |

#### Unposting without re-importing: `unpost-invoices` / `unpost-bills`

When you want to unpost without consulting any plaintext file (e.g. the
`.txt` is stale, or you just need a one-shot operation), use the
dedicated CLI commands:

```
gnucash-plaintext unpost-invoices ledger.gnucash INV-2026-001
gnucash-plaintext unpost-bills    ledger.gnucash BILL-2026-001
gnucash-plaintext unpost-invoices ledger.gnucash --by-guid 9f14a498cc894d50931f855a9a31d594
```

Behaviour:

- Calls GnuCash's `Unpost(False)` directly. The posting transaction is destroyed; payment transactions in the bank account remain but are no longer linked to a lot. (Same end state as the GnuCash UI's Unpost menu item.)
- **Entry GUIDs are preserved** — entries are not destroyed and recreated. External references to entries by GUID still resolve.
- Per-record line: `<id> (<guid>): unposted` (or `not posted`, `not found`, or `failed — multiple records share this id`).
- **Orphan-payment warning**: when the record being unposted was paid, the CLI lists each bank-side payment transaction that is about to be orphaned — with the orphan's GUID, date, bank account, amount, currency, customer/vendor name, and memo. The warning steers the user toward the two safe cleanup paths: `delete-transactions --by-guid <orphan-guid>` (drop the orphan, then re-import with a fresh `payment:` block), or a `payment:` block stating `txn_guid: "<orphan-guid>"` on re-import (links the existing bank tx into the new posted lot — see [Q-004](docs/issues/Q-004-payment-transaction-duplicates.md)). Importing the file the invoice or bill was read from also puts the payment back, though its `payment:` block states no `txn_guid:`: a block stating the orphan's date and amount on its account is that payment, because the unpost wrote the invoice's or bill's guid on the orphan, and the import prints a note that it was put back. A `payment:` block describing any other movement is a new payment, and recording it beside the orphan counts the money twice.
- **Disposals made pending**: a foreign-currency record's posting is its cost basis, and unposting destroys it. Each sale or repayment that stated that cost basis's guid is written `cost_basis_split_guid: $pending$`, and the CLI lists them under the record: `1 disposal(s) drew on its cost basis and are now pending their cost basis …`, then `2026-09-01 'Sell one dollar' (1.00 USD)`. An edit states the cost basis each draws on when it is known (see the cost basis section).
- Exit code 1 if any record was not found, not posted, or ambiguous; successful unposts are still saved.

For after-the-fact recovery — auditing a book that's already accumulated orphans from prior unpost runs — use `find-orphan-payments` (next section).

#### Unapplying a payment without unposting: `unapply-payment`

Where you kept the export from before the payment was booked, import it with `--atomic` instead: that undoes the booking in one file, and the export taken after it books it again (see [Pay by linking the bank's own transaction, and import with `--atomic`](#pay-by-linking-the-banks-own-transaction-and-import-with---atomic)). `unapply-payment` is for a book whose earlier export nobody kept.

When a payment was applied to the wrong invoice (or a deposit turned out not to be a payment at all), you want to peel that payment off **without** touching the invoice — the invoice stays posted and simply returns to Outstanding. That is different from unpost (which drops the invoice to Draft and destroys the posting). Use `unapply-payment`:

```
# INV has ONE payment — no selector needed. That payment is detached and
# the payment split takes the named liability; INV returns to Outstanding.
gnucash-plaintext unapply-payment ledger.gnucash INV-2026-001 --to "Liabilities:Due to customer"

# INV has SEVERAL payments — peel exactly one, named by its bank-tx GUID.
# The other payments stay applied (INV becomes partially-paid). Here the
# payment split takes an income account (e.g. it was really interest income).
gnucash-plaintext unapply-payment ledger.gnucash INV-2026-001 --txn <bank-tx-guid> --to "Income:Misc"

# THREE payments, two of them wrong — repeat --txn to peel just those two.
# The third payment stays applied; INV's Outstanding rises by the two amounts.
gnucash-plaintext unapply-payment ledger.gnucash INV-2026-001 \
    --txn <wrong-tx-1> --txn <wrong-tx-2> --to "Liabilities:Due to customer"

# Peel EVERY payment — INV returns to fully Outstanding (just-posted state).
gnucash-plaintext unapply-payment ledger.gnucash INV-2026-001 --all --to "Liabilities:Due to customer"

# A vendor bill instead of a customer invoice.
gnucash-plaintext unapply-payment ledger.gnucash BILL-2026-001 --bill --to "Liabilities:Due to vendor"
```

What it does: detaches the payment's AR/AP split from the invoice/bill's posted lot — so the lot reopens (Outstanding, or partially-paid if other payments remain) — and moves that payment split to the account you state with `--to`. The invoice stays **posted**; the bank/income transaction is **never deleted** (the money still happened); only the payment split's account changes, and its amount with it where the two accounts are kept in different currencies. Its *value* — the transaction's own side of it — is untouched either way, so the transaction stays balanced. Pass `--fx-rates` for a `--to` account in a currency the split holds no figure in; see `unlink` below, which is the same operation under the name for undoing a link.

- **`--to` is required**, and accepts **any** account *type* — what it is kept in is the constraint, not what type it is: an account in a third foreign currency, or one holding fund units rather than a currency, is refused, and an account kept coarser than the figure is too. The payment's prior account was overwritten when it was applied and isn't recorded, so only you know where that money belongs. Money you received that is no longer applied to an invoice is, in accounting terms, a payable you may owe back — typically a liability such as `Liabilities:Due to customer` / `Due to shareholder` (which need not be a GnuCash *A/Payable*-type account); you may equally route it to income, a clearing account, or an asset with a negative balance. It is your call.
- **Which payment(s)**: one payment → no selector needed; several → `--txn <bank-tx-guid>` to peel one, **repeat `--txn`** to peel a subset (two of three), or `--all` for every payment. On a multi-payment record, omitting all selectors is an error — never an implicit "all". Payments are identified by transaction GUID, so two payments of the same amount are unambiguous.
- `--bill` targets a vendor bill; `--by-guid` resolves the id argument as an invoice/bill GUID.
- `--fx-rates` is needed only for a `--to` account kept in the book's own currency where the payment split holds no figure in it. An account in a third foreign currency is refused whatever you pass — see the table under `unlink` below, which is the whole rule.

To find a payment's bank-tx GUID, run `find-orphan-payments` or read it from the invoice's exported `payment:` blocks (`txn_guid:`).

After unapplying, that money sits in your `--to` account. To link it to the *correct* invoice, apply it there as you would any payment (e.g. a `payment:` block with `txn_guid:` linking that transaction, or `auto_apply_credit:` if you routed it to an AR credit).

#### Undoing an invoice's payment by unlinking the transaction that paid it: `unlink`

As with `unapply-payment`, importing the export kept from before the booking, with `--atomic`, is the recommended way to undo it; `unlink` is for a book whose earlier export nobody kept.

An invoice can be paid without entering any money. The bank feed arrived first, or a director paid a supplier out of pocket, so the transaction is already in the book; a `payment:` block stating its guid puts the receivable's account on one of its splits, and that split becomes the settlement. `unlink` undoes that, and what it leaves is a payment with nothing to do with the invoice any more — the split comes off the receivable, leaves the record's lot, and moves to the account `--to` states, while the invoice owes again:

```bash
# The split takes Assets:Due From Director again; the invoice returns to Outstanding.
gnucash-plaintext unlink ledger.gnucash INV-2026-001 --to "Assets:Due From Director"

# One of several payments, by its transaction guid; repeatable, or --all.
gnucash-plaintext unlink ledger.gnucash INV-2026-001 --txn <tx-guid> --to "Assets:Due From Director"
```

**The transaction is not touched.** It was the book's own record before the link existed and it survives the unlink whole: nothing is deleted, its other side, its description, its date and every guid come through, and what changes is the one split the link wrote on — the account it is on, and the amount that account is kept in. Nothing here was made by this tool, so nothing here is this tool's to remake. That is the difference from `unpost-invoices`, which destroys the posting.

**An account in another currency is restated, not renumbered.** A split holds two figures — an amount, in the commodity of the account the split is on, and a value, in the currency the transaction is quoted in — so the figure changes with the account:

An account may be kept in one of **two** currencies: the commodity the split already holds, or the book's own. Anything else is refused, whatever you pass. The book's own currency is **CAD** throughout this tool — it is not read from the book — so a ledger kept in another currency will be told to use an account in CAD, and refused for the currency it actually keeps its books in.

| the account `--to` states | the split takes | rate |
|---|---|---|
| kept in the commodity the split already holds | the amount, unchanged — only the account differs | none |
| kept in CAD, where the split holds something else and the transaction is quoted in CAD | the **value**, which the split already holds | none |
| kept in CAD, where the split holds something else and the transaction is quoted elsewhere | converted at `--fx-rates`, on the transaction's own date | required |
| kept in any other currency | refused — see below | — |

**The first row wins wherever it applies**, which is why the other two say what the split does *not* hold. A CAD split of a USD-quoted entry — the shape a CAD invoice linked to a parked CAD split makes — takes its own amount and needs no rate, though the entry it sits in is foreign.

The currency the transaction is *quoted* in is not a third option. It is one of those two or it is refused like any other: a USD invoice settled by an HKD-quoted entry cannot send its split to an HKD account, because that would put HKD in the book with no cost basis behind it.

So a 100.00 USD settlement in a CAD-quoted entry, unlinked to a CAD account, is written as the −139.00 CAD the split already says it is worth — not left at 100.00 to be read as Canadian dollars. No rate is asked for in the first two rows, because none is needed: both figures are already on the split.

The third row is the case where nothing on the split is in the currency of the account you are moving it to — an invoice and its payment both in USD, going back to a CAD `Due From Director`. That genuinely converts, so it takes a rate:

```bash
gnucash-plaintext unlink ledger.gnucash INV-2026-001 \
  --to "Assets:Due From Director" --fx-rates rates.yaml
```

The rate is read at the transaction's own date, not today's, and the figure is rounded to the unit the destination account is kept to. Without `--fx-rates` it is refused, and the refusal names the file that would answer it.

**A fourth row is refused whatever you pass**, and it is not the arithmetic — that converts perfectly well. It is what the converted figure would leave behind. A split that brings foreign currency into the book holds a `share_price:` and a `value:` in the currency the transaction is quoted in, and its cost basis is opened from the two (see [Multi-currency](docs/multi-currency.md)); restating a settlement states neither figure. Unlinking a USD settlement onto a yen account wrote −14946 JPY, and `fx-balances` then listed the USD receivable and no JPY at all — yen held with no cost basis behind them. Use an account kept in the split's own currency, the transaction's, or CAD. Buying yen is a transaction of its own.

**An account too coarse for a figure read off the split is refused as well**, rather than rounded into. `commodity_scu:` lets an account be kept coarser than its own currency — whole dollars, no cents — and a −139.37 CAD settlement written onto one lands as −139 with nothing said, leaving a split whose amount and value disagree. Importing a figure finer than the account it is destined for is refused for the same reason, so this is the same rule on the way back out.

A **converted** figure is rounded to that account instead of refused, because a rate may have any number of decimals: 100.00 USD at 1.39375 is 139.375 CAD, which no account states, so a conversion has to be brought to the destination's unit or ordinary rates would be refused on ordinary accounts. The two cases are told apart by where the figure came from — read off the split, or computed — not by the account.

`--to` is required for the reason it is on `unapply-payment` — the account the split was on before the link was overwritten and never recorded, so only you know where it belongs.

**What a converting settlement drew out of a cost basis comes back; the realized difference does not.** Settling a 100.00 USD invoice booked at 1.40 into a CAD bank at 1.37 draws 100.00 USD out of the receivable's cost basis — that USD was spent — and realizes 3.00 CAD. Taking the payment off puts back on the cost basis what it drew, because the currency was not sold, it went back to being owed; without that the record was unsettleable, since re-applying the money hit "that USD has already been sold against it".

The `Income:FX Gain` split is not deleted, and nothing about it is rewritten. It is your line, not this tool's: a payment block that realizes a difference has to say where it belongs (`Income:FX Gain $residual$ CAD`) or the import refuses the block, so that split is one of the splits of the transaction you wrote — and neither command touches any split but the one the link wrote on.

**So a CAD `--to` takes 140.00, not the 137.00 the bank received.** Where a difference was realized the entry is quoted in CAD and the settlement split's value is written at the **`share_price:`** of the posting split that opened the cost basis — its value over its amount, 1.40, so 100.00 USD is valued 140.00 CAD — while the bank split holds what the bank was credited and your `$residual$` line holds the 3.00 between them. The value is the figure a CAD account takes, so it is 3.00 away from the receipt, and it is the only figure that leaves the entry balancing: writing 137.00 would put the transaction 3.00 out, and the only way to close that is to rewrite your line. Naming a USD account instead takes the 100.00 USD unchanged. Measured on that book, the result is a ledger saying both things — 100.00 USD owed and undisposed, and 3.00 CAD realized on disposing of it. Both are true of what happened. **If you then apply the money to another record with another `$residual$` line, the difference is recorded twice** — remove the first line, or rebuild that payment transaction.

**The transaction is a purchase again, and its cost basis comes back holding everything it brought in.** Writing the base-currency account the money came from into `--to` leaves `Due From CAD / Bank USD`, which is buying USD — so the split holding that USD is a cost basis once more, priced by the transaction and open for all of it. Nothing was sold out of it in the meantime: while it settled the record it was a settlement, and a settlement is no cost basis, so nothing could draw on it. A cost basis that read `none recorded` before the link comes back holding all of it too, because by then there is nothing to tell a balance this tool removed from one that was never written.

**Except where part of what the transaction brought in is somebody else's**, in which case the split comes back listed and priced with **none recorded**, and the listing says to state `cost_basis_balance:` on it. That is any transaction which already held a cost basis of its own — an overpayment's parked credit — or one still holding a split on a receivable or a payable: a share that settles another record, an orphan an unpost loosened, or a share not linked to its invoice yet. One deposit covering two invoices is the plain case: unapplying the first must not open the second's share, whether or not that second invoice has been linked. A split spent out of an owner's credit holds it back too, because spending takes the balance off to record that the currency went, which says nothing about how much of it had been sold beforehand.

**A vendor bill is unlinked the same way**, with `--bill`; everything above holds, with the payable in place of the receivable and the signs the other way round — a bill's settlement is positive on the payable where an invoice's is negative on the receivable, so a +100.00 USD split becomes +140.00 CAD and not −140.00. `--by-guid` reads the id argument as an invoice or bill GUID, for the legacy books where two records share an id. Selecting among several payments is `--txn <guid>`, repeatable, or `--all`; omitting both on a record with several is an error rather than a guess, and the refusal lists the guids to choose between.

```bash
gnucash-plaintext unlink ledger.gnucash BILL-2026-001 --bill --to "Assets:Due From Director"
```

**Either command takes either kind of payment.** `unapply-payment` is the same operation under the name for a payment this tool created, and neither refuses the other's case, because nothing in the book says which one you have: a bank entry reads as no transaction type at all until a `payment:` block names it and `P` afterwards, which is exactly what GnuCash stamps on a payment its own machinery creates. Both end in the same place — the split off the receivable and out of the lot, the record owing again — so pick the name that describes what you did.


Compared to the re-import path:

| | Re-import (`posted: { ... }` → `posted: none`) | `unpost-invoices` / `unpost-bills` |
|---|---|---|
| Reads .txt? | Yes — directive entries replace existing | No |
| Entry GUIDs | Preserved when only the posted block toggles; otherwise rebuilt | Always preserved |
| Use when... | The .txt is your source of truth and may also edit fields | The .txt is stale/absent and you only want the unpost |

#### Listing orphan bank-side payments: `find-orphan-payments`

After a series of unposts, the book may have payment-class bank transactions whose AR/AP-side split's lot is no longer attached to any invoice or bill — orphans. The live `unpost-invoices` / `unpost-bills` flow warns about each orphan it's about to create, but if those messages were missed (a prior session, an inherited book, etc.) the orphans accumulate silently and cause the re-pay-after-unpost duplicate-bank-balance trap.

`find-orphan-payments` scans the book and lists every orphan with its GUID, date, amount, currency, the customer/vendor it was originally paying, and the split memo. One row per orphaned payment, not per transaction: a deposit whose portions settled two records, both since unposted, holds two orphans and each is its own row, with its own owner read from its own split. The figure is named against the account it is *of* — on a USD invoice settled out of a CAD bank that is the receivable, and the bank it was paid through is named on the line below. Totals per account at the end. Read-only — the command never deletes or modifies anything; the user picks the cleanup path per orphan.

Each row also prints the evidence it was classified on, and prints only what actually held: the engine's `xaccTransGetTxnType(tx) == 'P'`, the `txn_type: P` a previous export wrote, the `orphaned_by_unpost` note this tool writes on the split, and where the owner came from — the split's own lot, `gncOwnerGetOwnerFromTxn`, the exported `owner:` line, or a sibling orphan's lot on the same transaction.

An overpayment is not an orphan. A payment larger than its invoice leaves the invoice settled and the rest in a credit lot, which `find-prepayments` lists. On a book that `unpost-invoices` or `unpost-bills` did not unpost — one GnuCash unposted itself — a payment is listed when its lot was an invoice's. Unposting empties the lot's `gncInvoice` slot and leaves it there, and a credit lot never has one (CLAUDE.md finding 10). An employee's expense voucher is listed like a bill, under its owner.

```bash
# Whole-book sweep:
gnucash-plaintext find-orphan-payments ledger.gnucash

# Scope to a single customer (matched on the owner resolved for each row):
gnucash-plaintext find-orphan-payments ledger.gnucash --customer C001

# Scope to a single vendor (bill-side orphans):
gnucash-plaintext find-orphan-payments ledger.gnucash --vendor V001
```

Exit code 0 whether or not any orphans are found — the command is informational. A clean book reports `No orphan bank-side payment transactions found.` and exits 0.

Cleanup options the command points at, per orphan:

  a) `gnucash-plaintext delete-transactions <book> --by-guid <guid>` — drop the orphan (with a plaintext backup written), then re-import the invoice/bill with a fresh `payment:` block.
  b) Re-import the invoice/bill with a `payment:` block stating `txn_guid: "<orphan-guid>"` — links the existing bank tx into the new posted lot (Q-004).

Option (a) is withdrawn for a GUID whose transaction holds money beyond the row listing it — another orphan on the same transaction, or a portion nobody has claimed yet — because deleting is by transaction and would take that with it. Those GUIDs are named at the end; where *every* GUID in the listing is one, the option is not offered at all. Option (b) moves a single split and is always available.

Detection criteria (so the user can trust the result). A transaction is examined when **either** reading answers: it is payment-class — `xaccTransGetTxnType(tx) == 'P'`, or the `txn_type: P` a previous export wrote — **or** one of its splits holds the `orphaned_by_unpost` note this tool writes on every split it is about to orphan. Either alone is enough, and the second is what finds a settlement attached by linking an existing bank transaction (`txn_guid:`), which is not payment-class and holds no owner backref: before the note existed such a settlement was listed by nothing at all. The note is needed because nothing in the book itself distinguishes the two shapes — unposting leaves the lot on the account, live and owner-attached, exactly like an owner's parked credit (CLAUDE.md finding 10).

Within an examined transaction, every marked split is reported as its own row. Where none is marked — a payment-class transaction on a book unposted by a version of this tool that predates the note — the row is the first AR/AP-side split whose lot has no invoice or bill attached. So a pre-note book lists what it always did; what it cannot do is separate a bank-paid orphan from an owner's credit on the same transaction, and unposting such an invoice again marks it.

Each orphan is pinned to a specific customer/vendor, though not to a specific invoice, since the lot → invoice link is destroyed by unpost.

#### Deleting unposted invoices/bills: `delete-invoices` / `delete-bills`

Hard-delete an unposted customer invoice or vendor bill by ID (or GUID
with `--by-guid`). Refuses posted records — to delete a previously
posted record, run the two-step:

```bash
gnucash-plaintext unpost-invoices ledger.gnucash INV-2026-001
gnucash-plaintext delete-invoices ledger.gnucash INV-2026-001
```

The explicit two-step keeps the destruction of the posting transaction
(and the orphaning of payment splits) under its own command rather
than as a silent side effect of `delete-*`.

```bash
gnucash-plaintext delete-invoices ledger.gnucash INV-DRAFT-001
gnucash-plaintext delete-bills    ledger.gnucash BILL-DRAFT-001 BILL-DRAFT-002
gnucash-plaintext delete-invoices ledger.gnucash --by-guid 9f14a498cc894d50931f855a9a31d594
```

Per-record output mirrors `delete-customers` / `unpost-invoices`:

```
INV-DRAFT-001 (abc123…): deleted
INV-POSTED-002 (def456…): failed — posted; run unpost-invoices first, then delete-invoices
INV-MISSING: not found
INV-DUPLICATE-ID: failed — multiple records share this id; rerun with --by-guid
```

Exit code 1 if any record was not found, was posted, or had a duplicate
id; successful deletes are still saved.

In all cases the importer first verifies that the directive's identity
agrees with whatever's already in the book. The following are caught
with a clear error rather than silently doing the wrong thing:

- the directive's `guid:` resolves to a record whose `id` (or name, for
  tax tables) doesn't match — refusing to silently rename, since
  invoices may reference the old id
- the directive's `guid:` is unknown but its `id` is taken — refusing
  to rebuild because we cannot assign the new guid without overwriting
  the existing record
- the book already contains multiple records with the same `id` —
  legacy data needs cleanup in the GnuCash GUI before re-import
- an invoice/bill cross-reference has both `customer_id` (or
  `vendor_id`) and the matching `_guid` field but they resolve to
  different records
- the requested guid is already used by a different entity type
  (transaction, account, customer, vendor, tax table) — GnuCash GUIDs
  are unique book-wide

### Reconciling invoice and bill payments with a bank feed

#### Pay by linking the bank's own transaction, and import with `--atomic`

This is the recommended way to record a payment, and to correct one:

1. Import the bank statement's lines as transactions. A line nobody has identified yet goes to a suspense account, such as `Assets:Due from director`.
2. Once you know what a line paid, export the book, keep the export, and book the line: move its split to the receivable's or payable's account, and state the line's `txn_guid:` and `txn_split_guid:` in the invoice's or bill's `payment:` block.
3. Import the file with `--strategy update --include-business-objects --atomic`.
4. To undo the booking, import the export you kept, the same way. To book it again, import the export taken after the booking.

The bank transaction is then the one record of the money, and the file states the whole of it. An undo is one import of a file you kept, and `--atomic` checks the book the file leaves, whatever order its blocks are applied in (see `--atomic` under [Import plaintext transactions to GnuCash](#import-plaintext-transactions-to-gnucash)).

Two other ways are still supported, and not recommended with `--atomic`:

- **A `payment:` block with no `txn_guid:`.** GnuCash's `ApplyPayment` makes a new bank transaction for it. When the bank statement is imported too, the same money is then in the book twice.
- **`unapply-payment` and `unlink`.** Each writes to the book on its own, outside any file. A booking undone that way cannot be put back by importing the export taken after it, since the file does not hold what the command did. Use them on a book whose earlier export nobody kept.

When a bank feed (QFX, CSV, HTML) is imported **before** the matching invoice or bill, you can link them without creating a duplicate bank entry using `txn_guid:` in the `payment:` block. An exported `payment:` block always names the money it refers to, so the importer can deterministically rebuild the same bank-tx-to-invoice routing in a fresh book — with `txn_guid:` and `txn_split_guid:` for a payment of one settling split, and with a `Transaction` block for one made of several:

```
payment:
  bank_account: "Assets:Bank"
  txn_guid: "317c8ae6e0084c33951d052b9f1b9f23"
  txn_split_guid: "b6b63193116644cbb33cd72b53980011"
```

Use `find-transactions` to look up the GUID:

```bash
gnucash-plaintext find-transactions ledger.gnucash \
    --account "Assets:Bank" --date 2026-01-15 --amount 500
```

The importer looks up the existing bank transaction by `txn_guid:`, finds the AR-side split whose guid `txn_split_guid:` states, and attaches it to the invoice's posted lot in-place — no new transaction is created and all original bank metadata is preserved. The block's `account:` (or `bank_account:`) has to be an account that transaction has a split on. Where the book holds the transaction and it has no split there, the import is refused before anything changes, stating the account and the transaction: the file and the book disagree about where the money went, and nothing an import does makes them agree.

**The block states the amount the split holds.** A split already on the invoice's receivable (or the bill's payable), stated by `txn_split_guid:` with no `prepayment:` beside it, is attached whole, so `amount:` has to be what it holds, and a block stating another figure is refused, stating both. Accepted, it would mean two things: in the book holding the transaction the invoice is paid what the split holds, and in a book that never held it the payment is entered from `amount:`. An export states the split's own amount. A block with `prepayment:` is not weighed this way: its `amount:` states what moved through the bank, and its `prepayment:` is weighed against the transaction's other receivable splits, the ones the block does not apply.

`txn_split_guid:` is optional in a file (the importer falls back to the iterative linking mechanism that walks the bank tx's counter-splits in plaintext order). It is emitted on export for every payment of one settling split, so those round-trips are order-independent and unambiguous. A payment made of several settling splits is written as a `Transaction` block instead and states neither key — see [One payment made of several splits](#one-payment-made-of-several-splits).

**A `txn_guid:` that names nothing has two readings**, and the block cannot tell them apart on its own: an invoice being rebuilt into a fresh book, where the bank transaction genuinely is not there yet, and a link against the book that holds it, where the guid is simply mistyped. The first has to go through — a printed invoice states the guids of the book it came from precisely so that book relinks rather than paying twice, and it still has to be readable elsewhere. The second must not: recording the payment from the block enters money that has already moved.

What separates them is the book. Where the block's own `date:`, `amount:`, direction, account and `memo:` describe a transaction the book already has, the money is here and the guid is wrong, and the run is refused — naming that transaction, its guid, and the invoice it already settles, so you can either correct the guid to it or drop `txn_guid:`. A rebuild into a book that never held the money matches nothing and is untouched.

Two payments can agree on every one of those fields, and then nothing in the file tells them apart: one customer with two invoices for the same figure, paid on the same day into the same account, with the same memo on both bank splits. Write a `memo:` of its own on the second — describing the movement is what a memo is for — and both import. Between two *different* owners the check never fires, because the remedy it offers does not exist there: one customer's receipt cannot settle another's invoice, so a match across owners can only be coincidence.

#### One bank transaction covering multiple invoices or bills

When a single bank deposit covers several invoices (or one cheque pays several bills), each invoice's `payment:` block names the same `txn_guid:` and its own `txn_split_guid:` — pointing at the specific AR/AP-side split that belongs to that invoice. The bank tx itself is emitted once as a standalone `*` transaction with `guid:` and per-split `guid:` so the per-invoice references resolve cleanly:

```
2026-05-15 * "Acme — wire covering INV-A/B/C"
  guid: "31f0b8e6c5a14df8b29a4d8e9c3471f2"
  Assets:Bank 400.00 CAD
    guid: "f3c561adfe1c4296bd6ed114773b7518"
  Assets:Accounts Receivable -100.00 CAD
    guid: "b6b63193116644cbb33cd72b53980011"
  Assets:Accounts Receivable -120.00 CAD
    guid: "67550ad77789476eb9dcd30982cffde7"
  Assets:Accounts Receivable -180.00 CAD
    guid: "aa746aa94e1d48118ec16d0fc31479d6"

invoice "INV-EX-A-100"
  ...
  payment:
    bank_account: "Assets:Bank"
    txn_guid: "31f0b8e6c5a14df8b29a4d8e9c3471f2"
    txn_split_guid: "b6b63193116644cbb33cd72b53980011"
```

The same `txn_guid:` appears on the other two invoices' payment blocks, each with its own `txn_split_guid:`.

#### One payment made of several splits

The mirror of the shape above: one transaction settling **one** invoice with more than one receivable split — two tranches of a wire, two lines entered separately. The money arrived once, so it is one payment and one block. Which splits are this record's is said with a `Transaction` directive and a `PaymentSplit` child per split:

```
	payment:
		date: 2026-02-27
		amount: 100
		account: "Assets:Bank:USD"
		Transaction "5e6f708192a3b4c5d6e7f80912233445"
			PaymentSplit "708192a3b4c5d6e7f809122334455667"
			PaymentSplit "8192a3b4c5d6e7f80912233445566778"
```

Splits are children of the transaction they belong to, which is where a split lives everywhere else in this format. These are directives rather than keys, and capitalised, which is what tells them from the lower-case keys of the block they sit in and from an account path opening a split line. A directive repeats natively — the parse loop appends a child per recognised line — and a key cannot: `key: value` is a dict assignment, so a key stated twice keeps the last.

`amount:` on such a block is **the sum of the splits it applies**. Read into a book that never held the transaction, the guids resolve to nothing and the payment is entered from the block, so stating one split's share would enter 60 for money that moved 100.

`txn_guid:` and `txn_split_guid:` are unchanged for a payment of one settling split, which is nearly every settlement and what every export so far emits. Where a block states both spellings the `Transaction` decides, and the run says the keys went unread.

Refused, each before anything moves:

- **a `PaymentSplit` that is not under a `Transaction`**, or a **`Transaction` that is not under a `payment:` block** — either names a split of nothing, and a line the file states and the run ignores is what every other unread line here is refused for;
- **a `Transaction` naming no `PaymentSplit` at all.** Its children are what it is for; childless it says only what `txn_guid:` says, and is then read by nobody;
- **two `Transaction` blocks under one payment.** One payment is one transaction — money that arrived twice is two payments, and the format spells that as a block each;
- **the same `PaymentSplit` named twice.** A split settles a record once, so naming it again claims a settlement the transaction does not hold;
- **a `PaymentSplit` on an account a settlement cannot be taken from**, where the block has more than one. Three kinds of account can be: this record's own receivable, or a bill's payable; an account money passes through — a bank, cash, an asset, a credit card, a plain liability; and, for a bill alone, an account the bill's own posting books. Anything else is refused. So is the split on the account `account:` states, whichever kind that account is: that is the side the money moved through, its guid is on the transaction, and it is the likeliest one to reach for. A block with exactly one `PaymentSplit` is read like `txn_guid:` + `txn_split_guid:` and takes that spelling's checks instead — the sign check that catches the bank side, and the account and commodity checks below;
- **the splits applied coming to more than the record still owes.** The block claims every split under it, so what is over is not a settlement but the owner's credit — leave it out and declare it with `prepayment:`;
- **a `PaymentSplit` for a split already in a lot** — somebody's settlement, or an owner's parked credit, which taking would leave short with every figure still balancing. Not one this record's own unpost abandoned, and not one already settling this very record. Stricter than `txn_split_guid:` on purpose: a single split's guid there spends a credit deliberately, while a block applying several says which of them settle this record rather than which credit to spend;
- **a `Transaction` beside `from_credit:`.** There is no grouped spelling of a credit block: a credit names what it spends with `txn_guid:` and `txn_split_guid:`. A `prepayment:` sits beside a `Transaction` block like any other, and is weighed against the receivable splits of the transaction the block does **not** apply — a residue is the payment's, not any one split's. On a printed invoice it is the only place a residue can be stated at all, that invoice having no transaction section for a `lot_owner:` line, so a payment made of several splits beside a residue stays one block and says what was left over.

#### Link a transaction whose split is not on the receivable yet

The split that settles an invoice may be sitting anywhere the bookkeeper put it while working out what the money was for — `Assets:Due From Director`, a suspense account, an `Imbalance` line. Name it and it becomes the settlement, whether or not it is in the invoice's own currency:

```
	payment:
		date: 2026-02-27
		amount: 100
		account: "Assets:Bank:USD"
		txn_guid: "5e6f708192a3b4c5d6e7f80912233445"
		txn_split_guid: "708192a3b4c5d6e7f809122334455667"
```

**Where the split `txn_split_guid:` states is in another currency than the invoice, the figure on it is not the settlement.** GnuCash quotes an entry in a currency both sides can be expressed in, so 100.00 USD received into a USD bank and booked against a CAD account makes the entry CAD and leaves 139.00 CAD on that split, at whatever rate applied that day. Both numbers are an artefact of the account it sits on and neither survives it being replaced. The settlement is **what the bank received**, and that is what is read: the split is moved to the receivable's account and restated from the bank side, and the transaction is requoted in the invoice's currency. No rate is asked for, because nothing converted.

**That restatement works only where the bank split is in the invoice's own currency.** Then the bank figure *is* the settlement and nothing has to be converted. Where the two differ the payment genuinely converts, only the payer knows at what rate, and nothing in the transaction states one — so it is refused rather than guessed at.

**Where that split is already in the invoice's currency, it states the settlement** and is left alone. That is the commoner shape, and also what a foreign *bank* leaves behind: a USD split behind a CAD bank holds 100.00 USD and its own CAD value, both written rather than inferred. Such a split only changes account; its figures and the entry's quote stay as they are.

Naming only `txn_guid:` reaches the same place where the transaction has exactly one side that is not the bank.

Refused, each before anything moves, so a refused file has changed nothing:

- an `account:` matching no split of the transaction — the settlement is read from the split that received the money, so not finding one would take the figure from somewhere else with nothing saying which;
- **anything in the entry besides the bank split and the one being placed, where the settlement has to be read off the bank.** A bank crediting 100.00 and keeping a 5.00 fee against a 105.00 receivable is either a customer who paid 105 with the fee borne here, or one who paid 100 with the fee theirs, and the book records neither — so the file is asked for the amounts. Where the split being placed is in the record's own currency it has already said which: it states the settlement outright, nothing is inferred from the bank, and a fee beside it is accepted;
- **a bank in a different currency from the receivable**, where the settlement genuinely converts and only the payer knows at what rate;
- several splits applied with **one or more** parked in another currency. Only a payment that applies a single split restates it from what the bank received, and dividing a settlement between several would need a ratio the book does not state — so one foreign split among them is enough to refuse;
- a split already in a lot — it is somebody's settlement or credit, and taking it would leave that one short with every figure in the book still balancing. Not one this record's own unpost abandoned, and not one already in this record's own lot, which is what re-importing an export points at;
- **a split on an account that is not one money passes through.** What may be applied is this record's own receivable or payable — the settlement as it stands — or a split on an asset, bank, cash, credit-card or liability account, waiting to be identified. Income, expense and equity are the other side of what the entry already records, so moving one to the receivable would take a sale out of the P&L with every figure still balancing — or, on a bill, an expense off it and onto the payable. **Unless it is a bill, the bill posts to that same account, and the account is neither income nor equity** — see "Link an existing expense transaction to a bill payment" below for what that supports. Every refusal here states the record's own account, which for a bill is the payable and not a receivable its book has not got;
- **a split whose account holds units rather than a currency** — a fund, a stock, anything a commodity is quoted in. A settlement is restated in the record's own currency, so moving one would write 100.00 USD over the 1.000 units that stood there. This is asked of the account's *commodity*, not its type: `type: Asset` may hold a fund, and it is refused just as a Mutual Fund account is.

Both spellings are refused alike — the split's own guid, in `txn_split_guid:` or in a lone `PaymentSplit`, and its transaction's guid alone in `txn_guid:`, which reaches the same split.

#### Link an existing expense transaction to a bill payment

A supplier is often paid before the bill is posted, so the only entry available at the time puts the cost straight on an expense account:

```
2026-02-10 * "Director paid the supplier"
	Expenses:Supplies:USD 100.00 USD
	Assets:Due From Director USD -100.00 USD
```

The other side may be an **asset** (a director's loan account, a bank), a **liability** (the company card), or **equity** (the owner put the money in). Post the bill afterwards and the cost is booked a second time as `DR Expenses / CR A/P` — so that expense split is now a second copy of the bill's own line.

Apply it as the settlement and it moves to the payable:

```
  payment:
    date: 2026-02-10
    amount: 100
    account: "Assets:Due From Director USD"
    txn_guid: "aa11bb22cc33dd44ee55ff6677889900"
    txn_split_guid: "bb22cc33dd44ee55ff6677889900aa11"
```

The bill is settled, and the cost is recorded once — by the bill's own posting rather than by the transaction that predated it. `account:` is the account the supplier was paid from, which here is the director rather than any bank.

Supported:

- the split must sit on an **expense account this bill posts to**. A bill posts to A/P and to the expense account of each of its entries, so this holds whenever the transaction recorded the cost where the bill records it. A split on an expense account the bill does not post to is somebody else's cost, and stays refused;
- that account may be in **another currency** than the bill — a Canadian company paying a US vendor records the cost in CAD while the bill and its payable are USD;
- the transaction may have **more than two splits**. One transaction paying two suppliers is linked one bill at a time, each bill applying its own split;
- **tax**: record the whole payment as one expense split, `DR Expenses:Supplies 113 / CR Credit Card −113`, and the bill's posting separates it into 100.00 of cost and 13.00 of GST. If you recorded the tax separately when you paid, apply both splits with a `Transaction` block (below);
- **overpayment**, with `txn_guid:` alone: pay 150.00 against a bill owing 100.00 and state the rest with `prepayment: 50`. That spelling divides the split, exactly as it does when the split sits on a bank account. Stating `txn_split_guid:` as well refuses an overpayment instead, because a single split's guid divides nothing;
- **bills only**, and the split must be on neither an income nor an equity account. A bill's own line can be booked to either, so being a bill does not make the split a cost: a vendor rebate is income, and capital put in is equity. Equity is still a payment account — that is the side `account:` states, which never moves;
- **not a posting transaction.** Posting a bill records what is owed: its two splits are the debt and the cost, and neither one pays anything. Its expense split otherwise passes every check here, and applying it would empty the expense account, settle the bill, and move no money — so `txn_guid:` is refused when it is the guid the export prints as `posted_txn_guid:` a few lines above. Any bill's posting, not only this one's: where two bills post to the same expense account, one bill's posting suits the other exactly.

**Applying more than one split of the transaction.** A bill with a separate tax entry posts to the expense account and the tax account. If the payment recorded the tax separately, it has a split on each, and both are the bill's:

```
  payment:
    date: 2026-02-18
    amount: 113
    account: "Liabilities:Credit Card USD"
    Transaction "ccddeeff00112233445566778899aabb"
      PaymentSplit "ddeeff00112233445566778899aabbcc"
      PaymentSplit "eeff00112233445566778899aabbccdd"
```

Both become splits on the payable and come to the 113.00 the bill owes.

A `Transaction` block may apply more than one split on an **invoice** too, where each is money waiting to be identified — an arrival recorded as two suspense splits settles one invoice. The expense rule above is the bill's: a cost is only this bill's where the bill posts to that account, whereas money in a suspense account is movable whichever record it turns out to settle.

**An account the bill posts to may not be left out whole.** Apply the cost split alone and the tax split stays on the tax account, beside the 13.00 the posting put there — the same tax recorded twice. That is refused, and the refusal states the account, what the bill posts there, what the transaction holds there, and how to write the payment.

Each account the bill's posting books is asked one question: does the payment apply anything on it? A part payment answers yes and is allowed — 60.00 paid toward a bill owing 100.00 leaves 40.00 owing, whatever else sits on that account. So does one transaction paying two suppliers, each bill applying its own split. Accounts are all this compares, so it can go no further: another supplier's split and an unpaid remainder of this bill's cost look the same.

#### Import order guarantee

A single `import --include-business-objects` call processes directives in this order:

```
accounts → company → customers/vendors/taxtables → standalone transactions → invoices/bills
```

The `company` block is the book's own, not a business object, so every import applies it, with or without `--include-business-objects`. Without the flag the order is `accounts → company → standalone transactions`, and customers, vendors, tax tables, invoices and bills are not imported.

Standalone transactions are created (with their declared `guid:` on both the transaction and each split) **before** any invoice or bill is processed, so the `payment:` blocks' `txn_guid:`/`txn_split_guid:` references always resolve in the same import call — no two-step import needed, even for a fresh book.

#### What order an export writes transactions in

A ledger states transactions in the order the book keeps them, which is GnuCash's own and the one every register shows: the posted date, then `num` where the transactions have one, then when each was entered, then the description, then the guid. Two transactions of one day are ordered by the `num` you write on them, then by the moment each was entered.

With one exception, which is about the file rather than the book: **a transaction holding a cost basis is stated above any transaction that draws on it.** `cost_basis_split_guid:` is resolved as each block is applied, so a sale whose cost basis the file states further down is refused with "matches no split in the book", and one stating that cost basis by its position is refused before any of the file is applied. Two transactions of one day entered at the same second, one a deposit and one a fee drawn on it, are in fee-first order by description, and written in that order the ledger would not rebuild the book it came from.

The exception does not ask which of the two is dated first, so a cost basis dated *after* the sale drawn on it — a mistyped date — is stated above the sale, and the file goes out of date order to stay readable. Where two transactions draw on each other no order reads back, and the book's own is written. A running balance is unaffected either way: `--with-balance` states a figure as at a date, added up over the book in its own order.

`export-transaction --guid` and the undo copy `delete-transactions -o` writes follow the same rule, whichever order the guids are passed in.

See **[docs/comprehensive-roundtrip-example.md](docs/comprehensive-roundtrip-example.md)** for the canonical end-to-end roundtrip walkthrough — a single source book exercising every plaintext surface (accounts, customers, vendors, tax tables, invoices and bills, all payment shapes: cash, a linked bank transaction, overpayment with prepayment credit, credit consumption via `auto_apply_credit`, and the multi-invoice-one-bank-tx shape) exported and re-imported into a fresh book with semantic identity preserved down to per-split GUIDs. And **[docs/invoice-payment-reconciliation.md](docs/invoice-payment-reconciliation.md)** for the bank-feed-first workflow, error reference, and the invoice-first alternative, plus **[docs/bill-payment-reconciliation.md](docs/bill-payment-reconciliation.md)** for the vendor-bill (Accounts Payable) side — partial payments, vendor credits, detection, and `unapply-payment` corrections.

#### Cash-basis sales (Q-018)

For cash-basis tax filers who want each sale's posted date to match the cash-receipt date, the workflow is the bank-feed-first pattern with three constraints: `posted.date == payment.date == bank-tx.date`, a single `payment:` block stating `txn_guid:` + `txn_split_guid:` to link the existing bank tx, and an optional `cash_basis: #True` line on the invoice header as a tax-method KVP. The flag is descriptive (purely a label for the issuer's tax filing — partial / installment payments are still allowed alongside it) and does not expose the tax-method classification in customer-facing rendering. For invoices that are issued but not yet paid, setting `cash_basis: #True` on an unposted invoice renders an **UNPAID** badge instead of DRAFT, and an optional `due_date: YYYY-MM-DD` header field supplies the customer-facing due date. See **[docs/invoice-payment-reconciliation.md § Cash-basis sales](docs/invoice-payment-reconciliation.md#cash-basis-sales-q-018-same-day-post--pay)** for the worked example.

### Retiring customers and vendors (archive)

Use `archive-customers` or `archive-vendors` to soft-hide one or more
entities by setting them inactive (`SetActive(False)`). Archived entities
are hidden from the GnuCash UI but remain in the book with all their invoice
and bill history intact. The `active: false` field is preserved on export and
restored on import.

```bash
# Archive one or more customers
gnucash-plaintext archive-customers mybook.gnucash CUST-001 CUST-002

# Archive one or more vendors
gnucash-plaintext archive-vendors mybook.gnucash VEND-001
```

Per-ID status is printed for every ID requested. Each line shows both
the user-facing id and the matched record's GUID so you can correlate the
output with whatever you have on hand:

```
CUST-001 (9f14a498cc894d50931f855a9a31d594): archived
CUST-002 (b02d3aa7df3a4f0a8e7c1cda5e88a3a1): archived — 5 invoice(s) linked
CUST-003 (47b9c5e0b7e44b53b4d9f2c8e1e8a3b1): already archived
CUST-004: not found
```

The "not found" line has no GUID because no record was matched.

The linked invoice/bill count is informational — archiving always succeeds for
a found, currently-active entity. Exit code 1 if any ID was not found or
already archived.

#### Addressing by GUID instead of customer/vendor number

Both `archive-customers` and `archive-vendors` accept a `--by-guid` flag.
With it set, positional args are interpreted as GUIDs (32-char hex, with or
without UUID hyphens) instead of customer/vendor numbers. The output format
is the same `<id> (<guid>)` regardless of which form you used as input:

```bash
gnucash-plaintext archive-customers mybook.gnucash --by-guid \
    9f14a498cc894d50931f855a9a31d594
```

```
CUST-001 (9f14a498cc894d50931f855a9a31d594): archived
```

Use this when you have an entity's GUID (e.g. parsed from an exported
plaintext file) and don't want the extra ID-lookup step. Mixing GUIDs and
numbers in one invocation isn't supported — pick one form per call.

A malformed GUID (e.g. wrong length, not hex) is rejected up-front with a
clear error rather than producing a confusing "not found".

### Deleting customers permanently

`delete-customers` hard-deletes a customer from the book. This is irreversible.
**Archiving is almost always the better choice** — it preserves all invoice
history and can be undone by re-importing the record without `active: false`.

Use `delete-customers` only for customers created by mistake that have **never
had any invoices created for them**. Deletion is blocked if any invoices
exist (paid or unpaid, posted or unposted):

```bash
gnucash-plaintext delete-customers mybook.gnucash CUST-001 CUST-002
```

To clean up a customer whose only invoices were also mistakes, drop the
invoices first with [`delete-invoices`](#deleting-unposted-invoicesbills-delete-invoices--delete-bills)
(running `unpost-invoices` first if any were posted), then re-run
`delete-customers`.

```
CUST-001 (9f14a498cc894d50931f855a9a31d594): deleted
CUST-002 (b02d3aa7df3a4f0a8e7c1cda5e88a3a1): failed — cannot delete, 3 invoice(s) linked
CUST-003: not found
```

Exit code 1 if any ID failed or was not found.

`delete-customers` also accepts `--by-guid` to address records by GUID
(same semantics as `archive-customers --by-guid` above):

```bash
gnucash-plaintext delete-customers mybook.gnucash --by-guid \
    9f14a498cc894d50931f855a9a31d594
```

> **Note:** Vendor deletion is not supported. GnuCash's vendor entity does not
> persist correctly through the XML backend when `Destroy()` is called — the
> vendor reappears after save/reload. Use `archive-vendors` instead.

### Print an invoice (PDF, HTML, or plaintext)

Generate a PDF for any posted invoice:

```bash
gnucash-plaintext print-invoice mybook.gnucash INV-2026-001 -o invoice.pdf
```

> **Needs Guile, and for PDF, WebKit.** GnuCash's own report draws the invoice and that report is Scheme, so a `libguile` has to be installed — most distributions pull it in with `gnucash` itself, but Fedora and openSUSE do not, and there `dnf install guile` / `zypper install guile` is the fix.
>
> **A PDF is laid out by WebKit, the engine GnuCash's own Print Invoice button prints with**, so a printed invoice is the one GnuCash prints rather than a second engine's reading of it. The difference is not cosmetic: GnuCash's report writes its table borders as HTML-4 presentational attributes (`border`, `cellpadding`, `bgcolor`), which WeasyPrint does not implement — measured on one invoice, 97 rectangles painted against none, so a printed invoice had no lines round anything. The sheet follows the machine's locale, as GnuCash's own does: A4 in most of the world, US Letter under `en_US` and `en_CA`. WebKit's library comes with GnuCash; its Python bindings and an X server for it to draw into do not:
>
> ```bash
> apt install python3-gi gir1.2-webkit2-4.1 xvfb xauth   # Debian, Ubuntu (4.0 on the older ones)
> dnf install python3-gobject webkit2gtk4.1 xorg-x11-server-Xvfb xorg-x11-xauth
> zypper install python3-gobject typelib-1_0-WebKit2-4_1 xorg-x11-server-Xvfb xauth
> pacman -S python-gobject webkit2gtk-4.1 xorg-server-xvfb xorg-xauth
> ```
>
> None of that is needed for `--format html`, which still wants Guile because GnuCash's report draws the invoice. `--format plaintext` wants neither: it is written here from the book's own objects, no report and no layout engine. A missing piece is reported by name rather than as a traceback.
>
> **The invoice is drawn with the GnuCash settings on the machine printing.** GnuCash reads a user configuration at startup — stylesheet settings, and every report configuration saved from a report's options dialog — and `print-invoice` reads the same files before rendering. A stylesheet customised in GnuCash therefore applies to `print-invoice` as well, and a report configuration holding a customised CSS is drawn by `--report "<the name saved under>"`, with the options held in the configuration. A machine that has never run GnuCash prints at GnuCash's defaults.
>
> Those files are Scheme, and reading them evaluates them — which is how a saved configuration works at all. So printing evaluates whatever `stylesheets-2.0`, `saved-reports-2.4` and `saved-reports-2.8` hold under the printing account's GnuCash data directory (`$GNC_DATA_HOME`, else `$XDG_DATA_HOME/gnucash`, else `~/.local/share/gnucash`) — the reader's own files on a personal machine, and whatever that account holds on a shared build server. **`GNUCASH_PLAINTEXT_NO_USER_CONFIG=1` skips the read**, drawing at GnuCash's built-in defaults, which is where a run that wants the same invoice whatever home it has should stand. A file that will not parse is passed over with a warning naming it, rather than costing the invoice.
>
> **And with the report the book is set to use.** GnuCash 5 added a **Default Invoice Report** setting to File → Properties → Business. It decides the report GnuCash draws with when the Print Invoice button is pressed on an open invoice, and a book that has never had one set prints with the Printable Invoice. `print-invoice` reads the same setting, so a book set to a different report prints with that report here too, with nothing to repeat on the command line. GnuCash 3.8 and the 4.x line have no such setting, so a book holding one prints with it on a GnuCash 5 machine and with the Printable Invoice on an older one — with nothing said, because there is no setting there to report. A saved report configuration can be named there, which is how a customised CSS reaches a printed invoice. Two consequences follow, each written to stderr as it happens: an invoice drawn by a saved configuration takes the options held in the configuration, so the three switches below stay unset (a combined `Tax` figure in place of one row per tax account, where the configuration was saved with the detailed summary off); and a machine holding no such configuration — a build server, a colleague's laptop — prints with the Printable Invoice rather than refusing, a saved configuration being a file in the GnuCash the configuration was saved from. `--report` overrides the book for a single run.

`--format {pdf,html,plaintext}` selects the output format (defaults to `pdf`). **The PDF and HTML invoices are GnuCash's own.** With the setting above left alone they are drawn by GnuCash's **Printable Invoice** — the report its own Print Invoice button uses — so a printed invoice is the invoice GnuCash prints: its heading, its columns, its totals, its wording. `--report` and `--report-file` choose another report, a report written from scratch included; see "Changing a printed invoice means changing the report that draws it" below. Every supported version renders it, GnuCash 3.8 included; a Guile interpreter runs inside this process and is handed the book this process already has open.

What that means for the printed invoice: `Invoice #<id>` at the top left, the customer on one side and your company on the other, then Date, Description, Action, Quantity, Unit Price, Discount, Taxable and Total, and Net Price, one row per tax account, Total Price and Amount Due beneath. An unposted invoice is priced from its entries and marked "Invoice in progress…"; a paid one lists its payments and an amount due of zero. A bill is a vendor's invoice and is drawn by the same report, with the vendor as the invoice's owner.

Three of the report's own switches are set, and nothing else — and only on the reports listed under `--report` below, never on a report loaded with `--report-file`. Each shows a field this format states and GnuCash ships hidden, so an invoice printed from a ledger states what the ledger says: the invoice's `notes:`, the seller's `contact:` (which GnuCash prints as "Please direct all enquiries to …"), and the tax **per account**, so an invoice states GST and PST by name and by amount rather than adding them into a single `Tax` figure — a filer reclaims the one and not the other, and a Canadian invoice has to state the GST/HST amount, which their sum does not.

### Set the footer and the CSS of a printed invoice

`set-invoice-style` writes the two boxes GnuCash's report options show as **Display → Extra Notes** and **Layout → CSS**, without opening GnuCash:

```bash
gnucash-plaintext set-invoice-style book.gnucash --note "Payment due in 30 days"
gnucash-plaintext set-invoice-style book.gnucash --note ""          # no footer
gnucash-plaintext set-invoice-style book.gnucash --clear-note       # the report's own
gnucash-plaintext set-invoice-style book.gnucash --css invoice.css
gnucash-plaintext set-invoice-style book.gnucash --clear-css        # the report's own
gnucash-plaintext set-invoice-style book.gnucash --show             # what the book holds
```

Three states, and `--show` names each: a book saying nothing about the footer prints the sentence the report has, `--note ""` prints no footer at all, and `--note "…"` prints the text. `--clear-note` is the way back to the first — worth knowing before setting a footer on a localized build, where GnuCash's own default is translated and cannot be retyped.

**`--css` takes the whole stylesheet, not an addition to one.** GnuCash's `Layout → CSS` box holds the report's entire stylesheet and ships filled in — the line-item borders, the table widths, the padding resets, the `@media print` rule — and a file passed here replaces all of it, so a file holding one font rule prints an invoice with no borders. GnuCash's own dialog pre-fills the box, which is why editing there feels different. To start from what the report draws with, print with `--clear-css` and copy the invoice's `<style>` block:

```bash
gnucash-plaintext set-invoice-style book.gnucash --clear-css
gnucash-plaintext print-invoice book.gnucash INV-001 --format html -o invoice.html
# edit the <style> block out of invoice.html into invoice.css, change it, then:
gnucash-plaintext set-invoice-style book.gnucash --css invoice.css
```

The same `<style>` block is where a stylesheet already set on a book can be read back if the file it came from is lost — `--show` prints it too, under a `css:` header, which is for reading rather than for redirecting into a file.

The book keeps the footer and the CSS, so one book prints the same invoice from a laptop, a server or a build, and `print-invoice` and `print-bill` apply both settings alike. A book holding neither setting prints the footer and styling the report itself has — GnuCash's default footer reads "Thank you for your patronage!", and `set-invoice-style --note ""` removes the footer.

The footer and the CSS reach **whatever report draws the invoice**, GnuCash's own reports and a report loaded with `--report-file` alike: `set-invoice-style` wrote each setting onto the book, for every invoice the book prints. A book holding a setting therefore **wins over a saved configuration holding the same one** — a CSS set with `set-invoice-style` replaces the CSS saved into a report configuration, the book being applied after the configuration's options are generated. `--clear-css` takes the book's back off, leaving the configuration's. The three switches above work the other way round — `print-invoice` and `print-bill` set the switches, and only on the reports listed under `--report`.

**Neither is part of the plaintext format.** A ledger says what a book contains, and how an invoice is styled is not that: nothing exports them and nothing imports them, so two books differing only in styling export the same ledger. They are read and written by this command alone.

Every figure is in the **invoice's** currency: a USD invoice on a CAD income account states USD throughout, never the book's valuation of it.

**Multi-invoice selection (Q-017)**: `print-invoice` accepts any combination of positional IDs, glob patterns, a `--from`/`--to` date range, or a `--customer` filter:

```bash
# Several invoices combined into one PDF
gnucash-plaintext print-invoice mybook.gnucash INV-001 INV-002 INV-003 -o combined.pdf

# All Q1 invoices for one customer, one PDF per invoice in a directory
gnucash-plaintext print-invoice mybook.gnucash --from 2026-01-01 --to 2026-03-31 \
    --customer C-001 -o q1/

# Glob pattern, plaintext output to stdout
gnucash-plaintext print-invoice mybook.gnucash 'INV-2026-*' --format plaintext -o -
```

Output composition is `-o file.ext` (single combined file), `-o dir/` (one file per invoice), or `-o -` (stdout, plaintext only).

**Into a directory, each file is named after its invoice** — `INV-2026-001.pdf` — with two adjustments, because an invoice's id is free text and is being used as a file name:

* **a separator is replaced.** `2026/001` is an ordinary way to number an invoice, and it would otherwise address `q1/2026/001.pdf`, a directory nobody made. It is written as `2026-001.pdf`, in the directory you named. The same applies to anything that would point outside it.
* **a repeated id takes the invoice's guid.** GnuCash does not require ids to be unique, and two invoices sharing one used to mean one file — the second overwriting the first, while the run reported having written both. Both files are now written as `<id>_<guid>.pdf`; *both* take the guid, so neither is the one that quietly kept the plain name.

An id that is unique and holds no separator — which is nearly all of them — names its file exactly as it always did.

**Plaintext format (Q-017)**: `--format plaintext` emits the same canonical plaintext syntax used by `export` — with one line left out, an `entry:`'s `guid:`, and **informational** totals added — `entry_amount` and `entry_tax` per line, repeatable `breakdown:` sub-blocks showing which tax account got which dollar (audit-friendly for combined HST = GST + PST), and invoice-level `invoice_subtotal`, `invoice_tax_total`, `invoice_total`. The exporter never emits these (round-trip stays minimal); the renderer does. On re-import every one of them is asked of GnuCash again — what it makes the line worth and what it makes the invoice worth — and an invoice whose figures are not the book's is refused, with the field and both numbers. So a rendered plaintext file is its own tamper detection. A draft states all three totals too: they are computed from the entries, so an unposted invoice or bill has them before it has splits.

**A printed invoice states no line guids**, where an exported ledger writes one under every `entry:`. A printed invoice is read into books that are not the one it was printed from, and those hold the same invoice under guids of their own — so stating the source book's would make every line of the invoice a line the reading book has not got, and a posted invoice or bill there would be refused rather than matched. The printed invoice states the *invoice's* guid and its posting transaction's, which is what relinks a payment; a line's guid matches nothing a reader of the printed invoice can use.

**Free text of your own, without a template of your own.** GnuCash's printed invoice has no row for two things people want on an invoice, so two rows are added to it and nothing else:

* the **seller's** block, under your company's address: your GST and each PST registration number (GnuCash has no field for either — this tool keeps them in book options), followed by the book's `extra_text1:`, `extra_text2:` … lines;
* the **owner's** block, under the customer or vendor address: *their* `extra_text1:`, `extra_text2:` … lines.

The report builds its invoice in Scheme and has no template file to edit, so these go in as one more row of the block they belong beside — added to what GnuCash drew, never woven into how it draws it.

One key is one row of the block, so another line means another key. These are ordinary custom keys rather than a reserved list, so they are numbered from one without brackets — the brackets on an address mark a key the format itself owns. They print exactly as written; nothing is interpreted, so "a different website for wholesale customers" is something you write on the customer rather than a template you maintain:

```
company
  extra_text1: "Payment by e-transfer to pay@example.test"
  extra_text2: "Net 30"

customer "C-001"
  extra_text1: "Order through wholesale.example.test"
  extra_text2: "Account manager: Jane"
```

They are ordinary custom keys, so they export and re-import with everything else. Other custom keys are **not** printed: the seller's `fiscal_year_end:` and a customer's `credit_rating:` are the book owner's business, and the invoice goes to the other party.

#### Changing a printed invoice means changing the report that draws it

In rising order of effort:

1. **The book's own fields.** The company block comes from **File → Properties → Business**; the customer's or vendor's block comes from their address. Most of what people want changed is here.
2. **The two `extra_text` blocks above**, for what GnuCash keeps no field for at all.
3. **A different report GnuCash already ships.** `--report` takes the report's English name — `Printable Invoice` (the default), `Fancy Invoice`, `Easy Invoice`, `Tax Invoice` or `Australian Tax Invoice` — or a template guid, in either case and with or without `uuidgen`'s dashes. All five draw on every supported version:

   ```bash
   gnucash-plaintext print-invoice mybook.gnucash INV-2026-001 \
       -o invoice.pdf --report "Fancy Invoice"
   ```

   `Fancy Invoice` and `Easy Invoice` lay out the same company and client blocks as the default, so everything this tool adds to the seller's block comes with you — **your GST and PST registration numbers** and the `extra_text` lines — and each tax is still named and totalled separately.

   **`Tax Invoice` and `Australian Tax Invoice` have none of that.** They build their invoice from their own template with no such blocks, so an invoice printed with either states neither registration number, and they total tax their own way — a Tax Rate and a Tax Amount column per line, rather than a named GST and PST total. If you are invoicing in Canada, that invoice is missing something the CRA requires you to state. It still prints — the report is doing what it was written to do — but the run says on stderr that it could not place those lines, naming the first of them, so an invoice that lost your GST number does not leave silently.

   A report registers its **English** name, and GnuCash translates only when it draws its own menus — so a French GnuCash lists `Facture améliorée` for the report that is `Fancy Invoice` here. Naming a report by its guid works in every language.

4. **A report of your own.** `--report-file` loads a `.scm` before the report is looked up, so a file of yours calling `gnc:define-report` is registered by the time `--report` names it:

   ```bash
   gnucash-plaintext print-invoice mybook.gnucash INV-2026-001 \
       -o invoice.pdf --report-file my-invoice.scm --report "My Invoice"
   ```

   This is GnuCash's own extension point, not one invented here: your report is written the way every report GnuCash ships is written, runs in the same machinery, and works from GnuCash's GUI too if you install it there. Start from `invoice.scm` in GnuCash's report directory — `/usr/share/guile/site/*/gnucash/reports/standard/` on 4.x and 5.x, `/usr/share/gnucash/scm/gnucash/report/` on 3.8 — and `tests/fixtures/a_report_of_your_own.scm` is a minimal one to read first, including the one thing to know: the options API changed between 3.8 and 4.x, so a report meant to run on both asks `(defined? 'gnc-new-optiondb)` and declares its options either way.

   **If you copy one of GnuCash's, set a `report-guid` of its own in your report** — `uuidgen` prints one, in any case and with or without its dashes. Keeping the guid you copied is the mistake this warns about twice: registered under a guid GnuCash already has, your report is refused as a duplicate and never registers at all, so `--report` cannot find it by name; registered under that guid in another case, both answer to every spelling of it and `--report <that guid>` is refused as ambiguous. Use a name of its own for it too, unless you mean to select it by guid from then on: GnuCash accepts a report that reuses another's *name* — the guids differ, so both register — but two of them then answer to it, and `--report "<that name>"` is refused as ambiguous, for the report you copied as well as yours.

   A report loaded with `--report-file` is handed the invoice through the `General / Invoice Number` option, which `print-invoice` sets — a report lacking the `General / Invoice Number` option is refused by name, there being no way to tell a report without the option which invoice to draw. None of the display switches above reaches a report loaded with `--report-file`: `print-invoice` and `print-bill` set the three switches on the reports listed under `--report`, and the layout of a report loaded from a `.scm` file is decided by the `.scm` file.

   **What does reach a report loaded with `--report-file` is what the book holds**: a footer or a stylesheet set with `set-invoice-style` goes on whatever report draws the invoice, a report from a `.scm` file included. Both settings come from the book — `set-invoice-style` puts each one there, for every invoice the book prints — so a report declaring an option under one of the names the shipped reports use has the book's value written into it. Those names, every one of which is written:

   | setting | section / name |
   |---|---|
   | the stylesheet | `Layout` / `CSS`, and `Notes` / `Embedded CSS` |
   | the footer | `Display` / `Extra Notes`, `Notes` / `Extra Notes`, and `Notes` / `Extra notes` |

   Five pairs, because the invoice family and the Tax Invoice family disagree about both boxes and GnuCash 3.8 spells one of them lowercase. Put an option of your own under a section and a name outside that table — a `Display / CSS` is untouched, for instance — or take both settings off the book with `--clear-note` and `--clear-css` (`--note ""` is a setting rather than an absence; `set-invoice-style book.gnucash --show` prints what the book holds).

   The seller's and owner's blocks follow the report's layout rather than being required of the report. A report keeping `make-company-table` and `make-client-table` — the case for a report started from `invoice.scm` — has the registration numbers and `extra_text` lines added to both blocks, as on GnuCash's own printed invoice. A report laying the invoice out some other way has the numbers and lines left out, with no refusal and no warning, where GnuCash's own Printable Invoice would have been refused for the same absence. The layout belongs to the `.scm` file, and the numbers stay on the book (`Business/Company GST Number` and the `extra_text` keys) for the report to read.

   Keeping the block but not a table inside it — the seller written out as text, say — is the case in between, and the run says so on stderr rather than staying quiet: the rows go in at the end of the block's own table, so a block without one has nowhere to hold them. Nothing is refused and the invoice prints; you are told which lines it could not place.

So a field this format states that GnuCash's printed invoice has no row for — an unposted invoice or bill's `due_date:` is the one such case — prints only if your own report prints it. It round-trips through the ledger either way.

**The `action:` field** is optional, on an invoice entry and on a bill entry alike — one entry field, shown in the Action column of both windows. Omitting the line is equivalent to `action: ""` — the entry's action is set to empty. To keep a non-empty action such as `Hours` across re-imports, name it every time; an entry block is the full source of truth for its line, not a partial patch, for the reason stated below the table.

**Every other column those windows have**, optional in a file and always written by an export:

| key | where | what it is |
|---|---|---|
| `notes: "…"` | invoice, bill | the note on that line, beside the block's own `notes:` |
| `discount: 10` | invoice | the discount figure |
| `discount_type: percent \| value` | invoice | whether that figure is a percentage or an amount |
| `discount_how: pretax \| sametime \| posttax` | invoice | where the discount falls relative to tax |
| `billable: true` | bill | the line is to be re-billed to a customer |
| `billable_to: "C001"` | bill | which customer — GnuCash's chargeback project |
| `payment_type: cash \| card` | bill | how a billable line was paid |

A file naming none of them still imports: an entry GnuCash has never been asked about holds an empty note, no discount, `percent`, `pretax`, not billable, billable to nobody and `cash`, and those are what an entry written without the keys gets. An export states every one of them rather than leaving them out, so a ledger says what the invoice window and the bill window show, and a reader does not have to know which absent line stands for which default.

`billable_to:` takes a customer id — the same one a `customer` block declares — and an id the book has not got is refused by name rather than dropped. `billable_to: ""` is a line billable to nobody, which is what an untouched line holds. GnuCash also lets a line be charged back to one of that customer's **jobs**, and this format has no key for a job: a book holding one is refused by `export --include-business-objects` and by `print-bill --format plaintext`, naming the line, because writing the customer behind the job would read back as a customer chargeback and quietly change the book.

**A flag is written `#True` or `#False`** — the same `#` that marks `#None` and `#3/4`, and the only spelling that is actually a boolean. A bare `true` is the *string* `"true"`, which is why `taxable: True` once read as false and `placeholder: false` once killed the account it was on. Every writer here spells every flag that way, and there is a test over a real export that says so.

**Reading is looser, because a person writes the word they know**: `true`, `1` or `yes`, and `false`, `0` or `no`, in any case, are all read as the flag they look like, so a ledger a person wrote, or an earlier release wrote, imports unchanged. Any *other* word is refused, naming the key and both sets of spellings, rather than read as one or the other — `taxable: "maybe"` is a word an invoice keeps no trace of otherwise, since it decides the line's tax, every `breakdown:` block and the three totals, so an invoice printed afterwards agrees with itself and re-imports against a book that dropped the tax.

The flags are `taxable:`, `tax_included:` and `billable:` on an `entry:`, `accumulate:` on a `posted:` block, `credit_note:` and `auto_apply_credit:` on an invoice, `from_credit:` on a payment, `active:` on a customer or vendor, `closing:` on a transaction, `placeholder:` and `tax_related:` on an `open` block, and `cost_basis_force:` on a split.

**An `entry:` block describes the whole line**, which is the one place this format departs from "an absent key says nothing" — and it applies to every key of the block, `action:` included. An unnamed key means the default above, on a line being created and on a line being edited alike: a line comes out of an import holding what its block says and nothing it held before, so a block that stops naming `tax_table:` is a line with no tax table. The comparison that decides `unchanged` reads those same defaults, so a book that differs from them is reported rather than silently kept. Editing one field of a line means writing the rest of that line too — which is what an exported ledger already states.

A key belonging to the other kind of invoice is refused rather than passed over: `discount:` on a bill entry names a column GnuCash's bill window has not got, and would otherwise be read by nothing, stored nowhere, and reported as `unchanged` on every later run.

The words are GnuCash's own — they are what it writes in its file — and a word outside those lists is refused by name rather than imported as something else. A discount needs all three keys to mean one thing: 10 off and 10 per cent off are different invoices and bills, and the same 10 per cent lands differently either side of tax.

The bill key is `payment_type:` and not `payment:` because a bill block already holds `payment:` blocks, each one a payment made against the bill. `payment_type:` sits on an `entry:` and says how that single line was paid.

A bill has no discount: GnuCash's bill window has no such column.

**A credit note is `credit_note: true` on the block**, and everything else about it reads as any other invoice's. GnuCash's Business → New Credit Note makes one — a `gncInvoice` with a flag, storing its lines negated:

```
invoice "CN-001"
	customer_id: "C001"
	currency: CAD
	date_opened: 2026-03-05
	credit_note: true
	entry:
		date: 2026-03-05
		description: "Two days of work, returned"
		account: "Income:Sales"
		quantity: -2
		price: 100
```

Measured on 5.10: that invoice's own totals answer **+200.00**, and it posts `Income:Sales` +200.00 against the receivable −200.00 — the mirror of the invoice it reverses. So the quantities a ledger states are the ones the book holds either way, a printed credit note states the same positive figures a person sees in the window, and this one key is the whole of the difference. It is written first on the block because it is what the rest of the block means: the same lines and the same accounts post the other way round.

A block that leaves the key out is an ordinary invoice or bill, which is what every ledger written before it said. A vendor credit note is the same key on a `bill` block. `print-invoice`/`print-bill` draw one in every format, and `export --include-business-objects` writes it like any other invoice.

**Back-compat**: the original `--invoice-id <ID>` flag is still accepted and behaves as a single-value alias for a positional ID.

Handle conflicts with resolution strategies:

```bash
# Skip conflicting transactions (default)
gnucash-plaintext import mybook.gnucash transactions.txt --strategy skip

# Keep existing transactions on conflict
gnucash-plaintext import mybook.gnucash transactions.txt --strategy keep-existing

# Replace with incoming transactions on conflict
gnucash-plaintext import mybook.gnucash transactions.txt --strategy keep-incoming

# Update existing transactions in-place by GUID (preserves GUID)
gnucash-plaintext import mybook.gnucash transactions.txt --strategy update
```

**`--strategy update`: stable edit-and-reimport workflow**

When a transaction in the plaintext file states a `guid:` metadata field that matches
an existing transaction in the book, `--strategy update` modifies that transaction
in-place — description, date, amounts, splits, notes, doc_link, and custom KVP
metadata — without destroying or recreating it. Custom metadata is **merged**: new
keys are added and existing keys are overwritten, but keys absent from the directive
are preserved unchanged. Because the GnuCash object itself is never replaced, its GUID is
preserved. This makes the workflow stable across multiple runs:

```
export → edit plaintext → re-import --strategy update → export again …
```

Each re-import finds the same GUID and updates the same transaction. No phantom
duplicates are created regardless of how many times you repeat the cycle.

**A transaction with no new changes is up to date, and is not edited.** Most of an exported book comes back as it went out: only the transactions you changed differ. A block that reads line for line as `export` writes that transaction states it as the book already holds it, so importing it would change nothing. It is left as it is, and the summary counts it apart from the updated ones:

```
  Updated:      10
  Up to date:   4990 (no new changes, not edited)
```

A file with no new changes saves nothing. A block that states the same figures written another way, such as `5.0` for `5.00`, is edited as any changed block is, and counted as updated.

Since an up-to-date transaction is not edited, nothing is read from it again either: a figure an earlier release stored on it, such as what a split brought in past zero, stays as that release stored it. To have a book's figures read again, bring it forward through its export into a new book, as the section "Foreign currency" above describes for a book an earlier release wrote.

**`--strategy update` is strict:** every transaction in the plaintext file must have a
`guid:` field, and every GUID must match an existing transaction in the book. The command
fails immediately if either condition is not met — it will never silently create a new
transaction. All GUIDs are validated before any changes are applied, so a file with one
bad GUID leaves the book untouched.

**An edit to a transaction touching a cost basis is read as the transaction would be read if it were new, and is accepted when the new version is a correct transaction and the book is correct afterwards.** Where it changes a split's account or amount, or anything a cost basis rests on, what the old version drew is put back and the new version is checked and applied as an import of it would be: the cost bases its shape establishes, what its splits draw, every refusal a new transaction meets, and `$residual$` for what it realizes. A cost basis the old shape needed and the new one does not is simply not established. A new version that does not balance is refused, stating what its values come to. A memo, a description or an unchanged figure is edited in place as before.

The book is correct afterwards when every other transaction drawing on the transaction's cost bases still draws on one the new version establishes, at the figures it drew at. So a US dollar arrival stated in US dollars, booked against the director's account for 3,791.14 CAD, can have that Canadian dollar split moved to income whatever else draws on it: the cost basis is priced the same. An edit that re-prices a cost basis another transaction draws on, moves it to another account or dates it later, or stops establishing it, is refused, because that transaction drew at the old figures: the refusal says which splits the book and the file hold differently, what that would change, and states one `delete-transactions --by-guid` command deleting the transactions drawing on it first and then the transaction, which is the order a delete accepts. A refused edit leaves the transaction exactly as it was. [Q-048](docs/issues/Q-048-accept-an-edit-that-leaves-every-cost-basis-as-it-was.md) and [Q-051](docs/issues/Q-051-let-a-statement-line-on-a-holding-account-be-edited-into-the-invoice-or-bill-it-settles.md) work through the cases.

**A statement line imported before its owner knows what it is can be booked later by editing it.** A US dollar deposit imported against a holding account such as "Due from director", its bank fee in the same transaction drawing on it by position, is edited, once the owner knows the customer paid an invoice, into the receivable settling that invoice, the bank charge, and the fee drawing on the invoice's cost basis, with the invoice's `payment:` block stating the transaction and the receivable's split. Dollars collected off an invoice whose posting is a cost basis are not dollars bought, so the deposit establishes no cost basis once it is booked so; the fee's check counts the invoice collected by the split this file's block applies. A withdrawal booked as a bill's payment is edited the same way. Nothing else may have drawn on the deposit's cost basis in between.

A balance an update restates exactly as the book holds it states nothing: an export restates every one, and only a figure the file changes is read as a balance stated net of the file's own disposals.

**`update` strategy — field update semantics:**

When using `--strategy update`, each field is updated only if it is explicitly present in the plaintext file. The rules for `memo` (and `action`) on splits are:

| Plaintext value | Effect on existing GnuCash memo |
|---|---|
| Field omitted entirely | Left unchanged |
| `memo: ""` (empty string) | Cleared (set to empty) |
| `memo: "some text"` | Replaced with new text |

In other words, **omitting a field means "leave it alone"**, while supplying an empty string means "clear it". This applies to both split `memo` and split `action`.

**Which split a block updates is decided by its `guid:`**, the same way the transaction's own guid decides which transaction it is. Position decides only where a block states none. Two blocks stating one split's guid are refused: a guid is one split, so the second would fall through to position and put its amount and memo on a split the file never mentioned. So is a block stating a guid the book holds on something that is not a split of that transaction — another transaction's split, an account, a line. **Changing a block's account line moves that split**, keeping its guid: changing a split's account is the commonest edit anyone makes to an exported ledger, and the split used to be destroyed and rebuilt under a guid GnuCash minted. A split sitting in a **lot** is not moved — it is settling an invoice or standing as an owner's credit, and moving it would leave a receivable's lot holding a split that now lives on an expense account. That is refused, and the refusal states the lot's guid; the way to move such money is the invoice's own `payment:` block or `unapply-payment`. A split in a lot that *no* block states is refused rather than removed, for the same reason: one mistyped digit of a `guid:` reads as a new split, and dropping the one it meant would take a settlement out of its invoice's lot while the account's balance stayed put — nothing looking wrong, and the invoice reading unpaid. The export writes one under every split, so a file whose two `Expenses:Dining` blocks were rewritten the other way round updates each split with its own block — where pairing by position moved the amounts between them, reported `Updated: 1`, and left the book contradicting the file that had just been imported into it. Two splits of the same amount are the case that moved in silence: 15.00 for coffee and 15.00 for cake swap their *memos* and nothing else, so no total changes, no balance changes, and no figure looks wrong.

**How conflicts are detected:**

An account from plaintext exists in GnuCash if:
- Account GUIDs are equal, or
- Account full names are equal
- If no GUID and names don't match, it's considered a new account

A transaction from plaintext exists in GnuCash if:
- Transaction GUIDs are equal, or
- Transaction signature matches: `(date, [split account 1, …, split account N], doc_link, tx_num, owner)` — two same-day same-account transactions that differ on any of `doc_link`, `tx_num`, or `owner` are treated as distinct, so a second grocery trip on the same day with a different receipt link or a different check number is not skipped as a duplicate.
- If no GUID and signature doesn't match, it's considered a new transaction

A transaction with a guid no transaction in the book has is a new transaction, even when its date, accounts, amounts and description are the same as a transaction in the book.

**The order of a day's transactions is the order the import creates them in.** GnuCash orders the transactions of one day by `num`, then by the moment each was entered, to the second, and an account's running balance follows that order. To keep the order of the file, an import enters the transactions it creates one second apart, the last one at the moment the import started. The transactions of an import started a second or more after another come after that import's. Transactions imported by separate runs within the same second are entered at the same second; write a `num` on each to set their order. A `num` made of digits sorts the same way on every supported GnuCash; one starting with a letter does not, because GnuCash 3.4 to 4.4 compare only the number at its start.

When a candidate transaction is skipped as a duplicate, `gnucash-plaintext import` logs a `WARNING` line spelling out the matched signature components and the GUID of the existing transaction it matched against, so you can see *why* an import was skipped without enabling verbose logging.

### Generate an income statement

`income-statement` prints the income statement for a period as plaintext, through a customized GnuCash report, in the currency the book is kept in (see [The currency a report is in](#the-currency-a-report-is-in)). The report is GnuCash's Income Statement report written to output plain text (see [The plaintext balance sheet and income statement are customized GnuCash reports](#the-plaintext-balance-sheet-and-income-statement-are-customized-gnucash-reports)). GnuCash runs it, adds up every figure and converts it through the book's price database, so no figure on the income statement is calculated by gnucash-plaintext.

A date range is required — use one of:

```bash
# Fiscal year end (start is auto-computed as end − 1 year + 1 day)
gnucash-plaintext income-statement mybook.gnucash --fiscal-year-end 2024-12-31

# Explicit date range
gnucash-plaintext income-statement mybook.gnucash --start 2023-04-01 --end 2024-03-31
```

Output formats — text (default), HTML, or PDF:

```bash
# Text to stdout (default)
gnucash-plaintext income-statement mybook.gnucash --fiscal-year-end 2024-12-31

# GnuCash's own Income Statement report, as HTML
gnucash-plaintext income-statement mybook.gnucash \
    --fiscal-year-end 2024-03-31 \
    --output-format html --output report.html

# The same report as a PDF
gnucash-plaintext income-statement mybook.gnucash \
    --fiscal-year-end 2024-03-31 \
    --output-format pdf --output report.pdf
```

HTML is GnuCash's Income Statement report as GnuCash ships it. A PDF is that report, laid out by WebKit as `print-invoice` lays out an invoice, and it needs what `print-invoice` needs for a PDF. The plaintext income statement is a block in this project's own format — a dated directive, then keys and account lines indented under it with tabs. On a book kept in CAD that holds US dollars, for the fiscal year 2026:

```
2026-01-01 income-statement
	# Every figure is GnuCash's own, from its Balance Sheet or Income
	# Statement report. An account line states what that account itself
	# holds — a parent's line is its own balance, not its children's.
	# A section's total, and any figure no account holds, is a key.
	#
	# share_price: and value: under an account line are what the report
	# valued that holding at on this date: the price read from the book's
	# price database, and what GnuCash converted the holding to. They are
	# not the keys of the same name on a transaction split, which record
	# the rate a transaction actually happened at and multiply out exactly.
	# A price here changes with the date and with the book's prices; a
	# split's does not change at all.
	end: "2026-12-31"
	currency.mnemonic: "CAD"
	Income:Consulting 8500.00 CAD
	Income:Realized FX Gains 240.00 CAD
	Income:Realized Gains 480.00 USD
		account.commodity.mnemonic: "USD"
		share_price: "1.42"
		value: "681.60"
	total_revenue: 9421.60 CAD
	Expenses:Fees 150.00 CAD
	Expenses:Interest 100.00 USD
		account.commodity.mnemonic: "USD"
		share_price: "1.42"
		value: "142.00"
	total_expenses: 292.00 CAD
	net_income: 9129.60 CAD
```

A fiscal year need not be the calendar's: `--fiscal-year-end 2026-03-31` opens the block at `2025-04-01` and reports that year's trading, and an account left holding nothing is left off the income statement entirely — one the period never touched, and one whose entries cancel each other out exactly — because a line for it would state a figure of zero in the block's currency rather than its own, which says nothing twice over.

The directive states the day the period starts and `end:` the day it ends, because a period needs both. Every account is a line stating its whole path, and that line is what the account itself took or paid — so `Income` appears only where something was booked to it directly, and money booked to `Income:Consulting` is on that line alone. The section's own figure is the `total_revenue:` key, as `total_expenses:` is for the expenses and `net_income:` for what the period made: each is a figure no account holds.

An account held in another currency states three keys under it: what it holds, the price GnuCash priced it at, and the value GnuCash made of it. Those are read against `currency.mnemonic:` at the top of the block, so `share_price: "1.42"` on a USD account in a CAD block is 1.42 CAD per US dollar and `value: "681.60"` is in CAD. The price is GnuCash's own, at the price its report chooses: by default the one nearest in time to the end of the period.

**A statement's `share_price:` and `value:` are not a split's, though they share the names.** On a split the two are recorded together by whoever entered the transaction, and `value` is `share_price × amount` exactly. On a statement line `share_price:` is the price the report read from the price database — written exactly, so a rate no decimal states comes out as `2/11` or `50/71` — and `value:` is what GnuCash converted the holding to at the currency's smallest unit, so the product need not close: 19,840.00 CAD at `50/71` is 992000/71, and the statement states `13971.83`. A split records what happened and does not change; a statement line reports what the holding was worth on a date, and states a different price as the date or the book's prices move.

**A currency the price database cannot price is valued at nothing, and the totals come to that much less.** The line states what the account holds and a `value:` of `0.00`, with no `share_price:` at all — a price of zero would read as "a US dollar is worth nothing", which is a claim the book does not make — and that zero is what the `Income`, `Expenses` and `net_income:` figures add up. So a period holding 500.00 USD of income the book has no USD price for reports a net income 500.00 USD lower than the truth, with nothing on the income statement marking the gap. Every figure here is GnuCash's own and this is what GnuCash's own report does, which is the point of printing it this way; it is also why the price matters before the statement does. Record it in the book with a `price` block (see [Prices](#prices)), or pass it for the one run with `--fx-rates` (see [Rates and prices for one run](#rates-and-prices-for-one-run---fx-rates---prices-and---price-source)), and the same command reports the whole figure.

The income statement **leaves out closing entries**, as GnuCash's Income Statement report does, so it reports the period's result whether or not the books have been closed for the year (see "Closing the books" below). Close the books and run it again — the statement is unchanged.

### Generate a balance sheet

`balance-sheet` prints the balance sheet as of a date as plaintext, through a customized GnuCash report, in the currency the book is kept in. As with `income-statement`, GnuCash adds up and converts every figure, and gnucash-plaintext calculates none of them:

```bash
gnucash-plaintext balance-sheet mybook.gnucash --as-of 2026-12-31
```

On a book kept in CAD that holds US and Hong Kong dollars and 12 shares of NASDAQ:AMZN, and owes US dollars:

```
2026-12-31 balance-sheet
	# ############################ WARNING ############################
	# These income and expense accounts are not kept in CAD:
	#
	#   Expenses:Interest — USD
	#
	# A book may keep one, but no cost basis records what its amounts
	# cost, so this book's cost bases are not expected to be correct,
	# and every amount on this statement those accounts reach can be wrong.
	#
	# An expense is what it cost on the day it was incurred, and a rate
	# that moves afterwards does not change it. The balance of one of
	# these accounts is a sum of amounts from many days, and each of
	# those days had a rate of its own. No one rate turns that sum
	# into CAD. This statement converts it at the rate of its own date,
	# so a statement drawn a month later states that expense differently.
	#
	# The account line states what the account holds in its own
	# currency, and the rate this statement converted it at, so a reader who
	# knows what each amount cost on its own day can work the right
	# figure out for themselves.
	#
	# Keep an income or expense account in CAD, or turn cost
	# bases off with `cost_bases: "off"` in the company block. Record a
	# payment made in another currency at what that currency cost on the
	# day it was spent.
	# #################################################################
	#
	# An account line is that account's own balance — never its children's.
	# A section total, and any figure no account holds, is a key.
	# share_price: and value: under an account line are what this report
	# valued the holding at on this date, not the rate a split happened at.
	#
	# A gain already taken is stated apart from one the book has yet to
	# take, and only the unrealized total reaches total_equity.
	# gnucash_balancing_amount is GnuCash's own figure, stated as it is so
	# the two can be read against each other, and added into nothing.
	currency.mnemonic: "CAD"
	Assets:AMZN 12.0000 AMZN
		account.commodity.mnemonic: "AMZN"
		share_price: "397.6"
		value: "4771.20"
	Assets:Receivable 2200.00 CAD
	Assets:CAD Bank 19840.00 CAD
	Assets:HKD Bank 5500.00 HKD
		account.commodity.mnemonic: "HKD"
		share_price: "0.2"
		value: "1100.00"
	Assets:USD Bank 7480.00 USD
		account.commodity.mnemonic: "USD"
		share_price: "1.42"
		value: "10621.60"
	total_assets: 38532.80 CAD
	Liabilities:USD Loan 2500.00 USD
		account.commodity.mnemonic: "USD"
		share_price: "1.42"
		value: "3550.00"
	total_liabilities: 3550.00 CAD
	Equity:Opening CAD 20000.00 CAD
	retained_earnings: 12726.00 CAD
	unrealized_gains_assets_fx: 605.60 CAD
	unrealized_gains_liabilities_fx: 0.00 CAD
	unrealized_gains_fx: 605.60 CAD # unrealized_gains_assets_fx + unrealized_gains_liabilities_fx
	realized_gains_fx: 0.00 CAD
	realized_gains_other: 728.00 CAD
	total_realized_gains: 728.00 CAD # realized_gains_fx + realized_gains_other
	unrealized_gains_other: 1651.20 CAD
	total_unrealized_gains: 2256.80 CAD # unrealized_gains_fx + unrealized_gains_other
	gnucash_balancing_amount: 2256.80 CAD
	total_equity: 34982.80 CAD
	total_liabilities_and_equity: 38532.80 CAD
```

The balance sheet explains itself: the comment lines are written by the report, and `#`, `;` and `;;` all open a comment, so anything reading the block passes over them. Its gains are shown as single figures — the shape `--no-itemize` prints. By default each of them lists the items it is made of, set out further down. This book borrowed its US dollars in a transaction stated wholly in US dollars, so the debt has no Canadian cost, its cost bases cannot account for what the accounts hold, and that currency keeps GnuCash's own revaluation: the items list it under `measured_from: gnucash_revaluation` with the cost and the worth that revaluation used, and they come to the 505.60 of the 605.60 the key states. [Q-044](docs/issues/Q-044-state-a-realized-gain-with-no-took-the-residual-key-and-say-what-the-balancing-amount-is.md) says what that measurement can and cannot answer for.

**This book also keeps `Expenses:Interest` in US dollars, which is why the balance sheet opens with a warning**, and it is the only statement in this file that has one: a book keeping its income and expense accounts in its own currency has none of those lines. The 100.00 USD of interest was paid with dollars costing 1.30, so it cost 130.00 CAD, and the balance sheet converts the account's balance at the sheet's own 1.42 and states 142.00 instead.

Every account line is the balance GnuCash's Balance Sheet report states for it, and every section total is the total that report states, but two: `total_equity` and `total_liabilities_and_equity` include the unrealized gain measured from the book's own cost bases, where GnuCash's own Balance Sheet report includes the amount it calculates to balance itself. The gain figures described below are this tool's own amounts rather than GnuCash's, measured from the cost bases the book records, and GnuCash's amount is stated beside them as `gnucash_balancing_amount` so the two can be read against each other:

- **An account is a line: its path, its amount, its commodity** — and the line is what that account **itself** holds, as GnuCash's own Balance Sheet report states it. A brokerage holding 3,000.00 USD with a share account under it prints `Assets:Brokerage 3000.00 USD` with its price and value, beside `Assets:Brokerage:AMZN 10.0000 AMZN` — not one line rolling the two together. There are no section headings, because the path on each line already says which section it is in.
- **A section's total is a key**, since no account holds it: `total_assets`, `total_liabilities` and `total_equity` on the balance sheet, `total_revenue` and `total_expenses` on the income statement. `total_equity` includes the retained earnings, the trading gains and the unrealized total under it, where GnuCash's `Total Equity` row includes the amount GnuCash calculates to balance itself instead — so the two differ by whatever those two amounts differ by, and `gnucash_balancing_amount` states GnuCash's beside it. The realized gains are stated beside them and added into nothing: a gain already taken left with the currency that earned it and is inside `retained_earnings` already, having gone through the income statement.
- **Every account in the book is listed**, however deep. GnuCash's statements show three levels by default and fold anything deeper into its parent — its Balance Sheet report prints one `Chequing C$1,000.00` row for an account holding 300.00 with 700.00 in a `Payroll` account under it, and no `Payroll` row at all. A block lists both, because an account missing from a statement a program reads is money that has gone somewhere unstated.
- **A figure no account holds is a key**, and states its currency: `retained_earnings`, `trading_gains`, the gain figures below, `total_liabilities_and_equity`, `net_income`. These have no quotes — quotes are for text, and a money figure in them reads as a string that happens to look like money. **Under an account line** `value:` and `share_price:` are quoted, because there they are split keys and this format writes a split's values quoted; **inside a gain's items** the same two words are figures of the block's own and have no quotes, like every other figure there. What is always quoted is text: an account path in `account:` or `name:`, and a mnemonic in `commodity.mnemonic:`. `retained_earnings` and `trading_gains` are written whenever the book holds the money behind them, and left off when it holds none of it at all, each being a thing the book either has or has not. Holding the money and valuing it are separate questions: a book earning only in a currency it holds no price for states `retained_earnings: 0.00 CAD`, because the earnings are there and GnuCash values what it cannot price at nothing. `net_income` and `total_liabilities_and_equity` are always written, a statement having a bottom line whatever it comes to.
- **Every asset and liability account type is in its section** — Bank, Cash, Stock, Mutual Fund and Accounts Receivable among the assets; Credit Card, Accounts Payable and the rest among the liabilities.
- **`retained_earnings`** is the income and expenses not yet closed into an equity account. After `close-books` the profit sits in `Equity:Retained Earnings:<currency>` as an account line and the key is gone, so the sheet balances either way.
- **A security is at its market value**, from the book's price database: AMZN is 12 shares at 280 USD, at 1.42 CAD, so 397.6 CAD a share.
- **An income or expense account kept in another currency is warned about at the top of the statement.** A book may keep one, but do not expect its cost bases to be correct: no cost basis records what the account's amounts cost, and nothing can check the book is consistent. Keep such accounts in the book's own currency, or turn cost bases off with `cost_bases: "off"` in the company block. An expense is what it cost on the day it was incurred, and the account's balance is a sum of amounts from many days, each of those days having had a rate of its own — no one rate turns that sum into the book's own currency. The statement converts it at the report date's rate, which states the expense at a rate it was never incurred at and states it differently again on a statement drawn a month later, so every figure those accounts reach can be wrong: `retained_earnings` and `total_equity` on the balance sheet, `total_revenue`, `total_expenses` and `net_income` on the income statement. The statement is drawn all the same, with a warning listing each such account and the currency it is kept in, because every other figure on it is right and because the statement states what a reader needs to work the expense out: the account line states what the account holds in its own currency and the rate the statement converted it at, so a reader who knows what each amount cost on its own day can read the right figure off it. Record a payment made in another currency at what that currency cost on the day it was spent. **A statement drawn in another currency than the book's own has a warning of its own**, since it converts every income and expense account at its own date's rate for the same reason: it says which currency the statement is in and which the book is kept in, and to draw the statement in the book's currency. The accounts are not listed as wrong, because they are not.
- **`--verify-integrity` and `fx-balances --verify-costs` say the same of such a book.** `--verify-integrity` lists the accounts as a finding and exits 1, and `--verify-costs` prints them as a warning, which does not set its exit code. Both say to turn cost bases off with `cost_bases: "off"` in the company block, or to read the cost bases and the checks as unverified.
- **A realized gain is recorded; an unrealized gain is calculated.** A realized gain has happened, so the book records it: the file states it on the `$residual$` split of the transaction that realized it, and the balance sheet states what the book records. It needs no cost basis, which is why a book that keeps none still states one. An unrealized gain has not happened, so nothing records it and the balance sheet calculates it: from the book's cost bases, or from GnuCash's revaluation where the book keeps none or they cannot speak for a holding.
- **A gain already taken is stated apart from one the book has yet to take**, and foreign currency apart from everything else. `realized_gains_fx` is what the book took when foreign currency left it — a disposal values what it sells at what that currency cost, so the splits facing it state its proceeds and the difference is what was made or lost. `unrealized_gains_assets_fx` is what the foreign currency the book holds is worth at the price nearest the date, less what its own cost bases say it cost, and `unrealized_gains_liabilities_fx` is the same question asked of the currency it owes — a loan drawn at 1.30 and worth 1.40 at the year end has cost the book the difference. `unrealized_gains_fx` is the two added together. A currency the cost bases cannot speak for keeps GnuCash's own revaluation and is still stated on its own side, because it is currency however it was measured. `realized_gains_other` and `unrealized_gains_other` are everything that is not a currency — a stock, a mutual fund — measured the same two ways: a security has a cost basis of its own in the book's own currency, so a sale realizes the difference between what the units cost and their proceeds, and what is still held is worth what its price says at the sheet's date less what its cost bases say it cost. A security the cost bases cannot speak for keeps GnuCash's own revaluation, as a currency does. `total_realized_gains` and `total_unrealized_gains` are their totals, and only the unrealized total reaches `total_equity`.
- **A book written before `took_the_residual` states no realized gain until its FX gain/loss account is specified.** That key records which split of a disposal is the exchange difference, and nothing else in a book answers it: every split of a balanced transaction takes part in the same arithmetic, and the account type separates nothing either — 8.60 USD disposed of paid an 11.92 bank charge beside 0.07 of exchange difference, both on expense accounts. A plaintext file imported before the key existed used `$residual$` correctly — `import` calculated the amount, and that amount is what was stored — but the release that stored it had no key to write. Such a book states `realized_gains_fx: 0.00` while its own income statement states the difference its income account holds. `--fx-gain-account "Income:FX Gain"` states the account those differences are booked to, on `balance-sheet` and on `report`, and is repeatable for a book that keeps its gains and its losses in two accounts. **With an FX gain/loss account specified, the key is not consulted at all** — the two are not added together. A reader who states where their differences are booked has answered the question for the whole book, and a balance sheet that also counted whatever keys happened to be in it would answer differently depending on which release imported which transaction. So a split holding the key on an account the option does not state is passed over, and a book that wants both counts states both accounts. **The account is believed**, because nothing in the book contradicts it: on a disposal, whatever sits on the stated account is taken for the exchange difference, so stating an account that holds something else counts that instead — a bank charge on a stated account is read as a loss. What the option cannot do is widen where a difference may sit. Three conditions the book answers for itself hold either way: the split must be on an **income or expense** account, its transaction must be stated in the book's own currency, and one of that transaction's splits must state the cost basis it draws on in `cost_basis_split_guid:`. So it counts nothing on a transaction that disposed of no currency — and nothing at all where the account stated is a bank, a receivable or any other balance-sheet account, since a split there moved money rather than measuring a difference. That last one is warned about, because such an account can never count and the option replaces the key rather than adding to it: passed such an account, a book that states `realized_gains_fx: 100.00` on its own would otherwise state `0.00` and exit 0. **It says nothing about `realized_gains_other`**, which is read from the key alone: a gain on shares is realized only where an import that writes the key drew down a share's cost basis, so no book is without it, and a share sale whose difference sits on another account is still a gain on shares.
- **`gnucash_balancing_amount` is an amount GnuCash adds to equity as the unrealized gain, and it is not always the unrealized gain** — which is why it is stated here under a name saying whose figure it is rather than under a name of its own. It is stated as GnuCash states it, sign included, so a reader with GnuCash's own Balance Sheet report beside them can find the same number, and nothing adds it in. GnuCash takes the summed values of the splits in a holding's own accounts from what that holding is worth at the sheet's date; that is the unrealized gain only where every one of those splits holds a figure in the book's own currency. Where foreign currency arrived with no figure in the book's own currency and was later spent, GnuCash's amount comes out as the negative of the realized gain — the realized gain is in the income and expense accounts, so `retained_earnings` includes it already, and adding an amount of the opposite sign cancels it rather than leaving it — which is why GnuCash's own Balance Sheet report can state more liabilities and equity than it has assets while this one balances. Currency bought with the book's own money and sold again does not do this: both splits hold the book's own figures, so GnuCash's subtraction cancels exactly and states `0.00`. Beneath the key the balance sheet states the subtraction GnuCash made rather than a verdict on it, commodity by commodity — the commodities its own figure is summed from, read out of the collector GnuCash sums rather than grouped by anything this tool decided, with the splits valued in each and the accounts holding it beside the amount — so which case a book is in is worked out from its own figures. [Q-044](docs/issues/Q-044-state-a-realized-gain-with-no-took-the-residual-key-and-say-what-the-balancing-amount-is.md) has the measurements.
- **`realized_gains_not_recorded` is a realized gain the book's own splits leave out**, and it reaches `total_equity`. Each disposal is valued at what the currency it draws cost, rounded to the cent, and the residual split beside it states the gain; several such values can add up to a cent or so more or less than what the currency cost. The import values the disposal that takes the last of a cost basis at what is left of its cost, so a book it writes records the whole gain. A book an earlier import wrote, or one edited in GnuCash, may not: 2,720.00 USD that cost 3,815.89 CAD, spent at 1.01, 12.06 and 3,802.81, records a realized loss of 44.60 where it is 44.61, and the balance sheet states `realized_gains_not_recorded: -0.01`. It is stated only where there is one, and itemized by cost basis. A `--strategy update` block restating that last disposal at what is left, 3,802.82, with its residual split, corrects the book in place. A book rebuilt from its own export is rebuilt as it was: the export states each cost basis's balance, so which disposal came last is not known from it, and each is taken at its own share or at what is left.

  A disposal in a transaction stated in another currency is stated here too, whatever its size. Its Canadian dollar split is what the currency was sold for that day, and a transaction stated in US dollars has no split that can record the difference from what the dollars cost: 2,710.68 USD sent at 3,758.36 CAD and 8.60 USD at 11.92 CAD, dollars that cost 3,778.15 CAD and 11.99 CAD, state `realized_gains_not_recorded: -19.86`. That is read where the disposal is the only split of its transaction drawing on a cost basis and the Canadian dollar splits value the whole of what it sold; otherwise no figure of the book's says what it was sold for, and nothing is stated for it. A Canadian dollar split of no value beside it, one recording the gain or loss in an income or expense account, counts as part of what it was sold for, so that gain is not stated again. To record the gain instead, write the transaction in CAD, the dollars at what their cost basis cost, and put the difference on a `$residual$` split.

  The Canadian dollar figure is taken as written, since only the file knows what the dollars were sold for that day. A figure typed wrong is imported as any other is, and the balance sheet states the difference as a gain not recorded; the balance sheet balances, so no check reports it. That gain is the place to look.
- **A figure is written exactly, never rounded** — padded to the commodity's own decimal places, and written as a fraction where no decimal states it exactly, as `share_price: "2/11"` for a Hong Kong dollar in a book that prices CAD in HKD at 5.5.
- **A book that uses trading accounts** (File → Properties → Accounts → "Use Trading Accounts" in GnuCash) keeps those gains in its Trading accounts, and the balance sheet states them as `trading_gains:` with none of the other gain figures beside it. The two are the same money by different bookkeeping, and a book has one or the other.
- **A currency or a security the price database has no price for is valued at nothing** — the line states what the account holds and a `value:` of `0.00`, and no `share_price:`. Record the price in the book with a `price` block (see [Prices](#prices)), or pass it for one run with `--fx-rates` or `--prices`.
- **Each gain figure shows its working**, as keys nested under it, because it is the one amount on the balance sheet a reader cannot check: an account line can be checked against the book and a section total by adding the lines above it, but a gain is measured against costs that appear on no line at all. **These are keys, not comment lines** — `cost_basis:`, `split:`, `account:`, `value:` — so a program reading the block sees them, where it passes over the `#` comments the balance sheet opens with. Each states its own arithmetic in a trailing `#` comment, so a reader can follow the figure down to the splits and cost bases it came from. **The items are a reference, never the computation** — the balance sheet states the figure it computed and then shows what stands behind it, which is why one column of the listing is not a column to add up (below):

```
	realized_gains_fx:
		realized_gains_fx: 250.00
		splits:
			split:
				date: 2026-07-01
				account: "Income:FX Gain"
				amount: 90.00
			split:
				date: 2026-08-01
				account: "Income:FX Gain"
				amount: 80.00
			split:
				date: 2026-09-01
				account: "Income:FX Gain"
				amount: 60.00
			split:
				date: 2026-10-01
				account: "Income:FX Gain"
				amount: 20.00
	realized_gains_other: 0.00 CAD
	total_realized_gains: 250.00 CAD # realized_gains_fx + realized_gains_other
```

  That is a book that earned US dollars three times and spent every one of them out in four payments: four disposals, each stating the date, the account the difference was booked to, and what it came to. A currency still held is itemised the other way — by the cost bases it is measured against and the accounts holding it:

```
	unrealized_gains_assets_fx:
		commodities:
			commodity:
				commodity.mnemonic: "HKD"
				type: asset
				share_price: 0.2 # current price of commodity in balance sheet currency
				cost_bases:
					cost_basis:
						split_guid: 133a45a926f642d6888413c3693d7b28
						account: "Assets:HKD Bank"
						cost_basis_balance: 5500.00
						cost_share_price: 2/11 # HKD in CAD, on the day it was bought
						cost_rate: 1 # CAD per CAD, on that same day
						cost_share_price_in_base: 2/11 # cost_share_price * cost_rate
						cost_value: 1000.00 # cost_basis_balance * cost_share_price_in_base
						value: 1100.00 # cost_basis_balance * share_price
						unrealized_gains_assets_fx: 100.00 # value - cost_value
				cost_basis_balance: 5500.00 # sum of each cost_basis's cost_basis_balance
				cost_value: 1000.00 # sum of each cost_basis's cost_value
				accounts:
					account:
						guid: 7ca52b000919455bade465f3a1254114
						name: "Assets:HKD Bank"
						balance: 5500.00
				balance_value: 5500.00 # sum of account's balance for all accounts
				value: 1100.00 # cost_basis_balance * share_price
				unrealized_gains_assets_fx: 100.00 # value - cost_value
			commodity:
				commodity.mnemonic: "USD"
				type: asset
				measured_from: gnucash_revaluation # its cost bases do not account for what the accounts hold
				cost_value: 9781.60 # what its splits were recorded at, converted
				value: 10621.60 # what the accounts hold, at the sheet's price
				unrealized_gains_assets_fx: 840.00 # value - cost_value
		cost_value: 10781.60 # sum of each commodity's cost_value
		value: 11721.60 # sum of each commodity's value
		unrealized_gains_assets_fx: 940.00 # value - cost_value
```

  **A cost basis states what a unit cost in three lines, not one**, because the figure every gain is measured against cannot be checked from the figure alone. `cost_share_price` is the price the trade happened at, in the currency the transaction was stated in; `cost_rate` is the price of that currency in the report's currency on the same day; and `cost_share_price_in_base` is the two multiplied out, which is what `cost_value` is reached with. A currency bought with the book's own money makes the first and the third the same number and the rate 1, as the Hong Kong dollars above do. A share bought in a transaction written wholly in US dollars is where they come apart: 99.00 USD a share at 1.30 is `cost_share_price_in_base: 128.7`.

  `cost_basis_balance` is how much of that currency the book's cost bases still account for and `balance_value` is what the accounts actually hold, so the two can be read side by side. Where they disagree the currency keeps GnuCash's own revaluation, which is the case the US dollars above are in: that group states no cost basis and no account, and states instead the cost and the worth GnuCash's own subtraction used, under `measured_from: gnucash_revaluation`. Both kinds of group are added into the same totals, so the items still come to the key above them however each was measured. A key with nothing behind it says so in place of the list: `commodities: # there is no cost basis on the asset side`, `splits: # there is no split`, `securities: # there is no security or fund`, which is an answer a reader can check where silence is not. That first note says which side it speaks for, because the owed side is measured from cost bases of its own and has its own key — a book that borrowed a currency has a cost basis for it while its asset side has none. **`--no-itemize` turns the items off**, leaving each key as the single figure it was.

  **A currency owed is itemised the same way, under `unrealized_gains_liabilities_fx`**, because that key is measured from cost bases as well — those of the currency the book owes. Its group says `type: liability`, and its figures are negative, as GnuCash signs a liability's balance: a 1,000.00 USD loan drawn at 1.30 and priced at 1.40 states `cost_basis_balance: -1000.00`, `cost_value: -1300.00`, `value: -1400.00` and `unrealized_gains_liabilities_fx: -100.00`. A receivable or a payable on both sides lists, on each side, only the lots that are on that side. With `--no-itemize` both keys are one line each.

  **Every entry is listed, however many there are**, because a list with entries missing is one a reader cannot add up. A book of 2,500 foreign purchases draws a balance sheet of 40,154 lines and 1.4 MB that way, nearly all of it those four keys, so **`--max-items N` shortens each list to `N` entries** where that is too much to read. `-1`, the default, is no cap; `0` lists none; every other number means itself. A shortened list says on its own line what it is not showing — `cost_bases: # 2500 cost bases, 5 listed and the rest under not_listed; --max-items -1 for all` — and **ends with a `not_listed:` entry stating how many were left out and what they come to**, so the entries above still add up to the total beneath them, which is what that total's own comment says of it. One list states the count and no figures: the `splits:` beneath a security's account, where each line reads one split's units beside what they cost in that transaction's own currency, and several transactions' currencies add to nothing — the figure those lines stand behind is `cost_value`, which is converted rather than summed from them. Grouping the entries instead was measured and does not shorten a real book at all: on one whose purchases differ from each other, 2,500 cost bases fall into 2,500 distinct account-and-price groups.

  **One column of a cost basis listing is not a column to add up: `value`, and the gain worked out from it.** A holding is converted once, at the commodity's price, and that single conversion is the figure the commodity's own `value:` states and the one the key is built from. The `value:` on each cost basis line converts that basis alone, so it is rounded to the commodity's places one basis at a time, and several of those need not come to the same figure as one conversion of the whole holding. Measured on `tests/fixtures/a_cad_book_with_two_cost_bases_that_round_apart.txt`: two 1.00 USD bases priced at 1.3833 each print `value: 1.38` and a gain of `0.08`, while the commodity prints `value: 2.77` and a gain of `0.17`. Converting basis by basis and adding is what produced a sheet stating 100.17 of assets against 100.16 of equity, so the balance sheet does not do it — the per-basis line says what that basis is worth on its own, for a reader checking one of them, and `cost_basis_balance` and `cost_value` are the columns that do add exactly.

  **A figure here is padded to its own commodity's places**, which GnuCash decides: `250000` for a yen balance beside `2500.00` for what those yen cost, because a yen divides into 1 and a Canadian dollar into 100. GnuCash's own Balance Sheet report writes the same figures as `JP¥250,000` and `C$2,500.00` — this balance sheet drops the symbol and the thousands separators, because a figure it writes has to be one `import` can read back.

`--output-format html` and `pdf` work as they do for `income-statement`, with one difference worth knowing: **those two formats are GnuCash's own Balance Sheet, not this one.** The gain figures above belong to the plaintext balance sheet, and GnuCash's Balance Sheet report states its single `Unrealized Gains` figure instead — the figure this section exists to replace. On a book whose foreign currency arrived in its own currency, that figure is the one that comes to nothing where the gain is real, so an HTML or PDF sheet of such a book can state a gain on money the book no longer holds, and need not balance. Draw the plaintext balance sheet for the figures described here.

### The currency a report is in

GnuCash keeps no currency for a book, and its reports come out in US dollars unless they are told otherwise. `balance-sheet`, `income-statement` and `report` put their reports in the first of these that states a currency:

1. `--currency HKD` on the command;
2. `base_currency: "HKD"` in the book's `company` block (see [Your own company info](#your-own-company-info-the-company-directive));
3. the currency of the book's top-level accounts, when every top-level account held in a currency holds the same one.

Accounts beneath the top level may hold any currency. A book whose `Assets`, `Liabilities`, `Equity`, `Income` and `Expenses` are held in HKD is kept in HKD, whatever USD and CAD accounts sit beneath them, and its reports convert the USD and the CAD into HK$.

The top-level accounts decide only the currency of a report. The cost bases, and the realized and unrealized gains, are measured in the `base_currency:` the `company` block states, and in CAD where it states none (see [Foreign currency](#foreign-currency)). So a book kept in HKD states `base_currency: "HKD"`, and its cost bases are then measured in HKD too.

When none of them states a currency — top-level accounts in two currencies, or no accounts at all — the report is refused, and the refusal says how to state it. A currency GnuCash does not know is refused too.

### Rates and prices for one run: `--fx-rates`, `--prices` and `--price-source`

A rates file or a prices file adds its prices to the book's price database for one run of `balance-sheet`, `income-statement` or `report`, and GnuCash's report prices from them as it prices from the book's own. The book is opened read-only and never saved, so none of them is kept. To keep a price, record it with a `price` block.

```yaml
# rates.yaml — each currency's price in the report's currency
USD: 1.40            # at the moment the report is for
HKD: 2/11            # a fraction is exact
JPY/CAD:             # the currency may be stated, and must be the report's
  2026-01-05: 0.0091 # a price on that day
```

One price a day, per pair: GnuCash keeps a single price for a commodity and a currency on a day, whichever way round it is written (Q-041). So a file stating for one currency both an undated rate and a dated one that lands on a day the run reports for is refused, rather than one of them being kept and the other dropped on the order they were written in.

```yaml
# prices.yaml — each security's price
AMZN: 250            # in the currency the book prices AMZN in
ACME/CAD: 60         # in the currency stated
```

```bash
gnucash-plaintext balance-sheet mybook.gnucash --as-of 2026-01-25 \
    --fx-rates rates.yaml --prices prices.yaml
```

- A price with no date is added at the end of the day the report is for, so at GnuCash's default price source it is the price the report uses. A dated price is added on its day, as a `price` block with a date is.
- On a day the book already has a price for the same two currencies, the file's price is the one the report uses.
- A security's price with no currency is in the currency of the book's own prices of that security, or, where the book has none, the currency of the transactions that hold it. Where that is more than one currency, the file has to state it.
- `income-statement` takes `--fx-rates` and not `--prices`.

`--price-source` sets the report's `Price Source` option. `pricedb-nearest` is GnuCash's default: the price nearest in time to the report date, a later one included. `pricedb-latest` is offered on every supported GnuCash, and `pricedb-before`, the last price up to the report date, from GnuCash 4.8. A choice the GnuCash in use does not offer is refused, and the refusal lists the ones it does.

**A statement is priced from the book's price database, and states the price it read.** Every choice reads a recorded price, so a `share_price:` on a statement is a price somebody entered and a reader can find in the book. What each purchase cost is on its own split, as `share_price:` and `value:`, and what the book still holds at cost is what `fx-balances` reports.

### The plaintext balance sheet and income statement are customized GnuCash reports

The plaintext balance sheet and income statement are printed by two customized GnuCash reports in `infrastructure/gnucash/reports/balance-sheet-and-income-statement-as-text.scm`, which the package ships, "Balance Sheet (plain text)" and "Income Statement (plain text)". Each is written from GnuCash's `balance-sheet.scm` or `income-statement.scm` and changed to output plain text instead of HTML. It is registered with `gnc:define-report` as GnuCash's reports are, takes GnuCash's own report options, makes the same GnuCash calls for every figure, and GnuCash runs it. That file decides how each statement is laid out; what the figures are is decided by GnuCash.

The options that decide *figures* are honoured — the report's currency, its dates, its price source. The ones that decide how GnuCash's own HTML report, laid out in columns, **looks** are not, a block having no columns to arrange: it lists every account whatever `Levels of Subaccounts` says, writes each account's own balance whatever `Parent account balances` says, and has no section headings or subtotal rows for `Use standard US layout` and the label and total switches to move.

### Both statements at once: `report`

T2/GIFI prep needs the income statement and the balance sheet for the same period. `report` runs the statements you list against a single (expensive) book open, output combined — `report` being GnuCash's own term for these:

```bash
gnucash-plaintext report mybook.gnucash income-statement balance-sheet \
    --fiscal-year-end 2024-12-31
```

You list the statements explicitly (`income-statement`, `balance-sheet`) — no hidden bundle. The income statement covers the fiscal period; the balance sheet is as of the period end (override with `--as-of`). `--currency`, `--fx-rates`, `--prices`, `--price-source` and `--output` apply to both. `--no-itemize`, `--max-items` and `--fx-gain-account` apply to the balance sheet, which is the only one of the two with gain figures to show the working of — passed with `income-statement` alone they are accepted and change nothing. It is read-only.

### Closing the books

`close-books` zeroes Income/Expense at year end into `Equity: Retained Earnings:
{currency}`, marking each closing transaction with GnuCash's closing-transaction
flag (so GnuCash's reports, the income statement above, and `--force` re-close
all recognise it — not a fragile description match). The flag round-trips through
plaintext export/import (`closing: #True`), so a roundtrip never silently
un-closes the books.

```bash
gnucash-plaintext close-books mybook.gnucash --closing-date 2024-12-31
gnucash-plaintext close-books mybook.gnucash --closing-date 2024-12-31 --status
gnucash-plaintext close-books mybook.gnucash --closing-date 2024-12-31 --force   # re-close
```

### Export account balances

Output account balances as of a date in balance directive format.
Each account balance is the **recursive cumulative sum** of the account and all its sub-accounts.

```bash
# Whole book: every account with its recursive total (requires FX rates for multi-currency books)
gnucash-plaintext account-balance mybook.gnucash --as-of 2024-12-31 --fx-rates rates.yaml

# Single account total only
gnucash-plaintext account-balance mybook.gnucash "Assets:Bank" --as-of 2024-12-31

# Single account + sub-account breakdown
gnucash-plaintext account-balance mybook.gnucash "Assets:Bank" --as-of 2024-12-31 --with-children

# Single-currency account (no FX needed)
gnucash-plaintext account-balance mybook.gnucash "Expenses:Food" --as-of 2024-12-31

# Save to file
gnucash-plaintext account-balance mybook.gnucash "Assets:Bank" --as-of 2024-12-31 -o balances.txt
```

**Without ACCOUNT_PREFIX**: outputs every account in the book. Multi-currency books require
`--fx-rates` (or rates already in the GnuCash pricedb); otherwise an error is raised.

**With ACCOUNT_PREFIX** (default): outputs only the matched account's recursive total.

**With ACCOUNT_PREFIX + `--with-children`**: outputs the matched account and each
sub-account, each showing its own recursive total.

Output format (balance directive):

```
2024-12-31 balance
	Assets:Bank  4899.00 CAD
	Assets:Bank:Checking  3420.00 CAD
	Assets:Bank:HKD  1479.00 CAD
		share_price: "17/100"
		original: "8700.00 HKD"
```

With `--fx-rates`: consolidate all accounts to CAD and update the GnuCash pricedb for any
currencies whose rate has changed (only when the rate differs from the current pricedb entry):

```bash
gnucash-plaintext account-balance mybook.gnucash \
    --as-of 2024-12-31 \
    --fx-rates rates.yaml
```

Non-CAD leaf accounts include `share_price` (exchange rate used) and `original` (amount in
the native currency) metadata lines, matching the transaction plaintext format.

The rates `account-balance --fx-rates` writes into the pricedb are ordinary [prices](#prices): source `user:price`, dated the day the command runs, at 12:00 local. `export-prices` writes them like any other price. To record a rate for another day, import a `price` block instead.

### Validate GnuCash ledger

Check ledger integrity:

```bash
# Full validation report
gnucash-plaintext validate mybook.gnucash

# Quick check (errors only)
gnucash-plaintext validate mybook.gnucash --quick

# Show statistics
gnucash-plaintext validate mybook.gnucash --stats

# Save report to file
gnucash-plaintext validate mybook.gnucash --report validation.txt
```

### Check whether a book is consistent and balanced: `--verify-integrity`

`validate` reads the ledger. `--verify-integrity` reads the statements, which is a different question: whether the figures the book produces hold together.

```bash
# On its own, on a book nobody is changing
gnucash-plaintext --verify-integrity mybook.gnucash

# On its own, to a date — its options come after the book
gnucash-plaintext --verify-integrity mybook.gnucash --as-of 2028-06-30

# After a command that writes, on the book it saved
gnucash-plaintext --verify-integrity import mybook.gnucash today.txt
```

Four things, each an exact comparison:

- **The balance sheet balances.** `total_assets` equals `total_liabilities_and_equity`. Every other figure on that balance sheet is GnuCash's own and only `total_unrealized_gains` is measured here, so a balance sheet that does not balance is one whose unrealized figure contradicts everything around it.
- **The income statement accounts for the retained earnings.** Drawn over the book's whole life, `net_income` is the sheet's `retained_earnings` together with what closing entries moved into equity: the income statement leaves out every entry with GnuCash's closing flag, which is what `close-books` writes, and the sheet's `retained_earnings` is only the profit not closed yet. Where the two disagree, the income statement left out a transaction that is no closing entry — one whose description matches its Closing Entries pattern. A book holding an income or expense account in another currency has this left unchecked, and says so: neither figure can be read for it.
- **Every income and expense account is kept in the book's own currency**, which is the account the statements warn about above.
- **No cost basis holds more of a currency than the accounts do**, per currency and side. Holding less is an ordinary state and is not reported: currency that arrived in a transaction stating no figure in the book's own currency has no cost, so no cost basis was opened for it. Holding more is the book offering currency it does not have. `fx-balances --verify-costs` runs as well, so one pass reports everything.

It prints what it looked at, what it could not look at and why, and then either that the book is consistent or each thing that is wrong:

```
Integrity check
  as of 2028-12-31, in CAD

  checked: every income and expense account is kept in the book's own currency
  checked: the balance sheet as of 2028-12-31 balances
  checked: the income statement's net income is the sheet's retained earnings and what closing entries moved into equity
  checked: no cost basis holds more of a currency than the accounts do
  checked: every cost basis agrees with the ledger it comes from

  The book is consistent and balanced.
```

On its own it exits 1 where something does not hold, so a daily run says so without anyone reading the report. After a command that writes, the book is reopened from disk — the book the next command will read, rather than a session a failed save never wrote.

`--as-of` draws the statements to a date, and without it they are drawn to the date of the book's last transaction, so every transaction is on the statements. `--currency` states the currency they are in, and without it the currency the book is kept in. With a currency that is not the book's own, the balance sheet and the income statement are listed as not checked: both convert every income and expense account at the rate of the statement's own date, so the sheet cannot balance on the book's own figures, and that is the currency the reader chose rather than a fault in the book.

**It is expensive**, which is why it is a flag rather than something every command does: each statement is a GnuCash report drawn through Guile, and the cost-basis pass walks every split in the book.

## Development

This project uses Docker for development to ensure a consistent environment across all platforms. GnuCash Python bindings are system-dependent and cannot be installed via pip, so Docker provides a reliable way to develop and test the application.

**Using Podman?** See [PODMAN.md](PODMAN.md) for Podman-specific instructions and compatibility notes.

### Getting Started

After cloning the repository, start the dev environment:

```bash
./scripts/dev-start.sh
```

**Windows users**: run from WSL2. Native PowerShell / CMD wrappers were
removed because Docker-in-Docker depends on the host's Unix socket;
Docker also runs meaningfully faster on Windows under WSL2.

**macOS, outside Docker**: the commands run against a MacPorts GnuCash, which
is the only mac install measured (`sudo port install gnucash py311-gnucash`,
then a venv built `--system-site-packages` so `import gnucash` works). `import`,
`export`, `balance-sheet`, `income-statement` and the `find-*` commands all
run; the **printed invoices, bills and PDF statements** — `print-invoice`, `print-bill`, and
`--output-format pdf` — do not, because they are laid out by WebKit through
`python3-gi` + `gir1.2-webkit2`, which no mac has. Use `--output-format html`,
or run those commands in Docker. A mac is not a supported build: the eleven
containers are, and `./scripts/test.sh` is still what tests a change — it works
on an Apple-silicon host, where the images run as arm64.

**What you get:**
- VS Code Server at https://localhost:8765 (password: `123456`)
  - **Note**: Uses self-signed SSL certificate - browser will show security warning
  - Click "Advanced" → "Proceed to localhost (unsafe)" to continue (safe for local dev)
- GnuCash Python bindings pre-installed and ready to use
- Python package installed with all dependencies
- Docker-in-Docker support — run test scripts from anywhere
- Live code sync - changes reflect immediately
- Git hooks automatically installed (linting + tests before commit)

**Inside VS Code Server terminal**, you can:
```bash
# Run tests directly (faster)
pytest tests/
pytest tests/unit/ -v

# Or use the same scripts as on host (Docker-in-Docker)
./scripts/test.sh
./scripts/test.sh debian12  # Test on different GnuCash version

# Use the CLI
gnucash-plaintext --help
gnucash-plaintext export myfile.gnucash output.txt
```

To stop the environment:
```bash
./scripts/dev-stop.sh
```

### Git Hooks

Git hooks are installed automatically when you run `./scripts/dev-start.sh`.

The pre-commit hook runs before every commit and checks:
- `ruff check` on the staged Python files
- The whole suite on all eleven supported GnuCash builds, through `./scripts/test-all-versions-parallel.sh`, with coverage recorded as it goes
- Those eleven runs added together, against 100% line and branch coverage, through `./scripts/coverage.sh --report-only`

The commit-msg hook then refuses a hard-wrapped message or an attribution line, and runs an independent AI review of the staged diff, with the commit message. It runs there because git runs the pre-commit hook before it reads the message; a review started from the pre-commit hook was handed none. For a `git commit` it runs only once the pre-commit checks have passed. A merge commit, which runs the commit-msg hook and not the pre-commit one, is not reviewed, and neither is a commit with nothing staged. `SKIP_AI_REVIEW=1` skips the review and nothing else.

A documentation-only commit skips the suite and the coverage gate; the AI review still runs. Commits are blocked if checks fail. To manually install hooks (if needed):

```bash
./scripts/install-hooks.sh
```

### Platform Support

- **Linux** and **macOS**: Full Docker-in-Docker support — same commands
  work on host and inside container.
- **Windows**: run from **WSL2**. Native PowerShell / CMD wrappers were
  removed (see "Getting Started" above for the rationale).

### Running Tests

```bash
# From host machine
./scripts/test.sh           # Run all tests with default image
./scripts/test.sh debian12  # Run with Debian 12 (GnuCash 4.13)
./scripts/test.sh latest tests/unit/  # Run specific test directory

# Inside VS Code Server
pytest tests/               # Direct execution (faster)
./scripts/test.sh           # Via Docker wrapper (Docker-in-Docker)
```

### Code Quality & Linting

This project uses [Ruff](https://docs.astral.sh/ruff/) for linting and formatting.

```bash
# Inside VS Code Server or dev container
# Check code for issues
ruff check .

# Auto-fix issues
ruff check --fix .

# Format code
ruff format .

# Check and format together
ruff check --fix . && ruff format .
```

**VS Code Integration**: Ruff extension is pre-installed in the dev environment. Code will be automatically formatted on save and imports will be organized.

### Supported GnuCash Versions

The project is tested against multiple GnuCash versions using different Docker base images:

| Distribution | GnuCash Version | Tag |
|--------------|----------------|-----|
| Debian 13 | 5.10 | `latest` |
| Debian 12 | 4.13 | `debian12` |
| Debian 11 | 4.4 | `debian11` |
| Debian 10 | 3.4 | `debian10` |
| Ubuntu 26.04 | 5.14 | `ubuntu26` |
| Ubuntu 24.04 | 5.5 | `ubuntu24` |
| Ubuntu 22.04 | 4.8 | `ubuntu22` |
| Ubuntu 20.04 | 3.8 | `ubuntu20` |
| Fedora 41 | 5.13 | `fedora41` |
| Arch Linux | 5.17 | `arch` |
| openSUSE Tumbleweed | 5.16 | `opensuse` |

Eleven builds, and the version is what each image's own package database reports rather than what the base distribution is expected to ship — `ubuntu24` has 5.5, not the 4.9 it was listed as for a long time. The last three build from their own Dockerfiles (`Dockerfile.fedora`, `Dockerfile.arch`, `Dockerfile.opensuse`) rather than from a `BASE_IMAGE` build argument.

The version changes what the commands cost, in both directions: newer GnuCash reads faster and writes slower, so the same 2,000-transaction `import --new` takes 2.8 s on 3.4 and 5.2 s on 5.16, while an export, a re-import that changes nothing, `fx-balances` and `find-transactions` are two to three times faster on 5.16. **[docs/performance.md](docs/performance.md)** has the figures for each command and each build, how they were measured, and the suite times for contributors picking a build to run.

**For a large book, use GnuCash 5.17 or later.** It is the first release that neither searches an account's whole list of splits for every split it reads, which slows opening a book up to 5.6, nor tests every split in the book for each account a balance sheet goes through, which slows a balance sheet with every account up to 5.16. "A large book: run GnuCash 5.17 or later" above has the measurements.

### Interactive Development Shell

```bash
# Start interactive bash shell in container
./scripts/shell.sh          # Use latest image
./scripts/shell.sh debian12 # Use Debian 12 image

# Inside container
cd /workspace
python3 -c "import gnucash; print('GnuCash available!')"
gnucash-plaintext --help
```

### Running Arbitrary Commands

```bash
# Run any command in Docker container
./scripts/run.sh python3 --version
./scripts/run.sh debian12 python3 script.py
./scripts/run.sh gnucash-plaintext --help
```

### More Information

For comprehensive documentation on Docker development, helper scripts, troubleshooting, and advanced usage, see [`scripts/README.md`](scripts/README.md).

Key topics covered:
- Docker Compose architecture (base image, dev image, volumes, DinD)
- Cross-platform script usage (Linux/macOS native; Windows via WSL2)
- Troubleshooting Docker socket permissions
- Fixing path mounting issues in Docker-in-Docker
- VS Code Server configuration and settings persistence
