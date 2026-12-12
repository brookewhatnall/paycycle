# Importing statements

Paycycle imports Revolut statement CSVs. By default, only the `Current` account counts toward your budget. See below for how to include other accounts or add support for another bank.

## Export from Revolut

1. In the Revolut app, open the account and tap **Statement**.
2. Choose **Excel/CSV** (not PDF).
3. Pick the date range. Overlapping ranges are fine: rows already imported are recognised.
4. Export and move the file to the computer that runs Paycycle.

If you have several accounts or pockets, export them all. Rows from accounts that do not count toward spending are still useful: a goal can follow a savings pocket's balance.

On the **Import** screen, drop or select the file. To import from the terminal, run:

```sh
paycycle import account-statement.csv
```

The summary shows how many rows were new, updated, skipped or filed automatically. It also shows how many still need a category.

## Columns

| Column | Used for |
|---|---|
| `Type` | Stored and shown (card payment, transfer, top-up, exchange, fee...). Not used for maths. |
| `Product` | Which account the row belongs to, for example `Current`, `Savings`, or a pocket name. Decides whether the row counts (see below). Empty means `Current`. |
| `Started Date` | The date and time of the payment. The cycle is decided by this date. Required. |
| `Completed Date` | Empty while a payment is pending. |
| `Description` | The merchant or transfer text. Paycycle derives the merchant key from it. |
| `Amount` | Signed amount: negative is money out. |
| `Fee` | Positive fee. The money effect of a row is `Amount - Fee`. |
| `Currency` | Only `EUR` rows count toward totals. Others are imported and listed with a "not in totals" tag. |
| `State` | `COMPLETED` and `PENDING` rows are imported. `REVERTED`, `DECLINED` and `FAILED` rows are skipped. |
| `Balance` | Optional. The account balance after the row. Goals that follow an account read it. |

The parser requires `Type, Product, Started Date, Completed Date, Description, Amount, Fee, Currency, State`. If any are missing, the import stops and reports the missing columns.

### Row identity

Each row gets an id from a hash of product, start time, description, amount and currency. Two identical lines in one file get a counter so both are kept. Because the id does not depend on the state or the completed date, a pending payment that completes later is updated in place when you import the next statement.

## Which rows count

The setting `counted_products` lists the accounts whose rows count toward spending, income and budgets. It is `Current` by default.

Rows from other products are imported and shown in the transaction list with a "not in totals" tag. They matter in two places:

- a goal can follow the newest `Balance` of a product,
- `GET /api/budget/products` lists every product with its latest balance.

To count another account too:

```sh
curl -X PATCH http://127.0.0.1:8780/api/budget/settings \
  -H 'Content-Type: application/json' -d '{"counted_products": "Current,Joint"}'
```

## Moves to pockets and vaults

Moving money from the main account to a savings pocket shows up twice in the export:

```
TRANSFER,Current,...,To pocket EUR Savings from EUR,-300.00,...
TRANSFER,Savings,...,To pocket EUR Savings from EUR,300.00,...
```

Only the `Current` line counts, because `Savings` is not a counted product. File it under a category of kind **savings** and it shows as "moved to savings" instead of spending. A `starts_with` rule such as `to pocket eur savings` files every future move automatically.

The pocket's own line is still useful: its `Balance` column is what a goal that follows the `Savings` product reads, so interest paid into the pocket counts toward the goal too.

Use kind **transfer** for money that is neither spending nor saving, such as moving money between your own accounts or a currency exchange.

## Adding another bank

To support another bank, write a parser that converts its export into Paycycle's normalised rows.

1. Create `paycycle/<bank>.py` with a `parse(text) -> ParseResult` function, using the `Row` and `ParseResult` dataclasses from `paycycle/revolut.py`. Each row needs:
   - a stable `id` (hash the fields that never change for that payment, and prefix it, for example `xb_`),
   - `product`, `date` (`YYYY-MM-DD`), `started_at`, `description`, `merchant_key` (use `merchants.merchant_key()`),
   - `amount_cents` and `fee_cents` as integers (use `money.to_cents()`, never floats),
   - `currency`, `state`, and `balance_cents` if the bank provides it.
2. Raise a `ValueError` subclass with a readable message when the file is not in that format. The API turns it into a 400 or 422 and the UI shows the message.
3. In `importer.import_csv()`, pick the parser by looking at the header row.
4. Add a small synthetic fixture under `tests/fixtures/` and tests like `tests/test_revolut.py`. Never commit a real statement.

Sign conventions matter: money out must be negative, and the fee must be a separate positive number (or zero).
