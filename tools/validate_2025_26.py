#!/usr/bin/env python3
"""Check the parsers and derivation rules against the hand-filled 2025-26 table.

What it does
------------
1. Extracts text from every archived capture PDF (``pdftotext``, default and
   ``-layout`` modes, cached) and reads each PDF's creation time (``pdfinfo``).
2. Runs the parsers over all seasons and counts what could not be read.
3. For 2025-26, derives every table column with every candidate rule and
   compares the result with the technician's hand-entered value for the days
   the technician filled in (Dec 1 2025 to Jan 6 2026).
4. Tests simple FISHABLE rules against the technician's YES/NO.

Outputs (``--out``, default ``data/validation``):
    captures_2025_26.csv      one row per capture with the extracted fields
    column_rules.csv          rule, matches, mismatching dates for every column
    daily_comparison.csv      hand value and default-rule value, per day and column
    fishable_rules.csv        confusion counts for each FISHABLE rule tested
    parse_robustness.csv      parse problems per source and season

Usage:
    python3 tools/validate_2025_26.py --archive /path/to/Fishable_days \
        --truth /path/to/Fishable_Days_La_Push.2025.2026.xlsx

Needs ``pdftotext``/``pdfinfo`` (poppler-utils) and ``openpyxl``.
"""

import argparse
import collections
import csv
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fishable_days import captures, derive, table  # noqa: E402

TABLE_COLS = ["D", "E", "F", "G", "I", "J", "K", "L", "N", "O", "P", "Q", "R", "S", "T"]


# --------------------------------------------------------- shared with the package

def load_captures(archive, cache):
    """Index and parse every PDF under ``archive`` (text is cached under ``cache``)."""
    return captures.load_captures([archive], cache_dir=cache, digest=False)


season_of = table.season_of
days_from = table.build_days
same = table.values_agree
show = table.show_value


# --------------------------------------------------------------- ground truth

def load_truth(xlsx, first_row=15, season_start=2025):
    from openpyxl import load_workbook
    ws = load_workbook(xlsx, data_only=True, read_only=True)["LaPush"]
    months = {"Nov.": 11, "Dec.": 12, "Jan.": 1, "Feb.": 2, "Mar.": 3, "Apr.": 4}
    truth = {}
    for row in ws.iter_rows(min_row=first_row, max_row=107, max_col=22, values_only=True):
        mon, dom, fish = row[0], row[1], row[2]
        if mon not in months or not isinstance(dom, (int, float)) or fish in (None, ""):
            continue
        mo = months[mon]
        d = date(season_start if mo >= 7 else season_start + 1, mo, int(dom)).isoformat()
        truth[d] = {chr(65 + i): row[i] for i in range(22)}
    return truth


# ---------------------------------------------------------------------- main

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--archive", required=True, help="folder holding the capture PDFs (season subfolders)")
    ap.add_argument("--truth", required=True, help="hand-filled Fishable_Days_La_Push 2025-26 workbook")
    ap.add_argument("--cache", default=os.path.join(".cache", "pdftext"), help="where extracted text is kept")
    ap.add_argument("--out", default=os.path.join("data", "validation"))
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)
    os.makedirs(args.out, exist_ok=True)
    say = (lambda *a: None) if args.quiet else print

    caps = load_captures(args.archive, args.cache)
    truth = load_truth(args.truth)
    days = days_from(caps)
    tdates = sorted(truth)
    say("captures: %d  | ground-truth days: %d (%s to %s)" % (len(caps), len(tdates), tdates[0], tdates[-1]))

    # ---- 1. robustness over every season -----------------------------------
    rob = collections.defaultdict(lambda: collections.Counter())
    for c in caps:
        if c["parsed"] is None:
            continue
        key = (season_of(c["date"]) if c["date"] else "?", c["source"])
        rob[key]["captures"] += 1
        probs = c["parsed"].get("problems") or []
        rob[key]["with_problem"] += bool(probs)
        for p in probs:
            rob[key]["problem: " + p] += 1
        if c["name_ambiguous"]:
            rob[key]["ambiguous_name"] += 1
    with open(os.path.join(args.out, "parse_robustness.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["season", "source", "captures", "captures_with_problem", "problems"])
        say("\nPARSE ROBUSTNESS (captures with at least one unread field)")
        for (season, source), cnt in sorted(rob.items()):
            probs = "; ".join("%s x%d" % (k[9:], v) for k, v in sorted(cnt.items()) if k.startswith("problem: "))
            w.writerow([season, source, cnt["captures"], cnt["with_problem"], probs])
            say("  %s %-8s %4d captures, %3d with a problem  %s" % (season, source, cnt["captures"], cnt["with_problem"], probs))
    unknown = [c["name"] for c in caps if c["source"] is None]
    undated = [c["name"] for c in caps if not c["name_date"]]
    say("  files with an unrecognised source name: %d | names whose date needed the PDF creation time: %d" % (len(unknown), len(undated)))

    # ---- 2. per-capture extraction for 2025-26 ------------------------------
    fields = ["date", "time", "source", "name", "created_local", "problems"] + captures.SUMMARY_FIELDS
    with open(os.path.join(args.out, "captures_2025_26.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for c in sorted(caps, key=lambda c: (c["date"] or "", c["time"] or "", c["name"])):
            p = c["parsed"]
            if p is None or not c["date"] or season_of(c["date"]) != "2025-26":
                continue
            r = {"date": c["date"], "time": c["time"], "source": c["source"], "name": c["name"],
                 "created_local": c["created_local"], "problems": "; ".join(p.get("problems") or [])}
            r.update(captures.summary_fields(c["source"], p))
            w.writerow(r)

    # ---- 3. column rules against the hand-entered values --------------------
    say("\nCOLUMN RULES vs hand values (%d days). '*' marks the default rule." % len(tdates))
    rule_rows, best = [], {}
    for col in TABLE_COLS:
        results = []
        for name, fn in derive.RULES[col].items():
            miss = []
            for d in tdates:
                got = fn(days.get(d, {}))
                hand = truth[d].get(col)
                if not same(hand, got):
                    miss.append((d, hand, got))
            results.append((len(tdates) - len(miss), name, miss))
        results.sort(key=lambda r: (-r[0], r[1] != derive.DEFAULT_RULES.get(col)))
        best[col] = results[0]
        for ok, name, miss in results:
            star = "*" if derive.DEFAULT_RULES.get(col) == name else " "
            detail = "; ".join("%s hand=%s got=%s" % (d[5:], show(h), show(g)) for d, h, g in miss)
            rule_rows.append([col, name, star.strip(), ok, len(tdates), detail])
            say("  %s %s%-26s %2d/%d%s" % (col, star, name, ok, len(tdates), ("  miss: " + detail[:230]) if (star == "*" or ok == results[0][0]) and miss else ""))
    # F and G together: is the hand pair {seas max, a wave-detail height} in either order?
    pair_ok, sum_ok, pair_miss = 0, 0, []
    for d in tdates:
        day = days.get(d, {})
        seas, dmax = derive.fc_seas_first(day), derive.fc_detail_max(day)
        det = [c["ft"] for c in (derive._detail(day) or [])]
        hf, hg = truth[d].get("F"), truth[d].get("G")
        ok = any({hf, hg} == {seas, x} or (hf == hg == seas == x) for x in det) if seas is not None else False
        pair_ok += ok
        sum_ok += (seas is not None and dmax is not None and isinstance(hf, (int, float)) and isinstance(hg, (int, float)) and hf + hg == seas + dmax)
        if not ok:
            pair_miss.append("%s hand F/G=%s/%s seas=%s detail=%s" % (d[5:], show(hf), show(hg), show(seas), det))
    say("  F and G as an unordered pair {first Seas range upper bound, a wave-detail height}: %d/%d; hand F+G = that bound + largest detail: %d/%d" % (pair_ok, len(tdates), sum_ok, len(tdates)))
    for m in pair_miss:
        say("      pair miss: " + m)
    rule_rows.append(["F+G", "unordered_pair_first_seas_bound_and_a_detail_height", "", pair_ok, len(tdates), "; ".join(pair_miss)])
    rule_rows.append(["F+G", "sum_equals_first_seas_bound_plus_detail_max", "", sum_ok, len(tdates), ""])
    with open(os.path.join(args.out, "column_rules.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["column", "rule", "default", "matches", "days", "mismatches"])
        w.writerows(rule_rows)

    with open(os.path.join(args.out, "daily_comparison.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["date", "hand_FISHABLE"] + [x for col in TABLE_COLS for x in ("hand_" + col, "auto_" + col)] + ["auto_N_comment", "columns_differing"])
        for d in tdates:
            got = derive.derive_day(days.get(d, {}))
            diff = [col for col in TABLE_COLS if not same(truth[d].get(col), got.get(col))]
            w.writerow([d, truth[d].get("C")] + [show(v) for col in TABLE_COLS for v in (truth[d].get(col), got.get(col))]
                       + [got.get("N_comment") or "", " ".join(diff)])

    # ---- 4. FISHABLE rules ---------------------------------------------------
    say("\nFISHABLE rules vs hand YES/NO (weather clause only; landings are blank in the sheet)")

    def numeric(v):
        if isinstance(v, str):
            return 0 if v.strip().upper() in ("LIGHT/VARIABLE", "CALM") else None
        return v

    def hand_inputs(d):
        t = truth[d]
        return {"fc_wind": numeric(t["D"]), "fc_sum": (t["F"] or 0) + (t["G"] or 0) if t["F"] is not None else None,
                "fc_F": t["F"], "fc_G": t["G"], "fc_maxFG": max(t["F"], t["G"]) if t["F"] is not None and t["G"] is not None else None,
                "bar_wind": numeric(t["I"]), "bar_seas": t["K"], "bar_restricted": str(t["N"]).upper() == "RESTRICTED",
                "buoy_wind": t["O"], "buoy_seas": t["Q"], "di_wind": t["R"], "flood": t["T"]}

    def auto_inputs(d):
        day = days.get(d, {})
        b = derive._st(day, "buoy") or {}
        fc = derive._first(day.get("forecast") or []) or {}
        return {"fc_wind": derive.fc_wind_first_period_first_entry(day), "fc_wind_max": derive.fc_wind_first_period_max(day),
                "fc_gust": derive.fc_wind_first_period_with_gusts(day),
                "fc_seas_first": derive.fc_seas_first(day), "fc_seas": derive.fc_seas_max(day),
                "fc_seas2": derive.fc_seas_two_periods_max(day), "fc_wind2": derive.fc_wind_two_periods_max(day),
                "bar_wind": numeric(derive.bar_wind_first(day)), "bar_wind_max": numeric(derive.bar_wind_max(day)),
                "bar_seas": derive.bar_channel_first(day), "bar_series": derive.bar_series_first(day),
                "bar_series_max": derive.bar_series_occasional_max(day),
                "bar_restricted": derive.bar_status_any(day) == "RESTRICTED",
                "buoy_wind": b.get("wspd_kt"), "buoy_gust": b.get("gst_kt"),
                "buoy_wvht": derive.buoy_wvht_current(day), "buoy_swh": b.get("swh_ft"),
                "buoy_wvht_max": derive.buoy_wvht_max_shown(day),
                "di_wind": derive.di_wspd_current(day), "di_gust": derive.di_gst_current(day),
                "di_wind_max": derive.di_wspd_max_shown(day),
                "flood": derive.river_observed_or_warning(day) or "NO",
                "headline_gale": any("Gale" in h or "Storm" in h for h in (fc.get("headlines") or []))}

    def ok3(seas, wind, flood):
        return derive.fishable_by_criteria(seas, wind, flood)

    def mxn(*v):
        v = [x for x in v if isinstance(x, (int, float))]
        return max(v) if v else None

    frules = collections.OrderedDict()
    H, A = hand_inputs, auto_inputs
    frules["hand: forecast wind & F+G (sheet's H)"] = lambda d: ok3(H(d)["fc_sum"], H(d)["fc_wind"], H(d)["flood"])
    frules["hand: forecast wind & max(F,G)"] = lambda d: ok3(H(d)["fc_maxFG"], H(d)["fc_wind"], H(d)["flood"])
    frules["hand: bar wind & bar seas (K)"] = lambda d: ok3(H(d)["bar_seas"], H(d)["bar_wind"], H(d)["flood"])
    frules["hand: buoy wind & buoy seas (Q)"] = lambda d: ok3(H(d)["buoy_seas"], H(d)["buoy_wind"], H(d)["flood"])
    frules["hand: DI wind & bar seas"] = lambda d: ok3(H(d)["bar_seas"], H(d)["di_wind"], H(d)["flood"])
    frules["hand: DI wind & buoy seas"] = lambda d: ok3(H(d)["buoy_seas"], H(d)["di_wind"], H(d)["flood"])
    frules["hand: max obs wind (bar,buoy,DI) & max obs seas (bar,buoy)"] = lambda d: ok3(
        mxn(H(d)["bar_seas"], H(d)["buoy_seas"]), mxn(H(d)["bar_wind"], H(d)["buoy_wind"], H(d)["di_wind"]), H(d)["flood"])
    frules["hand: max wind of all four & max(F,G,K,Q)"] = lambda d: ok3(
        mxn(H(d)["fc_maxFG"], H(d)["bar_seas"], H(d)["buoy_seas"]),
        mxn(H(d)["fc_wind"], H(d)["bar_wind"], H(d)["buoy_wind"], H(d)["di_wind"]), H(d)["flood"])
    frules["hand: bar not RESTRICTED"] = lambda d: (not H(d)["bar_restricted"]) and str(H(d)["flood"]).upper() != "YES"
    frules["auto: forecast first wind range & first Seas range"] = lambda d: ok3(A(d)["fc_seas_first"], A(d)["fc_wind"], A(d)["flood"])
    frules["auto: forecast period-max wind & Seas max (first period)"] = lambda d: ok3(A(d)["fc_seas"], A(d)["fc_wind_max"], A(d)["flood"])
    frules["auto: forecast wind incl. gusts & Seas max"] = lambda d: ok3(A(d)["fc_seas"], A(d)["fc_gust"], A(d)["flood"])
    frules["auto: forecast Today+Tonight wind & Seas max"] = lambda d: ok3(A(d)["fc_seas2"], A(d)["fc_wind2"], A(d)["flood"])
    frules["auto: buoy wind & buoy WVHT (significant wave height)"] = lambda d: ok3(A(d)["buoy_wvht"], A(d)["buoy_wind"], A(d)["flood"])
    frules["auto: buoy gust & buoy WVHT"] = lambda d: ok3(A(d)["buoy_wvht"], A(d)["buoy_gust"], A(d)["flood"])
    frules["auto: buoy wind & buoy SwH (swell only)"] = lambda d: ok3(A(d)["buoy_swh"], A(d)["buoy_wind"], A(d)["flood"])
    frules["auto: DI wind & buoy WVHT"] = lambda d: ok3(A(d)["buoy_wvht"], A(d)["di_wind"], A(d)["flood"])
    frules["auto: DI gust & buoy WVHT"] = lambda d: ok3(A(d)["buoy_wvht"], A(d)["di_gust"], A(d)["flood"])
    frules["auto: DI max shown & buoy WVHT max shown"] = lambda d: ok3(A(d)["buoy_wvht_max"], A(d)["di_wind_max"], A(d)["flood"])
    frules["auto: bar wind & bar series height (first report)"] = lambda d: ok3(A(d)["bar_series"], A(d)["bar_wind"], A(d)["flood"])
    frules["auto: bar wind & bar height incl. series/occasional (all reports)"] = lambda d: ok3(A(d)["bar_series_max"], A(d)["bar_wind_max"], A(d)["flood"])
    frules["auto: forecast Seas max & max wind(forecast, DI, buoy)"] = lambda d: ok3(
        A(d)["fc_seas"], mxn(A(d)["fc_wind_max"], A(d)["di_wind"], A(d)["buoy_wind"]), A(d)["flood"])
    frules["auto: max(forecast Seas, buoy WVHT) & max wind(forecast, DI, buoy)"] = lambda d: ok3(
        mxn(A(d)["fc_seas"], A(d)["buoy_wvht"]), mxn(A(d)["fc_wind_max"], A(d)["di_wind"], A(d)["buoy_wind"]), A(d)["flood"])
    frules["auto: max(first Seas range, bar series, buoy SwH) & max wind(forecast first, bar, buoy, DI)"] = lambda d: ok3(
        mxn(A(d)["fc_seas_first"], A(d)["bar_series"], A(d)["buoy_swh"]),
        mxn(A(d)["fc_wind"], A(d)["bar_wind"], A(d)["buoy_wind"], A(d)["di_wind"]), A(d)["flood"])
    frules["auto: bar not RESTRICTED (any report)"] = lambda d: not A(d)["bar_restricted"] and A(d)["flood"] != "YES"

    frows = []
    for name, fn in frules.items():
        tp = tn = fp = fn_ = na = 0
        wrong = []
        for d in tdates:
            hand = str(truth[d]["C"]).strip().upper() == "YES"
            got = fn(d)
            if got is None:
                na += 1
                continue
            if got and hand:
                tp += 1
            elif not got and not hand:
                tn += 1
            elif got and not hand:
                fp += 1
                wrong.append(d[5:] + " rule=YES hand=NO")
            else:
                fn_ += 1
                wrong.append(d[5:] + " rule=NO hand=YES")
        frows.append([name, tp + tn, len(tdates), tp, tn, fp, fn_, na, "; ".join(wrong)])
    frows.sort(key=lambda r: -r[1])
    with open(os.path.join(args.out, "fishable_rules.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["rule", "agree", "days", "both_yes", "both_no", "rule_yes_hand_no", "rule_no_hand_yes", "not_computable", "disagreements"])
        w.writerows(frows)
    for r in frows:
        say("  %2d/%d  yes/yes %2d  no/no %2d  rule-yes/hand-no %2d  rule-no/hand-yes %2d  n/a %d  %s" % (r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[0]))
    say("  disagreements of the best rule: " + frows[0][8])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
