# PDFs to download by hand

**Why this file exists.** The AU Bank site serves this repo's crawler a 403.
On 20 Dec 2026, `https://www.au.bank.in/service-fee` answered 200 once and its
DOM was read for `.pdf` anchors — 277 of them, all on `www.au.bank.in`. The
very next request to that host, for `/fincare-service-fee`, came back **HTTP
403**. Per the project rule, fetching on that host stopped there: no retry, no
user-agent change, no challenge solving, no cookies from anyone's browser. So
**no PDF was downloaded by the machine**, and the fifteen below have to be
fetched by a person with a browser.

These are the fifteen most useful of the 277, chosen because they contain the
fee tables the demo questions ask about. Every URL is the document's own
address, taken from the page's HTML — none is guessed or constructed.

## How to use this list

1. Click a link. Chrome opens the PDF.
2. **Ctrl+S** and save it to your Downloads folder. Do not rename it — the
   helper matches it by its original name.
3. When you have saved some or all of them, run:

   ```bash
   .venv/Scripts/python.exe scripts/pack_helper.py --collect
   ```

   It watches Downloads, moves each PDF into `var/supplied/pack-01/` under the
   target name below, checks the file has extractable text (an image-only scan
   is rejected, not imported), and appends the row to `extras.csv`.
4. Anything you skip simply stays unanswerable. A short pack is fine; a wrong
   row is not.

## The list

All fifteen are linked from <https://www.au.bank.in/service-fee>.

<!-- parent: https://www.au.bank.in/service-fee -->


| # | Document | Target filename | Link |
|---|---|---|---|
| 1 | Savings accounts — consolidated schedule of charges (English) | `e01-savings-soc-en.pdf` | [consolidated-SOC-Resident-Savings-Accounts-EN.pdf](https://www.au.bank.in/content-fragmnets/pdf/service-fees/savings-account/consolidated-SOC-Resident-Savings-Accounts-EN.pdf) |
| 2 | CASA service fee ("click here" on the fee page) | `e02-casa-service-fee.pdf` | [au-casa-service-fee.pdf](https://www.au.bank.in/content-fragmnets/pdf/service-fees/au-casa-service-fee.pdf) |
| 3 | Savings accounts — consolidated schedule of charges (Hindi) | `e03-savings-soc-hindi.pdf` | [Consolidated-SOC-Hindi.pdf](https://www.au.bank.in/content-fragmnets/pdf/service-fees/savings-account/Consolidated-SOC-Hindi.pdf) |
| 4 | Debit card schedule of charges | `e04-debit-card-soc.pdf` | [Debit-Card-SOC.pdf](https://www.au.bank.in/content-fragmnets/pdf/service-fees/debit-card/Debit-Card-SOC.pdf) |
| 5 | Personal loan schedule of charges | `e05-personal-loan-soc.pdf` | [Schedule-of-Charges-personal-loan.pdf](https://www.au.bank.in/content-fragmnets/pdf/service-fees/loan/Schedule-of-Charges-personal-loan-Schedule-of-Charges-personal-loan.pdf) |
| 6 | Home loan schedule of charges | `e06-home-loan-soc.pdf` | [soc-homeloan-home-loan-soc.pdf](https://www.au.bank.in/content-fragmnets/pdf/service-fees/loan/soc-homeloan-home-loan-soc.pdf) |
| 7 | Gold loan schedule of charges | `e07-gold-loan-soc.pdf` | [SOC_Gold-Loan.pdf](https://www.au.bank.in/content-fragmnets/pdf/service-fees/loan/SOC_Gold-Loan.pdf) |
| 8 | Safe deposit locker schedule of charges | `e08-locker-soc.pdf` | [soc-safe-deposit-bank-locker.pdf](https://www.au.bank.in/content-fragmnets/pdf/service-fees/safe-deposit-locker/soc-safe-deposit-bank-locker-soc-safe-deposit-bank-locker.pdf) |
| 9 | Consumer durable loan schedule of charges | `e09-consumer-durable-loan-soc.pdf` | [soc-consumer-durable-loan.pdf](https://www.au.bank.in/content-fragmnets/pdf/service-fees/loan/soc-consumer-durable-loan-consumer-durable-loan-soc.pdf) |
| 10 | Micro finance loans schedule of charges | `e10-micro-finance-loans-soc.pdf` | [Micro-Finance-Loans.pdf](https://www.au.bank.in/content-fragmnets/pdf/service-fees/loan/Micro-Finance-Loans.pdf) |
| 11 | Current account — exclusive service fees (Oct 25) | `e11-current-account-exclusive-soc.pdf` | [current-account_exclusive-service-fees-oct25.pdf](https://www.au.bank.in/content-fragmnets/pdf/service-fees/current-account/current-account_exclusive-service-fees-oct25-20217.pdf) |
| 12 | AU Vyapar current account charges | `e12-vyapar-current-account-soc.pdf` | [au-vyapar-current-account.pdf](https://www.au.bank.in/content-fragmnets/pdf/service-fees/current-account/au-vyapar-current-account_20244-new.pdf) |
| 13 | AU Current Account Basic charges | `e13-current-account-basic-soc.pdf` | [AU Current Account Basic.pdf](https://www.au.bank.in/content-fragmnets/pdf/service-fees/current-account/AU%20Current%20Account%20Basic_20210-new.pdf) |
| 14 | AU Lite current account charges | `e14-lite-current-account-soc.pdf` | [AU-Lite-Current-Account.pdf](https://www.au.bank.in/content-fragmnets/pdf/service-fees/current-account/AU-Lite-Current-Account.pdf) |
| 15 | Fixed deposit overdraft account charges | `e15-fd-overdraft-soc.pdf` | [Fixed-Deposit-Overdraft-Account.pdf](https://www.au.bank.in/content-fragmnets/pdf/service-fees/current-account/Fixed-Deposit-Overdraft-Account.pdf) |

## What is *not* here, and why

**Credit card charges and the credit card MITC.** The demo's first question
asks about a late payment charge on a credit card. That document is linked
from the credit-card pages, not from `/service-fee`, and those pages are
behind the same 403. No credit-card fee PDF could be listed without opening a
page the host has refused, so none is. If you have one, save it and add a row
to `extras.csv` by hand — the import path is the same.

The remaining 262 links from `/service-fee` are mostly superseded versions
(under an `/old/` path) and per-product current-account sheets. The full list
is in `var/supplied/pdf-links.json` if a demo question needs one of them.

## Effective dates

After collecting, open each PDF and look for a line like "w.e.f. 5th Apr 2026"
or "Service Fee applicable from …". Put only dates the document states in its
own words into `var/supplied/pack-01/effective_dates.csv`:

```csv
file,effective_date
# e01: "<the sentence you read it from>"
e01-savings-soc-en.pdf,2026-04-05
```

Nothing infers a date from a file timestamp or a sitemap. A document that
states none keeps a blank cell, and the UI labels it "not available".
