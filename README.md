# Discogs Chaos Finder

A local web and command-line tool that searches your Discogs wantlist and
finds marketplace sellers who, between them, stock several of the records you
want — grouping different pressings of the same album so they count as one
"target album".

[Test results and verification steps](TESTING.md)

> **Status:** Working. It groups your wantlist into albums, lets you pick
> targets, and cross-references named sellers' inventories to find who can
> supply *all* your chosen albums.

---

## Important: how seller searching works (and why)

The Discogs API can list **a seller's** inventory, but it has **no way** to ask
"who is selling this release?" — that's a deliberate design choice on Discogs'
part, and their marketplace web pages are bot-protected. Scraping them would
break Discogs' terms of service.

So this tool works the other way around, entirely within the official API:

1. You browse the Discogs marketplace **in your web browser** for the albums you
   want, and copy a few **seller usernames** (e.g. ones with cheap UK copies).
2. The tool pulls each seller's inventory via the official API and does all the
   cross-referencing for you: variant grouping, the "one from every album"
   logic, UK-shipping flagging, and sorting by total price.

You do ~30 seconds of copy-pasting; the tool does the tedious comparison.

---

## What it does

1. Loads your settings from a `.env` file and authenticates to Discogs.
2. Fetches your **entire** wantlist and groups it into albums (artist + title),
   so all pressings of one album count as a single target.
3. Lets you choose target albums **by row number or by search term**
   (e.g. `2, 14` or `dangerous woman, thank u`).
4. Asks for candidate **seller usernames** (typed in, or from a `sellers.txt`).
5. Scans each seller's inventory (cheapest copies first) and keeps only sellers
   who can supply **at least one listing from every album group you chose**.
   A seller with three *Dangerous Woman* pressings only satisfies the
   *Dangerous Woman* group — not three different groups.
6. Shows each listing's **ships-from country** (your country is highlighted)
   and shipping price, so you can judge UK-shippability.
7. Prints qualifying sellers **sorted by total item price**, and saves a
   formatted Excel spreadsheet, **`chaos_results.xlsx`**, containing **every**
   seller's matching items. In the spreadsheet:
   - sellers are sorted **A–Z**;
   - rows for sellers who have **all** your chosen albums are **highlighted
     green**;
   - column headers and seller names are **bold**, text wraps, and listing URLs
     are clickable.

   Columns: seller, location, album, exact release/variant, media condition,
   sleeve condition, price, currency, ships-from, shipping, listing URL,
   "has all albums", and the seller's total.

---

## Requirements

- Python 3.12 for the tested development setup
- A free Discogs account and a **personal access token**

## Setup

1. **Get a Discogs token.** Go to
   <https://www.discogs.com/settings/developers> and click
   *Generate new token*. Copy the token.

2. **Create your `.env` file.** Copy the example and fill in your details:

   ```powershell
   copy .env.example .env
   ```

   Then edit `.env`:

   ```env
   DISCOGS_TOKEN=your_personal_access_token_here
   DISCOGS_USERNAME=your_username_here
   SHIP_TO_COUNTRY=United Kingdom
   ```

   Your `.env` file is listed in `.gitignore`. This protects untracked files
   during normal Git use; it does not protect files already tracked, added
   with `git add -f`, or uploaded through GitHub's file-upload interface.

3. **Create a virtual environment and install the packages.**

   ```powershell
   python -m venv .venv
   .venv\Scripts\activate
   python -m pip install -r requirements-lock.txt
   ```

## Run the web interface

Run `python app.py` for local access. The app opens a browser on loopback.
When Team Lab is already using port 8000, use
`python -m uvicorn app:app --host 127.0.0.1 --port 8001 --no-access-log`
and open port 8001 instead. Other processes on the same computer can use the
local service. Keep this app on a trusted single-user machine.

### Optional private network access

Use `python app.py` with all four of these environment variables set. Set
`DISCOGS_LAN_IP` to the private IPv4 address of the chosen interface and
`DISCOGS_LAN_PASSWORD` to a separate random password of at least 24 characters.
Set `DISCOGS_TLS_CERT` and `DISCOGS_TLS_KEY` to paths outside the checkout.
Use a certificate trusted by the client, with the IP in its subject alternative
names. Open the printed HTTPS address and sign in as `discogs`. Anyone with
these credentials can use the account, read the wantlist and create exports.
Restrict firewall access to trusted devices. Never port-forward this service.
Unset the LAN variables to return to local mode.

### Find listings

1. Your wantlist loads automatically, **grouped by Discogs master release**.
   Tick a whole album, or expand it (▶) to tick individual pressings. The
   master checkbox shows a "partial" (indeterminate) state when only some
   variants are ticked.
2. Paste seller usernames into the box (one per line).
3. Click **Search sellers**. Live progress messages appear while it works.
4. Results show in a table (full-match sellers highlighted green). Click
   **Export to Excel** to download the same formatted spreadsheet as the CLI.

## Run it — command line

```powershell
python main.py
```

Then follow the prompts:

1. It prints your wantlist grouped into numbered album groups.
2. **Choose targets** — type row numbers and/or search terms, e.g.
   `dangerous woman, thank u, a moment apart` or `2, 14, 15`.
3. **Enter sellers** — paste seller usernames separated by commas, or type
   `file` to read them from a `sellers.txt` file (one username per line).
4. It scans each seller and prints the sellers who can supply *all* your chosen
   albums, cheapest total first — and saves a formatted `chaos_results.xlsx`
   spreadsheet with every seller's matching items (full-match sellers
   highlighted green).

> **Note on speed:** Discogs limits API calls to ~60/minute, so the tool paces
> itself (about one request per second). To stay fast even with huge shops
> (some sellers have 40,000+ items), it **searches** each seller's inventory by
> album title rather than downloading their whole shop.

### How matching works

A seller's listing counts toward an album group if **either**:

- its release ID is one of the exact pressings on your wantlist, **or**
- its **artist and title both match** the album group.

The second rule matters: it means a seller's *different pressing* of an album
(one you didn't specifically wantlist) still counts — which is the whole point
of grouping variants. (Matching ignores case, accents, and Discogs quirks like
`Artist (2)` or trailing `*`.)

### Debug commands

If a seller isn't matching as expected, these help diagnose why:

```powershell
# Inspect a seller's inventory endpoint (status, pagination, sample data).
# --max-pages limits how much it fetches (default 3) so you don't pull 40k items.
python main.py --debug-seller Juno_Records --max-pages 3

# Test whether/how the inventory search filter works for a seller.
python main.py --debug-seller-search Juno_Records "Dangerous Woman"
```

---

## The packages we use

| Package          | Why                                              |
| ---------------- | ------------------------------------------------ |
| `requests`       | Makes the HTTP calls to the Discogs API.         |
| `python-dotenv`  | Reads secrets from your `.env` file.             |
| `rich`           | Prints nice tables and colours in the terminal.  |
| `pandas`         | Builds the results table.                        |
| `openpyxl`       | Writes & styles the Excel (`.xlsx`) spreadsheet. |

## Troubleshooting

- **`DISCOGS_TOKEN is missing`** — you haven't created a `.env` file yet, or it
  doesn't contain the token. Copy `.env.example` to `.env` and fill it in.
- **`Authentication failed (401)`** — your token is wrong or expired. Generate
  a new one on the Discogs developers page.
- **`Not found (404)`** — your `DISCOGS_USERNAME` is misspelled.
- **`Rate limited (429)`** — Discogs limits how often you can call the API.
  Wait a minute and run it again.

## A note on your token

Treat your Discogs token like a password. If it is exposed (for example, in a
commit, chat or screenshot), revoke the exposed token on the Discogs developers
page and generate a replacement. Creating a new token alone should not be
assumed to revoke the old one.

## Repository hygiene

Commit the Python and frontend source, `requirements.txt`, documentation,
`.gitignore`, and the placeholder `.env.example`. Keep real environment files,
virtual environments, caches, `sellers.txt`, generated spreadsheets, and local
assistant settings on your machine. Back up personal exports and secrets
separately using storage appropriate for their sensitivity. Do not upload the
whole project folder through GitHub's file-upload interface.

For development run `python -m pytest -q` with the locked dependencies.
Tests use synthetic data and temporary exports. See [security and risk register](SECURITY.md)
and [security review](SECURITY_REVIEW.md) for controls and limitations.
Personal spreadsheets and CSV files are ignored by default.

## API reference

This project uses the official Discogs API:
<https://www.discogs.com/developers>

## Licence

The [MIT License](LICENSE) covers this project’s original source code.
Third-party libraries, Discogs data and exchange-rate data remain subject to
their own licences and terms. See [third-party notices](THIRD_PARTY.md).
