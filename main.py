"""
Discogs Chaos Finder
====================

Finds Discogs marketplace sellers who, between them, can satisfy SEVERAL
albums from your wantlist at once — grouping different pressings/variants of
the same album so they count as ONE target album.

How it works (and why):
-----------------------
The Discogs API can list a *seller's* inventory, but it has NO way to ask
"who is selling this release?". So the workflow is:

  1. We fetch your wantlist and group it into albums (artist + title).
  2. You choose which album groups to hunt for.
  3. You paste in a few seller usernames (found by browsing the Discogs
     marketplace for those albums in your web browser).
  4. The tool pulls each seller's inventory and works out which sellers can
     supply AT LEAST ONE listing from EVERY album group you chose.
  5. Results are filtered/flagged for UK shipping and sorted by total price.

This stays entirely within Discogs' official, documented API and rate limits.

Run it with:

    python main.py
"""

# --- Standard library ---
import os
import sys
import time
import json
import hashlib
import argparse
import threading
import unicodedata
import concurrent.futures
from urllib.parse import urlsplit

# --- Third-party packages (see requirements.txt) ---
import requests
import pandas as pd
from dotenv import load_dotenv
from rich.console import Console
from rich.table import Table
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

# On Windows the default terminal encoding (cp1252) can't print many
# characters that appear in album titles (curly quotes, accents, "…", CJK
# text, etc.). Switching stdout/stderr to UTF-8 prevents crashes.
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass

console = Console()

# ---------------------------------------------------------------------------
# Settings / constants
# ---------------------------------------------------------------------------
DISCOGS_API = "https://api.discogs.com"

# Discogs REQUIRES a User-Agent identifying your app. Edit the contact if you
# publish this. Format: "AppName/Version +url".
USER_AGENT = "DiscogsChaosFinder/0.2 +https://github.com/Camel360/Discogs-wallet-destroyer"

# Discogs allows ~60 authenticated requests per minute. We keep ~1.1s between
# calls to stay safely under that without needing to count.
MIN_REQUEST_INTERVAL = 1.1

# When the Discogs rate-limit headers say we have this few requests left in the
# current window, we automatically ease off (add an extra gap) to avoid a 429.
RATELIMIT_SLOWDOWN_THRESHOLD = 5

# How many sellers to search at the same time. Several searches can overlap
# their network waits, but they all share ONE rate limiter, so we never exceed
# Discogs' request rate no matter how high this is. Kept low (3) to be polite.
MAX_CONCURRENT_SELLERS = 3

# Early-stop: a seller is abandoned once it's impossible for them to reach this
# many matching album groups. Used by the CLI (default 3). The web app passes 1
# so its results are unchanged. Capped at the number of albums actually chosen.
DEFAULT_MIN_MATCHES = 3

# Local cache of seller scan results so repeat searches don't re-hit Discogs.
SELLER_CACHE_FILE = "seller_cache.json"   # survives restarts; ignored by git
SELLER_CACHE_TTL = 24 * 60 * 60           # entries older than this are ignored

# The inventory endpoint supports an undocumented but reliable `q=` search.
# We search each seller's inventory by album title instead of scanning their
# whole shop (some sellers have 40,000+ items!). This caps how many pages of
# search results we read per album — usually it's just one.
SEARCH_MAX_PAGES = 5

# Where we save the results spreadsheet (ignored by git via *.xlsx).
RESULTS_XLSX = "chaos_results.xlsx"

# --- Currency conversion ---------------------------------------------------
# Seller prices come back in many currencies (GBP, EUR, USD, JPY, …). To compare
# them fairly we convert every price into GBP. We fetch exchange rates from a
# free, no-API-key service, cache them in a file, and only refresh once a day.
#
# open.er-api.com returns rates with GBP as the base, e.g.
#   { "result": "success", "base_code": "GBP",
#     "rates": { "GBP": 1, "USD": 1.27, "EUR": 1.17, "JPY": 190, ... } }
# Each rate is "how many of that currency you get for 1 GBP", so to turn an
# amount in currency C into GBP we divide:  gbp = amount / rates[C].
RATES_API_URL = "https://open.er-api.com/v6/latest/GBP"
RATES_CACHE_FILE = "exchange_rates.json"   # local cache (ignored by git)
RATES_MAX_AGE = 24 * 60 * 60               # refresh rates after one day (seconds)

# A few currencies that are normally written WITHOUT decimal places (e.g. JPY
# is "¥19,000", not "¥19,000.00"). Anything not listed gets 2 decimals.
ZERO_DECIMAL_CURRENCIES = {"JPY", "KRW", "HUF", "ISK", "CLP", "VND"}

# Symbols shown in front of an original price. If a currency isn't here we just
# show its 3-letter code, which is always printed too, so it's never ambiguous.
CURRENCY_SYMBOLS = {
    "GBP": "£", "EUR": "€", "USD": "$", "JPY": "¥", "AUD": "A$", "CAD": "C$",
    "CHF": "CHF ", "HKD": "HK$", "NZD": "NZ$", "SEK": "kr ", "NOK": "kr ",
    "DKK": "kr ", "PLN": "zł ", "CZK": "Kč ", "ZAR": "R ", "SGD": "S$",
}

# When True, print a line for EVERY seller listing we examine while matching,
# showing its title, its release id, and whether that id is in your selected
# wantlist ids. Toggled by the CLI flag --debug-matching (and the web app can
# set it too). Off by default so normal runs stay quiet.
DEBUG_MATCHING = False

# When False (the default), the command-line tool prints ONLY high-level
# progress ("Loading wantlist…", "Found N matching sellers", etc.) plus any
# warnings/errors. When True (via --verbose), it also prints the full result
# tables and per-seller scanning detail. The web app and Excel export are the
# primary interfaces now, so the terminal stays quiet unless you ask for detail.
VERBOSE = False


# ---------------------------------------------------------------------------
# 1. Settings
# ---------------------------------------------------------------------------
def load_settings():
    """Read DISCOGS_TOKEN, DISCOGS_USERNAME and SHIP_TO_COUNTRY from .env."""
    load_dotenv()
    token = os.getenv("DISCOGS_TOKEN")
    username = os.getenv("DISCOGS_USERNAME")
    ship_to = os.getenv("SHIP_TO_COUNTRY", "United Kingdom")

    if not token:
        console.print(
            "[bold red]Error:[/] DISCOGS_TOKEN is missing.\n"
            "Copy [bold].env.example[/] to [bold].env[/] and add your token."
        )
        sys.exit(1)
    if not username:
        console.print(
            "[bold red]Error:[/] DISCOGS_USERNAME is missing.\n"
            "Add your Discogs username to the [bold].env[/] file."
        )
        sys.exit(1)

    return token, username, ship_to


def make_session(token):
    """Build a requests Session with auth + User-Agent set once."""
    session = requests.Session()
    session.headers.update({
        "User-Agent": USER_AGENT,
        "Authorization": f"Discogs token={token}",
    })
    return session


# ---------------------------------------------------------------------------
# 2. A safe, rate-limit-aware GET helper
# ---------------------------------------------------------------------------
class _RateLimiter:
    """
    Thread-safe pacing for Discogs API calls.

    Even when several seller searches run at once, requests must still be spaced
    out so we stay under Discogs' ~60-per-minute limit. Each caller reserves the
    *next* time-slot (slots are handed out spaced by `interval`) and then sleeps
    until that slot. Because the sleep happens OUTSIDE the lock, threads wait
    concurrently and their network time overlaps — instead of stacking up — yet
    the requests themselves still leave at a safe, steady rate.
    """

    def __init__(self, interval):
        self.interval = interval
        self.lock = threading.Lock()
        self.next_allowed = 0.0
        # Latest numbers from the response headers (shown in verbose mode).
        self.limit = None
        self.used = None
        self.remaining = None

    def acquire(self):
        """Block until this caller is allowed to make its request."""
        with self.lock:
            now = time.time()
            wait = max(0.0, self.next_allowed - now)
            self.next_allowed = max(now, self.next_allowed) + self.interval
        if wait > 0:
            time.sleep(wait)

    def note_headers(self, limit, used, remaining):
        """Record the rate-limit headers and ease off if we're running low."""
        with self.lock:
            self.limit, self.used, self.remaining = limit, used, remaining
            if (remaining is not None
                    and remaining <= RATELIMIT_SLOWDOWN_THRESHOLD):
                # Push the next slot back so we slow down automatically.
                self.next_allowed = max(self.next_allowed, time.time()) + self.interval


# One shared limiter for the whole program.
_rate_limiter = _RateLimiter(MIN_REQUEST_INTERVAL)


def _header_int(headers, name):
    """Read an integer response header, or None if missing/not a number."""
    value = headers.get(name)
    if value is not None and str(value).isdigit():
        return int(value)
    return None


def get(session, url, params=None, fatal=True):
    """
    Perform one GET request, handling the things that commonly go wrong.

    fatal=True  -> on a serious error, print a message and stop the program.
    fatal=False -> on error, return None so the caller can skip and continue
                   (used when scanning sellers: one bad seller shouldn't kill
                   the whole run).

    Returns parsed JSON (a dict) on success, or None on a non-fatal error.
    """
    # Try a few times so a single rate-limit blip doesn't end the run.
    for attempt in range(4):
        _rate_limiter.acquire()
        try:
            response = session.get(url, params=params, timeout=30)
        except requests.exceptions.RequestException:
            if fatal:
                console.print("[bold red]Network error:[/] Request failed.")
                sys.exit(1)
            console.print("[yellow]Network error (skipping):[/] Request failed.")
            return None

        # 429 = rate limited. Wait and retry.
        if response.status_code == 429:
            wait = int(response.headers.get("Retry-After", 60))
            console.print(
                f"[yellow]Rate limited. Waiting {wait}s before retrying…[/]"
            )
            time.sleep(wait)
            continue

        if response.status_code == 401:
            # A bad token is always fatal — nothing will work.
            console.print(
                "[bold red]Authentication failed (401).[/] "
                "Your DISCOGS_TOKEN looks wrong or expired."
            )
            sys.exit(1)

        if response.status_code == 404:
            if fatal:
                console.print(
                    "[bold red]Not found (404).[/] "
                    "Check DISCOGS_USERNAME is spelled correctly."
                )
                sys.exit(1)
            return None  # e.g. a seller username that doesn't exist

        if not response.ok:
            if fatal:
                console.print(
                    f"[bold red]Request failed[/] (status {response.status_code})."
                )
                sys.exit(1)
            console.print(
                f"[yellow]Request failed (status {response.status_code}), skipping.[/]"
            )
            return None

        # Success — record the live rate-limit headers so the limiter can ease
        # off automatically if we're running low (and log them in verbose mode).
        limit = _header_int(response.headers, "X-Discogs-Ratelimit")
        used = _header_int(response.headers, "X-Discogs-Ratelimit-Used")
        remaining = _header_int(response.headers, "X-Discogs-Ratelimit-Remaining")
        _rate_limiter.note_headers(limit, used, remaining)
        if VERBOSE and limit is not None:
            console.print(f"[dim]  rate limit: {used}/{limit} used, "
                          f"{remaining} remaining[/]")

        try:
            return response.json()
        except ValueError:
            if fatal:
                console.print("[bold red]Error:[/] Discogs returned unreadable data.")
                sys.exit(1)
            return None

    # Ran out of retries (kept getting 429).
    if fatal:
        console.print("[bold red]Gave up after repeated rate limits.[/]")
        sys.exit(1)
    return None


# ---------------------------------------------------------------------------
# 2b. Currency conversion to GBP
# ---------------------------------------------------------------------------
# We keep the rates in module-level variables so we only fetch them ONCE per
# run (and reuse them for every price we convert).
_RATES = None              # dict: currency code -> units per 1 GBP
_RATES_FETCHED_AT = 0.0    # when we last got them (Unix seconds)
_RATES_WARNING = None      # a message to show the user if rates are stale/missing
_RATES_ATTEMPTED = False   # have we already tried (and failed) to fetch this run?
_RATES_LOCK = threading.Lock()   # so parallel workers don't all fetch at once


def _read_rates_cache():
    """Return (rates_dict, fetched_at) from the cache file, or (None, 0)."""
    try:
        with open(RATES_CACHE_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
        return data.get("rates"), data.get("fetched_at", 0)
    except (FileNotFoundError, ValueError, OSError):
        return None, 0


def _write_rates_cache(rates, fetched_at):
    """Save rates to the cache file. Best-effort: failures are ignored."""
    try:
        with open(RATES_CACHE_FILE, "w", encoding="utf-8") as fh:
            json.dump({"rates": rates, "fetched_at": fetched_at}, fh)
    except OSError:
        pass


def get_exchange_rates(force=False):
    """
    Return a dict mapping currency code -> units per 1 GBP, or None if rates
    can't be obtained at all.

    The lookup order keeps us off the rate API unless we really need it:
      1. Rates already loaded this run and still fresh? Reuse them.
      2. A cache file that's less than a day old? Use it.
      3. Otherwise fetch fresh rates and cache them.
      4. If the fetch fails, fall back to a stale cache if we have one.
      5. If we have nothing, return None and remember a warning to show.
    """
    global _RATES, _RATES_FETCHED_AT, _RATES_WARNING, _RATES_ATTEMPTED

    # The lock means that if several seller searches run at once, only ONE of
    # them does the (slow) network fetch; the rest reuse the result.
    with _RATES_LOCK:
        now = time.time()

        # 1. Fresh enough in memory?
        if _RATES is not None and not force and (now - _RATES_FETCHED_AT) < RATES_MAX_AGE:
            return _RATES

        # Already tried and failed this run? Don't hammer the API on every price.
        if _RATES is None and _RATES_ATTEMPTED and not force:
            return None

        # 2. Fresh enough on disk?
        cached_rates, cached_at = _read_rates_cache()
        if cached_rates and not force and (now - cached_at) < RATES_MAX_AGE:
            _RATES, _RATES_FETCHED_AT, _RATES_WARNING = cached_rates, cached_at, None
            return _RATES

        # 3. Fetch fresh rates from the web.
        _RATES_ATTEMPTED = True
        try:
            response = requests.get(RATES_API_URL, timeout=15,
                                    headers={"User-Agent": USER_AGENT})
            response.raise_for_status()
            data = response.json()
            rates = data.get("rates")
            if not rates or data.get("result") == "error":
                raise ValueError("exchange-rate data was missing or malformed")
            _RATES, _RATES_FETCHED_AT, _RATES_WARNING = rates, now, None
            _write_rates_cache(rates, now)
            return _RATES
        except (requests.exceptions.RequestException, ValueError, KeyError):
            # 4. Couldn't refresh — use a stale cache if we have one…
            if cached_rates:
                _RATES, _RATES_FETCHED_AT = cached_rates, cached_at
                _RATES_WARNING = ("Using saved exchange rates from an earlier day "
                                  "(couldn't refresh them just now).")
                return _RATES
            # 5. …otherwise we have no rates at all.
            _RATES = None
            _RATES_WARNING = ("Couldn't fetch exchange rates, so prices are shown "
                              "in their original currency without GBP conversion.")
            return None


def get_rates_warning():
    """Return the current rates warning message (or None if all is well)."""
    return _RATES_WARNING


def convert_to_gbp(value, currency):
    """
    Convert an amount in `currency` into GBP.

    Returns a float (GBP) or None when we can't convert: no value, no rates
    available, or an unknown currency code. GBP values pass straight through.
    """
    if value is None:
        return None
    code = (currency or "").upper()
    if code in ("", "GBP"):
        return value
    rates = get_exchange_rates()
    if not rates:
        return None
    rate = rates.get(code)
    if not rate:
        return None
    return value / rate


# --- Price formatting (shared by the CLI table and the Excel export) -------
def format_gbp(value_gbp):
    """Format a GBP amount like '£34.50', or '—' if unknown."""
    if value_gbp is None:
        return "—"
    return f"£{value_gbp:,.2f}"


def format_original_price(value, currency):
    """Format a price in its OWN currency, e.g. '€29.99 EUR' or '¥19,000 JPY'."""
    if value is None:
        return "—"
    code = (currency or "").upper()
    symbol = CURRENCY_SYMBOLS.get(code, "")
    if code in ZERO_DECIMAL_CURRENCIES:
        amount = f"{value:,.0f}"
    else:
        amount = f"{value:,.2f}"
    return f"{symbol}{amount} {code}".strip()


def format_price_display(value_gbp, original_value, original_currency):
    """
    Build the user-facing price string. GBP always appears first because it's
    the value the app compares on:
      GBP listing:      '£34.50'
      converted:        '£34.50 approx (€29.99 EUR)'
      no rates at all:  '€29.99 EUR'   (original only, graceful fallback)
    """
    code = (original_currency or "").upper()
    if code in ("", "GBP"):
        # Already GBP — just show it (prefer the converted value if present).
        return format_gbp(value_gbp if value_gbp is not None else original_value)
    if value_gbp is None:
        return format_original_price(original_value, original_currency)
    return (f"{format_gbp(value_gbp)} approx "
            f"({format_original_price(original_value, original_currency)})")


# ---------------------------------------------------------------------------
# 3. Wantlist
# ---------------------------------------------------------------------------
def fetch_all_wantlist(session, username):
    """
    Fetch the ENTIRE wantlist, following pagination.
    Endpoint: GET /users/{username}/wants
    Docs: https://www.discogs.com/developers/#page:user-wantlist
    """
    url = f"{DISCOGS_API}/users/{username}/wants"
    page = 1
    all_wants = []

    while True:
        data = get(session, url, params={"per_page": 100, "page": page})
        wants = data.get("wants", [])
        all_wants.extend(wants)

        pagination = data.get("pagination", {})
        if page >= pagination.get("pages", 1):
            break
        page += 1

    return all_wants


def _artist_name(info):
    """Join all artists on a release into one display string."""
    artists = info.get("artists", [])
    names = " & ".join(a.get("name", "") for a in artists)
    return names or "Unknown Artist"


def _format_name(info):
    """Turn the formats list into a readable string, e.g. 'Vinyl, LP'."""
    formats = info.get("formats", [])
    return ", ".join(f.get("name", "") for f in formats) or "—"


def normalize(text):
    """
    Make text comparable: lowercase, trim, collapse spaces, drop accents.
    Used so 'A Moment Apart' and 'a  moment apart' group together.
    """
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(text.lower().split())


def build_album_groups(wants):
    """
    Group wantlist items into albums by (artist + title).

    Returns a list of group dicts, each:
        {
          "artist":  "Odesza",
          "title":   "A Moment Apart",
          "label":   "Odesza – A Moment Apart",
          "release_ids": {123, 456, ...},   # every variant's release id
          "variants": [ {id, year, format}, ... ],
        }

    This is the heart of "group variants together": all pressings of the same
    album share one group, so a seller with ANY one of them satisfies it.
    """
    groups = {}  # key -> group dict

    for item in wants:
        info = item.get("basic_information", {})
        artist = _artist_name(info)
        title = info.get("title", "Unknown")
        release_id = info.get("id")

        key = f"{normalize(artist)}|{normalize(title)}"
        if key not in groups:
            groups[key] = {
                "artist": artist,
                "title": title,
                "label": f"{artist} – {title}",
                "release_ids": set(),
                "variants": [],
            }

        if release_id is not None:
            groups[key]["release_ids"].add(release_id)
        groups[key]["variants"].append({
            "id": release_id,
            "year": info.get("year") or "—",
            "format": _format_name(info),
        })

    # Return as a list sorted by artist then title for a stable, readable order.
    return sorted(groups.values(), key=lambda g: (normalize(g["artist"]),
                                                   normalize(g["title"])))


def build_master_groups(wants):
    """
    Group wantlist items by Discogs **master release** where available.

    A "master" is Discogs' canonical album that all its pressings/variants
    belong to (its id is `basic_information.master_id`). Grouping by master is
    more precise than artist+title. When a release has no master (master_id is
    0/absent), we fall back to grouping by normalized artist+title.

    Returns a list of group dicts, each:
        {
          "id":      "m1233960"  (stable key for the web UI),
          "master_id": 1233960   (0 if none),
          "artist":  "ODESZA",
          "title":   "A Moment Apart",
          "label":   "ODESZA – A Moment Apart",
          "release_ids": {123, 456, ...},
          "variants": [ {id, title, year, format}, ... ],
        }

    The dict has the same keys the search logic expects (label/artist/title/
    release_ids), so these groups work directly with build_results().
    """
    groups = {}

    for item in wants:
        info = item.get("basic_information", {})
        artist = _artist_name(info)
        title = info.get("title", "Unknown")
        release_id = info.get("id")
        master_id = info.get("master_id") or 0

        if master_id and master_id > 0:
            key = f"m{master_id}"
        else:
            key = f"at|{normalize(artist)}|{normalize(title)}"

        if key not in groups:
            groups[key] = {
                "id": key,
                "master_id": master_id,
                "artist": artist,      # representative artist (first seen)
                "title": title,        # representative title (first seen)
                "label": f"{artist} – {title}",
                "release_ids": set(),
                "variants": [],
            }

        if release_id is not None:
            groups[key]["release_ids"].add(release_id)
        groups[key]["variants"].append({
            "id": release_id,
            "title": title,
            "year": info.get("year") or "—",
            "format": _format_name(info),
        })

    return sorted(groups.values(), key=lambda g: (normalize(g["artist"]),
                                                  normalize(g["title"])))


def display_groups(groups):
    """Print the album groups in a numbered table."""
    table = Table(title=f"Your Wantlist — {len(groups)} album groups")
    table.add_column("#", justify="right", style="cyan")
    table.add_column("Artist", style="green")
    table.add_column("Title", style="white")
    table.add_column("Variants", justify="right", style="magenta")

    for index, group in enumerate(groups, start=1):
        table.add_row(
            str(index),
            group["artist"],
            group["title"],
            str(len(group["variants"])),
        )
    console.print(table)


# ---------------------------------------------------------------------------
# 4. Choosing target album groups (by number OR search term)
# ---------------------------------------------------------------------------
def parse_selection(raw, groups):
    """
    Turn the user's typed input into a list of chosen groups.

    Each comma-separated token can be:
      - a number  -> that row in the table  (e.g. "3")
      - text      -> matches any group whose label contains it (e.g. "next")

    Kept as its own function (separate from input()) so it's easy to test.
    Returns (chosen_groups, unmatched_tokens).
    """
    chosen = []
    unmatched = []

    for token in raw.split(","):
        token = token.strip()
        if not token:
            continue

        # Is it a row number?
        if token.isdigit():
            idx = int(token)
            if 1 <= idx <= len(groups):
                chosen.append(groups[idx - 1])
            else:
                unmatched.append(token)
            continue

        # Otherwise treat it as a search term (substring, case-insensitive).
        needle = normalize(token)
        matches = [g for g in groups if needle in normalize(g["label"])]
        if matches:
            chosen.extend(matches)
        else:
            unmatched.append(token)

    # Remove duplicates while preserving order (a group could be chosen twice).
    seen = set()
    unique = []
    for g in chosen:
        if g["label"] not in seen:
            seen.add(g["label"])
            unique.append(g)

    return unique, unmatched


def select_groups(groups):
    """Ask the user which album groups to hunt for. Loops until valid."""
    console.print(
        "\n[bold]Choose target albums.[/] Type row numbers and/or search terms, "
        "separated by commas.\n"
        "Examples:  [cyan]2, 14, 15[/]   or   [cyan]dangerous woman, thank u, a moment apart[/]\n"
    )
    while True:
        raw = input("Your selection: ").strip()
        if not raw:
            console.print("[yellow]Please type at least one number or term.[/]")
            continue

        chosen, unmatched = parse_selection(raw, groups)
        if unmatched:
            console.print(f"[yellow]No match for:[/] {', '.join(unmatched)}")
        if not chosen:
            console.print("[yellow]Nothing selected — try again.[/]")
            continue

        console.print("\n[bold]You selected these album groups:[/]")
        for g in chosen:
            console.print(f"  • {g['label']}  "
                          f"([magenta]{len(g['variants'])}[/] variants)")
        confirm = input("\nProceed with these? [Y/n]: ").strip().lower()
        if confirm in ("", "y", "yes"):
            return chosen
        # otherwise loop and let them re-pick


def prompt_sellers():
    """
    Ask for candidate seller usernames. Accept comma/space separated input,
    or read from a 'sellers.txt' file (one per line) if the user types 'file'.
    """
    console.print(
        "\n[bold]Enter seller usernames to check[/] (comma-separated).\n"
        "Tip: open each album on the Discogs marketplace in your browser and "
        "copy the usernames of sellers with UK copies.\n"
        "Or type [cyan]file[/] to read them from a [bold]sellers.txt[/] file.\n"
    )
    raw = input("Sellers: ").strip()

    if raw.lower() == "file":
        try:
            with open("sellers.txt", encoding="utf-8") as fh:
                names = [line.strip() for line in fh if line.strip()]
        except FileNotFoundError:
            console.print("[yellow]No sellers.txt found in this folder.[/]")
            return []
    else:
        # Split on commas (and tidy whitespace).
        names = [n.strip() for n in raw.replace("\n", ",").split(",") if n.strip()]

    # De-duplicate while preserving order.
    seen, unique = set(), []
    for n in names:
        if n.lower() not in seen:
            seen.add(n.lower())
            unique.append(n)
    return unique


# ---------------------------------------------------------------------------
# 5. Scanning a seller's inventory
# ---------------------------------------------------------------------------
def get_seller_location(session, username):
    """Fetch a seller's profile location (free text), or '' if unavailable."""
    data = get(session, f"{DISCOGS_API}/users/{username}", fatal=False)
    if not data:
        return ""
    return data.get("location", "") or ""


def listing_matches_group(listing, group):
    """
    Decide whether a marketplace listing belongs to an album group.

    STRICT RULE — match by Discogs RELEASE ID only:
      A listing matches ONLY if its release id is one of the *selected wantlist
      release ids* for this group (``group["release_ids"]``).

    We deliberately do NOT match by title, by artist, or by artist+title. That
    fuzzy matching produced false positives — e.g. a seller's *CD* of
    "Dangerous Woman" (release id 8536748) matching a *vinyl* you wantlisted
    (release id 9360646) just because the titles look alike.

    Master-release grouping is for DISPLAY only (see build_master_groups). It
    groups your chosen variants under one album heading, but it never widens
    what counts as a match: the listing's id must still be one you selected.

    A listing with no release id can't be verified, so it is ignored.
    """
    rel = listing.get("release", {}) or {}
    release_id = rel.get("id")
    selected_ids = group["release_ids"]
    title = rel.get("title", "?")

    # No release id -> we can't verify it, so it never matches.
    if release_id is None:
        if DEBUG_MATCHING:
            console.print(f"      [dim]· '{title}' has NO release id — "
                          f"ignored.[/]")
        return False

    matched = release_id in selected_ids
    if DEBUG_MATCHING:
        mark = "[green]MATCH[/]" if matched else "[red]not in wantlist[/]"
        console.print(f"      · '{title}' (release id [bold]{release_id}[/]) "
                      f"in selected wantlist ids? {mark}")
    return matched


def find_cheapest_for_group(session, username, group):
    """
    Use the inventory `q=` search to find this seller's CHEAPEST listing for one
    album group. Returns (ok, listing):
      ok=False  -> the request failed (e.g. seller doesn't exist / hidden shop)
      ok=True, listing=None  -> searched fine, but no matching listing
      ok=True, listing=<dict> -> the cheapest matching listing
    """
    url = f"{DISCOGS_API}/users/{username}/inventory"
    page = 1
    while page <= SEARCH_MAX_PAGES:
        data = get(session, url, fatal=False, params={
            "status": "For Sale",
            "per_page": 100,
            "page": page,
            "q": group["title"],      # search this seller's stock by album title
            "sort": "price",          # cheapest first…
            "sort_order": "asc",      # …so the first match we accept is cheapest
        })
        if data is None:
            return (False, None)

        for listing in data.get("listings", []):
            if listing_matches_group(listing, group):
                return (True, listing)   # first match = cheapest (sorted asc)

        pagination = data.get("pagination", {})
        if page >= pagination.get("pages", 1):
            break
        page += 1

    return (True, None)


def scan_seller(session, username, selected_groups, min_matches=1):
    """
    Find each selected album group's cheapest listing in one seller's stock.

    Returns (status, matches):
      status "invalid"  -> couldn't read the seller (skip them)
      status "stopped"  -> abandoned early: they can't reach `min_matches`
      status "complete" -> every selected group was searched
      matches: {group_label -> cheapest matching listing}

    EARLY STOP (performance): we process groups one at a time. If the matches
    found so far PLUS the groups still to check can no longer reach the minimum
    threshold, there's no point spending more API calls on this seller, so we
    bail out. The threshold is capped at the number of albums actually chosen
    (you can't match more groups than you picked).
    """
    matches = {}
    total_groups = len(selected_groups)
    threshold = min(min_matches, total_groups)

    for index, group in enumerate(selected_groups):
        # Can this seller still possibly reach the threshold?
        groups_left = total_groups - index            # this group + the rest
        if len(matches) + groups_left < threshold:
            return ("stopped", matches)

        ok, listing = find_cheapest_for_group(session, username, group)
        if not ok:
            # If the very first search fails, the seller is probably invalid —
            # skip them entirely rather than report misleading partial results.
            if index == 0:
                return ("invalid", matches)
            continue
        if listing is not None:
            matches[group["label"]] = listing

    return ("complete", matches)


# ---------------------------------------------------------------------------
# 5b. Local seller-result cache (so repeat searches don't re-hit Discogs)
# ---------------------------------------------------------------------------
def _format_age(seconds):
    """Turn an age in seconds into a friendly string, e.g. '4 hours'."""
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"{max(minutes, 1)} minute{'' if minutes == 1 else 's'}"
    hours = minutes // 60
    if hours < 48:
        return f"{hours} hour{'' if hours == 1 else 's'}"
    days = hours // 24
    return f"{days} day{'' if days == 1 else 's'}"


class SellerCache:
    """
    A small on-disk cache of seller scan results, so searching the same seller
    for the same albums again is instant and uses no API calls.

    • Survives restarts (stored as JSON on disk).
    • Keyed by seller username + the exact set of albums searched (title +
      selected release ids), because a different album selection means a
      different result.
    • Entries older than `ttl` seconds are ignored (default 24 hours).
    • Only COMPLETE scans are cached (a scan abandoned early would be partial).
    • Thread-safe, so it works with the parallel search.
    """

    def __init__(self, path=SELLER_CACHE_FILE, ttl=SELLER_CACHE_TTL):
        self.path = path
        self.ttl = ttl
        self.lock = threading.Lock()
        self.data = self._load()

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as fh:
                return json.load(fh)
        except (FileNotFoundError, ValueError, OSError):
            return {}

    def _save(self):
        """Write the whole cache to disk. Best-effort (failures are ignored)."""
        try:
            with open(self.path, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh)
        except OSError:
            pass

    @staticmethod
    def _key(seller, selected_groups):
        """A stable fingerprint of (seller + exactly which albums/ids)."""
        signature = sorted(
            [normalize(g["title"]), sorted(g["release_ids"])]
            for g in selected_groups
        )
        raw = json.dumps([seller.lower(), signature], sort_keys=True,
                         default=list)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def get(self, seller, selected_groups):
        """
        Return (entry, age_seconds) for a fresh cached scan, or (None, None).
        `entry` has keys: location, matches ({group_label: listing}).
        """
        key = self._key(seller, selected_groups)
        with self.lock:
            entry = self.data.get(key)
        if not entry or not entry.get("complete"):
            return None, None
        age = time.time() - entry.get("fetched_at", 0)
        if age > self.ttl:
            return None, None
        return entry, age

    def set(self, seller, selected_groups, location, matches):
        """Store a COMPLETE scan result for next time."""
        key = self._key(seller, selected_groups)
        entry = {
            "fetched_at": time.time(),
            "seller": seller,
            "location": location,
            "matches": matches,     # {group_label: raw listing dict}
            "complete": True,
        }
        with self.lock:
            self.data[key] = entry
            self._save()


# ---------------------------------------------------------------------------
# 6. Building & displaying results
# ---------------------------------------------------------------------------
def _listing_row(seller, location, group, listing):
    """Flatten one matched listing into a dict of output columns."""
    rel = listing.get("release", {})
    price = listing.get("price", {}) or {}
    shipping = listing.get("shipping_price") or {}

    price_value = price.get("value")
    price_currency = price.get("currency", "")
    shipping_value = (shipping.get("value")
                      if shipping.get("value") is not None else None)
    # Shipping is usually quoted in the same currency as the item; fall back to
    # the item's currency if Discogs doesn't say.
    shipping_currency = shipping.get("currency") or price_currency

    return {
        "seller": seller,
        "location": location,
        "album": group["label"],
        # artist/title kept separately too, so the web UI can show them in
        # its album headers (the CLI/Excel keep using "album"/"release").
        "artist": group.get("artist", ""),
        "title": group.get("title", ""),
        "release_id": rel.get("id"),
        "release": f"{rel.get('title', '?')} "
                   f"({rel.get('year', '—')}) [{rel.get('format', '')}]",
        "media_condition": listing.get("condition", "—"),
        "sleeve_condition": listing.get("sleeve_condition", "—"),
        # Original price (always kept and shown to the user)…
        "price": price_value,
        "currency": price_currency,
        "shipping_price": shipping_value,
        # …and the GBP-converted values the app sorts and totals on.
        "price_gbp": convert_to_gbp(price_value, price_currency),
        "shipping_gbp": convert_to_gbp(shipping_value, shipping_currency),
        "ships_from": listing.get("ships_from", "—"),
        "listing_url": listing.get("uri", ""),
    }


# Values that all mean "we don't actually know this seller's location".
_UNKNOWN_LOCATIONS = {"", "-", "—", "null", "none", "unknown", "location unknown"}


def infer_seller_location(raw_location, listing_locations):
    """
    Work out the best location to DISPLAY for a seller.

    • If the seller's profile location is known, use it unchanged.
    • If it's unknown/blank/null/"—"/"location unknown", fall back to the
      matched listings' ships-from — but ONLY if they ALL agree on one
      non-empty location (mixed locations stay "unknown").

    Returns the inferred display location (which may still be "" if unknowable).
    This is an INFERRED value only; callers keep the raw profile location too.
    """
    raw = (raw_location or "").strip()
    if raw.lower() not in _UNKNOWN_LOCATIONS:
        return raw   # profile location is known — trust it

    # Profile location unknown: look at where the matched listings ship from.
    seen = {loc.strip() for loc in listing_locations
            if loc and loc.strip().lower() not in _UNKNOWN_LOCATIONS}
    if len(seen) == 1:
        return next(iter(seen))   # all listings agree → use that location
    return ""                     # mixed, or none available → stay unknown


def _build_seller_record(seller, location, matches, selected_keys, key_to_group):
    """
    Turn one seller's matched listings into the result record the UI/Excel use.
    Kept separate so it can be reused for BOTH live scans and cached results.
    """
    qualifies = set(selected_keys).issubset(matches.keys())
    missing = [k for k in selected_keys if k not in matches]

    rows = [_listing_row(seller, location, key_to_group[k], matches[k])
            for k in matches if k in key_to_group]
    rows.sort(key=lambda r: r["album"])

    # Inferred display location (raw `location` is preserved untouched below).
    display_location = infer_seller_location(location,
                                             [r["ships_from"] for r in rows])

    currencies = {r["currency"] for r in rows if r["price"] is not None}
    prices = [r["price"] for r in rows if r["price"] is not None]
    total = sum(prices)
    currency = ("MIXED" if len(currencies) > 1
                else (next(iter(currencies)) if currencies else ""))

    # GBP totals. Items are summed; shipping is the single HIGHEST shipping cost
    # (sellers normally combine postage, so this is a safe estimate — never the
    # sum). seller_total_gbp = items + that one shipping.
    gbp_prices = [r["price_gbp"] for r in rows if r["price_gbp"] is not None]
    gbp_ships = [r["shipping_gbp"] for r in rows if r["shipping_gbp"] is not None]
    items_gbp = sum(gbp_prices) if gbp_prices else None
    shipping_gbp = max(gbp_ships) if gbp_ships else None
    seller_total_gbp = (None if items_gbp is None
                        else items_gbp + (shipping_gbp or 0))

    return {
        "seller": seller,
        "location": location,                 # raw profile location (untouched)
        "display_location": display_location,  # inferred — use this for display
        "qualifies": qualifies,
        "matched_count": len(matches),
        "missing": missing,
        "total": total,
        "currency": currency,
        "total_gbp": items_gbp,
        "shipping_gbp": shipping_gbp,
        "seller_total_gbp": seller_total_gbp,
        "rows": rows,
    }


def build_results(session, sellers, selected_groups, on_progress=None,
                  min_matches=1, concurrency=MAX_CONCURRENT_SELLERS,
                  use_cache=True, cache_ttl=SELLER_CACHE_TTL):
    """
    Scan every seller and record what each one has.

    on_progress: optional callback given a plain-text status message for each
                 step (used by the web app for live progress). The CLI leaves it
                 None. It may be called from several threads at once, so the
                 callback must be thread-safe (the web app's already is).
    min_matches: skip a seller as soon as it's impossible for them to reach this
                 many matching album groups (default 1 = never skips, i.e. the
                 original behaviour). Capped at the number of albums chosen.
    concurrency: how many sellers to search at once (they share one rate
                 limiter, so Discogs' limits are still respected).
    use_cache:   reuse recent on-disk results instead of re-hitting Discogs.

    Returns a list of seller records (one per readable seller). Sellers who
    satisfy every group are the headline result; the rest are kept too, so ALL
    matching items can go into the spreadsheet.
    """
    selected_keys = [g["label"] for g in selected_groups]
    key_to_group = {g["label"]: g for g in selected_groups}

    # progress() may run on worker threads — guard the callback with a lock.
    progress_lock = threading.Lock()

    def progress(message):
        if on_progress is not None:
            with progress_lock:
                on_progress(message)

    # Per-seller outcome lines are numbered "[n/total]" so the user can see how
    # far through the seller list we are. Each seller produces exactly one such
    # line (matched / cached / skipped / error), so the counter runs 1..total.
    total_sellers = len(sellers)
    _seller_done = [0]   # a 1-element list so the inner closure can mutate it

    def seller_result(message):
        """Emit ONE numbered per-seller outcome line."""
        if on_progress is not None:
            with progress_lock:
                _seller_done[0] += 1
                on_progress(f"[{_seller_done[0]}/{total_sellers}] {message}")

    def _match_summary(record):
        """The shared "matched X of Y album group(s)…" text."""
        return (f"{record['seller']}: matched {record['matched_count']} of "
                f"{len(selected_keys)} album group(s)"
                + (" — has all!" if record["qualifies"] else "."))

    # Warm up the exchange rates ONCE, up front (before threads start), so every
    # listing can be priced in GBP. If they can't be fetched we carry on.
    get_exchange_rates()
    if get_rates_warning():
        progress(get_rates_warning())

    cache = SellerCache(ttl=cache_ttl) if use_cache else None

    def process_seller(seller):
        """Scan (or load from cache) one seller. Returns a record or None."""
        # 1. Cached result for this exact seller + album selection?
        if cache is not None:
            entry, age = cache.get(seller, selected_groups)
            if entry is not None:
                if VERBOSE:
                    console.print(
                        f"  [dim]Using cached result for {seller} "
                        f"(age: {_format_age(age)})[/]")
                record = _build_seller_record(seller, entry["location"],
                                              entry["matches"], selected_keys,
                                              key_to_group)
                seller_result(f"{_match_summary(record)} (cache)")
                return record

        # 2. Live scan.
        if VERBOSE:
            console.print(f"  Scanning [bold]{seller}[/]…")
        status, matches = scan_seller(session, seller, selected_groups,
                                      min_matches=min_matches)
        if status == "invalid":
            # A failed seller is a warning — always worth showing.
            console.print("  [yellow]Could not read inventory — skipped.[/]")
            seller_result("Could not read inventory — skipped.")
            return None
        if status == "stopped":
            # Provably can't reach the minimum — skip (no record, no caching).
            seller_result(f"{seller}: can't reach the minimum of {min_matches} "
                          f"album(s) — skipped early.")
            return None

        # Only fetch the seller's location if they actually have something.
        location = get_seller_location(session, seller) if matches else ""

        # 3. Cache this COMPLETE scan for next time.
        if cache is not None:
            cache.set(seller, selected_groups, location, matches)

        record = _build_seller_record(seller, location, matches,
                                      selected_keys, key_to_group)
        seller_result(f"{_match_summary(record)} (live)")
        return record

    # Search sellers in parallel (bounded), but they all share ONE rate limiter
    # so the request rate to Discogs stays safe regardless of `concurrency`.
    records = []
    workers = max(1, min(concurrency, len(sellers))) if sellers else 1
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(process_seller, s): s for s in sellers}
        for future in concurrent.futures.as_completed(futures):
            seller = futures[future]
            try:
                record = future.result()
            except Exception:   # never let one seller kill the run
                console.print("  [yellow]Seller scan failed[/]")
                seller_result("Seller scan failed")
                record = None
            if record is not None:
                records.append(record)   # consumed on one thread → safe

    return records


def display_results(records, ship_to):
    """Print qualifying sellers (sorted by GBP total) and a partial-match hint."""
    # Sort by GBP seller total (items + highest shipping), cheapest first.
    # Sellers we couldn't convert at all sink to the bottom.
    def total_key(r):
        return (r["seller_total_gbp"] is None, r["seller_total_gbp"] or 0.0)

    qualifying = sorted([r for r in records if r["qualifies"]], key=total_key)
    partials = [r for r in records if not r["qualifies"]]

    if get_rates_warning():
        console.print(f"[yellow]Note:[/] {get_rates_warning()}")

    # In normal (quiet) mode we stop here — run_finder prints the one-line
    # summary, and the full detail lives in the Excel export / web UI.
    if not VERBOSE:
        return

    if not qualifying:
        console.print("\n[bold yellow]No seller satisfied every album group.[/]")
    else:
        console.print(
            f"\n[bold green]Found {len(qualifying)} seller(s) who can supply "
            f"all selected albums[/] (sorted by GBP total):\n"
        )

    for entry in qualifying:
        header = (f"[bold]{entry['seller']}[/]  "
                  f"— {entry.get('display_location') or 'location unknown'}  "
                  f"— items {format_gbp(entry['total_gbp'])} "
                  f"+ ship {format_gbp(entry['shipping_gbp'])} "
                  f"= [bold green]{format_gbp(entry['seller_total_gbp'])}[/]")
        console.print(header)

        table = Table(show_edge=True, pad_edge=False)
        table.add_column("Album", style="green", no_wrap=False)
        table.add_column("Release / Variant")
        table.add_column("Media")
        table.add_column("Sleeve")
        table.add_column("Price", justify="right")
        table.add_column("Ships from")
        table.add_column("Ship£", justify="right")
        table.add_column("Listing URL", style="blue")

        for r in entry["rows"]:
            # Highlight rows that ship from the user's country.
            ships = r["ships_from"]
            ships_disp = (f"[bold green]{ships}[/]"
                          if ships == ship_to else ships)
            price_disp = format_price_display(r["price_gbp"], r["price"],
                                              r["currency"])
            ship_cost = format_price_display(r["shipping_gbp"],
                                             r["shipping_price"], r["currency"])
            table.add_row(
                r["album"], r["release"], r["media_condition"],
                r["sleeve_condition"], price_disp, ships_disp,
                ship_cost, r["listing_url"],
            )
        console.print(table)
        console.print()  # blank line between sellers

    # Helpful hint: who ALMOST qualified.
    if partials:
        console.print("[dim]Sellers who matched only some groups:[/]")
        for rec in partials:
            miss = ", ".join(rec["missing"]) if rec["missing"] else "—"
            console.print(f"[dim]  • {rec['seller']}: matched "
                          f"{rec['matched_count']}, missing: {miss}[/]")


# Column order for the spreadsheet (header text shown in the sheet).
# Prices are GBP (the comparison value) with the seller's ORIGINAL price kept
# alongside, so the sheet matches what the app shows on screen.
EXCEL_COLUMNS = [
    "Seller", "Location", "Album", "Release / Variant",
    "Media Condition", "Sleeve Condition",
    "Price (GBP)", "Original Price", "Shipping (GBP)",
    "Ships From", "Listing URL", "Has All Albums", "Seller Total (GBP)",
]
# How wide each column should be (in Excel character units).
EXCEL_WIDTHS = {
    "Seller": 18, "Location": 22, "Album": 26, "Release / Variant": 36,
    "Media Condition": 16, "Sleeve Condition": 16,
    "Price (GBP)": 12, "Original Price": 18, "Shipping (GBP)": 13,
    "Ships From": 16, "Listing URL": 42,
    "Has All Albums": 13, "Seller Total (GBP)": 15,
}


def _row_to_excel(rec, row):
    """Turn one matched listing into a spreadsheet row dict."""
    return {
        "Seller": rec["seller"],
        # Inferred location when the profile location is unknown (raw kept too).
        "Location": rec.get("display_location") or rec.get("location") or "—",
        "Album": row["album"],
        "Release / Variant": row["release"],
        "Media Condition": row["media_condition"],
        "Sleeve Condition": row["sleeve_condition"],
        # GBP value (number, so Excel can sort it) + the original price as text.
        "Price (GBP)": row["price_gbp"],
        "Original Price": format_original_price(row["price"], row["currency"]),
        "Shipping (GBP)": row["shipping_gbp"],
        "Ships From": row["ships_from"],
        "Listing URL": row["listing_url"],
        "Has All Albums": "Yes" if rec["qualifies"] else "No",
        # Items + highest single shipping (sellers combine postage).
        "Seller Total (GBP)": rec["seller_total_gbp"],
    }


def safe_listing_url(value):
    if not isinstance(value, str) or not value.startswith("https://"):
        return False
    try:
        return urlsplit(value).netloc.lower() in {"discogs.com", "www.discogs.com", "api.discogs.com"}
    except ValueError:
        return False


def _style_worksheet(ws, headers):
    """Apply the eye-catching formatting to the results worksheet."""
    header_fill = PatternFill("solid", fgColor="305496")    # dark blue
    header_font = Font(bold=True, color="FFFFFF", size=12)
    green_fill = PatternFill("solid", fgColor="C6EFCE")     # light green
    wrap_top = Alignment(wrap_text=True, vertical="top")
    thin = Side(style="thin", color="D9D9D9")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    seller_col = headers.index("Seller") + 1
    flag_col = headers.index("Has All Albums") + 1
    url_col = headers.index("Listing URL") + 1
    money_cols = [headers.index(name) + 1
                  for name in ("Price (GBP)", "Shipping (GBP)",
                               "Seller Total (GBP)")]

    # --- Header row: bold, coloured, wrapped, centred ---
    for col, name in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(wrap_text=True, vertical="center",
                                   horizontal="center")
        cell.border = border
        ws.column_dimensions[get_column_letter(col)].width = \
            EXCEL_WIDTHS.get(name, 16)
    ws.row_dimensions[1].height = 30
    ws.freeze_panes = "A2"   # keep header visible while scrolling

    # --- Data rows ---
    for row in range(2, ws.max_row + 1):
        qualifies = ws.cell(row=row, column=flag_col).value == "Yes"
        for col in range(1, len(headers) + 1):
            cell = ws.cell(row=row, column=col)
            cell.alignment = wrap_top
            cell.border = border
            if qualifies:
                cell.fill = green_fill   # highlight whole row green

        # Bold the seller name (the "row name").
        ws.cell(row=row, column=seller_col).font = Font(bold=True)

        # Make the listing URL a clickable blue hyperlink.
        url_cell = ws.cell(row=row, column=url_col)
        if safe_listing_url(url_cell.value):
            url_cell.hyperlink = url_cell.value
            url_cell.font = Font(color="0563C1", underline="single")

        # GBP money columns get a pound sign and 2-decimal formatting.
        for col in money_cols:
            ws.cell(row=row, column=col).number_format = "£#,##0.00"


def save_results_excel(records, path=None, preserve_order=False):
    """
    Write EVERY seller's matching items to a formatted Excel spreadsheet.
    Sellers who have all selected albums are highlighted green; headers and
    seller names are bold, and text wraps for readability.

    Parameters
    ----------
    path : str | None
        Where to write the .xlsx. Defaults to RESULTS_XLSX (used by the CLI).
        The web app passes an explicit, timestamped filename so each export is
        a brand-new file (never overwriting a previous one).
    preserve_order : bool
        When False (the CLI default) sellers are sorted A–Z and their rows by
        album. When True the caller's order is kept exactly — the web app uses
        this so the spreadsheet matches the filtered/sorted order on screen.

    Returns the path written on success, or None if there was nothing to write
    (or the file could not be written).
    """
    target = path or RESULTS_XLSX

    flat = []
    if preserve_order:
        # Keep the caller's exact order (already filtered/sorted to match the
        # results shown in the web UI).
        for rec in records:
            for row in rec["rows"]:
                flat.append(_row_to_excel(rec, row))
    else:
        # Sort sellers A–Z (case-insensitive), then by album within each seller.
        for rec in sorted(records, key=lambda r: r["seller"].lower()):
            for row in sorted(rec["rows"], key=lambda x: x["album"]):
                flat.append(_row_to_excel(rec, row))

    if not flat:
        console.print("[yellow]No matching items found — spreadsheet not created.[/]")
        return None

    df = pd.DataFrame(flat, columns=EXCEL_COLUMNS)
    try:
        with pd.ExcelWriter(target, engine="openpyxl") as writer:
            df.to_excel(writer, index=False, sheet_name="Sellers")
            sheet = writer.sheets["Sellers"]
            # All strings are data, including formula-like external metadata.
            for row in sheet.iter_rows(min_row=2):
                for cell in row:
                    if isinstance(cell.value, str):
                        cell.data_type = "s"
            _style_worksheet(sheet, EXCEL_COLUMNS)
    except PermissionError:
        console.print(
            f"[bold red]Could not write {target}.[/] "
            "Is it already open in Excel? Close it and run again."
        )
        return None

    green = sum(1 for r in flat if r["Has All Albums"] == "Yes")
    console.print(f"[green]Saved {len(flat)} rows to {target}[/] "
                  f"({green} highlighted as full-match).")
    return target


# ---------------------------------------------------------------------------
# 7. Debug helpers (used by the --debug-* command-line options)
# ---------------------------------------------------------------------------
def _raw_get(session, url, params):
    """
    Like get(), but returns the raw requests.Response so debug code can see the
    status code, headers and exact URL. Still respects the rate limit.
    """
    _rate_limiter.acquire()
    return session.get(url, params=params, timeout=30)


def debug_seller(session, username, max_pages):
    """
    Inspect a single seller's inventory endpoint, page by page (up to
    max_pages). Prints everything we need to diagnose pagination problems.
    """
    url = f"{DISCOGS_API}/users/{username}/inventory"
    console.print("[bold]== DEBUG inventory "
                  f"(max_pages={max_pages}) ==[/]\n")

    for page in range(1, max_pages + 1):
        params = {
            "status": "For Sale",
            "per_page": 100,          # 100 = the maximum Discogs allows
            "page": page,
            "sort": "artist",
            "sort_order": "asc",
        }
        response = _raw_get(session, url, params=params)

        # Show the exact URL (with query string) that was called.
        console.print("[cyan]GET inventory[/]")
        console.print(f"  status code   : {response.status_code}")

        if not response.ok:
            console.print("  Response body omitted.")
            break

        data = response.json()
        pagination = data.get("pagination", {})
        listings = data.get("listings", [])

        console.print("  pagination summary")
        console.print(f"  current page  : {pagination.get('page')}")
        console.print(f"  per_page      : {pagination.get('per_page')}")
        console.print(f"  total items   : {pagination.get('items')}")
        console.print(f"  total pages   : {pagination.get('pages')}")
        console.print(f"  listings here : {len(listings)}")

        console.print("  first 5 listings:")
        for L in listings[:5]:
            rel = L.get("release", {})
            console.print(f"    - rel_id={rel.get('id')}  "
                          f"{rel.get('artist','?')} — {rel.get('title','?')}")

        # On the very first page, dump the structure of one listing object.
        if page == 1 and listings:
            L = listings[0]
            console.print("\n  [bold]raw listing keys:[/] " + ", ".join(L.keys()))
            console.print("  [bold]release keys:[/] "
                          + ", ".join(L.get("release", {}).keys()))
            sample = {
                "id": L.get("id"),
                "uri": L.get("uri"),
                "condition": L.get("condition"),
                "sleeve_condition": L.get("sleeve_condition"),
                "price": L.get("price"),
                "release.id": L.get("release", {}).get("id"),
                "release.artist": L.get("release", {}).get("artist"),
                "release.title": L.get("release", {}).get("title"),
                # Note: there is NO top-level "artist"/"title" on a listing —
                # they live under "release". We print to prove that.
                "top-level artist?": L.get("artist", "<<absent>>"),
                "top-level title?": L.get("title", "<<absent>>"),
            }
            console.print("  [bold]sample fields:[/]")
            console.print(json.dumps(sample, indent=2, default=str))

        console.print()
        if page >= pagination.get("pages", 1):
            console.print("  (reached last page)")
            break


def debug_seller_search(session, username, query):
    """
    Test whether the inventory endpoint supports a search/query parameter.
    We try several likely parameter names and report, for each, the total
    number of items Discogs says match. If a parameter actually filters, its
    total will be far smaller than the unfiltered total.
    """
    url = f"{DISCOGS_API}/users/{username}/inventory"
    console.print("[bold]== DEBUG inventory search ==[/]\n")

    # Baseline: how many items without any filter?
    base = _raw_get(session, url, params={"status": "For Sale", "per_page": 1})
    base_total = base.json().get("pagination", {}).get("items") if base.ok else "?"
    console.print(f"unfiltered total items: [bold]{base_total}[/]\n")

    for param in ("q", "search", "query", "artist", "title", "release_title"):
        response = _raw_get(session, url, params={
            "status": "For Sale", "per_page": 5, param: query,
        })
        console.print(f"[cyan]param '{param}'[/]  -> status {response.status_code}, "
                      "inventory query")
        if response.ok:
            data = response.json()
            total = data.get("pagination", {}).get("items")
            console.print(f"    total items reported: [bold]{total}[/]")
            for L in data.get("listings", [])[:5]:
                rel = L.get("release", {})
                console.print(f"      - {rel.get('artist','?')} — {rel.get('title','?')}")
        else:
            console.print(f"    [red][omitted][/]")
        console.print()


# ---------------------------------------------------------------------------
# 8. Main flow
# ---------------------------------------------------------------------------
def run_finder(session, username, ship_to, min_matches=DEFAULT_MIN_MATCHES,
               concurrency=MAX_CONCURRENT_SELLERS, use_cache=True):
    # Startup banner (always shown).
    console.print("[bold]Discogs Chaos Finder[/]\n")

    # --- Load wantlist ---
    console.print("Loading wantlist…")
    wants = fetch_all_wantlist(session, username)
    if not wants:
        console.print(
            "[bold yellow]Your wantlist is empty.[/] "
            "Add some records on Discogs, then run this again."
        )
        return
    console.print(f"Loaded {len(wants)} items.")

    groups = build_album_groups(wants)
    # The numbered table IS the way you pick albums, so it's input — always show.
    display_groups(groups)

    selected = select_groups(groups)
    sellers = prompt_sellers()
    if not sellers:
        console.print("[yellow]No sellers entered — nothing to search.[/]")
        return

    # --- Search ---
    console.print(f"\nSearching {len(sellers)} seller(s) "
                  f"(up to {concurrency} at a time)…")
    records = build_results(session, sellers, selected,
                            min_matches=min_matches, concurrency=concurrency,
                            use_cache=use_cache)

    # --- Summary (always) + optional detail (verbose) ---
    matching = sum(1 for r in records if r["qualifies"])
    console.print(f"Found {matching} matching seller(s) "
                  f"(with all {len(selected)} selected album group(s)).")
    display_results(records, ship_to)   # prints full tables only in --verbose

    # --- Export ---
    console.print("Exporting Excel…")
    save_results_excel(records)
    console.print("Done.")


def main():
    """Parse command-line options and dispatch to the right mode."""
    parser = argparse.ArgumentParser(description="Discogs Chaos Finder")
    parser.add_argument("--debug-seller", metavar="USERNAME",
                        help="Inspect one seller's inventory endpoint.")
    parser.add_argument("--debug-seller-search", nargs=2,
                        metavar=("USERNAME", "QUERY"),
                        help="Test whether the inventory endpoint supports a "
                             "search parameter.")
    parser.add_argument("--max-pages", type=int, default=3,
                        help="Limit pages fetched in --debug-seller "
                             "(default: 3).")
    parser.add_argument("--debug-matching", action="store_true",
                        help="Print every listing examined and whether its "
                             "release id is in your selected wantlist ids.")
    parser.add_argument("--verbose", "-v", action="store_true",
                        help="Show full result tables and detailed diagnostics. "
                             "Without it, only high-level progress is printed.")
    parser.add_argument("--min-matches", type=int, default=DEFAULT_MIN_MATCHES,
                        help="Skip a seller once they can't reach this many "
                             f"matching albums (default: {DEFAULT_MIN_MATCHES}; "
                             "use 1 to keep every seller).")
    parser.add_argument("--concurrency", type=int, default=MAX_CONCURRENT_SELLERS,
                        help="How many sellers to search at once "
                             f"(default: {MAX_CONCURRENT_SELLERS}).")
    parser.add_argument("--no-cache", action="store_true",
                        help="Ignore the local seller cache and always re-fetch "
                             "from Discogs.")
    args = parser.parse_args()

    # --verbose turns on the detailed output (result tables + per-seller
    # scanning) and the listing-by-listing matching diagnostics. --debug-matching
    # can also enable just the matching detail on its own.
    global DEBUG_MATCHING, VERBOSE
    VERBOSE = args.verbose
    DEBUG_MATCHING = args.debug_matching or args.verbose

    token, username, ship_to = load_settings()
    session = make_session(token)

    if args.debug_seller:
        debug_seller(session, args.debug_seller, args.max_pages)
    elif args.debug_seller_search:
        seller, query = args.debug_seller_search
        debug_seller_search(session, seller, query)
    else:
        run_finder(session, username, ship_to,
                   min_matches=args.min_matches, concurrency=args.concurrency,
                   use_cache=not args.no_cache)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        console.print("\n[yellow]Cancelled.[/]")
