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
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fishable_days import derive, parsers  # noqa: E402

PACIFIC = ZoneInfo("America/Los_Angeles")
SOURCE_OF_STEM = {
    "NOAA_Forecast": "forecast", "Quillayute_River_Bar_Report": "bar", "Cape_Elizabeth_Buoy": "buoy",
    "DI_Station": "di", "Bogachiel_River": "river",
    "Coastal_Bar_Reports": "allbars", "NOAA_coastal_waters_forecast": "cwf", "NOAA_coastal_waters_forcast": "cwf",
}
PARSER = {"forecast": parsers.parse_marine_forecast, "bar": parsers.parse_bar_report,
          "allbars": parsers.parse_all_bars, "buoy": parsers.parse_ndbc_station,
          "di": parsers.parse_ndbc_station, "river": parsers.parse_river_gauge}
# Default-mode text keeps label/value pairs and the bar header in reading order, so it is read
# first for every source; the -layout reading then fills gaps and supplies the NDBC table rows.
PRIMARY_MODE = {"forecast": "plain", "bar": "plain", "allbars": "plain", "river": "plain",
                "buoy": "plain", "di": "plain"}
TABLE_COLS = ["D", "E", "F", "G", "I", "J", "K", "L", "N", "O", "P", "Q", "R", "S", "T"]


# ----------------------------------------------------------------- text cache

def _text(pdf, rel, cache, mode):
    out = os.path.join(cache, mode, os.path.splitext(rel)[0] + ".txt")
    if not os.path.exists(out):
        os.makedirs(os.path.dirname(out), exist_ok=True)
        cmd = ["pdftotext"] + (["-layout"] if mode == "layout" else []) + [pdf, out]
        subprocess.run(cmd, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        with open(out, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def _created(pdf, rel, meta):
    if rel not in meta:
        try:
            res = subprocess.run(["pdfinfo", pdf], capture_output=True, text=True, check=False).stdout
        except OSError:
            res = ""
        m = re.search(r"CreationDate:\s+\w{3} (\w{3})\s+(\d{1,2}) (\d\d:\d\d:\d\d) (\d{4})(?: (\w+))?", res)
        iso = None
        if m:
            try:
                dt = datetime.strptime("%s %s %s %s" % (m.group(1), m.group(2), m.group(4), m.group(3)), "%b %d %Y %H:%M:%S")
                iso = dt.replace(tzinfo=timezone.utc).isoformat()
            except ValueError:
                pass
        meta[rel] = iso
    return datetime.fromisoformat(meta[rel]) if meta[rel] else None


def load_captures(archive, cache):
    """Index and parse every PDF under ``archive``. Returns a list of dicts."""
    meta_path = os.path.join(cache, "pdf_created.json")
    meta = json.load(open(meta_path)) if os.path.exists(meta_path) else {}
    caps = []
    for root, _dirs, files in os.walk(archive):
        for fn in sorted(files):
            if not fn.lower().endswith(".pdf"):
                continue
            pdf = os.path.join(root, fn)
            rel = os.path.relpath(pdf, archive)
            created = _created(pdf, rel, meta)
            local = created.astimezone(PACIFIC) if created else None
            info = parsers.parse_capture_filename(fn, hint_date=local.date() if local else None)
            stem = info["stem"] or ""
            source = SOURCE_OF_STEM.get(stem)
            cap = {"rel": rel, "folder": os.path.dirname(rel), "name": fn, "stem": stem, "source": source,
                   "name_style": info["style"], "name_ambiguous": info["ambiguous"],
                   "name_date": info["date"], "name_time": info["time"],
                   "created_local": local.strftime("%Y-%m-%dT%H:%M:%S") if local else None,
                   "date": info["date"] or (local.date().isoformat() if local else None),
                   "time": info["time"] or (local.strftime("%H:%M:%S") if local else None), "parsed": None}
            if source in PARSER:
                first = PRIMARY_MODE[source]
                second = "layout" if first == "plain" else "plain"
                a = PARSER[source](_text(pdf, rel, cache, first))
                b = PARSER[source](_text(pdf, rel, cache, second))
                cap["parsed"] = parsers.merge_parsed(a, b)
                cap["problems_primary_only"] = a.get("problems", [])
            caps.append(cap)
    os.makedirs(cache, exist_ok=True)
    json.dump(meta, open(meta_path, "w"))
    return caps


def season_of(d):
    y, m = int(d[:4]), int(d[5:7])
    start = y if m >= 7 else y - 1
    return "%d-%02d" % (start, (start + 1) % 100)


def days_from(caps):
    days = collections.defaultdict(lambda: collections.defaultdict(list))
    for c in sorted(caps, key=lambda c: (c["date"] or "", c["time"] or "")):
        if c["parsed"] is not None and c["date"]:
            item = dict(c["parsed"], capture_time=c["time"], capture_name=c["name"])
            days[c["date"]][c["source"]].append(item)
    return days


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


def same(hand, got):
    if hand in (None, "") and got in (None, ""):
        return True
    if hand in (None, "") or got in (None, ""):
        return False
    if isinstance(hand, (int, float)) and isinstance(got, (int, float)):
        return abs(float(hand) - float(got)) < 0.051
    return str(hand).strip().upper() == str(got).strip().upper()


def show(v):
    if v is None or v == "":
        return "-"
    if isinstance(v, float):
        return ("%.1f" % v).rstrip("0").rstrip(".")
    return str(v)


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
    unknown = [c["rel"] for c in caps if c["source"] is None]
    undated = [c["rel"] for c in caps if not c["name_date"]]
    say("  files with an unrecognised source name: %d | names whose date needed the PDF creation time: %d" % (len(unknown), len(undated)))

    # ---- 2. per-capture extraction for 2025-26 ------------------------------
    fields = ["date", "time", "source", "name", "created_local", "problems",
              "fc_last_update", "fc_headlines", "fc_first_label", "fc_wind", "fc_wind_max_kt", "fc_wind_max_dir",
              "fc_gust_kt", "fc_seas", "fc_seas_max_ft", "fc_wave_detail", "fc_p2_label", "fc_p2_wind_max_kt", "fc_p2_seas_max_ft",
              "bar_obs_datetime", "bar_status", "bar_restrictions", "bar_wind_lo_kt", "bar_wind_hi_kt", "bar_wind_dir",
              "bar_wind_category", "bar_wind_gust_kt", "bar_wind_reconstructed", "bar_mouth_hi_ft",
              "bar_channel_buoy_hi_ft", "bar_series_hi_ft", "bar_occasional_hi_ft", "bar_conditions",
              "st_station", "st_obs_gmt", "st_tz_shown", "st_wdir", "st_wspd_kt", "st_gst_kt", "st_wvht_ft",
              "st_swh_ft", "st_wwh_ft", "st_rows", "st_rows_max_wspd_kt", "st_rows_max_gst_kt",
              "st_wave_rows", "st_wave_rows_max_swh_ft", "st_wave_rows_max_wvht_ft",
              "rv_page_kind", "rv_observed_ft", "rv_observed_time", "rv_latest_value_ft", "rv_chart_flags_ft",
              "rv_forecast_issued", "rv_alerts"]
    with open(os.path.join(args.out, "captures_2025_26.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for c in sorted(caps, key=lambda c: (c["date"] or "", c["time"] or "", c["name"])):
            p = c["parsed"]
            if p is None or not c["date"] or season_of(c["date"]) != "2025-26":
                continue
            r = {"date": c["date"], "time": c["time"], "source": c["source"], "name": c["name"],
                 "created_local": c["created_local"], "problems": "; ".join(p.get("problems") or [])}
            if c["source"] == "forecast":
                ps = p.get("periods") or []
                p1 = ps[0] if ps else {}
                p2 = ps[1] if len(ps) > 1 else {}
                r.update(fc_last_update=p.get("last_update"), fc_headlines="; ".join(p.get("headlines") or []),
                         fc_first_label=p1.get("label"),
                         fc_wind=" > ".join("%s %s-%s" % (e["dir"], e["lo"], e["hi"]) for e in p1.get("wind") or []),
                         fc_wind_max_kt=p1.get("wind_max_kt"), fc_wind_max_dir=p1.get("wind_max_dir"),
                         fc_gust_kt=p1.get("gust_kt"),
                         fc_seas=" > ".join("%s-%s" % (e["lo"], e["hi"]) for e in p1.get("seas") or []),
                         fc_seas_max_ft=p1.get("seas_max_ft"),
                         fc_wave_detail=" + ".join("%s %sft@%ss" % (e["dir"], e["ft"], e["period_s"]) for e in p1.get("wave_detail") or []),
                         fc_p2_label=p2.get("label"), fc_p2_wind_max_kt=p2.get("wind_max_kt"), fc_p2_seas_max_ft=p2.get("seas_max_ft"))
            elif c["source"] in ("bar", "allbars"):
                wd = p.get("wind") or {}
                r.update(bar_obs_datetime=p.get("obs_datetime"), bar_status=p.get("status"), bar_restrictions=p.get("restrictions"),
                         bar_wind_lo_kt=wd.get("lo_kt"), bar_wind_hi_kt=wd.get("hi_kt"), bar_wind_dir=wd.get("dir"),
                         bar_wind_category=wd.get("category"), bar_wind_gust_kt=wd.get("gust_kt"),
                         bar_wind_reconstructed=wd.get("reconstructed") or "", bar_mouth_hi_ft=p.get("mouth_hi_ft"),
                         bar_channel_buoy_hi_ft=p.get("channel_buoy_hi_ft"), bar_series_hi_ft=p.get("channel_buoy_series_hi_ft"),
                         bar_occasional_hi_ft=p.get("channel_buoy_occasional_hi_ft"), bar_conditions=p.get("conditions"))
            elif c["source"] in ("buoy", "di"):
                r.update(st_station=p.get("station"), st_obs_gmt=p.get("obs_gmt"), st_tz_shown=p.get("tz_shown"),
                         st_wdir=p.get("wdir"), st_wspd_kt=p.get("wspd_kt"), st_gst_kt=p.get("gst_kt"),
                         st_wvht_ft=p.get("wave_wvht_ft") if p.get("wave_wvht_ft") is not None else p.get("wvht_ft"),
                         st_swh_ft=p.get("swh_ft"), st_wwh_ft=p.get("wwh_ft"), st_rows=len(p.get("rows") or []),
                         st_rows_max_wspd_kt=p.get("rows_max_wspd_kt"), st_rows_max_gst_kt=p.get("rows_max_gst_kt"),
                         st_wave_rows=len(p.get("wave_rows") or []), st_wave_rows_max_swh_ft=p.get("wave_rows_max_swh_ft"),
                         st_wave_rows_max_wvht_ft=p.get("wave_rows_max_wvht_ft"))
            elif c["source"] == "river":
                r.update(rv_page_kind=p.get("page_kind"), rv_observed_ft=p.get("observed_ft"), rv_observed_time=p.get("observed_time"),
                         rv_latest_value_ft=p.get("latest_value_ft"),
                         rv_chart_flags_ft=" ".join(str(x) for x in p.get("chart_flags_ft") or []),
                         rv_forecast_issued=p.get("forecast_issued"), rv_alerts="; ".join(p.get("alerts") or []))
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
