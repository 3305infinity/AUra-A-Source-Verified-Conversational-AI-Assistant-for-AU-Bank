# Pages to save — pack-01

50 AU Bank public pages to save as PDF by hand, because the crawler is
blocked at the edge (HTTP 403) and no workaround is in scope. Each row is one
file. Save them into `var/supplied/pack-01/` using **exactly** the target
filename given — `scripts/build_manifest.py` matches on the `NN-` prefix and
the slug, and will refuse to guess if a name does not match.

Every URL below comes from `data/corpus/source-inventory.csv`. None was
invented, and none is a login or customer-specific page.

## How to save one

**HTML pages (all 50 here):**

1. Open the URL in Chrome while signed out.
2. Let the page finish loading — rate tables and fee tables are often
   rendered late, and a PDF taken too early silently loses them.
3. `Ctrl+P` → **Destination: Save as PDF**.
4. **More settings → uncheck "Headers and footers".** Leave "Background
   graphics" **on**, or table shading disappears and columns run together.
5. Paper size A4, Scale: Default.
6. Save into `var/supplied/pack-01/` with the exact target filename.

**If a page offers an official PDF** (a linked schedule of charges, MITC or
T&C document), download that file directly instead of printing the page, and
still save it under the target filename. A publisher's own PDF is better
evidence than a print of the page that links to it.

**Do not** edit, crop, merge or re-export the PDFs. They are the evidence.

## Before you start

```bash
mkdir -p var/supplied/pack-01
```

## If a page will not save

Leave the checkbox unticked and skip it. A short pack is fine; a pack with a
placeholder or a near-miss page in it is not. `build_manifest.py` reports
every file it cannot match rather than guessing, so anything you rename by
accident will surface there instead of quietly entering the corpus.

## The list (50 pages)

### schedule-of-charges (5)

| | # | URL | Target filename |
|---|---|---|---|
| [ ] | 01 | <https://www.au.bank.in/service-fee> | `01-service-fee-schedule-of-charges.pdf` |
| [ ] | 02 | <https://www.au.bank.in/fincare-service-fee> | `02-fincare-service-fee.pdf` |
| [ ] | 03 | <https://www.au.bank.in/schedule-of-charges-for-secured-business-loans> | `03-soc-secured-business-loans.pdf` |
| [ ] | 04 | <https://www.au.bank.in/business-banking/trade-schedule-of-charges> | `04-trade-schedule-of-charges.pdf` |
| [ ] | 05 | <https://www.au.bank.in/business-banking/intermediary-bank-charges> | `05-intermediary-bank-charges.pdf` |

### credit-card (8)

| | # | URL | Target filename |
|---|---|---|---|
| [ ] | 06 | <https://www.au.bank.in/personal-banking/credit-cards> | `06-credit-cards-hub.pdf` |
| [ ] | 07 | <https://www.au.bank.in/cards/credit-card> | `07-cards-credit-card.pdf` |
| [ ] | 09 | <https://www.au.bank.in/personal-banking/credit-cards/lit-credit-card> | `09-lit-credit-card.pdf` |
| [ ] | 10 | <https://www.au.bank.in/personal-banking/credit-cards/ananta-credit-card> | `10-ananta-credit-card.pdf` |
| [ ] | 11 | <https://www.au.bank.in/personal-banking/credit-cards/tejas-credit-card> | `11-tejas-credit-card.pdf` |
| [ ] | 12 | <https://www.au.bank.in/personal-banking/credit-cards/laksya-credit-card> | `12-laksya-credit-card.pdf` |
| [ ] | 13 | <https://www.au.bank.in/premium-banking/credit-cards/zenith-plus-credit-card> | `13-zenith-plus-credit-card.pdf` |
| [ ] | 14 | <https://www.au.bank.in/personal-banking/credit-cards/convert-to-emi> | `14-credit-card-convert-to-emi.pdf` |

### credit-card-mitc (1)

| | # | URL | Target filename |
|---|---|---|---|
| [ ] | 08 | <https://www.au.bank.in/cards/credit-card/documents> | `08-credit-card-documents-mitc.pdf` |

### savings-account (7)

| | # | URL | Target filename |
|---|---|---|---|
| [ ] | 15 | <https://www.au.bank.in/personal-banking/savings-account> | `15-savings-account-hub.pdf` |
| [ ] | 16 | <https://www.au.bank.in/personal-banking/savings-account/savings-account-value> | `16-savings-account-value.pdf` |
| [ ] | 17 | <https://www.au.bank.in/personal-banking/savings-account/digital-savings-account> | `17-digital-savings-account.pdf` |
| [ ] | 18 | <https://www.au.bank.in/personal-banking/savings-account/women-savings-account> | `18-women-savings-account.pdf` |
| [ ] | 19 | <https://www.au.bank.in/personal-banking/savings-account/kisan-savings-account> | `19-kisan-savings-account.pdf` |
| [ ] | 20 | <https://www.au.bank.in/personal-banking/savings-account/nri-savings-account> | `20-nri-savings-account.pdf` |
| [ ] | 21 | <https://www.au.bank.in/premium-banking/savings-account/royale-world> | `21-royale-world-savings-account.pdf` |

### current-account (5)

| | # | URL | Target filename |
|---|---|---|---|
| [ ] | 22 | <https://www.au.bank.in/personal-banking/current-account> | `22-current-account-hub.pdf` |
| [ ] | 23 | <https://www.au.bank.in/personal-banking/current-account/au-basic-current-account> | `23-au-basic-current-account.pdf` |
| [ ] | 24 | <https://www.au.bank.in/personal-banking/current-account/au-premium-current-account> | `24-au-premium-current-account.pdf` |
| [ ] | 25 | <https://www.au.bank.in/personal-banking/current-account/au-business-plus-current-account> | `25-au-business-plus-current-account.pdf` |
| [ ] | 26 | <https://www.au.bank.in/personal-banking/current-account/au-maximum-current-account> | `26-au-maximum-current-account.pdf` |

### interest-rates (6)

| | # | URL | Target filename |
|---|---|---|---|
| [ ] | 27 | <https://www.au.bank.in/interest-rates/savings-account-interest-rates> | `27-savings-account-interest-rates.pdf` |
| [ ] | 28 | <https://www.au.bank.in/interest-rates/fixed-deposit-interest-rates> | `28-fixed-deposit-interest-rates.pdf` |
| [ ] | 29 | <https://www.au.bank.in/interest-rates/recurring-deposits-interest-rates> | `29-recurring-deposit-interest-rates.pdf` |
| [ ] | 30 | <https://www.au.bank.in/interest-rate> | `30-interest-rate-hub.pdf` |
| [ ] | 31 | <https://www.au.bank.in/interest-rates/mclr> | `31-mclr.pdf` |
| [ ] | 32 | <https://www.au.bank.in/interest-rates/bulk-fixed-deposit-interest-rates> | `32-bulk-fd-interest-rates.pdf` |

### fixed-deposit (5)

| | # | URL | Target filename |
|---|---|---|---|
| [ ] | 33 | <https://www.au.bank.in/personal-banking/term-deposits/fixed-deposits> | `33-fixed-deposits-hub.pdf` |
| [ ] | 34 | <https://www.au.bank.in/personal-banking/term-deposits/fixed-deposits/regular-fixed-deposits> | `34-regular-fixed-deposits.pdf` |
| [ ] | 35 | <https://www.au.bank.in/personal-banking/term-deposits/fixed-deposits/5-year-tax-saving-fixed-deposit> | `35-tax-saving-fixed-deposit.pdf` |
| [ ] | 36 | <https://www.au.bank.in/personal-banking/term-deposits/recurring-deposits> | `36-recurring-deposits.pdf` |
| [ ] | 37 | <https://www.au.bank.in/personal-banking/term-deposits/overdraft-against-fixed-deposit> | `37-overdraft-against-fd.pdf` |

### personal-loan (1)

| | # | URL | Target filename |
|---|---|---|---|
| [ ] | 38 | <https://www.au.bank.in/personal-banking/personal-loan> | `38-personal-loan.pdf` |

### home-loan (4)

| | # | URL | Target filename |
|---|---|---|---|
| [ ] | 39 | <https://www.au.bank.in/personal-banking/home-loan> | `39-home-loan-hub.pdf` |
| [ ] | 40 | <https://www.au.bank.in/personal-banking/home-loan/home-purchase-loan> | `40-home-purchase-loan.pdf` |
| [ ] | 41 | <https://www.au.bank.in/personal-banking/home-loan/home-balance-transfer> | `41-home-balance-transfer.pdf` |
| [ ] | 42 | <https://www.au.bank.in/personal-banking/loan-against-property> | `42-loan-against-property.pdf` |

### vehicle-loan (2)

| | # | URL | Target filename |
|---|---|---|---|
| [ ] | 43 | <https://www.au.bank.in/business-banking/vehicle-loan/car-loan> | `43-car-loan-hub.pdf` |
| [ ] | 44 | <https://www.au.bank.in/business-banking/vehicle-loan/car-loan/new-car-loan> | `44-new-car-loan.pdf` |

### business-loan (1)

| | # | URL | Target filename |
|---|---|---|---|
| [ ] | 45 | <https://www.au.bank.in/business-banking/business-loan/unsecured-business-loan> | `45-unsecured-business-loan.pdf` |

### debit-card (2)

| | # | URL | Target filename |
|---|---|---|---|
| [ ] | 46 | <https://www.au.bank.in/personal-banking/debit-cards/rupay-platinum-debit-card> | `46-rupay-platinum-debit-card.pdf` |
| [ ] | 47 | <https://www.au.bank.in/premium-banking/debit-cards/au-eternity-debit-card> | `47-au-eternity-debit-card.pdf` |

### faq (2)

| | # | URL | Target filename |
|---|---|---|---|
| [ ] | 48 | <https://www.au.bank.in/faq> | `48-faq-hub.pdf` |
| [ ] | 50 | <https://www.au.bank.in/personal-banking/digital-banking/au-0101-mobile-banking-app/faqs> | `50-au-0101-mobile-app-faqs.pdf` |

### terms-and-policies (1)

| | # | URL | Target filename |
|---|---|---|---|
| [ ] | 49 | <https://www.au.bank.in/terms-and-conditions> | `49-terms-and-conditions.pdf` |

## Effective dates — `effective_dates.csv`

`build_manifest.py` never derives `effective_date`. The inventory's
`last_modified` is a sitemap hint about the page, not a date the bank stated on
the document, and AUra must never show an inferred date as though the source
carried one.

Dates go in **`<pack>/effective_dates.csv`**, not in `manifest.csv`:

```csv
file,effective_date
# 01: "W.e.f 5th Apr 2026, the service fees on your AU a/c have been revised."
01-service-fee-schedule-of-charges.pdf,2026-04-05
```

The manifest is rewritten from scratch on every run, so a date typed into it
directly is blanked the next time the script runs — which happened. A `#` line
records the sentence the date was read from, so the claim can be checked later
without reopening the PDF. A file with no row keeps a blank date and the UI
labels it "not available".

## Extra PDFs the pages link to — `extras.csv`

Several fee pages carry no figures at all. `/service-fee`, for example, is a
wrapper: the amounts live in a PDF behind "Download PDF for all Savings Account
service fees and charges". Printing the page captures the navigation and none
of the data.

Save that PDF too and declare it in **`<pack>/extras.csv`**:

```csv
file,url,parent_page,title
sa-schedule-of-charges.pdf,https://www.au.bank.in/documents/....pdf,https://www.au.bank.in/service-fee,Savings Account schedule of charges
```

* `file` — the saved filename. No `NN-` prefix: an extra is matched by name,
  not by a number in the issued list.
* `url` — **the PDF's own URL**, copied from the link (right-click → Copy link
  address). This becomes the citation AUra shows, so it must be the document's
  address and not the page that linked to it.
* `parent_page` — the listed page you found it on. Recorded in the approval
  reason so the provenance survives.
* `title` — what the link called it. Left blank, the filename is used; nothing
  is invented.

Then:

```bash
python scripts/build_manifest.py          # checks the domains, writes the manifest
python scripts/register_extras.py --dry-run
python scripts/register_extras.py         # register + approve the PDF URLs
python scripts/import_corpus.py --pack ... --manifest ...
```

Every extra URL is checked against `config/approved_sources.yaml`, the same
allowlist the crawler obeys. A URL on a domain that is not listed there is
**left out of the manifest and reported**, and neither script will register it.
Adding a domain — an asset or CDN host, say — is a person's decision, taken
once and written into that file with a note; it is not something a script does
to make its own import succeed.
