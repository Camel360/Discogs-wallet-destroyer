/* Discogs Chaos Finder — frontend logic.
 *
 * Beginner notes:
 *  - We talk only to OUR backend (/api/...). The backend holds the Discogs
 *    token; the browser never sees it.
 *  - "async/await" + fetch() is how we call the backend without reloading.
 */

// Run once the page has loaded.
document.addEventListener("DOMContentLoaded", () => {
  setupThemeToggle();
  loadWantlist();

  document.getElementById("reload").addEventListener("click", loadWantlist);
  document.getElementById("search").addEventListener("click", startSearch);
  document.getElementById("extract").addEventListener("click", extractSellers);
  document.getElementById("dedupe").addEventListener("click", dedupeSellers);
  document.getElementById("export").addEventListener("click", exportExcel);
  document.getElementById("expand-all")
    .addEventListener("click", () => setAllExpanded(true));
  document.getElementById("collapse-all")
    .addEventListener("click", () => setAllExpanded(false));

  // Results controls (grouped/collapsible/sortable/filterable view).
  document.getElementById("results-expand")
    .addEventListener("click", () => setResultsExpanded(true));
  document.getElementById("results-collapse")
    .addEventListener("click", () => setResultsExpanded(false));
  document.getElementById("results-sort").addEventListener("click", onSortClick);
  ["f-hasall", "f-uk", "f-europe", "f-shipping", "f-condition"].forEach((id) =>
    document.getElementById(id).addEventListener("change", readFilters)
  );
});


/* ------------------------------------------------------------------ */
/* Dark mode: toggle + remember the choice in localStorage             */
/* ------------------------------------------------------------------ */
/* The initial theme is applied by a tiny inline script in index.html
 * (before paint, so there's no flash). Here we just wire the button. */
function setupThemeToggle() {
  const btn = document.getElementById("theme-toggle");
  if (!btn) return;

  const syncIcon = () => {
    const dark = document.documentElement.getAttribute("data-theme") === "dark";
    btn.textContent = dark ? "☀️" : "🌙";
    btn.title = dark ? "Switch to light mode" : "Switch to dark mode";
  };
  syncIcon();

  btn.addEventListener("click", () => {
    const dark = document.documentElement.getAttribute("data-theme") === "dark";
    const next = dark ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    try { localStorage.setItem("theme", next); } catch (e) { /* ignore */ }
    syncIcon();
  });
}


/* ------------------------------------------------------------------ */
/* Step 1: load and render the grouped wantlist                        */
/* ------------------------------------------------------------------ */
async function loadWantlist() {
  const container = document.getElementById("groups");
  container.textContent = "Loading…";
  try {
    const res = await fetch("/api/wantlist");
    if (!res.ok) throw new Error("HTTP " + res.status);
    const data = await res.json();

    document.getElementById("subtitle").textContent =
      `Wantlist for ${data.username} — ${data.total_items} items in ` +
      `${data.groups.length} albums (shipping to ${data.ship_to})`;

    container.innerHTML = "";
    data.groups.forEach((group) => container.appendChild(renderGroup(group)));
    updateSelectedCount();
  } catch (err) {
    container.textContent = "Could not load wantlist: " + err.message;
  }
}

// Build the HTML for one master-release group.
function renderGroup(group) {
  const wrap = document.createElement("div");
  wrap.className = "group";
  wrap.dataset.groupId = group.id;   // used later by getSelections()

  // --- the main row: [master checkbox] [toggle] artist – title [N variants]
  const row = document.createElement("div");
  row.className = "group-row";

  const master = document.createElement("input");
  master.type = "checkbox";
  master.className = "master-cb";

  // Must-have ("required") star, sitting right next to the album checkbox.
  // Empty ☆ = optional, gold ★ = required.
  const star = document.createElement("button");
  star.type = "button";
  star.className = "star ghost";
  star.textContent = "☆";
  star.title = "Mark as must-have (only show sellers who have this album)";
  star.setAttribute("aria-pressed", "false");

  const toggle = document.createElement("button");
  toggle.className = "toggle ghost";
  toggle.textContent = "▶";
  toggle.title = "Show variants";

  const title = document.createElement("div");
  title.className = "group-title";
  title.innerHTML =
    `<span class="artist"></span> <span class="title"></span>`;
  title.querySelector(".artist").textContent = group.artist;
  title.querySelector(".title").textContent = "– " + group.title;

  const badge = document.createElement("span");
  badge.className = "badge";
  badge.textContent =
    group.variant_count + (group.variant_count === 1 ? " variant" : " variants");

  row.append(master, star, toggle, title, badge);

  // --- the (hidden) list of variants, each with its own checkbox
  const variants = document.createElement("div");
  variants.className = "variants hidden";
  group.variants.forEach((v) => {
    const line = document.createElement("label");
    line.className = "variant";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.className = "variant-cb";
    cb.dataset.releaseId = v.id;
    const meta = document.createElement("span");
    meta.innerHTML =
      `${escapeHtml(v.title)} <span class="v-meta">(${escapeHtml(v.year)}) · ` +
      `${escapeHtml(v.format)} · id ${escapeHtml(v.id)}</span>`;
    line.append(cb, meta);
    variants.append(line);
  });

  wrap.append(row, variants);

  // --- behaviour ---
  // Star toggles "must-have". Turning it on also selects the album (a required
  // album has to be part of the search) if no variant is ticked yet.
  star.addEventListener("click", (event) => {
    event.stopPropagation();
    const turningOn = wrap.dataset.mustHave !== "1";
    wrap.dataset.mustHave = turningOn ? "1" : "";
    star.textContent = turningOn ? "★" : "☆";
    star.classList.toggle("on", turningOn);
    star.setAttribute("aria-pressed", String(turningOn));
    if (turningOn) {
      const cbs = [...variants.querySelectorAll(".variant-cb")];
      if (!cbs.some((c) => c.checked)) {
        cbs.forEach((c) => (c.checked = true));
        master.checked = true;
        master.indeterminate = false;
      }
    }
    updateSelectedCount();
  });

  // Expand / collapse.
  toggle.addEventListener("click", () => {
    const open = variants.classList.toggle("hidden") === false;
    toggle.textContent = open ? "▼" : "▶";
  });

  // Ticking the master ticks/unticks every variant.
  master.addEventListener("change", () => {
    variants.querySelectorAll(".variant-cb")
      .forEach((cb) => (cb.checked = master.checked));
    master.indeterminate = false;
    updateSelectedCount();
  });

  // Ticking variants updates the master to checked / unchecked / indeterminate.
  variants.querySelectorAll(".variant-cb").forEach((cb) => {
    cb.addEventListener("change", () => {
      const all = [...variants.querySelectorAll(".variant-cb")];
      const checked = all.filter((c) => c.checked).length;
      master.checked = checked === all.length;
      master.indeterminate = checked > 0 && checked < all.length;
      updateSelectedCount();
    });
  });

  return wrap;
}

function setAllExpanded(open) {
  document.querySelectorAll(".group").forEach((g) => {
    const variants = g.querySelector(".variants");
    const toggle = g.querySelector(".toggle");
    variants.classList.toggle("hidden", !open);
    toggle.textContent = open ? "▼" : "▶";
  });
}

// Gather the user's selections as [{group_id, release_ids:[...]}, ...].
function getSelections() {
  const selections = [];
  document.querySelectorAll(".group").forEach((g) => {
    const ids = [...g.querySelectorAll(".variant-cb")]
      .filter((cb) => cb.checked)
      .map((cb) => Number(cb.dataset.releaseId));
    if (ids.length > 0) {
      // The group id is encoded on the variants' parent; simplest is to read
      // it back from the first variant via a data attribute we set below.
      selections.push({
        group_id: g.dataset.groupId,
        release_ids: ids,
        must_have: g.dataset.mustHave === "1",   // starred = required
      });
    }
  });
  return selections;
}

function updateSelectedCount() {
  const groups = getSelections().length;
  const el = document.getElementById("selected-count");
  el.textContent = groups
    ? `${groups} album group(s) selected`
    : "No albums selected yet";
}


/* ------------------------------------------------------------------ */
/* Step 2 helper: extract seller usernames from pasted page text       */
/* ------------------------------------------------------------------ */
/*
 * You copy a whole Discogs marketplace page (Ctrl+A, Ctrl+C) and paste it in.
 * On those pages each seller's username sits just above their rating line, e.g.
 *
 *     Terminal_Store
 *     Independent record store badge.
 *     100.0%, 487 ratings
 *
 * So we find the rating lines, then walk UP to the nearest real username,
 * skipping blank lines and Discogs' badge/helper lines. Pure text parsing —
 * no network calls, no scraping.
 */
function extractSellers() {
  const text = document.getElementById("paste-text").value;
  const usernames = parseSellersFromText(text);

  // APPEND the newly extracted sellers to whatever is already in the box, on
  // new lines at the bottom. This lets you build a list across several Discogs
  // release pages (paste → extract, paste → extract, …). Existing sellers are
  // preserved; use "Remove duplicate sellers" afterwards to tidy up overlaps.
  const box = document.getElementById("sellers");
  const existing = box.value.replace(/\s+$/, "");   // drop trailing blank lines
  box.value = existing
    ? existing + "\n" + usernames.join("\n")
    : usernames.join("\n");

  const count = document.getElementById("extract-count");
  count.textContent = usernames.length
    ? `Added ${usernames.length} seller${usernames.length === 1 ? "" : "s"}`
    : "No sellers found in that text.";
}

/* ------------------------------------------------------------------ */
/* Step 2 helper: remove duplicate sellers from the username box        */
/* ------------------------------------------------------------------ */
/*
 * Deduplicate the seller box in place: keep the FIRST occurrence of each
 * seller, drop later repeats, and preserve the original order. Blank lines are
 * ignored and each name is trimmed. Matching is case-insensitive (so
 * "Juno_Records" and "juno_records" count as the same), but the first
 * occurrence keeps its original casing.
 */
function dedupeSellers() {
  const box = document.getElementById("sellers");
  const seen = new Set();
  const kept = [];
  box.value.split(/\r?\n/).forEach((line) => {
    const name = line.trim();
    if (!name) return;                      // ignore blank lines
    const key = name.toLowerCase();         // case-insensitive comparison
    if (seen.has(key)) return;              // a later duplicate — drop it
    seen.add(key);
    kept.push(name);                        // keep first occurrence's casing
  });
  box.value = kept.join("\n");

  const count = document.getElementById("dedupe-count");
  count.textContent = `${kept.length} unique seller${kept.length === 1 ? "" : "s"}`;
}

function parseSellersFromText(text) {
  const lines = text.split(/\r?\n/).map((line) => line.trim());

  // A rating line looks like "94.5%, 1,227 ratings" or "100.0%, 1 rating".
  const ratingRe = /\d+(?:\.\d+)?%\s*,\s*[\d,]+\s+ratings?\b/i;

  // A username is a single token: letters, digits, dot, underscore, hyphen
  // (e.g. "K.B.K", "Terminal_Store", "jrj9478"). This alone rejects sentences.
  const usernameRe = /^[A-Za-z0-9._-]+$/;

  // Helper/badge lines that can appear between a username and its rating.
  const ignoreRe = [
    /independent record store badge/i,
    /trusted seller badge/i,
    /^ships from/i,
    /free shipping/i,
    /\bhas \d[\d,]* items? i want/i,
  ];

  const isIgnorable = (line) =>
    line === "" ||
    ratingRe.test(line) ||
    ignoreRe.some((re) => re.test(line));

  const found = [];
  const seen = new Set();

  lines.forEach((line, i) => {
    if (!ratingRe.test(line)) return;          // only act on rating lines
    // Walk upward to the nearest line that looks like a username.
    for (let j = i - 1; j >= 0; j--) {
      const candidate = lines[j];
      if (isIgnorable(candidate)) continue;    // skip blanks/badges/ratings
      if (!usernameRe.test(candidate)) continue; // skip stray sentences
      if (!seen.has(candidate)) {              // dedupe, keep first appearance
        seen.add(candidate);
        found.push(candidate);
      }
      break;                                   // nearest username wins
    }
  });

  return found;
}


/* ------------------------------------------------------------------ */
/* Step 2/4: run the search and poll for progress                      */
/* ------------------------------------------------------------------ */
async function startSearch() {
  const sellers = document.getElementById("sellers").value
    .split(/[\n,]/).map((s) => s.trim()).filter(Boolean);
  const selections = getSelections();

  if (selections.length === 0) { alert("Pick at least one album first."); return; }
  if (sellers.length === 0) { alert("Enter at least one seller username."); return; }

  // Reset the UI.
  const statusSection = document.getElementById("status-section");
  const log = document.getElementById("status-log");
  statusSection.classList.remove("hidden");
  log.innerHTML = "";
  document.getElementById("results-section").classList.add("hidden");
  setExportAvailable(false);   // hide the Export button until new results land
  setBusy(true);

  try {
    const res = await fetch("/api/search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sellers, selections }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || ("HTTP " + res.status));
    }
    const { job_id } = await res.json();
    pollJob(job_id);
  } catch (err) {
    addLogLine("Error: " + err.message);
    setBusy(false);
  }
}

// Repeatedly ask the backend how the job is going until it finishes.
async function pollJob(jobId) {
  const log = document.getElementById("status-log");
  let shown = 0;  // how many messages we've already displayed

  const tick = async () => {
    let data;
    try {
      const res = await fetch("/api/search/" + jobId);
      data = await res.json();
    } catch (err) {
      addLogLine("Lost contact with server: " + err.message);
      setBusy(false);
      return;
    }

    // Show any new progress messages.
    for (; shown < data.messages.length; shown++) addLogLine(data.messages[shown]);

    if (data.status === "running") {
      setTimeout(tick, 900);   // poll again shortly
    } else if (data.status === "done") {
      renderResults(data.results);
      setBusy(false);
    } else {
      addLogLine("Search failed.");
      setBusy(false);
    }
  };
  tick();
}

function addLogLine(text) {
  const log = document.getElementById("status-log");
  const div = document.createElement("div");
  div.className = "line";
  div.textContent = text;
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;
}

function setBusy(busy) {
  document.getElementById("search").disabled = busy;
  document.getElementById("search").textContent =
    busy ? "Searching…" : "Search sellers";
}


/* ------------------------------------------------------------------ */
/* Step 4/5: show results — grouped, collapsible, sortable, filterable */
/* ------------------------------------------------------------------ */
/*
 * The backend sends a "tree": { total_selected, sellers:[ {seller, location,
 * currency, albums:[ {artist, title, label, variants:[ {...listing...} ]} ]} ].
 *
 * We keep that raw tree in `resultTree` and, every time a filter or sort
 * changes, build a fresh "view" from it (filtered + aggregated + sorted) and
 * redraw. Doing it in the browser means changes feel instant.
 */
let resultTree = null;   // the raw tree from /api/search/{id}

// How each level is sorted. Each = { key, dir } where dir is "asc" or "desc".
// These defaults match the spec: cheapest sellers first, albums A–Z, cheapest
// variants first.
let sellerSort  = { key: "seller_total", dir: "asc" };
let albumSort   = { key: "album",        dir: "asc" };
let variantSort = { key: "item_price",   dir: "asc" };

// Which filters are currently switched on.
let filters = {
  hasAll: false, uk: false, europe: false, includeShipping: false, minCondition: 0,
};

// Country names that mean "United Kingdom". Used by the UK filter and also
// counted as part of Europe. Single words are matched as whole words (so "uk"
// inside "Fukuoka" doesn't count); multi-word names are matched as substrings.
const UK_NAMES = [
  "united kingdom", "great britain", "uk", "u.k", "england", "scotland",
  "wales", "northern ireland",
];

// A broad list of European countries (and common alternative spellings), so a
// location like "Berlin, Germany" or "The Hague, Netherlands" is recognised.
// This is intentionally generous — it's "Europe", not strictly the EU.
const EUROPE_NAMES = [
  ...UK_NAMES, "ireland",
  "germany", "deutschland", "france", "spain", "espana", "españa",
  "portugal", "netherlands", "the netherlands", "holland", "italy", "italia",
  "belgium", "austria", "switzerland", "luxembourg", "liechtenstein", "monaco",
  "andorra", "san marino", "gibraltar", "malta", "cyprus",
  "sweden", "norway", "denmark", "finland", "iceland", "faroe islands",
  "poland", "czech republic", "czechia", "slovakia", "slovenia", "hungary",
  "estonia", "latvia", "lithuania", "greece",
  "romania", "bulgaria", "croatia", "serbia", "bosnia", "herzegovina",
  "montenegro", "north macedonia", "macedonia", "albania", "kosovo",
  "ukraine", "moldova", "belarus", "guernsey", "jersey", "isle of man",
];

function renderResults(tree) {
  resultTree = tree;
  document.getElementById("results-section").classList.remove("hidden");

  // Show a warning if GBP exchange rates were stale or unavailable.
  const warn = document.getElementById("rates-warning");
  if (tree && tree.rates_warning) {
    warn.textContent = "⚠ " + tree.rates_warning;
    warn.classList.remove("hidden");
  } else {
    warn.classList.add("hidden");
  }

  // applyAndRender() shows/hides the floating Export button based on the
  // filtered view (so it disappears if filters empty the results).
  applyAndRender();
}

// Read the filter controls into `filters`, then redraw.
function readFilters() {
  filters.hasAll = document.getElementById("f-hasall").checked;
  filters.uk = document.getElementById("f-uk").checked;
  filters.europe = document.getElementById("f-europe").checked;
  filters.includeShipping = document.getElementById("f-shipping").checked;
  filters.minCondition = Number(document.getElementById("f-condition").value);
  applyAndRender();
}

// A sort button was clicked: same key flips direction, new key starts ascending.
function onSortClick(event) {
  const btn = event.target.closest(".sort-btn");
  if (!btn) return;
  const state = sortStateFor(btn.dataset.level);
  if (state.key === btn.dataset.key) {
    state.dir = state.dir === "asc" ? "desc" : "asc";
  } else {
    state.key = btn.dataset.key;
    state.dir = "asc";
  }
  applyAndRender();
}

function sortStateFor(level) {
  if (level === "seller") return sellerSort;
  if (level === "album") return albumSort;
  return variantSort;
}

// The heart of it: filter + aggregate + sort the raw tree, then draw.
function applyAndRender() {
  if (!resultTree) return;
  const view = buildView();
  updateSummary(view);
  drawTree(view);
  updateSortIndicators();
  // Only offer export when something is actually shown (filters can empty it).
  setExportAvailable(view.length > 0);
}

/* ---- building the filtered/aggregated/sorted view ---- */

// The price we sort/aggregate by — ALWAYS the GBP-converted value, never the
// raw source-currency number. Item-only, or item+shipping if the user ticked
// "Include shipping in totals". May be null if a listing couldn't be converted.
function effectivePrice(variant) {
  return filters.includeShipping ? variant.total_cost_gbp : variant.price_gbp;
}

function buildView() {
  const sellers = [];
  // The starred ("must-have") album labels for this search.
  const requiredLabels = new Set(resultTree.must_have_labels || []);

  resultTree.sellers.forEach((s) => {
    // 1) Filter + rebuild each album from variants that pass the condition filter.
    const albums = [];
    s.albums.forEach((a) => {
      const variants = a.variants.filter(
        (v) => conditionRank(v.media_condition) >= filters.minCondition
      );
      if (variants.length === 0) return;     // album disappears if nothing left
      sortVariants(variants);
      const prices = variants.map(effectivePrice).filter((p) => p != null);
      albums.push({
        artist: a.artist,
        title: a.title,
        label: a.label,
        mustHave: requiredLabels.has(a.label),   // draw a gold star on these
        variantCount: variants.length,
        lowestPrice: prices.length ? Math.min(...prices) : null,
        variants,
      });
    });
    if (albums.length === 0) return;          // seller drops out entirely

    sortAlbums(albums);

    // 2) Roll the surviving variants up into seller-level totals — all in GBP.
    //    Items are summed, but SHIPPING is the single HIGHEST shipping cost
    //    among the matched listings (Discogs sellers normally combine postage,
    //    so charging the largest single shipping is a safe estimate — never the
    //    sum, which would over-count badly for a multi-item order).
    let itemTotal = 0, maxShip = 0, variantMatches = 0;
    let anyPrice = false, anyShip = false;
    albums.forEach((a) => {
      variantMatches += a.variantCount;
      a.variants.forEach((v) => {
        if (v.price_gbp != null) { itemTotal += v.price_gbp; anyPrice = true; }
        if (v.shipping_gbp != null) {
          maxShip = Math.max(maxShip, v.shipping_gbp);
          anyShip = true;
        }
      });
    });

    // How many of this seller's albums are required vs optional?
    const albumLabels = new Set(albums.map((a) => a.label));
    let requiredMatched = 0;
    requiredLabels.forEach((label) => {
      if (albumLabels.has(label)) requiredMatched++;
    });
    const requiredTotal = requiredLabels.size;
    const hasAllRequired = requiredTotal === 0 || requiredMatched === requiredTotal;

    const seller = {
      seller: s.seller,
      location: s.location,
      currency: s.currency,
      albums,
      uniqueMatches: albums.length,
      variantMatches,
      // Must-have breakdown for the header.
      requiredTotal,
      requiredMatched,
      optionalMatched: albums.length - requiredMatched,
      hasAllRequired,
      // GBP totals (the values the app ranks on).
      itemTotal: anyPrice ? itemTotal : null,
      shippingTotal: anyShip ? maxShip : null,   // highest single shipping cost
      combinedTotal: anyPrice ? itemTotal + (anyShip ? maxShip : 0) : null,
      hasAll: albums.length === resultTree.total_selected,
      isUK: isUK(s.location),
      isEurope: isEurope(s.location),
    };

    // 3) Seller-level filters.
    // Must-have: when any album is starred, only show sellers who have EVERY
    // starred album. (No stars → this is skipped → original behaviour.)
    if (requiredTotal > 0 && !hasAllRequired) return;
    if (filters.hasAll && !seller.hasAll) return;
    if (filters.uk || filters.europe) {
      const regionOk = (filters.uk && seller.isUK) ||
        (filters.europe && seller.isEurope);
      if (!regionOk) return;
    }

    sellers.push(seller);
  });

  sortSellers(sellers);
  return sellers;
}

// The total we DISPLAY/sort sellers by (item-only or item+shipping).
function sellerTotal(seller) {
  return filters.includeShipping ? seller.combinedTotal : seller.itemTotal;
}

/* ---- sorting ---- */

function sortSellers(list) {
  const dir = sellerSort.dir === "asc" ? 1 : -1;
  list.sort((a, b) => {
    // Rule #1 (always): sellers who have ALL selected albums come first,
    // whatever the chosen sort key/direction is.
    if (a.hasAll !== b.hasAll) return a.hasAll ? -1 : 1;

    let cmp = 0;
    switch (sellerSort.key) {
      case "seller":
        cmp = a.seller.toLowerCase().localeCompare(b.seller.toLowerCase());
        break;
      case "location":
        cmp = (a.location || "").toLowerCase()
          .localeCompare((b.location || "").toLowerCase());
        break;
      case "unique_matches":
        cmp = a.uniqueMatches - b.uniqueMatches;
        break;
      case "seller_total":
      default: {
        const ta = sellerTotal(a), tb = sellerTotal(b);
        // Sellers with an unknown total always sit at the bottom.
        if (ta == null && tb == null) cmp = 0;
        else if (ta == null) return 1;
        else if (tb == null) return -1;
        else cmp = ta - tb;
      }
    }
    // Tie-breaker (spec): more unique matches first, then username A–Z.
    // Tie-breakers are NOT reversed when sorting descending.
    if (cmp === 0) {
      const t = (b.uniqueMatches - a.uniqueMatches) ||
        a.seller.toLowerCase().localeCompare(b.seller.toLowerCase());
      return t;
    }
    return cmp * dir;
  });
}

function sortAlbums(list) {
  const dir = albumSort.dir === "asc" ? 1 : -1;
  list.sort((a, b) =>
    dir * a.label.toLowerCase().localeCompare(b.label.toLowerCase()));
}

function sortVariants(list) {
  const dir = variantSort.dir === "asc" ? 1 : -1;
  list.sort((a, b) => {
    let cmp = 0;
    switch (variantSort.key) {
      case "variant_title":
        cmp = (a.release || "").toLowerCase()
          .localeCompare((b.release || "").toLowerCase());
        break;
      case "shipping":
        cmp = numCmp(a.shipping_gbp, b.shipping_gbp);   // GBP, not raw currency
        break;
      case "item_price":
      default:
        cmp = numCmp(effectivePrice(a), effectivePrice(b));
    }
    return cmp * dir;
  });
}

// Compare two numbers; unknown (null) values are treated as larger (sink down).
function numCmp(a, b) {
  if (a == null && b == null) return 0;
  if (a == null) return 1;
  if (b == null) return -1;
  return a - b;
}

// Put the ↑ / ↓ arrow on whichever button is the active sort for its level.
function updateSortIndicators() {
  document.querySelectorAll(".sort-btn").forEach((btn) => {
    if (!btn.dataset.label) btn.dataset.label = btn.textContent.trim();
    const state = sortStateFor(btn.dataset.level);
    const active = state.key === btn.dataset.key;
    btn.classList.toggle("active", active);
    btn.textContent =
      btn.dataset.label + (active ? (state.dir === "asc" ? " ↑" : " ↓") : "");
  });
}

/* ---- region + condition helpers ---- */

// Escape any characters that have a special meaning inside a RegExp.
function escapeRe(s) {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

// Does `location` mention any of these country names?
//   • multi-word names ("united kingdom") are matched as a substring, so
//     "London, United Kingdom" works.
//   • single words ("uk", "spain") are matched as whole words, so "uk" inside
//     "Fukuoka" or "spain" inside a longer word doesn't trigger a false match.
function matchesCountryList(location, names) {
  const t = (location || "").toLowerCase().trim();
  if (!t) return false;
  return names.some((name) => {
    if (name.includes(" ")) return t.includes(name);
    // (^|non-letter) name (non-letter|$)  — our own word boundary.
    return new RegExp(`(^|[^a-z])${escapeRe(name)}([^a-z]|$)`).test(t);
  });
}

function isUK(location) {
  return matchesCountryList(location, UK_NAMES);
}

function isEurope(location) {
  return matchesCountryList(location, EUROPE_NAMES);
}

// Turn a Discogs media-condition string into a rank we can compare.
// 8 = Mint, 7 = Near Mint, ... 1 = Poor, 0 = unknown.
function conditionRank(text) {
  if (!text) return 0;
  const t = text.toLowerCase();
  if (t.includes("near mint") || t.includes("nm") || t.includes("m-")) return 7;
  if (t.includes("mint")) return 8;
  if (t.includes("very good plus") || t.includes("vg+")) return 6;
  if (t.includes("very good") || t.includes("vg")) return 5;
  if (t.includes("good plus") || t.includes("g+")) return 4;
  if (t.includes("good")) return 3;
  if (t.includes("fair")) return 2;
  if (t.includes("poor")) return 1;
  return 0;
}

/* ---- drawing the tree ---- */

function updateSummary(view) {
  const summary = document.getElementById("results-summary");
  if (!view.length) {
    summary.textContent = resultTree.sellers.length
      ? "No results match the current filters."
      : "No matching items found for those sellers.";
    return;
  }
  const withAll = view.filter((s) => s.hasAll).length;
  const listings = view.reduce((n, s) => n + s.variantMatches, 0);
  const requiredTotal = (resultTree.must_have_labels || []).length;
  let text =
    `${view.length} seller(s), ${listings} listing(s). ` +
    `${withAll} seller(s) have all ${resultTree.total_selected} selected ` +
    `album(s) (highlighted green).`;
  if (requiredTotal > 0) {
    text = `Showing only sellers with all ${requiredTotal} ★ must-have ` +
      `album(s). ` + text;
  }
  summary.textContent = text;
}

function drawTree(view) {
  const container = document.getElementById("results-tree");
  container.innerHTML = "";
  view.forEach((s) => container.appendChild(renderSeller(s)));
}

function renderSeller(s) {
  const card = document.createElement("div");
  card.className = "seller-card" + (s.hasAll ? " has-all" : "");

  const header = document.createElement("div");
  header.className = "seller-header";

  const toggle = document.createElement("button");
  toggle.className = "toggle ghost";

  const name = document.createElement("span");
  name.className = "seller-name";
  name.textContent = s.seller;

  const loc = document.createElement("span");
  loc.className = "seller-loc";
  loc.textContent = s.location || "location unknown";

  const stats = document.createElement("div");
  stats.className = "seller-stats";
  // When albums are starred, lead with the required/optional breakdown.
  if (s.requiredTotal > 0) {
    stats.append(
      stat(`Required: ${s.requiredMatched}/${s.requiredTotal}`,
           s.hasAllRequired ? "yes" : "no"),
      stat(`Optional matched: ${s.optionalMatched}`),
    );
  }
  stats.append(
    stat(`${s.uniqueMatches} album${s.uniqueMatches === 1 ? "" : "s"}`),
    stat(`${s.variantMatches} listing${s.variantMatches === 1 ? "" : "s"}`),
    stat(`Items ${gbpMoney(s.itemTotal)}`),
    stat(`Shipping ${gbpMoney(s.shippingTotal)}`),
    stat(`Total ${gbpMoney(s.combinedTotal)}`, "strong"),
    stat(s.hasAll ? "Has all ✓" : "Partial", s.hasAll ? "yes" : "no"),
  );

  header.append(toggle, name, loc, stats);

  const body = document.createElement("div");
  body.className = "seller-body";
  s.albums.forEach((a) => body.appendChild(renderAlbum(a, s)));

  // Sellers start expanded on desktop (current layout), but collapsed on small
  // screens so a long results list stays scannable on a phone / Fold outer.
  const startCollapsed = window.matchMedia("(max-width: 768px)").matches;
  body.classList.toggle("hidden", startCollapsed);
  toggle.textContent = startCollapsed ? "▶" : "▼";

  header.addEventListener("click", () => {
    const hidden = body.classList.toggle("hidden");
    toggle.textContent = hidden ? "▶" : "▼";
  });

  card.append(header, body);
  return card;
}

function renderAlbum(a, s) {
  const wrap = document.createElement("div");
  wrap.className = "album-card";

  const header = document.createElement("div");
  header.className = "album-header";

  const toggle = document.createElement("button");
  toggle.className = "toggle ghost";
  toggle.textContent = "▶";          // albums start collapsed

  const title = document.createElement("span");
  title.className = "album-title";
  // Gold star marks a must-have (required) album.
  if (a.mustHave) {
    const reqStar = document.createElement("span");
    reqStar.className = "req-star";
    reqStar.textContent = "★";
    reqStar.title = "Must-have (required) album";
    title.append(reqStar);
  }
  const artistEl = document.createElement("span");
  artistEl.className = "artist";
  artistEl.textContent = a.artist || "";
  const titleEl = document.createElement("span");
  titleEl.className = "title";
  titleEl.textContent = a.title ? " – " + a.title : a.label;
  title.append(artistEl, titleEl);

  const meta = document.createElement("span");
  meta.className = "album-meta";
  meta.textContent =
    `${a.variantCount} variant${a.variantCount === 1 ? "" : "s"} · ` +
    `from ${gbpMoney(a.lowestPrice)}`;

  header.append(toggle, title, meta);

  const body = document.createElement("div");
  body.className = "album-body hidden";
  body.appendChild(renderVariantTable(a));

  header.addEventListener("click", () => {
    const hidden = body.classList.toggle("hidden");
    toggle.textContent = hidden ? "▶" : "▼";
  });

  wrap.append(header, body);
  return wrap;
}

function renderVariantTable(a) {
  const wrap = document.createElement("div");
  wrap.className = "table-wrap";

  const table = document.createElement("table");
  table.className = "variant-table";
  const thead = document.createElement("thead");
  thead.innerHTML =
    "<tr><th>Release</th><th>ID</th><th>Seller</th><th>Media</th>" +
    "<th>Sleeve</th><th>Price</th><th>Shipping</th><th>Total</th>" +
    "<th>Location</th><th>Listing</th></tr>";
  const tbody = document.createElement("tbody");

  a.variants.forEach((v) => {
    const tr = document.createElement("tr");
    // The 3rd arg is the column label, used as the row label when the table
    // collapses into stacked cards on narrow screens (see style.css).
    tr.append(
      td(v.release, null, "Release"),
      td(v.release_id != null ? String(v.release_id) : "—", null, "ID"),
      td(v.seller, null, "Seller"),
      td(v.media_condition, null, "Media"),
      td(v.sleeve_condition, null, "Sleeve"),
      td(priceDisplay(v.price_gbp, v.price, v.currency), "num", "Price"),
      td(priceDisplay(v.shipping_gbp, v.shipping_price, v.currency), "num", "Shipping"),
      td(priceDisplay(v.total_cost_gbp, v.total_cost, v.currency), "num", "Total"),
      td(v.ships_from, null, "Location"),
      linkTd(v.listing_url, "Listing"),
    );
    tbody.appendChild(tr);
  });

  table.append(thead, tbody);
  wrap.appendChild(table);
  return wrap;
}

/* ---- expand / collapse all + export ---- */

function setResultsExpanded(open) {
  document.querySelectorAll(".seller-card").forEach((card) => {
    card.querySelector(".seller-body").classList.toggle("hidden", !open);
    card.querySelector(".seller-header .toggle").textContent = open ? "▼" : "▶";
  });
  document.querySelectorAll(".album-card").forEach((card) => {
    card.querySelector(".album-body").classList.toggle("hidden", !open);
    card.querySelector(".album-header .toggle").textContent = open ? "▼" : "▶";
  });
}

// Export the CURRENTLY DISPLAYED results (after filters/sorting) to a new,
// timestamped Excel file. Nothing is written until this runs.
function exportExcel() {
  if (!resultTree) return;
  const view = buildView();          // the same filtered/sorted list we draw
  if (!view.length) return;

  // Send exactly what's on screen, in display order, so the spreadsheet
  // matches the current filtering, sorting and must-have view.
  const payload = {
    sellers: view.map((s) => ({
      seller: s.seller,
      location: s.location || "",
      has_all: s.hasAll,
      seller_total_gbp: sellerTotal(s),
      albums: s.albums.map((a) => ({
        label: a.label,
        variants: a.variants.map((v) => ({
          release: v.release,
          media_condition: v.media_condition,
          sleeve_condition: v.sleeve_condition,
          price: v.price,
          currency: v.currency,
          price_gbp: v.price_gbp,
          shipping_price: v.shipping_price,
          shipping_gbp: v.shipping_gbp,
          ships_from: v.ships_from,
          listing_url: v.listing_url,
        })),
      })),
    })),
  };

  doExport(payload);
}

async function doExport(payload) {
  const btn = document.getElementById("export");
  btn.disabled = true;
  try {
    const res = await fetch("/api/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || ("HTTP " + res.status));
    }

    const filename = res.headers.get("X-Export-Filename") ||
      "discogs_chaos_finder_results.xlsx";
    const rows = res.headers.get("X-Export-Rows") || "";
    const diskPath = res.headers.get("X-Export-Path") || "";
    const blob = await res.blob();

    // Trigger the browser's download of the freshly created file.
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();

    showExportToast(filename, rows, diskPath, url);
  } catch (err) {
    alert("Export failed: " + err.message);
  } finally {
    btn.disabled = false;
  }
}

// Small success message with a "download again" link and the on-disk path.
function showExportToast(filename, rows, diskPath, objectUrl) {
  const prev = document.getElementById("export-toast");
  if (prev) prev.remove();

  const toast = document.createElement("div");
  toast.id = "export-toast";
  toast.className = "export-toast";

  const title = document.createElement("div");
  title.className = "toast-title";
  title.textContent = "✓ Exported to Excel";

  const line = document.createElement("div");
  if (rows) {
    line.append(
      document.createTextNode(`${rows} row${rows === "1" ? "" : "s"} · `)
    );
  }
  const link = document.createElement("a");
  link.href = objectUrl;
  link.download = filename;
  link.textContent = filename;
  line.append(link);

  toast.append(title, line);

  if (diskPath) {
    const path = document.createElement("div");
    path.className = "toast-path";
    path.textContent = "Saved to: " + diskPath;
    toast.append(path);
  }

  document.body.appendChild(toast);
  // Auto-dismiss after a while; the file has already downloaded and the link
  // above re-downloads it if needed.
  setTimeout(() => toast.remove(), 9000);
}

// Show/hide + enable/disable the floating Export button based on whether
// there are results currently on screen to export.
function setExportAvailable(available) {
  const btn = document.getElementById("export");
  btn.classList.toggle("hidden", !available);
  btn.disabled = !available;
}


/* ------------------------------------------------------------------ */
/* Small helpers                                                       */
/* ------------------------------------------------------------------ */
function td(text, className, label) {
  const cell = document.createElement("td");
  cell.textContent = (text == null || text === "") ? "—" : text;
  if (className) cell.className = className;
  if (label) cell.dataset.label = label;   // shown when stacked on mobile
  return cell;
}

function linkTd(url, label) {
  const cell = document.createElement("td");
  if (label) cell.dataset.label = label;
  if (/^https:\/\/(?:(?:www|api)\.)?discogs\.com\//i.test(url)) {
    const a = document.createElement("a");
    a.href = url;
    a.target = "_blank";
    a.rel = "noopener";
    a.textContent = "View";
    cell.appendChild(a);
  } else {
    cell.textContent = "—";
  }
  return cell;
}

// A little pill of summary text in a seller header.
function stat(text, className) {
  const span = document.createElement("span");
  span.className = "stat" + (className ? " " + className : "");
  span.textContent = text;
  return span;
}

/* ---- GBP-first price display (mirrors main.py's formatting) ---- */

// Currencies normally written without decimal places (e.g. ¥19,000).
const ZERO_DECIMAL_CURRENCIES = new Set(["JPY", "KRW", "HUF", "ISK", "CLP", "VND"]);

// Symbols shown before an original price. The 3-letter code is always printed
// too, so a shared symbol like "$" is never ambiguous.
const CURRENCY_SYMBOLS = {
  GBP: "£", EUR: "€", USD: "$", JPY: "¥", AUD: "A$", CAD: "C$",
  CHF: "CHF ", HKD: "HK$", NZD: "NZ$", SEK: "kr ", NOK: "kr ", DKK: "kr ",
  PLN: "zł ", CZK: "Kč ", ZAR: "R ", SGD: "S$",
};

// Format a GBP amount, e.g. "£34.50" (or "—" if unknown).
function gbpMoney(valueGbp) {
  if (valueGbp == null) return "—";
  return "£" + Number(valueGbp).toLocaleString("en-GB",
    { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

// Format a price in its OWN currency, e.g. "€29.99 EUR" or "¥19,000 JPY".
function originalMoney(value, currency) {
  if (value == null) return "—";
  const code = (currency || "").toUpperCase();
  const symbol = CURRENCY_SYMBOLS[code] || "";
  const digits = ZERO_DECIMAL_CURRENCIES.has(code) ? 0 : 2;
  const amount = Number(value).toLocaleString("en-GB",
    { minimumFractionDigits: digits, maximumFractionDigits: digits });
  return `${symbol}${amount} ${code}`.trim();
}

// The user-facing price string — GBP first (it's the comparison value):
//   GBP listing:     "£34.50"
//   converted:       "£34.50 approx (€29.99 EUR)"
//   no rates at all: "€29.99 EUR"   (original only, graceful fallback)
function priceDisplay(valueGbp, originalValue, currency) {
  const code = (currency || "").toUpperCase();
  if (code === "" || code === "GBP") {
    return gbpMoney(valueGbp != null ? valueGbp : originalValue);
  }
  if (valueGbp == null) return originalMoney(originalValue, currency);
  return `${gbpMoney(valueGbp)} approx (${originalMoney(originalValue, currency)})`;
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
