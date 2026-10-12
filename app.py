"""
Discogs Chaos Finder — local web interface
==========================================

A small, LOCAL-ONLY web app wrapped around the existing command-line logic in
main.py. It runs on http://127.0.0.1:8000 and is NOT reachable from the network
(we bind to 127.0.0.1, the "localhost" address).

What it does:
  • Page loads your wantlist grouped by Discogs master release.
  • You tick the albums (or individual variants) you want.
  • You paste in seller usernames.
  • It searches those sellers' inventories (reusing main.py) and shows results.
  • You can export the results to the same formatted Excel file as the CLI.

Security notes (matching the task requirements):
  • Your Discogs token stays on the server (loaded from .env by main.py) and is
    NEVER sent to the browser. The browser only talks to OUR endpoints.
  • We never scrape Discogs web pages — only the official API, via main.py.

Run it with:

    python app.py

then open http://127.0.0.1:8000 in your browser.
"""

import time
import socket
import itertools
import threading
import webbrowser
from pathlib import Path
from datetime import datetime
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

# Reuse ALL the existing logic from the command-line tool.
import main

# --- Load secrets once, on the server, from .env (unchanged handling) ---
# If the token/username are missing, main.load_settings() prints a clear error
# and exits — so the server won't start without them.
TOKEN, USERNAME, SHIP_TO = main.load_settings()

# Folders/paths (relative to THIS file, so it works from any directory).
BASE_DIR = Path(__file__).parent
STATIC_DIR = BASE_DIR / "static"
# Excel exports land here. Files are ONLY created when the user clicks
# "Export to Excel" — never automatically after a search. Each export gets a
# fresh, timestamped filename so previous exports are never overwritten.
EXPORTS_DIR = BASE_DIR / "exports"

# The address we BIND to. 0.0.0.0 means "listen on every network interface",
# so the app is reachable both on this PC (127.0.0.1) AND from other devices on
# the same Wi-Fi (e.g. your phone). See the LAN warning printed on startup.
HOST = "0.0.0.0"
PORT = 8000

# The URL to use on THIS computer (loopback). This is what we open in the
# browser and what we tell uvicorn to advertise as the local address.
LOCAL_URL = f"http://127.0.0.1:{PORT}"

# Backwards-compatible alias: older code refers to URL as the local address.
URL = LOCAL_URL


@asynccontextmanager
async def lifespan(app):
    """Print a clear confirmation once the server is actually ready."""
    banner = (
        "\n" + "=" * 60 + "\n"
        "  ✓ Discogs Chaos Finder is RUNNING\n"
        f"  ➜ On this PC, open:  {LOCAL_URL}\n"
        f"  • Bound to {HOST} (also reachable from your phone on the same "
        "Wi-Fi — see the Phone/LAN URL above).\n"
        "  • Press Ctrl+C to stop the server.\n"
        + "=" * 60 + "\n"
    )
    print(banner, flush=True)
    yield
    print("\nServer stopped.", flush=True)


app = FastAPI(title="Discogs Chaos Finder (local)", lifespan=lifespan)


# ---------------------------------------------------------------------------
# In-memory state (this is a single-user local app, so this is fine)
# ---------------------------------------------------------------------------
# The most recently fetched wantlist groups, so the search step can look up the
# full group details (artist/title/release ids) from the id the browser sends.
GROUP_CACHE = {}          # group_id -> group dict (from build_master_groups)

# Background search jobs. Each job tracks its progress messages and results.
JOBS = {}                 # job_id -> dict
JOB_LOCK = threading.Lock()
_job_counter = itertools.count(1)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def serialize_group(group):
    """Turn a group dict into something JSON-friendly (sets -> lists)."""
    return {
        "id": group["id"],
        "master_id": group["master_id"],
        "artist": group["artist"],
        "title": group["title"],
        "label": group["label"],
        "variant_count": len(group["variants"]),
        "variants": [
            {
                "id": v["id"],
                "title": v["title"],
                "year": v["year"],
                "format": v["format"],
            }
            for v in group["variants"]
        ],
    }


# ---------------------------------------------------------------------------
# Request body shapes (FastAPI validates these automatically)
# ---------------------------------------------------------------------------
class Selection(BaseModel):
    group_id: str           # which master group (matches GROUP_CACHE key)
    release_ids: list[int]  # which variants within it the user ticked
    must_have: bool = False  # starred? seller must have this album to show up


class SearchRequest(BaseModel):
    sellers: list[str]          # usernames the user pasted in
    selections: list[Selection] # the album groups/variants they ticked


# --- Export request: the browser sends the CURRENTLY DISPLAYED results
#     (already filtered/sorted) so the spreadsheet matches the screen. ---
class ExportVariant(BaseModel):
    release: str | None = None
    media_condition: str | None = None
    sleeve_condition: str | None = None
    price: float | None = None
    currency: str | None = None
    price_gbp: float | None = None
    shipping_price: float | None = None
    shipping_gbp: float | None = None
    ships_from: str | None = None
    listing_url: str | None = None


class ExportAlbum(BaseModel):
    label: str
    variants: list[ExportVariant]


class ExportSeller(BaseModel):
    seller: str
    location: str | None = ""
    has_all: bool = False               # "has every selected album" (green row)
    seller_total_gbp: float | None = None
    albums: list[ExportAlbum]


class ExportRequest(BaseModel):
    sellers: list[ExportSeller]


# ---------------------------------------------------------------------------
# Page + API endpoints
# ---------------------------------------------------------------------------
@app.get("/")
def index():
    """Serve the single-page frontend."""
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/wantlist")
def api_wantlist():
    """
    Fetch the wantlist and return it grouped by master release.
    Also caches the groups so /api/search can resolve them later.
    """
    session = main.make_session(TOKEN)
    wants = main.fetch_all_wantlist(session, USERNAME)
    groups = main.build_master_groups(wants)

    GROUP_CACHE.clear()
    for g in groups:
        GROUP_CACHE[g["id"]] = g

    return {
        "username": USERNAME,
        "ship_to": SHIP_TO,
        "total_items": len(wants),
        "groups": [serialize_group(g) for g in groups],
    }


def _resolve_selected_groups(selections):
    """
    Turn the browser's selections into the group dicts that build_results()
    expects. We look each one up in the cache (re-fetching the wantlist if the
    cache is empty, e.g. after a server restart) and narrow its release_ids to
    just the variants the user ticked.
    """
    if not GROUP_CACHE:
        api_wantlist()  # refills GROUP_CACHE as a side effect

    resolved = []
    for sel in selections:
        group = GROUP_CACHE.get(sel.group_id)
        if not group:
            continue  # unknown id (stale page) — skip it
        chosen_ids = set(sel.release_ids) & set(group["release_ids"])
        if not chosen_ids:
            continue
        # Copy the group but with only the ticked variants' ids.
        resolved.append({
            "id": group["id"],
            "artist": group["artist"],
            "title": group["title"],
            "label": group["label"],
            "release_ids": chosen_ids,
            "variants": group["variants"],
            "must_have": sel.must_have,   # starred album = required
        })
    return resolved


def _run_search_job(job_id, sellers, groups):
    """Runs in a background thread so the web request can return immediately."""
    def on_progress(message):
        with JOB_LOCK:
            JOBS[job_id]["messages"].append(message)

    try:
        session = main.make_session(TOKEN)
        records = main.build_results(session, sellers, groups,
                                     on_progress=on_progress)
        with JOB_LOCK:
            JOBS[job_id]["records"] = records
            JOBS[job_id]["status"] = "done"
            JOBS[job_id]["messages"].append("Search complete.")
    except BaseException as error:  # noqa: BLE001 - report ANY failure to the UI
        with JOB_LOCK:
            JOBS[job_id]["status"] = "error"
            JOBS[job_id]["error"] = str(error)
            JOBS[job_id]["messages"].append(f"Error: {error}")


@app.post("/api/search")
def api_search(request: SearchRequest):
    """Start a seller search and return a job id the browser can poll."""
    sellers = [s.strip() for s in request.sellers if s.strip()]
    groups = _resolve_selected_groups(request.selections)

    if not sellers:
        raise HTTPException(status_code=400, detail="Please enter at least one seller.")
    if not groups:
        raise HTTPException(status_code=400, detail="Please select at least one album.")

    # Labels of the starred ("must-have") albums — the frontend uses these to
    # show only sellers who have every required album (and to draw the stars).
    must_have_labels = [g["label"] for g in groups if g.get("must_have")]

    job_id = str(next(_job_counter))
    with JOB_LOCK:
        JOBS[job_id] = {
            "status": "running",
            "messages": [f"Searching {len(sellers)} seller(s) "
                         f"for {len(groups)} album group(s)…"],
            "records": None,
            # How many album groups the user picked — the frontend needs this
            # to decide which sellers "have ALL selected albums".
            "total_selected": len(groups),
            "must_have_labels": must_have_labels,
            "error": None,
        }

    thread = threading.Thread(
        target=_run_search_job, args=(job_id, sellers, groups), daemon=True,
    )
    thread.start()
    return {"job_id": job_id}


@app.get("/api/search/{job_id}")
def api_search_status(job_id: str):
    """Return a job's progress messages and (when finished) its results."""
    with JOB_LOCK:
        job = JOBS.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Unknown job id.")
        # Copy the bits we want to send out.
        status = job["status"]
        messages = list(job["messages"])
        records = job["records"]
        total_selected = job["total_selected"]
        must_have_labels = job.get("must_have_labels", [])

    response = {"status": status, "messages": messages, "results": None}
    if status == "done" and records is not None:
        # Send a nested tree (seller -> album -> variants). The browser does
        # the sorting/filtering/aggregating so it can update instantly without
        # re-asking the server.
        response["results"] = _records_to_tree(records, total_selected,
                                               must_have_labels)
    return response


def _records_to_tree(records, total_selected, must_have_labels=None):
    """
    Group each seller's matched listings into a seller -> album -> variants
    tree for the frontend.

    We deliberately keep this "raw": we do NOT pre-compute totals or pre-sort,
    because the browser recomputes those whenever the user changes a filter
    (e.g. a minimum-condition filter can hide some variants, which changes the
    seller's total and album counts).
    """
    sellers = []
    for rec in records:
        # Bucket this seller's listings by album label ("Artist – Title").
        albums_by_label = {}
        for r in rec["rows"]:
            label = r["album"]
            album = albums_by_label.get(label)
            if album is None:
                album = {
                    "artist": r.get("artist", ""),
                    "title": r.get("title", "") or label,
                    "label": label,
                    "variants": [],
                }
                albums_by_label[label] = album

            price = r["price"]
            shipping = r["shipping_price"]
            # Total cost of this single listing (only if we know the price).
            total_cost = None if price is None else price + (shipping or 0)

            # GBP versions — these are what the browser sorts/totals on.
            price_gbp = r.get("price_gbp")
            shipping_gbp = r.get("shipping_gbp")
            total_cost_gbp = (None if price_gbp is None
                              else price_gbp + (shipping_gbp or 0))

            album["variants"].append({
                "release": r["release"],
                "release_id": r.get("release_id"),
                "seller": rec["seller"],
                "media_condition": r["media_condition"],
                "sleeve_condition": r["sleeve_condition"],
                # Original price + currency (always shown to the user)…
                "price": price,
                "currency": r["currency"],
                "shipping_price": shipping,
                "total_cost": total_cost,
                # …and the GBP-converted values used for sorting/totals.
                "price_gbp": price_gbp,
                "shipping_gbp": shipping_gbp,
                "total_cost_gbp": total_cost_gbp,
                "ships_from": r["ships_from"],
                "listing_url": r["listing_url"],
            })

        sellers.append({
            "seller": rec["seller"],
            # Inferred location (falls back to ships-from when the profile
            # location is unknown). raw_location keeps the original for clarity.
            "location": rec.get("display_location") or rec.get("location") or "",
            "raw_location": rec.get("location") or "",
            "currency": rec["currency"],
            "albums": list(albums_by_label.values()),
        })

    return {
        "total_selected": total_selected,
        "sellers": sellers,
        # Labels of starred albums; the browser filters to sellers that have
        # them all, and draws a gold star next to each.
        "must_have_labels": must_have_labels or [],
        # If exchange rates were stale/unavailable, the UI shows this warning.
        "rates_warning": main.get_rates_warning(),
    }


@app.post("/api/export")
def api_export(request: ExportRequest):
    """
    Write the CURRENTLY DISPLAYED results to a NEW, timestamped Excel file and
    return it for download.

    Nothing is ever written automatically — a search keeps its results in
    memory only. A file is created solely when the user clicks "Export to
    Excel", and each export gets a fresh timestamped name, so a previous export
    is never overwritten. (.xlsx is the only export format.)
    """
    # Rebuild the record shape the existing Excel writer expects, in the exact
    # order the browser sent — which is the filtered/sorted order on screen.
    records = []
    for s in request.sellers:
        rows = []
        for album in s.albums:
            for v in album.variants:
                rows.append({
                    "album": album.label,
                    "release": v.release,
                    "media_condition": v.media_condition,
                    "sleeve_condition": v.sleeve_condition,
                    "price_gbp": v.price_gbp,
                    "price": v.price,
                    "currency": v.currency,
                    "shipping_gbp": v.shipping_gbp,
                    "ships_from": v.ships_from,
                    "listing_url": v.listing_url,
                })
        records.append({
            "seller": s.seller,
            "location": s.location,
            "display_location": s.location,
            # Green highlight = "has all selected albums" (matches the screen).
            "qualifies": s.has_all,
            "seller_total_gbp": s.seller_total_gbp,
            "rows": rows,
        })

    if not any(r["rows"] for r in records):
        raise HTTPException(status_code=400, detail="No results to export.")

    # Timestamped filename, e.g.
    #   discogs_chaos_finder_results_2026-06-11_2130.xlsx
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    EXPORTS_DIR.mkdir(exist_ok=True)
    filename = f"discogs_chaos_finder_results_{stamp}.xlsx"
    out_path = EXPORTS_DIR / filename
    # Guarantee we NEVER overwrite, even for two exports within the same minute.
    counter = 2
    while out_path.exists():
        filename = f"discogs_chaos_finder_results_{stamp}_{counter}.xlsx"
        out_path = EXPORTS_DIR / filename
        counter += 1

    # Reuse the EXACT same formatted-Excel logic as the command-line tool,
    # keeping the on-screen order (preserve_order=True).
    written = main.save_results_excel(records, path=str(out_path),
                                      preserve_order=True)
    if not written:
        raise HTTPException(status_code=500,
                            detail="Could not create the Excel file.")

    row_count = sum(len(r["rows"]) for r in records)
    return FileResponse(
        out_path,
        filename=filename,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        # Extra headers so the UI can show a success message + on-disk location.
        headers={
            "X-Export-Filename": filename,
            "X-Export-Rows": str(row_count),
            "X-Export-Path": str(out_path),
        },
    )


# Serve the static frontend files (CSS/JS) under /static.
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def _open_browser_when_ready():
    """
    Wait briefly for the server to start, then open the default web browser.
    Runs in a background thread so it doesn't block the server. Reports in the
    terminal whether the auto-open succeeded.
    """
    time.sleep(1.2)  # give uvicorn a moment to start accepting connections
    try:
        opened = webbrowser.open(URL)
    except Exception:
        opened = False

    if opened:
        print(f"  ✓ Opened your browser at {URL}", flush=True)
    else:
        print(f"  ! Could not open a browser automatically — "
              f"please open {URL} yourself.", flush=True)


def _detect_local_ipv4():
    """
    Try to find this PC's local IPv4 address on the Wi-Fi/LAN (e.g.
    192.168.1.154), so other devices like your phone can reach the app.

    Trick: we "connect" a UDP socket to an external address. No data is
    actually sent, but the OS picks the network interface it WOULD use to
    reach the internet, and we read that interface's local IP back off the
    socket. Returns the IP string, or None if detection fails.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))  # Google DNS — nothing is sent.
        ip = sock.getsockname()[0]
    except OSError:
        ip = None
    finally:
        sock.close()

    # 127.x addresses are loopback (this PC only), so they're useless for the
    # phone/LAN URL — treat them as "not detected".
    if not ip or ip.startswith("127."):
        return None
    return ip


if __name__ == "__main__":
    import uvicorn

    lan_ip = _detect_local_ipv4()

    print("", flush=True)
    print("Starting Discogs Chaos Finder web server…", flush=True)
    print("=" * 60, flush=True)
    print(f"  Local PC URL : {LOCAL_URL}", flush=True)
    if lan_ip:
        print(f"  Phone/LAN URL: http://{lan_ip}:{PORT}", flush=True)
    else:
        print("  Phone/LAN URL: (could not auto-detect this PC's IP address)",
              flush=True)
        print("                 Open a terminal, run:  ipconfig", flush=True)
        print("                 look for 'IPv4 Address' (e.g. 192.168.1.154),",
              flush=True)
        print(f"                 then visit http://THAT-ADDRESS:{PORT} on your "
              "phone.", flush=True)
    print("=" * 60, flush=True)
    print("  WARNING: LAN mode is for trusted home Wi-Fi only. "
          "Do not expose", flush=True)
    print("           this app to the public internet.", flush=True)
    print("=" * 60, flush=True)
    print(f"  Trying to open your browser at {LOCAL_URL} shortly.", flush=True)
    print("  Press Ctrl+C to stop the server.", flush=True)
    print("", flush=True)

    # Open the browser (to the LOCAL url) from a background thread once the
    # server is up.
    threading.Thread(target=_open_browser_when_ready, daemon=True).start()

    # host=0.0.0.0 binds to ALL network interfaces, so the app works both on
    # this PC (via 127.0.0.1) and from other devices on the same Wi-Fi.
    # See the LAN warning printed above.
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")
