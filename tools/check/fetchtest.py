#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""sbdb_fetch.py's covariance overlay and refresh against scripted SBDB answers.

Astrolog found (2026-10-25) that one body's covariance JPL publishes with
no element values at its epoch -- every "A/" object's -- raised out of the
loop and cost the whole run, and so did one designation SBDB refused. This
drives `covariance()` with `fetch_single` replaced by a script, so no
request leaves the machine, over four designations: a body with a usable
covariance, an "A/"-style one, one SBDB refuses, and one with none.

Assertions (each fires on the defect it names):
  * run-stopped          a later designation was not reached;
  * unusable-written     the "A/" body's unusable covariance was written as
                         cells, or its row is missing;
  * reason-missing       the manifest does not say why it was not used;
  * refusal-silent       the refused designation did not make the exit
                         status 1;
  * good-cells-wrong     the usable covariance's cells were not written;
  * refresh-misses-body  the refresh constraint, evaluated term by term over
                         a scripted table, left out a body it must bring. The
                         date term alone found 22 of 1,025 new bodies: an
                         MPC orbit has no soln_date;
  * refresh-takes-all    the constraint brought a body it had no reason to;
  * shortfall-silent     bodies in neither the base nor the sweep did not make
                         the exit status 1;
  * exact-refused        a base + sweep that agree with SBDB's count, or one
                         with bodies gone from SBDB, failed the run;
  * thrust-law-wrong     a thrust law's constants were not the ones
                         given, or the comets' default where none are, or a
                         body without terms was written with some;
  * thrust-unknown-silent  a solution with a parameter the force model does
                         not have was written as if it were complete;
  * comet-name-wrong     a name read out of a full name is not the query
                         API's: sbdb.api gives comets no shortname, and until
                         2026-12-27 their overlays had no names.

  * pull-without-thrust  an ordinary pull did not bring the thrust of exactly
                         its own bodies that have one;
  * pull-asks-again      run again over a finished directory, it swept again,
                         asked for an answer it had, or dated the sweep anew;
                         or it kept an answer older than its sweep.

Hermetic and instant. In tools/gate.sh.
"""

import argparse
import contextlib
import io
import json
import os
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "fetch"))
import assertlib  # noqa: E402
import sbdb_fetch  # noqa: E402

ASSERTIONS = ("run-stopped", "unusable-written", "reason-missing", "refusal-silent",
              "good-cells-wrong", "refresh-misses-body", "refresh-takes-all",
              "shortfall-silent", "exact-refused", "thrust-law-wrong",
              "thrust-unknown-silent", "comet-name-wrong", "pull-without-thrust",
              "pull-asks-again")

DATA = [[float(10 * i + j + 1) for j in range(6)] for i in range(6)]


def doc(spkid, cov):
    return {"object": {"spkid": str(spkid), "fullname": str(spkid)},
            "orbit": {"orbit_id": "1", "covariance": cov}}


GOOD_COV = {"epoch": "2460000.5", "labels": list(sbdb_fetch.COV_LABELS), "data": DATA,
            "elements": [{"name": n, "value": str(v)} for n, v in
                         (("e", 0.1), ("q", 2.5), ("tp", 2460100.0), ("om", 80.0),
                          ("w", 73.0), ("i", 10.0))]}
# What JPL sends for A/2018 V3: labels, a full matrix, an epoch, no elements.
A_COV = {"epoch": "2458644.5", "labels": list(sbdb_fetch.COV_LABELS), "data": DATA,
         "elements": []}

SCRIPT = {
    "good": doc(20000001, GOOD_COV),
    "A/2018 V3": doc(1003001, A_COV),
    "missing": None,  # SBDB refuses it
    "plain": doc(20000002, None),
}


def fake_fetch(des, covariance=False):
    answer = SCRIPT[des]
    if answer is None:
        raise sbdb_fetch.SbdbRefusal(f"SBDB found no unique object for {des!r}")
    return answer


def fake_row(d):
    return ["a", d["object"]["spkid"]] + [""] * (len(sbdb_fetch.DEFAULT_FIELDS) - 1)


# (spkid, soln_date, name, must the refresh since 2026-10-27 bring it?)
REFRESH_TABLE = [
    (54668182, "2026-10-29 11:09:54", None, True),   # re-solved by JPL
    (54663758, None, None, True),                    # an MPC orbit: new, no date
    (50000001, "2020-01-01 00:00:00", None, False),  # untouched
    (20000001, "2020-01-01 00:00:00", "Ceres", True),  # named
    (20895911, "2020-01-01 00:00:00", None, True),   # numbered after the base
]


def term_holds(term, body):
    """One sb-cdata term, as the documented operators read it."""
    spkid, soln_date, name, _ = body
    field, op, *values = term.split("|")
    value = {"soln_date": soln_date, "name": name, "spkid": spkid}[field]
    if op == "DF":
        return value is not None
    if op == "ND":
        return value is None
    if op == "GT":
        return value is not None and value > values[0]
    if op == "RG":
        return int(values[0]) <= value <= int(values[1])
    raise ValueError(term)


def refresh_selection():
    terms = json.loads(sbdb_fetch.refresh_constraint("2026-10-27", 895910))["OR"]
    return {b[0] for b in REFRESH_TABLE if any(term_holds(t, b) for t in terms)}


def completeness_status(base, sweep, live):
    """check_refresh_complete's exit status over scripted shards and count."""
    sbdb_fetch.fetch_page = lambda *a, **k: {"count": live}
    with tempfile.TemporaryDirectory() as root:
        for name, ids in (("base", base), ("sweep", sweep)):
            os.mkdir(os.path.join(root, name))
            with open(os.path.join(root, name, "part-a-000000000.tsv"), "w") as f:
                f.write("# fields: kind\tspkid\n")
                f.writelines(f"a\t{i}\tx\n" for i in ids)
        args = types.SimpleNamespace(kinds="a", delay=0, out_dir=os.path.join(root, "sweep"),
                                     base_dir=[os.path.join(root, "base")])
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            return sbdb_fetch.check_refresh_complete(args)


# (designation, full name, the query API's `name`), as SBDB gives them.
NAMES = [("50P", "50P/Arend", "Arend"), ("16P", "16P/Brooks 2", "Brooks"),
         ("11P", "11P/Tempel-Swift-LINEAR", "Tempel-Swift-LINEAR"),
         ("73P-C", "73P/Schwassmann-Wachmann 3-C", "Schwassmann-Wachmann"),
         ("1996 B2", "C/1996 B2 (Hyakutake)", "Hyakutake"),
         ("2017 U1", "'Oumuamua (A/2017 U1)", "'Oumuamua"),
         ("363305", "363305 (2002 NV16)", ""), ("2005 VL1", "(2005 VL1)", "")]


def thrust_answers():
    """thrust_cells over a comet (constants left out: the default law, and
    S0, which is no force), an asteroid's inverse square, a body without
    terms, and one with a parameter nobody here knows."""
    def cells(**pars):
        return sbdb_fetch.thrust_cells(
            {"orbit": {"model_pars": [{"name": k, "value": v} for k, v in pars.items()]}})
    try:
        unknown = cells(A2="1E-14", AMRAT="0.01")
    except sbdb_fetch.UnknownModelParameter:
        unknown = "refused"
    return (cells(A1="1E-9", DT="-37.5", S0="577.8"),
            cells(A2="-3E-15", ALN="1.", NK="0.", NM="2.", R0="1."), cells(), unknown)


def pulls():
    """Three runs of main() over one directory: a fresh pull of bodies 1-3,
    the same again, and again with body 2's answer older than the sweep. SBDB
    lists 2, 3 and 9 with a thrust, and 9 is not in the pull. Returns each
    run's status, sweeps, bodies asked for, shard rows and sweep dates."""
    fields = sbdb_fetch.DEFAULT_FIELDS
    asked = []

    def page(kind, columns, *rest, sb_cdata="", **_):
        if "A1|DF" in sb_cdata:
            return {"count": 3, "data": [["2"], ["3"], ["9"]]}
        asked.append("sweep")
        return {"count": 3, "data": [[str(i)] + ["0"] * (len(fields) - 1) for i in (1, 2, 3)]}

    def single(spkid, covariance=False):
        asked.append(spkid)
        return {"object": {"spkid": spkid, "fullname": spkid},
                "orbit": {"model_pars": [{"name": "A2", "value": f"-{spkid}E-14"}]}}

    sbdb_fetch.fetch_page, sbdb_fetch.fetch_single = page, single
    runs = []
    argv = sys.argv
    with tempfile.TemporaryDirectory() as out:
        sys.argv = ["sbdb_fetch.py", "--out-dir", out, "--kinds", "a", "--delay", "0"]
        for run in range(3):
            if run == 2:
                os.utime(os.path.join(out, "json", "2.json"), (0, 0))
            asked.clear()
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                status = sbdb_fetch.main()
            with open(os.path.join(out, "thrust.tsv")) as f:
                head, *rows = [ln.rstrip("\n").split("\t") for ln in f]
            a2 = head.index("A2")
            with open(os.path.join(out, "provenance.txt")) as f:
                dates = [ln for ln in f if ln.startswith("finished_utc")]
            runs.append((status, list(asked), [(r[1], r[a2]) for r in rows], dates))
            if run == 0:  # a sweep of an hour ago, so a new date would show
                path = os.path.join(out, "manifest.json")
                with open(path) as f:
                    manifest = json.load(f)
                manifest["pages"][0]["fetched_at_utc"] = "2026-01-01T00:00:00Z"
                with open(path, "w") as f:
                    json.dump(manifest, f)
    sys.argv = argv
    return runs


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--list-assertions", action="store_true")
    if ap.parse_args().list_assertions:
        return assertlib.Assertions(ASSERTIONS).list_and_exit()
    asserts = assertlib.Assertions(ASSERTIONS)
    fails = []
    sbdb_fetch.fetch_single = fake_fetch
    sbdb_fetch.sbdb_single_to_row = fake_row
    with tempfile.TemporaryDirectory() as out:
        args = types.SimpleNamespace(covariance=list(SCRIPT), covariance_file=None,
                                     out_dir=out, delay=0)
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            try:
                status = sbdb_fetch.covariance(args)
            except Exception as e:  # the defect itself: the loop raised
                status = f"raised {type(e).__name__}: {e}"
        with open(os.path.join(out, "covariance.tsv")) as f:
            rows = [ln.rstrip("\n").split("\t") for ln in f if not ln.startswith("#")]
        manifest = {}
        if os.path.exists(os.path.join(out, "manifest-covariance.json")):
            with open(os.path.join(out, "manifest-covariance.json")) as f:
                manifest = json.load(f)["fetched"]
    by_spkid = {r[1]: r for r in rows}
    ncov = len(sbdb_fetch.COV_FIELDS)

    asserts.judge("run-stopped", "20000002" not in by_spkid,
                  f"run-stopped: status {status!r}, rows for {sorted(by_spkid)}", into=fails)
    a_row = by_spkid.get("1003001")
    asserts.judge("unusable-written", a_row is None or any(a_row[-ncov:]),
                  f"unusable-written: row {a_row}", into=fails)
    asserts.judge("reason-missing", "covariance_unusable" not in manifest.get("A/2018 V3", {}),
                  f"reason-missing: manifest entry {manifest.get('A/2018 V3')}", into=fails)
    asserts.judge("refusal-silent", status != 1, f"refusal-silent: status {status!r}",
                  into=fails)
    good = by_spkid.get("20000001")
    asserts.judge("good-cells-wrong",
                  good is None or good[-ncov:][0] != "2460000.5" or "" in good[-ncov:],
                  f"good-cells-wrong: row {good}", into=fails)

    picked = refresh_selection()
    wanted = {b[0] for b in REFRESH_TABLE if b[3]}
    asserts.judge("refresh-misses-body", wanted - picked,
                  f"refresh-misses-body: {sorted(wanted - picked)}", into=fails)
    asserts.judge("refresh-takes-all", picked - wanted,
                  f"refresh-takes-all: {sorted(picked - wanted)}", into=fails)
    short = completeness_status([1, 2, 3], [3, 4], 5)
    asserts.judge("shortfall-silent", short != 1, f"shortfall-silent: status {short}",
                  into=fails)
    ice, square, none, unknown = thrust_answers()
    asserts.judge("thrust-law-wrong",
                  ice != ["1E-9", "0", "0", "-37.5", "0.1112620426", "4.6142", "2.15",
                          "5.093", "2.808"]
                  or square != ["0", "-3E-15", "0", "0", "1.", "0.", "2.", "5.093", "1."]
                  or any(none), f"thrust-law-wrong: {ice} {square} {none}", into=fails)
    asserts.judge("thrust-unknown-silent", unknown != "refused",
                  f"thrust-unknown-silent: {unknown}", into=fails)
    names = [(des, got) for des, full, want in NAMES
             if (got := sbdb_fetch.name_in_full(des, full)) != want]
    asserts.judge("comet-name-wrong", names, f"comet-name-wrong: {names}", into=fails)
    exact = completeness_status([1, 2, 3], [3, 4], 4)
    gone = completeness_status([1, 2, 3], [3, 4], 3)
    asserts.judge("exact-refused", (exact, gone) != (0, 0),
                  f"exact-refused: statuses {exact}, {gone}", into=fails)
    fresh, again, stale = pulls()
    want = [("2", "-2E-14"), ("3", "-3E-14")]
    asserts.judge("pull-without-thrust", fresh[:3] != (0, ["sweep", "2", "3"], want),
                  f"pull-without-thrust: {fresh}", into=fails)
    dated = ["finished_utc=2026-01-01T00:00:00Z\n"]
    asserts.judge("pull-asks-again", again != (0, [], want, dated)
                  or stale != (0, ["2"], want, dated),
                  f"pull-asks-again: {again} {stale}", into=fails)
    for msg in fails:
        print(msg)
    asserts.report()
    return 1 if asserts.any_fired() else 0


if __name__ == "__main__":
    sys.exit(main())
