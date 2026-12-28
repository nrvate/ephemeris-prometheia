#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""prometheia-fetch — bulk-pull small-body orbital elements from the public
JPL SBDB Query API into resumable TSV shards ("sbdb-raw v1").

JPL SBDB data is US-government work (public domain). This script only
downloads and tabulates it; all EPM1 encoding happens in the C++ converter,
so the container format has exactly one implementation.

Modes:
  full pull (default)  — paged full-precision sweep of all bodies. This is
                         the base-catalog producer. A pull then asks for
                         each of its bodies whose orbit was fitted with a
                         small thrust (about 1,000 in all: near-Earth
                         asteroids, comets), one sbdb.api request each: only
                         the single-object answer has the whole force. They
                         go into the same directory (json/, thrust.tsv), and
                         prometheia-convert takes them over the sweep's
                         rows. --refresh-since and --sb-class pulls do the
                         same. See docs/INGESTION.md, "The thrust terms".
  --slim               — identity sweep only: kind,spkid,orbit_id per body.
                         Cheap (~2 MB/page); the input to freshness
                         tracking. Shards: slim-<kind>-<from>.tsv,
                         manifest: manifest-slim.json.
  --delta-prev DIR     — run a slim sweep, diff it against a previous slim
                         dir, and re-fetch only the bodies whose orbit
                         solution changed (orbit_id moved), one object per
                         request via sbdb.api. Output is overlay shards in
                         --delta-out with the standard columns, so
                         prometheia-convert turns them into a stackable
                         overlay .epm with zero converter changes.
                         See docs/INGESTION.md, "Freshness".
  --sb-class CEN,TJN   — hot-subset sweeps by SBDB orbit class (composable
                         with --fields / full-prec for tier-1 polling).
  --refresh-since DATE — one full-precision sweep of every body whose orbit
                         was re-solved since DATE (soln_date, a day earlier
                         than asked: SBDB keeps it as Pacific local time),
                         OR whose orbit is the MPC's (soln_date null, so no
                         date can select it, and most new discoveries are
                         these), OR that has a proper name (namings and
                         renamings move no orbit), OR, with --numbered-after
                         N, that was numbered after N. Standard 21-column
                         shards, so prometheia-convert makes the overlay .epm
                         that keeps a base current. With --base-dir, base +
                         sweep is then checked against SBDB's own totals, and
                         a body neither carries fails the run. See
                         docs/INGESTION.md, "Freshness".
  --covariance DES...  — on-demand full orbit covariance: one sbdb.api
                         request per designation (cov=mat), written as a
                         covariance overlay shard (the standard and thrust
                         columns plus the covariance ones) that
                         prometheia-convert turns into a stackable overlay
                         .epm whose records answer sigma_arcsec. Also
                         --covariance-file FILE (one designation per line).
Server etiquette (deliberate policy — do not "optimize" away):
  - Requests are strictly SEQUENTIAL. One request in flight, ever. No
    threads, no connection pools, no pipelining.
  - --delay (default 2 s) sleeps between requests, including per-object
    delta fetches.
  - The User-Agent is generic and says nothing about us (CLAUDE.md); the
    pacing is what keeps us polite.
  - Retries back off exponentially (5, 10, 20, 40 s) and never speed up.
  - Development pulls stay tiny (--page-size 100 --max-pages 1); full
    pulls are deliberate, announced runs. Never a build side effect.

Resume: completed pages are recorded in manifest.json (or manifest-slim.json)
and skipped on re-run. Provenance: provenance.txt (key=value) for the C++
converter; manifest.json carries the full per-page audit record.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fetchlog  # noqa: E402  (one timestamped line per GET)

BASE_URL = "https://ssd-api.jpl.nasa.gov/sbdb_query.api"
SINGLE_URL = "https://ssd-api.jpl.nasa.gov/sbdb.api"

DEFAULT_FIELDS = [
    "spkid", "pdes", "name", "full_name", "class", "epoch",
    "e", "a", "i", "om", "w", "ma",
    "sigma_e", "sigma_a", "sigma_i", "sigma_om", "sigma_w", "sigma_ma",
    "H", "G", "diameter",
]

SLIM_FIELDS = ["spkid", "orbit_id"]

# Covariance overlay columns: the covariance epoch, the cometary elements
# at that epoch (angles in degrees, as delivered), and the packed upper
# triangle of the 6x6 covariance in {e, q, tp, node, peri, i} (row-major).
COV_LABELS = ["e", "q", "tp", "node", "peri", "i"]
COV_FIELDS = (["cov_epoch", "cov_e", "cov_q", "cov_tp", "cov_om", "cov_w", "cov_i"] +
              [f"cov_{i}{j}" for i in range(6) for j in range(i, 6)])

# The thrust columns, in every row that comes from sbdb.api. The terms, then the constants of the law
# they are scaled by, g(r) = ALN (r/R0)^-NM (1 + (r/R0)^NN)^-NK. SBDB lists a
# constant only when it is not the standard one of comets (its own "default",
# in each parameter's description), so an absent constant is the default and
# an absent term is zero.
THRUST_DEFAULTS = {"A1": "0", "A2": "0", "A3": "0", "DT": "0", "ALN": "0.1112620426",
                    "NK": "4.6142", "NM": "2.15", "NN": "5.093", "R0": "2.808"}
THRUST_FIELDS = list(THRUST_DEFAULTS)
# Published beside them, and no force: a comet's offset between its centres of
# light and mass.
THRUST_IGNORED = {"S0"}

# A row from the single-object API: the sweep's columns, then the thrust its
# orbit was fitted with. Never one without the other: a newer record replaces
# a body's whole, so a row that left the thrust out would take it away.
SINGLE_ROW_FIELDS = DEFAULT_FIELDS + THRUST_FIELDS

USER_AGENT = "curl/8.5.0"  # generic: nothing that identifies us (CLAUDE.md)


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def http_get_json(url: str, tries: int = 4) -> dict:
    last_err = None
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            fetchlog.log(f"GET {url}")
            with fetchlog.Timer() as t, urllib.request.urlopen(req, timeout=180) as resp:
                body = resp.read()
            fetchlog.log(f"  {resp.status} {len(body)} bytes {t.seconds:.1f} s")
            return json.loads(body.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001 - retry any transport error
            last_err = exc
            wait = 2 ** attempt * 5
            fetchlog.log(f"  attempt {attempt + 1}/{tries} failed ({exc}); retrying in {wait}s")
            time.sleep(wait)
    raise RuntimeError(f"GET failed after {tries} tries: {last_err}")


def fetch_page(kind: str, fields: list[str], limit_from: int, page_size: int,
               full_prec: bool, sb_class: str = "", sb_cdata: str = "") -> dict:
    params = [
        ("fields", ",".join(fields)),
        ("sb-kind", kind),
        ("limit", str(page_size)),
        ("limit-from", str(limit_from)),
    ]
    if sb_class:
        params.append(("sb-class", sb_class))
    if sb_cdata:
        params.append(("sb-cdata", sb_cdata))
    if full_prec:
        params.append(("full-prec", "1"))
    url = f"{BASE_URL}?{urllib.parse.urlencode(params)}"
    doc = http_get_json(url)
    if "code" in doc and doc.get("code") not in (200, None):
        raise RuntimeError(f"SBDB error: {doc.get('message', doc)}")
    return doc


class SbdbRefusal(RuntimeError):
    """SBDB answered, and refused this one object (not found, ambiguous): a
    fact about the designation, so a run over many continues past it. A
    transport failure is not one of these and still stops the run."""


class UnusableCovariance(ValueError):
    """The orbit publishes a covariance the overlay cannot use."""


def fetch_single(spkid, covariance: bool = False) -> dict:
    """One body, full precision, via the single-object endpoint. `spkid` may
    be any SBDB search string (designation, number, name)."""
    params = [("sstr", str(spkid)), ("full-prec", "1"), ("phys-par", "True")]
    if covariance:
        params.append(("cov", "mat"))
    doc = http_get_json(f"{SINGLE_URL}?{urllib.parse.urlencode(params)}")
    if "code" in doc and doc.get("code") not in (200, None):
        raise SbdbRefusal(f"SBDB error for {spkid}: {doc.get('message', doc)}")
    if "object" not in doc:
        raise SbdbRefusal(f"SBDB found no unique object for {spkid!r}: "
                          f"{doc.get('message') or list(doc.keys())}")
    return doc


def covariance_cells(doc: dict) -> list[str]:
    """The COV_FIELDS cells of one sbdb.api response, or empty cells when the
    orbit publishes no covariance. Extra labels beyond the six elements
    (thrust parameters) are marginalized by dropping their rows
    and columns; the six must come first, in COV_LABELS order.

    Raises UnusableCovariance when a covariance is published but cannot be
    used: other labels, or no element values at the covariance's own epoch
    (JPL publishes the "A/" objects' covariances with an empty element
    list, 2026-10-25), which the overlay needs to place it."""
    cov = (doc.get("orbit") or {}).get("covariance")
    if not cov:
        return [""] * len(COV_FIELDS)
    labels = cov.get("labels") or []
    if labels[:6] != COV_LABELS:
        raise UnusableCovariance(f"unexpected covariance labels {labels}")
    values = {e.get("name"): e.get("value") for e in cov.get("elements") or []}
    cells = [str(cov.get("epoch", ""))]
    for name in ("e", "q", "tp", "om", "w", "i"):
        cells.append(str(values.get(name, "")).strip())
    data = cov.get("data") or []
    for i in range(6):
        for j in range(i, 6):
            cells.append(str(data[i][j]).strip())
    if any(c == "" for c in cells):
        missing = "no element values at its epoch" if not values else "incomplete block"
        raise UnusableCovariance(f"covariance published with {missing}")
    return cells


class UnknownModelParameter(ValueError):
    """The orbit was solved with a parameter the force model does not have."""


def thrust_cells(doc: dict) -> list[str]:
    """The THRUST_FIELDS cells of one sbdb.api response, or empty cells when
    its solution has no A1, A2 or A3. A parameter this table does not know
    raises: an orbit integrated without one of its forces is a wrong orbit."""
    pars = {m.get("name"): m.get("value") for m in
            (doc.get("orbit") or {}).get("model_pars") or []}
    unknown = sorted(set(pars) - set(THRUST_DEFAULTS) - THRUST_IGNORED)
    if unknown:
        raise UnknownModelParameter(f"unknown model parameter(s) {', '.join(unknown)}")
    if not any(pars.get(k) is not None for k in ("A1", "A2", "A3")):
        return [""] * len(THRUST_FIELDS)
    return [str(default if pars.get(k) is None else pars[k]).strip()
            for k, default in THRUST_DEFAULTS.items()]


def name_in_full(des: str, full: str) -> str:
    """The proper name in a full name, as the query API's `name` has it, for
    the bodies sbdb.api gives no shortname (every comet, and 'Oumuamua):
    "50P/Arend", "16P/Brooks 2" (Brooks), "73P/Schwassmann-Wachmann 3-C",
    "C/1996 B2 (Hyakutake)", "'Oumuamua (A/2017 U1)"."""
    head, paren, tail = full.partition(" (")
    if head == des:
        return ""  # "363305 (2002 NV16)": numbered, unnamed
    if paren:
        inside = tail.rstrip(")")
        name = head if inside.endswith(des) else inside
    elif "/" in full and not full.endswith("/" + des):
        name = full.split("/", 1)[1]
    else:
        return ""
    # A fragment's letter ("73P-C") and a discoverer's ordinal are not in it.
    fragment = re.search(r"-[A-Z]+\d*$", des)
    if fragment:
        name = name.removesuffix(fragment.group())
    return re.sub(r" \d+$", "", name)


def sbdb_single_to_row(doc: dict) -> list[str]:
    """Flatten a sbdb.api response into one sbdb-raw v1 TSV row (22 cols,
    kind first). Missing values become empty cells, matching query-API
    null handling."""
    obj = doc.get("object", {})
    orb = doc.get("orbit", {})

    def clean(s) -> str:
        return str(s).strip().strip('"') if s is not None else ""

    elements = {}
    for el in orb.get("elements") or []:
        elements[el.get("name", "")] = el

    def elem(name: str, which: str) -> str:
        el = elements.get(name)
        if not el:
            return ""
        v = el.get(which)
        return "" if v is None else str(v)

    phys = {}
    for p in doc.get("phys_par") or []:
        phys[p.get("name", "").strip()] = p

    def phys_val(name: str) -> str:
        p = phys.get(name)
        if not p:
            return ""
        v = p.get("value")
        return "" if v is None else str(v)

    # sbdb.api has no bare proper-name field: shortname is "<des> <name>"
    # ("1 Ceres") or the designation alone ("(2005 RM43)"); the query API's
    # `name` column is just "Ceres". Derive the same value.
    des = clean(obj.get("des"))
    shortname = clean(obj.get("shortname"))
    proper = ""
    if shortname.startswith(des + " "):
        proper = shortname[len(des) + 1:].strip()
    elif shortname and shortname not in (des, f"({des})"):
        proper = shortname
    elif not shortname:
        proper = name_in_full(des, clean(obj.get("fullname")))

    orbit_class = obj.get("orbit_class")
    if isinstance(orbit_class, dict):
        orbit_class = orbit_class.get("code", "")
    row = [
        clean(obj.get("kind")),
        clean(obj.get("spkid")),
        des,
        proper,
        clean(obj.get("fullname")),
        clean(orbit_class),
        clean(orb.get("epoch")),
    ]
    for name in ("e", "a", "i", "om", "w", "ma"):
        row.append(elem(name, "value"))
    for name in ("e", "a", "i", "om", "w", "ma"):
        row.append(elem(name, "sigma"))
    row += [phys_val("H"), phys_val("G"), phys_val("diameter")]
    return row


def single_row(doc: dict) -> list[str]:
    """One sbdb.api response as kind and the SINGLE_ROW_FIELDS cells."""
    return sbdb_single_to_row(doc) + thrust_cells(doc)


def start_shard(shard: Path, fields: list[str]) -> None:
    """Writes a new shard's header. One already there is appended to, so its
    columns must be these."""
    header = "# fields: kind\t" + "\t".join(fields) + "\n"
    if not shard.exists():
        shard.write_text(header, encoding="utf-8")
        return
    with shard.open(encoding="utf-8") as fh:
        if fh.readline() != header:
            raise SystemExit(f"{shard} has other columns (an earlier version's?): "
                             "start a new directory")


def load_slim_map(slim_dir: Path) -> dict[int, str]:
    """spkid -> orbit_id from a slim dir's shards."""
    slim = {}
    for shard in sorted(slim_dir.glob("slim-*.tsv")):
        lines = shard.read_text(encoding="utf-8").splitlines()
        if len(lines) < 2:
            continue
        for line in lines[1:]:
            if not line:
                continue
            cols = line.split("\t")
            if len(cols) >= 3 and cols[1].isdigit():
                slim[int(cols[1])] = cols[2]
    return slim


def write_provenance(out_dir: Path, kv: dict[str, str]) -> None:
    with (out_dir / "provenance.txt").open("w", encoding="utf-8") as fh:
        for k, v in kv.items():
            fh.write(f"{k}={v}\n")


def sweep(args, fields: list[str], manifest_name: str, shard_prefix: str,
          provenance: bool) -> None:
    """Paged sweep of the query API into resumable shards."""
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    kinds = [k.strip() for k in args.kinds.split(",") if k.strip()]

    manifest_path = out_dir / manifest_name
    manifest = {
        "schema": "sbdb-raw v1",
        "base_url": BASE_URL,
        "fields": fields,
        "kinds": kinds,
        "page_size": args.page_size,
        "sb_class": args.sb_class,
        "sb_cdata": getattr(args, "sb_cdata", ""),
        "pages": [],
    }
    if manifest_path.exists():
        old = json.loads(manifest_path.read_text())
        if (old.get("schema") == manifest["schema"]
                and old.get("fields") == fields
                and old.get("page_size") == args.page_size
                and old.get("sb_class") == args.sb_class
                and old.get("sb_cdata", "") == manifest["sb_cdata"]):
            manifest = old
        else:
            print("manifest mismatch; starting fresh", file=sys.stderr)

    def done_from(kind: str) -> int:
        return sum(p["count"] for p in manifest["pages"]
                   if p["kind"] == kind and p["status"] == "ok")

    def finished(kind: str) -> bool:
        pages = [p for p in manifest["pages"] if p["kind"] == kind]
        return bool(pages) and done_from(kind) >= pages[-1]["total_reported"]

    started = utc_now()
    for kind in kinds:
        limit_from = done_from(kind)
        if finished(kind):  # a resumed run; SBDB may have grown since
            print(f"kind {kind}: already complete, {limit_from} rows")
            continue
        pages_this_kind = 0
        while True:
            if args.max_pages and pages_this_kind >= args.max_pages:
                break
            doc = fetch_page(kind, fields, limit_from, args.page_size,
                             args.full_prec, args.sb_class, manifest["sb_cdata"])
            rows = doc.get("data", [])
            total = int(doc.get("count", 0))
            print(f"kind {kind}: rows {limit_from}..{limit_from + len(rows)} "
                  f"of {total}")
            if not rows and limit_from == 0:
                print(f"kind {kind}: no data", file=sys.stderr)
                break
            if rows:
                shard = out_dir / f"{shard_prefix}{kind}-{limit_from:09d}.tsv"
                with shard.open("w", encoding="utf-8", newline="") as fh:
                    fh.write("# fields: kind\t" + "\t".join(fields) + "\n")
                    for row in rows:
                        fh.write(kind + "\t" + "\t".join(
                            "" if v is None else str(v) for v in row) + "\n")
                manifest["pages"].append({
                    "kind": kind,
                    "limit_from": limit_from,
                    "count": len(rows),
                    "total_reported": total,
                    "file": shard.name,
                    "fetched_at_utc": utc_now(),
                    "status": "ok",
                })
                manifest_path.write_text(json.dumps(manifest, indent=1))
                limit_from += len(rows)
            pages_this_kind += 1
            if len(rows) < args.page_size or limit_from >= total:
                break
            if args.delay > 0:
                time.sleep(args.delay)  # be a polite guest on a public science API
        print(f"kind {kind}: complete, {limit_from} rows")

    if provenance:
        write_provenance(out_dir, {
            "schema": "sbdb-raw v1",
            "source": "JPL SBDB (Small-Body DataBase) Query API",
            "url": BASE_URL,
            # The sweep's own times, also on a resumed run: what the next
            # --refresh-since counts from.
            "started_utc": min([started] + [p["fetched_at_utc"] for p in manifest["pages"]]),
            "finished_utc": max([p["fetched_at_utc"] for p in manifest["pages"]],
                                default=started),
            "fields": ",".join(fields),
            "kinds": ",".join(kinds),
            "page_size": str(args.page_size),
            "sb_class": args.sb_class,
            "sb_cdata": manifest["sb_cdata"],
            "pages": str(len(manifest["pages"])),
            "count": str(max((p["total_reported"] for p in manifest["pages"]),
                             default=0)),
            "tool": "prometheia-fetch 0.1.0",
        })


def delta(args) -> int:
    """Slim sweep + diff + per-object refetch of changed orbit solutions."""
    out_dir = Path(args.out_dir)
    delta_out = Path(args.delta_out)
    delta_out.mkdir(parents=True, exist_ok=True)

    if not args.delta_prev or not Path(args.delta_prev).exists():
        print("--delta-prev must point at a previous slim dir", file=sys.stderr)
        return 2

    # 1. Fresh slim sweep into out-dir (resume-aware).
    sweep(args, SLIM_FIELDS, "manifest-slim.json", "slim-", provenance=False)
    current = load_slim_map(out_dir)
    previous = load_slim_map(Path(args.delta_prev))

    changed = sorted(int(k) for k, oid in current.items()
                     if k not in previous or previous[k] != oid)
    vanished = sorted(int(k) for k in previous if k not in current)
    print(f"delta: {len(current)} bodies now, {len(previous)} before; "
          f"{len(changed)} changed, {len(vanished)} vanished")

    if len(changed) > args.max_delta:
        print(f"changed set ({len(changed)}) exceeds --max-delta "
              f"({args.max_delta}); do a full pull instead. Changed spkids "
              f"written to {delta_out / 'changed-spkids.txt'}", file=sys.stderr)
        (delta_out / "changed-spkids.txt").write_text(
            "".join(f"{k}\n" for k in changed))
        return 2
    (delta_out / "changed-spkids.txt").write_text(
        "".join(f"{k}\n" for k in changed))

    # 2. Refetch changed bodies, one request each, sequential, delayed.
    delta_manifest_path = delta_out / "manifest-delta.json"
    delta_manifest = {
        "schema": "prometheia-delta v1",
        "prev_slim": str(args.delta_prev),
        "fetched": {},  # spkid -> fetched_at_utc
    }
    if delta_manifest_path.exists():
        delta_manifest = json.loads(delta_manifest_path.read_text())

    shard = delta_out / "delta-changed.tsv"
    start_shard(shard, SINGLE_ROW_FIELDS)

    failed = 0
    for spkid in changed:
        if str(spkid) in delta_manifest["fetched"]:
            continue
        doc = fetch_single(spkid)
        try:
            row = single_row(doc)
        except UnknownModelParameter as e:
            failed += 1
            print(f"  NOT WRITTEN {spkid}: {e}", file=sys.stderr)
            continue
        with shard.open("a", encoding="utf-8", newline="") as fh:
            fh.write("\t".join(row) + "\n")
        delta_manifest["fetched"][str(spkid)] = utc_now()
        delta_manifest_path.write_text(json.dumps(delta_manifest, indent=1))
        print(f"  refetched spkid {spkid} "
              f"(orbit_id {doc.get('orbit', {}).get('orbit_id')})")
        if args.delay > 0:
            time.sleep(args.delay)

    write_provenance(delta_out, {
        "schema": "prometheia-delta v1",
        "source": "JPL SBDB single-object API (sbdb.api), delta refetch",
        "url": SINGLE_URL,
        "started_utc": utc_now(),
        "finished_utc": utc_now(),
        "fields": ",".join(SINGLE_ROW_FIELDS),
        "kinds": "a,c",
        "page_size": "1",
        "pages": str(len(delta_manifest["fetched"])),
        "count": str(len(changed)),
        "prev_slim": str(args.delta_prev),
        "vanished": ",".join(str(k) for k in vanished[:100]),
        "tool": "prometheia-fetch 0.1.0",
    })
    print(f"delta complete: {len(delta_manifest['fetched'])} bodies -> {shard}")
    return 1 if failed else 0


def refresh_constraint(since: str, numbered_after: int) -> str:
    """The sb-cdata of a refresh sweep. soln_date is compared a day early:
    SBDB stores it as Pacific local time, so a solution made late on the
    base's date (UTC) can carry the previous date. An MPC orbit has no
    soln_date at all, so soln_date|ND brings all of them every time: without
    it a sweep found 22 of the 1,025 bodies new in six days."""
    day = datetime.strptime(since, "%Y-%m-%d") - timedelta(days=1)
    terms = [f"soln_date|GT|{day:%Y-%m-%d}", "soln_date|ND", "name|DF"]
    if numbered_after > 0:
        # Numbered asteroids are SPK-ID 20000000 + number.
        terms.append(f"spkid|RG|{20000000 + numbered_after + 1}|29999999")
    return json.dumps({"OR": terms}, separators=(",", ":"))


def shard_spkids(directory: Path, kind: str) -> set[str]:
    """The SPK-IDs in one raw directory's shards of one kind."""
    ids = set()
    for shard in directory.glob(f"part-{kind}-*.tsv"):
        with shard.open(encoding="utf-8") as fh:
            for line in fh:
                if not line.startswith("#"):
                    ids.add(line.split("\t", 2)[1])
    return ids


def check_refresh_complete(args) -> int:
    """Base + sweep against SBDB's own count of each kind, one small request
    each: the refresh selects by filter, and a filter's misses are silent.
    A positive shortfall is bodies neither carries, and fails the run. A
    negative one is bodies gone from SBDB, which a sweep cannot name; the two
    can cancel, so a zero says no more than that the counts agree."""
    status = 0
    for kind in [k.strip() for k in args.kinds.split(",") if k.strip()]:
        if args.delay > 0:
            time.sleep(args.delay)
        base = set()
        for directory in args.base_dir:
            base |= shard_spkids(Path(directory), kind)
        if not base:
            print(f"kind {kind}: nothing in --base-dir", file=sys.stderr)
            status = 1
            continue
        new = len(shard_spkids(Path(args.out_dir), kind) - base)
        live = int(fetch_page(kind, ["spkid"], 0, 1, False).get("count", 0))
        short = live - len(base) - new
        print(f"kind {kind}: SBDB {live}, base {len(base)}, new in sweep {new}, "
              f"unaccounted {short}")
        if short > 0:
            print(f"kind {kind}: {short} bodies are in neither the base nor the "
                  "sweep; this refresh is incomplete", file=sys.stderr)
            status = 1
        elif short < 0:
            print(f"kind {kind}: {-short} base bodies are gone from SBDB and stay "
                  "in a fold until the next full pull", file=sys.stderr)
    return status


def covariance(args) -> int:
    """On-demand covariance overlay: one sbdb.api request per designation."""
    wanted = list(args.covariance)
    if args.covariance_file:
        for line in Path(args.covariance_file).read_text(encoding="utf-8").splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                wanted.append(line)
    if not wanted:
        print("no designations given", file=sys.stderr)
        return 2
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "manifest-covariance.json"
    manifest = {"schema": "prometheia-covariance v1", "fetched": {}}
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text())
    shard = out_dir / "covariance.tsv"
    start_shard(shard, SINGLE_ROW_FIELDS + COV_FIELDS)

    started = utc_now()
    fetched = 0
    refused = []
    for des in wanted:
        if des in manifest["fetched"]:
            continue
        if fetched and args.delay > 0:
            time.sleep(args.delay)
        fetched += 1
        # One body's refusal or unusable covariance costs only that body.
        try:
            doc = fetch_single(des, covariance=True)
        except SbdbRefusal as e:
            refused.append(des)
            print(f"  {des}: REFUSED, not written: {e}", file=sys.stderr)
            continue
        orb = doc.get("orbit", {})
        unusable = None
        try:
            cov_cells = covariance_cells(doc)
        except UnusableCovariance as e:
            unusable = str(e)
            cov_cells = [""] * len(COV_FIELDS)
        try:
            row = single_row(doc) + cov_cells
        except UnknownModelParameter as e:
            refused.append(des)
            print(f"  {des}: not written: {e}", file=sys.stderr)
            continue
        with shard.open("a", encoding="utf-8", newline="") as fh:
            fh.write("\t".join(row) + "\n")
        manifest["fetched"][des] = {
            "spkid": doc["object"].get("spkid"),
            "orbit_id": orb.get("orbit_id"),
            "covariance_epoch": (orb.get("covariance") or {}).get("epoch"),
            "fetched_at_utc": utc_now(),
        }
        if unusable:
            manifest["fetched"][des]["covariance_unusable"] = unusable
        manifest_path.write_text(json.dumps(manifest, indent=1))
        note = ("" if orb.get("covariance") and not unusable else
                f" (covariance not used: {unusable})" if unusable else
                " (no covariance published)")
        print(f"  {des}: spkid {doc['object'].get('spkid')} orbit {orb.get('orbit_id')}{note}")

    write_provenance(out_dir, {
        "schema": "prometheia-covariance v1",
        "overlay": "covariance",
        "source": "JPL SBDB single-object API (sbdb.api), cov=mat",
        "url": SINGLE_URL,
        "started_utc": started,
        "finished_utc": utc_now(),
        "fields": ",".join(SINGLE_ROW_FIELDS + COV_FIELDS),
        "kinds": "a,c",
        "page_size": "1",
        "pages": str(len(manifest["fetched"])),
        "count": str(len(manifest["fetched"])),
        "tool": "prometheia-fetch 0.1.0",
    })
    print(f"covariance overlay: {len(manifest['fetched'])} bodies -> {shard}")
    if refused:
        print(f"{len(refused)} designation(s) not written: "
              f"{', '.join(refused)}", file=sys.stderr)
        return 1
    return 0


def thrust_bodies(kinds: list[str], delay: float) -> set[str]:
    """The SPK-IDs of every body whose solution has A1, A2 or A3."""
    ids = set()
    cdata = json.dumps({"OR": ["A1|DF", "A2|DF", "A3|DF"]}, separators=(",", ":"))
    for kind in kinds:
        time.sleep(delay)
        doc = fetch_page(kind, ["spkid"], 0, 50000, False, sb_cdata=cdata)
        rows = doc.get("data") or []
        if len(rows) != int(doc.get("count", 0)):
            raise RuntimeError(f"kind {kind}: {len(rows)} of {doc.get('count')} listed")
        ids |= {str(row[0]) for row in rows}
    return ids


def thrust(args) -> int:
    """The last step of a pull: its bodies whose orbit was fitted with a
    thrust, one sbdb.api request each. The query API has the terms but not
    the law they go with, and an orbit and its thrust must be one solution,
    so the whole row comes from that answer. Resumable: the answers are kept
    verbatim under json/, and thrust.tsv is rebuilt from them."""
    out_dir = Path(args.out_dir)
    raw = out_dir / "json"
    raw.mkdir(exist_ok=True)
    kinds = [k.strip() for k in args.kinds.split(",") if k.strip()]
    swept = set().union(*(shard_spkids(out_dir, kind) for kind in kinds))
    pages = json.loads((out_dir / "manifest.json").read_text())["pages"]
    began = min((p["fetched_at_utc"] for p in pages), default=utc_now())
    began = datetime.strptime(began, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)

    # An answer older than the sweep belongs to an earlier one.
    have = {p.stem for p in raw.glob("*.json") if p.stat().st_mtime >= began.timestamp()}
    ids = sorted((thrust_bodies(kinds, args.delay) | have) & swept, key=int)
    print(f"{len(ids)} bodies have thrust terms, {len(set(ids) - have)} to ask for")
    failed, rows = [], []
    for spkid in ids:
        path = raw / f"{spkid}.json"
        if spkid not in have:
            time.sleep(args.delay)
            try:
                doc = fetch_single(spkid)
            except SbdbRefusal as e:
                failed.append(f"{spkid}: {e}")
                continue
            part = path.with_suffix(".part")
            part.write_text(json.dumps(doc), encoding="utf-8")
            part.rename(path)
        try:
            rows.append(single_row(json.loads(path.read_text(encoding="utf-8"))))
        except UnknownModelParameter as e:
            failed.append(f"{spkid}: {e}")
    shard = out_dir / "thrust.tsv"
    shard.unlink(missing_ok=True)
    if rows:
        start_shard(shard, SINGLE_ROW_FIELDS)
        with shard.open("a", encoding="utf-8", newline="") as fh:
            for row in rows:
                fh.write("\t".join(row) + "\n")
    print(f"thrust terms: {len(rows)} bodies -> {shard}")
    for line in failed:
        print(f"  WITHOUT ITS THRUST {line}", file=sys.stderr)
    return 1 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out-dir", default="sbdb-raw")
    ap.add_argument("--kinds", default="a,c",
                    help="comma list of SBDB kinds: a=asteroid, c=comet")
    ap.add_argument("--page-size", type=int, default=50000)
    ap.add_argument("--max-pages", type=int, default=0,
                    help="stop after N pages per kind (0 = until exhausted)")
    ap.add_argument("--delay", type=float, default=2.0,
                    help="seconds to sleep between requests "
                         "(server etiquette; never set to 0 for bulk pulls)")
    ap.add_argument("--full-prec", action="store_true", default=True)
    ap.add_argument("--fields", default=",".join(DEFAULT_FIELDS))
    ap.add_argument("--sb-class", default="",
                    help="SBDB orbit-class filter, e.g. CEN,TJN (hot subsets)")
    ap.add_argument("--slim", action="store_true",
                    help="identity sweep only: kind,spkid,orbit_id")
    ap.add_argument("--delta-prev", default="",
                    help="previous slim dir; enables delta mode")
    ap.add_argument("--delta-out", default="",
                    help="overlay output dir for delta mode "
                         "(default: <out-dir>-overlay)")
    ap.add_argument("--max-delta", type=int, default=1000,
                    help="refetch at most this many changed bodies per delta "
                         "run; beyond it, insist on a full pull (default 1000)")
    ap.add_argument("--refresh-since", default="",
                    help="YYYY-MM-DD: sweep bodies re-solved since then, every "
                         "MPC-orbit body, every named body, and (with "
                         "--numbered-after) every newly numbered one")
    ap.add_argument("--numbered-after", type=int, default=0,
                    help="the base catalog's highest asteroid number (895910 for "
                         "sbdb-20261027): numbered bodies above it are refreshed")
    ap.add_argument("--base-dir", action="append", default=[],
                    help="with --refresh-since: a raw directory of the base (repeat "
                         "for a base plus its refreshes); checks base + sweep "
                         "against SBDB's totals and fails on a shortfall")
    ap.add_argument("--covariance", nargs="*", default=[],
                    help="designations to fetch full orbit covariance for "
                         "(one sbdb.api request each)")
    ap.add_argument("--covariance-file", default="",
                    help="file of designations, one per line (# comments)")
    args = ap.parse_args()

    if args.covariance or args.covariance_file:
        return covariance(args)

    if args.delta_prev:
        if not args.delta_out:
            args.delta_out = args.out_dir.rstrip("/") + "-overlay"
        return delta(args)

    if args.slim:
        sweep(args, SLIM_FIELDS, "manifest-slim.json", "slim-", provenance=False)
        return 0

    args.sb_cdata = ""
    if args.refresh_since:
        args.sb_cdata = refresh_constraint(args.refresh_since, args.numbered_after)

    fields = [f.strip() for f in args.fields.split(",") if f.strip()]
    sweep(args, fields, "manifest.json", "part-", provenance=True)
    status = 0
    if fields == DEFAULT_FIELDS:  # other columns are not a catalog's
        status = thrust(args)
    if args.refresh_since and args.base_dir:
        status = max(status, check_refresh_complete(args))
    return status


if __name__ == "__main__":
    sys.exit(main())
