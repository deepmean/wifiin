#!/usr/bin/env python3
"""Compare a register-access trace against the vendor golden init sequence.

usage:
    python seq_diff.py <trace.jsonl> [--json out.json] [--strict]
    python seq_diff.py --golden-summary

The golden sequence is tools/golden_init.py (GOLDEN / STAGE_ORDER), extracted
from rtl8188eu_hal_init() of the Realtek reference driver.

Trace format (JSON Lines, one register access per line, execution order):
    {"stage": "mac", "seq": 0, "op": "w8", "reg": 256, "val": 63}

op names are accepted in both conventions seen in the wild:
    r8 / w8   read / write of 1 byte   (8-bit naming, as in the spec example)
    r16 / w16 read / write of 2 bytes
    r32 / w32 read / write of 4 bytes
    r1 / w1   read / write of 1 byte   (byte-count naming, what
    r2 / w2   read / write of 2 bytes   tools/trace_bringup.py actually
    r4 / w4   read / write of 4 bytes   emits today)

Any other op (e.g. "wblk", a firmware payload block write) is treated as
unclassified: it is counted in the summary line only, is never reported as
an extra write and never fails the run.

Reported per vendor stage:
    MISSING   a golden op the trace never performs
    MISMATCH  same register, different width and/or different masked value
    ORDER     a golden op matched by a trace access that happens earlier
              than the access matched by the previous golden op
    TABLE     a table op: how many trace writes it explains (or that it is
              absent)

Extras: trace writes that no golden op explains (grouped by trace stage).

Exit status:
    0  no required op is missing or mismatched
    1  at least one required op is missing or mismatched
       (with --strict: also any out-of-order op or extra write)
    2  usage / input error

ASCII only.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from golden_init import GOLDEN, STAGE_ORDER  # noqa: E402

READ_OPS = {"r1": 1, "r2": 2, "r4": 4, "r8": 1, "r16": 2, "r32": 4}
WRITE_OPS = {"w1": 1, "w2": 2, "w4": 4, "w8": 1, "w16": 2, "w32": 4}


def load_trace(path):
    recs = []
    bad = []
    with Path(path).open("r", encoding="utf-8", errors="replace") as fh:
        for n, line in enumerate(fh):
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                bad.append(n + 1)
                continue
            if not isinstance(d, dict) or "op" not in d or "reg" not in d:
                bad.append(n + 1)
                continue
            recs.append({
                "seq": d.get("seq", len(recs)),
                "stage": str(d.get("stage", "?")),
                "op": str(d.get("op")),
                "reg": int(d.get("reg")),
                "val": d.get("val"),
                "len": d.get("len"),
                "i": len(recs),
            })
    recs.sort(key=lambda r: (r["seq"], r["i"]))
    for i, r in enumerate(recs):
        r["i"] = i
    return recs, bad


def classify(recs):
    known, unknown, unknown_recs = [], {}, []
    for r in recs:
        if r["op"] in WRITE_OPS:
            r["is_write"] = True
            r["width"] = WRITE_OPS[r["op"]]
            known.append(r)
        elif r["op"] in READ_OPS:
            r["is_write"] = False
            r["width"] = READ_OPS[r["op"]]
            known.append(r)
        else:
            r["is_write"] = None
            r["width"] = None
            unknown[r["op"]] = unknown.get(r["op"], 0) + 1
            unknown_recs.append(r)
    return known, unknown, unknown_recs


def value_ok(g, t):
    """True when the trace access satisfies the golden value check."""
    if g["val"] is None:
        return True
    tv = t["val"]
    if tv is None:
        return False
    mask = g["mask"]
    if mask is None:
        mask = (1 << (8 * g["width"])) - 1
    return (int(tv) & mask) == (int(g["val"]) & mask)


def pick(g, known, cursor, used):
    """Best unused trace access for golden op g, or None."""
    want_write = g["kind"] in ("write", "rmw")
    cands = [t for t in known
             if t["i"] not in used and t["reg"] == g["reg"]
             and t["is_write"] == want_write]
    if not cands:
        return None

    def key(t):
        perfect = (t["width"] == g["width"]) and value_ok(g, t)
        behind = 0 if t["i"] >= cursor else 1
        wdiff = 0 if t["width"] == g["width"] else 1
        return (0 if perfect else 1, behind, wdiff, t["i"])

    return min(cands, key=key)


def describe_golden(g):
    bits = ["%s" % g["kind"]]
    if g["reg"] is None:
        if g.get("ranges"):
            wins = ",".join("0x%04X..0x%04X" % (a, b) for a, b in g["ranges"])
        else:
            lo, hi = g.get("range") or [0, 0]
            wins = "0x%04X..0x%04X" % (lo, hi)
        bits.append("window=%s" % wins)
    else:
        bits.append("reg=0x%04X" % g["reg"])
    bits.append("w%s" % g["width"])
    if g["mask"] is not None:
        bits.append("mask=0x%X" % g["mask"])
    if g["val"] is not None:
        bits.append("val=0x%X" % g["val"])
    return " ".join(bits)


def table_ranges(g):
    """List of [lo, hi] windows covered by a table op."""
    if g.get("ranges"):
        return [[int(a), int(b)] for a, b in g["ranges"]]
    lo, hi = g.get("range") or [0, 0]
    return [[int(lo), int(hi)]]


def compare(known, unknown_recs):
    """Match the golden ops against the trace.

    Pass 1: required register ops, in vendor order (order is checked here,
            for state-changing ops only - a poll read that happens to be the
            read half of our own read-modify-write is not an order violation).
    Pass 2: optional register ops (presence / width / value only).
    Pass 3: table ops.  They do not consume trace entries: a table op is
            present when at least one trace write (classified or not, e.g.
            a firmware "wblk") falls in one of its windows and in its trace
            stage hint, and every leftover write in those windows counts as
            explained rather than extra.
    """
    used = {}          # trace index -> golden index
    cursor = -1
    cursor_op = None
    result = []        # one dict per golden op

    def match_op(gi, g, check_order):
        row = {"golden": gi, "op": g, "status": None, "trace": None,
               "reason": ""}
        t = pick(g, known, cursor, used)
        if t is None:
            row["status"] = "missing"
            row["reason"] = "no %s access to 0x%04X in trace" % (
                "write" if g["kind"] in ("write", "rmw") else "read", g["reg"])
            return row
        used[t["i"]] = gi
        row["trace"] = t
        ok_w = t["width"] == g["width"]
        ok_v = value_ok(g, t)
        if not ok_w or not ok_v:
            row["status"] = "mismatch"
            what = []
            if not ok_w:
                what.append("width want %d got %d" % (g["width"], t["width"]))
            if not ok_v:
                mask = g["mask"]
                if mask is None:
                    mask = (1 << (8 * g["width"])) - 1
                what.append("value want 0x%X got 0x%X (mask 0x%X)" % (
                    int(g["val"]) & mask, int(t["val"]) & mask, mask))
            row["reason"] = "; ".join(what)
        elif check_order and t["i"] < cursor:
            row["status"] = "order"
            row["reason"] = ("matched by seq %d, but an earlier vendor op "
                             "already matched seq %d (%s %s of stage %s)"
                             % (t["seq"], cursor_op["trace"]["seq"],
                                cursor_op["op"]["kind"],
                                "0x%04X" % cursor_op["op"]["reg"]
                                if cursor_op["op"]["reg"] is not None else "table",
                                cursor_op["op"]["stage"]))
        else:
            row["status"] = "ok"
        return row

    for gi, g in enumerate(GOLDEN):
        if g["kind"] in ("table", "delay") or not g["required"]:
            continue
        row = match_op(gi, g, check_order=g["kind"] in ("write", "rmw"))
        t = row["trace"]
        if t is not None and t["i"] > cursor:
            cursor = t["i"]
            cursor_op = row
        result.append(row)

    for gi, g in enumerate(GOLDEN):
        if g["kind"] in ("table", "delay") or g["required"]:
            continue
        result.append(match_op(gi, g, check_order=False))

    # table ops: presence check over the whole window, explanation for extras
    table_ops = [g for g in GOLDEN if g["kind"] == "table"]
    for gi, g in enumerate(GOLDEN):
        if g["kind"] != "table":
            continue
        row = {"golden": gi, "op": g, "status": None, "trace": None,
               "reason": "", "explained": 0}
        hint = g.get("stage_hint")
        wins = table_ranges(g)
        hits, explained = [], 0
        for t in known + unknown_recs:
            if t["is_write"] is False:
                continue
            if not any(lo <= t["reg"] <= hi for lo, hi in wins):
                continue
            if hint is not None and t["stage"] != hint:
                continue
            hits.append(t)
            if t["i"] not in used:
                used[t["i"]] = gi
                explained += 1
        row["explained"] = explained
        if hits:
            row["status"] = "ok"
            row["trace"] = hits[0]
            row["reason"] = ("%d trace write(s) in window, %d not claimed "
                             "by a concrete op" % (len(hits), explained))
        else:
            row["status"] = "missing"
            row["reason"] = "no write in %s%s" % (
                ", ".join("0x%04X..0x%04X" % (lo, hi) for lo, hi in wins),
                "" if hint is None else " of trace stage '%s'" % hint)
        result.append(row)

    result.sort(key=lambda r: r["golden"])

    extras = [t for t in known if t["is_write"] and t["i"] not in used]
    return result, extras


def build_report(path, recs, bad, unknown, result, extras):
    stages = []
    for st in STAGE_ORDER:
        rows = [r for r in result if r["op"]["stage"] == st]
        if not rows:
            continue
        stages.append({
            "stage": st,
            "ops": len(rows),
            "missing": [r for r in rows if r["status"] == "missing"],
            "mismatch": [r for r in rows if r["status"] == "mismatch"],
            "order": [r for r in rows if r["status"] == "order"],
            "ok": [r for r in rows if r["status"] == "ok"],
        })
    req_missing = [r for r in result
                   if r["status"] == "missing" and r["op"]["required"]]
    req_mismatch = [r for r in result
                    if r["status"] == "mismatch" and r["op"]["required"]]
    opt_missing = [r for r in result
                   if r["status"] == "missing" and not r["op"]["required"]]
    opt_mismatch = [r for r in result
                    if r["status"] == "mismatch" and not r["op"]["required"]]
    order = [r for r in result if r["status"] == "order"]
    return {
        "trace": str(path),
        "records": len(recs),
        "bad_lines": bad,
        "unclassified": unknown,
        "golden_ops": len(GOLDEN),
        "required_ops": sum(1 for g in GOLDEN if g["required"]),
        "optional_ops": sum(1 for g in GOLDEN if not g["required"]),
        "required_missing": len(req_missing),
        "required_mismatch": len(req_mismatch),
        "optional_missing": len(opt_missing),
        "optional_mismatch": len(opt_mismatch),
        "out_of_order": len(order),
        "extra_writes": len(extras),
        "stages": stages,
        "extras": extras,
    }


def print_report(rep, strict):
    print("trace: %s (%d records, %d bad line(s))"
          % (rep["trace"], rep["records"], len(rep["bad_lines"])))
    print("golden: %d ops (%d required, %d optional)"
          % (rep["golden_ops"], rep["required_ops"], rep["optional_ops"]))
    print("")
    for st in rep["stages"]:
        n = len(st["missing"]) + len(st["mismatch"]) + len(st["order"])
        print("== %-34s %d op(s), %d problem(s)" % (st["stage"], st["ops"], n))
        for r in st["missing"] + st["mismatch"] + st["order"]:
            g = r["op"]
            tag = {"missing": "MISSING ", "mismatch": "MISMATCH",
                   "order": "ORDER   "}[r["status"]]
            req = "req" if g["required"] else "opt"
            print("  [%s] %s %s" % (tag, req, describe_golden(g)))
            print("      why : %s" % r["reason"])
            if r["trace"] is not None:
                t = r["trace"]
                print("      got : seq=%d stage=%s op=%s reg=0x%04X val=%s"
                      % (t["seq"], t["stage"], t["op"], t["reg"], t["val"]))
            print("      src : %s" % g["src"])
            print("      note: %s" % g["note"])
    if rep["extras"]:
        print("")
        print("== extra writes (no vendor op explains them)")
        by_stage = {}
        for t in rep["extras"]:
            by_stage.setdefault(t["stage"], []).append(t)
        for st in by_stage:
            print("  trace stage %s: %d write(s)" % (st, len(by_stage[st])))
            for t in by_stage[st]:
                print("    seq=%-6d %-4s reg=0x%04X val=%s"
                      % (t["seq"], t["op"], t["reg"], t["val"]))
    print("")
    print("summary: required missing=%d mismatch=%d | optional missing=%d "
          "mismatch=%d | out-of-order=%d | extra writes=%d"
          % (rep["required_missing"], rep["required_mismatch"],
             rep["optional_missing"], rep["optional_mismatch"],
             rep["out_of_order"], rep["extra_writes"]))
    unk = rep["unclassified"]
    if unk:
        parts = ", ".join("%s=%d" % (k, v) for k, v in sorted(unk.items()))
        print("unclassified ops (ignored, not reported as extra): %s" % parts)
    else:
        print("unclassified ops (ignored, not reported as extra): none")
    fail = rep["required_missing"] + rep["required_mismatch"] > 0
    if strict:
        fail = fail or rep["out_of_order"] or rep["extra_writes"]
    print("result: %s" % ("FAIL" if fail else "PASS"))
    return 1 if fail else 0


def print_golden():
    print("vendor stage order (rtl8188eu_hal_init, usb_halinit.c:1334-1633):")
    for i, st in enumerate(STAGE_ORDER, 1):
        print("  %2d. %s" % (i, st))
    print("")
    print("golden ops: %d (required %d, optional %d)"
          % (len(GOLDEN), sum(1 for g in GOLDEN if g["required"]),
             sum(1 for g in GOLDEN if not g["required"])))
    print("")
    last = None
    for g in GOLDEN:
        if g["stage"] != last:
            last = g["stage"]
            print("== %s" % last)
        req = "req" if g["required"] else "opt"
        print("  %s %-40s %s" % (req, describe_golden(g), g["src"]))
    return 0


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("trace", nargs="?", help="JSON Lines register trace")
    ap.add_argument("--json", dest="json_out", help="write the full report as JSON")
    ap.add_argument("--golden-summary", action="store_true",
                    help="print the extracted vendor sequence and exit")
    ap.add_argument("--strict", action="store_true",
                    help="also fail on out-of-order ops and extra writes")
    a = ap.parse_args(argv)

    if a.golden_summary:
        return print_golden()
    if not a.trace:
        ap.error("a trace file is required (or use --golden-summary)")
    if not Path(a.trace).exists():
        print("error: trace file not found: %s" % a.trace)
        return 2

    recs, bad = load_trace(a.trace)
    known, unknown, unknown_recs = classify(recs)
    result, extras = compare(known, unknown_recs)
    rep = build_report(a.trace, recs, bad, unknown, result, extras)
    rc = print_report(rep, a.strict)

    if a.json_out:
        serial = dict(rep)
        serial["stages"] = []
        for st in rep["stages"]:
            e = dict(st)
            for k in ("missing", "mismatch", "order", "ok"):
                e[k] = [{
                    "kind": r["op"]["kind"], "reg": r["op"]["reg"],
                    "width": r["op"]["width"], "mask": r["op"]["mask"],
                    "val": r["op"]["val"], "required": r["op"]["required"],
                    "src": r["op"]["src"], "note": r["op"]["note"],
                    "status": r["status"], "reason": r["reason"],
                    "trace": None if r["trace"] is None else {
                        "seq": r["trace"]["seq"], "stage": r["trace"]["stage"],
                        "op": r["trace"]["op"], "reg": r["trace"]["reg"],
                        "val": r["trace"]["val"]},
                } for r in st[k]]
            serial["stages"].append(e)
        serial["extras"] = [{"seq": t["seq"], "stage": t["stage"], "op": t["op"],
                             "reg": t["reg"], "val": t["val"]} for t in rep["extras"]]
        Path(a.json_out).write_text(json.dumps(serial, indent=2, sort_keys=True) + "\n",
                                    encoding="ascii")
        print("json report: %s" % a.json_out)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
