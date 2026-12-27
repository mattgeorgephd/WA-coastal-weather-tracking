"""Parsers for the text of the daily condition captures (PDF text in, dict out).

Pure functions, standard library only, no I/O. Every parser accepts the text
that ``pdftotext`` produces from a capture, in either its default mode or its
``-layout`` mode, and returns a plain dict. A value that could not be read is
``None`` (or an empty list); nothing is guessed.

Two extraction modes matter because the pages lay out differently:

* default mode keeps label/value pairs and the bar report header in reading
  order, so it is the better input for "current conditions" values;
* ``-layout`` mode keeps table rows on one line, so it is the only mode from
  which the NDBC "Previous observations" and wave tables can be read.

``merge_parsed`` combines the two results for one capture.

Sources covered
---------------
* ``parse_marine_forecast``  NWS marine zone forecast page (PZZ150)
* ``parse_bar_report``       NWS Portland single-bar page (USCG Quillayute River bar)
* ``parse_all_bars``         NWS Portland all-bars table page, one bar's row
* ``parse_ndbc_station``     NDBC station page (46041 buoy, DESW1 C-MAN)
* ``parse_river_gauge``      NWPS gauge page (BOGW1, Bogachiel River)
* ``parse_capture_filename`` every file naming style used since 2023
"""

import re
from datetime import date, datetime, timedelta

__all__ = [
    "parse_capture_filename",
    "parse_marine_forecast",
    "parse_bar_report",
    "parse_all_bars",
    "parse_ndbc_station",
    "parse_river_gauge",
    "merge_parsed",
    "compass_abbrev",
]

_WS = re.compile(r"\s+")
_ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍﻿"), None)


def _flat(text):
    """Collapse all whitespace to single spaces."""
    return _WS.sub(" ", (text or "").translate(_ZERO_WIDTH)).strip()


def _num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def _int_if_whole(x):
    if x is None:
        return None
    return int(x) if float(x).is_integer() else x


# --------------------------------------------------------------------------
# compass directions
# --------------------------------------------------------------------------

_POINTS = {"N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
           "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"}

_DIR_WORD = (r"(?:NORTH|SOUTH|EAST|WEST)(?:[ -]?(?:NORTH|SOUTH|EAST|WEST)){0,2}(?:ERLY)?"
             r"|NNE|ENE|ESE|SSE|SSW|WSW|WNW|NNW|NE|SE|SW|NW|N|E|S|W")


def compass_abbrev(s):
    """'SOUTHEAST', 'South-East', 'southeasterly', 'se' -> 'SE'. None if unknown."""
    if not s:
        return None
    t = re.sub(r"[^A-Z]", "", s.upper())
    t = re.sub(r"ERLY$", "", t)
    for word, letter in (("NORTH", "N"), ("SOUTH", "S"), ("EAST", "E"), ("WEST", "W")):
        t = t.replace(word, letter)
    return t if t in _POINTS else None


# --------------------------------------------------------------------------
# file names
# --------------------------------------------------------------------------

_KNOWN_STEMS = (
    "Quillayute_River_Bar_Report", "Coastal_Bar_Reports", "NOAA_coastal_waters_forecast",
    "NOAA_coastal_waters_forcast", "NOAA_Forecast", "Cape_Elizabeth_Buoy", "DI_Station",
    "Bogachiel_River",
)

_NAME_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})_(\d{2})(\d{2})(\d{2})_(.+)$")
_NAME_TIMED = re.compile(r"^(\d{4})(\d{2,4})_(\d{5,6}) ?(AM|PM)_(.+)$", re.I)
_NAME_RUNON = re.compile(r"^(\d{4})(\d{2,4})(\d{6}) ?(AM|PM)_(.+)$", re.I)
_NAME_DATEONLY = re.compile(r"^(\d{4})(\d{2,4})_(.+)$")


def _month_day_candidates(year, md):
    """Every valid (month, day) reading of an unpadded month+day digit string."""
    cands = []
    for split in range(1, len(md)):
        m, d = md[:split], md[split:]
        if (len(m) > 1 and m[0] == "0") or (len(d) > 1 and d[0] == "0") or len(m) > 2 or len(d) > 2:
            continue
        try:
            cands.append(date(year, int(m), int(d)))
        except ValueError:
            pass
    return cands


def _clock(hms, ampm):
    hms = hms.ljust(6, "0") if len(hms) == 5 else hms  # one malformed 2025 name has 5 digits
    hh, mm, ss = int(hms[:2]), int(hms[2:4]), int(hms[4:6])
    if ampm:
        ampm = ampm.upper()
        if ampm == "PM" and hh != 12:
            hh += 12
        if ampm == "AM" and hh == 12:
            hh = 0
    if hh > 23 or mm > 59 or ss > 59:
        return None
    return "%02d:%02d:%02d" % (hh, mm, ss)


def parse_capture_filename(name, hint_date=None):
    """Read the capture date, time and source from a file name.

    Handles every style in the archive plus the style used from Dec 2026:

    ========================================  ===========================
    ``2026-12-01_090014_Stem.pdf``            ISO date, 24-hour time
    ``2026121_090014 AM_Stem.pdf``            unpadded month and day
    ``20231216090106 AM_Stem.pdf``            date and time run together
    ``2023124_Stem.pdf``                      date only (2023-24 season)
    ========================================  ===========================

    Unpadded names can be ambiguous (``2026121`` is Jan 21 and Dec 1).
    ``hint_date`` (a ``date``, for example the file's upload date) resolves
    them: the latest candidate on or before the hint wins, otherwise the
    nearest. Without a hint an ambiguous name returns ``date=None``.
    """
    base = re.sub(r"\.(pdf|txt)$", "", name.strip(), flags=re.I)
    base = base.rsplit("/", 1)[-1]
    copy = bool(re.search(r" \(\d+\)$", base))
    base = re.sub(r" \(\d+\)$", "", base)
    out = {"name": name, "style": None, "stem": None, "date": None, "time": None,
           "date_candidates": [], "ambiguous": False, "duplicate_copy": copy}

    m = _NAME_ISO.match(base)
    if m:
        y, mo, d, hh, mm, ss, stem = m.groups()
        try:
            dt = date(int(y), int(mo), int(d))
        except ValueError:
            return out
        out.update(style="iso", stem=stem, date=dt.isoformat(), date_candidates=[dt.isoformat()],
                   time=_clock(hh + mm + ss, None))
        return out

    cands, hms, ampm, stem, style = None, None, None, None, None
    m = _NAME_TIMED.match(base)
    if m:
        y, md, hms, ampm, stem = m.groups()
        cands, style = _month_day_candidates(int(y), md), "unpadded_timed"
    else:
        m = _NAME_RUNON.match(base)
        if m:
            y, md, hms, ampm, stem = m.groups()
            cands, style = _month_day_candidates(int(y), md), "runon_timed"
        else:
            m = _NAME_DATEONLY.match(base)
            if m:
                y, md, stem = m.groups()
                cands, style = _month_day_candidates(int(y), md), "date_only"
    if cands is None:
        return out

    out.update(style=style, stem=stem, date_candidates=[c.isoformat() for c in cands],
               time=_clock(hms, ampm) if hms else None, ambiguous=len(cands) > 1)
    if len(cands) == 1:
        out["date"] = cands[0].isoformat()
    elif cands and hint_date is not None:
        if isinstance(hint_date, datetime):
            hint_date = hint_date.date()
        on_or_before = [c for c in cands if c <= hint_date]
        best = max(on_or_before) if on_or_before else min(cands, key=lambda c: abs((c - hint_date).days))
        out["date"] = best.isoformat()
    return out


# --------------------------------------------------------------------------
# NWS marine zone forecast (PZZ150)
# --------------------------------------------------------------------------

_PERIOD_LABEL = (
    r"(?:Rest [Oo]f (?:Today|Tonight|This (?:Morning|Afternoon|Evening))"
    r"|Late (?:Today|Tonight|This (?:Morning|Afternoon|Evening))"
    r"|This (?:Morning|Afternoon|Evening)|Today|Tonight|Overnight"
    r"|(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)(?:day|sday|nesday|rsday|urday)?(?: Night)?"
    r"|Christmas (?:Day|Eve)|New Year'?s (?:Day|Eve)|Thanksgiving Day|Veterans Day"
    r"|Labor Day|Memorial Day|Independence Day|Columbus Day|Presidents'? Day"
    r"|Washington'?s Birthday|M\.? ?L\.? ?King(?: Jr\.?)? Day|Martin Luther King(?: Jr\.?)? Day)"
)
_PERIOD_RE = re.compile(r"(?<![A-Za-z])(" + _PERIOD_LABEL + r"(?: Night)?): ")
_HAZARD_RE = re.compile(
    r"(Small Craft Advisory(?: [Ff]or [A-Z][a-z]+(?: [A-Z][a-z]+)*)?|Gale Warning|Gale Watch"
    r"|Storm Warning|Storm Watch|Hurricane Force Wind (?:Warning|Watch)|Hazardous Seas (?:Warning|Watch)"
    r"|Dense Fog Advisory|Special Marine Warning|Heavy Freezing Spray (?:Warning|Watch)"
    r"|Freezing Spray Advisory|High Surf (?:Advisory|Warning)|Tsunami (?:Warning|Watch|Advisory))"
)
_RANGE = r"(\d+)(?: to (\d+))?"
_WIND_FIRST = re.compile(
    r"(?:^|(?<=[ .]))(?P<dir>[NSEW]{1,3}|Variable|Light)(?: winds?)?"
    r"(?: (?P<q>around|to|up to|less than|near))? (?P<lo>\d+)(?: to (?P<hi>\d+))? kt", re.I)
_WIND_CHANGE = re.compile(
    r"(?P<verb>becoming|veering to|backing to|shifting to|rising to|increasing to|easing to|"
    r"decreasing to|diminishing to|subsiding to)"
    r"(?: (?P<dir>[NSEW]{1,3}|variable)\b)?(?: (?:around|to|up to|less than|near))?"
    r"(?: (?P<lo>\d+)(?: to (?P<hi>\d+))? kt)?", re.I)
_GUST = re.compile(r"gusts? (?:up )?to (\d+) kt", re.I)
_SEAS_SENT = re.compile(r"(?:Combined seas|Seas) ([^.]*?)\.(?: |$)", re.I)
_SEAS_RANGE = re.compile(r"(?:(?P<q>around|near|up to|less than) )?(?P<lo>\d+)(?: to (?P<hi>\d+))? ft(?P<orless> or less)?", re.I)
_WAVE_DETAIL = re.compile(r"Wave detail: ([^.]*?)\.(?: |$)", re.I)
_WAVE_COMP = re.compile(r"(?P<dir>[NSEW]{1,3}) (?P<ht>\d+) ft at (?P<per>\d+) seconds?")
_WINDWAVE_SENT = re.compile(r"Wind waves? ([^.]*?)\.(?: |$)", re.I)
_SWELL_SENT = re.compile(r"(?:(?<=\. )|^)((?:[NSEW]{1,3} |Mixed )?swell [^.]*?)\.(?: |$)", re.I)
_SWELL_COMP = re.compile(r"(?:(?P<dir>[NSEW]{1,3}) )?(?:swell )?(?P<ht>\d+)(?: to (?P<ht2>\d+))? ft(?: at (?P<per>\d+) seconds?)?", re.I)


def _parse_wind(sentence):
    """Wind entries in the order stated: [{'dir','lo','hi','verb'}], plus gust."""
    entries, gust = [], None
    g = [int(x) for x in _GUST.findall(sentence)]
    if g:
        gust = max(g)
    body = _GUST.sub("", sentence)
    m = _WIND_FIRST.search(body)
    if not m:
        return entries, gust
    cur_dir = m.group("dir").upper()
    lo = int(m.group("lo"))
    hi = int(m.group("hi")) if m.group("hi") else lo
    q = (m.group("q") or "").lower()
    if q in ("to", "up to", "less than") and not m.group("hi"):
        lo = 0
    entries.append({"dir": cur_dir if cur_dir in _POINTS else cur_dir.title(), "lo": lo, "hi": hi, "verb": None})
    for c in _WIND_CHANGE.finditer(body, m.end()):
        if c.group("dir"):
            d = c.group("dir").upper()
            cur_dir = d if d in _POINTS else d.title()
        if c.group("lo"):
            lo = int(c.group("lo"))
            hi = int(c.group("hi")) if c.group("hi") else lo
            entries.append({"dir": cur_dir, "lo": lo, "hi": hi, "verb": c.group("verb").lower()})
        elif c.group("dir"):
            last = entries[-1]
            entries.append({"dir": cur_dir, "lo": last["lo"], "hi": last["hi"], "verb": c.group("verb").lower()})
    return entries, gust


def _parse_period(label, text):
    p = {"label": label, "text": text, "wind": [], "wind_max_kt": None, "wind_max_dir": None,
         "wind_first_dir": None, "gust_kt": None, "seas": [], "seas_max_ft": None,
         "wave_detail": [], "wind_waves": [], "wind_wave_max_ft": None, "swell": [],
         "swell_max_ft": None, "format": None}
    # the wind sentence is everything before the first sea-state sentence
    cut = re.search(r"(?:Combined seas|Seas|Wind waves?) ", text)
    wind_part = text[:cut.start()] if cut else text.split(". ")[0]
    p["wind"], p["gust_kt"] = _parse_wind(wind_part)
    if p["wind"]:
        top = max(p["wind"], key=lambda e: e["hi"])  # first entry wins ties
        p["wind_max_kt"], p["wind_max_dir"] = top["hi"], top["dir"]
        p["wind_first_dir"] = p["wind"][0]["dir"]

    for s in _SEAS_SENT.finditer(text):
        for r in _SEAS_RANGE.finditer(s.group(1)):
            lo = int(r.group("lo"))
            hi = int(r.group("hi")) if r.group("hi") else lo
            if (r.group("q") or "").lower() in ("up to", "less than") or r.group("orless"):
                lo = 0
            p["seas"].append({"lo": lo, "hi": hi})
    if p["seas"]:
        p["seas_max_ft"] = max(e["hi"] for e in p["seas"])
        p["format"] = "seas"

    for w in _WAVE_DETAIL.finditer(text):
        for c in _WAVE_COMP.finditer(w.group(1)):
            p["wave_detail"].append({"dir": c.group("dir").upper(), "ft": int(c.group("ht")),
                                     "period_s": int(c.group("per"))})

    # older wording (2023-24): "Wind waves 3 to 5 ft ... SW swell 13 ft at 14 seconds"
    for s in _WINDWAVE_SENT.finditer(text):
        for r in _SEAS_RANGE.finditer(s.group(1)):
            lo = int(r.group("lo"))
            hi = int(r.group("hi")) if r.group("hi") else lo
            p["wind_waves"].append({"lo": lo, "hi": hi})
    if p["wind_waves"]:
        p["wind_wave_max_ft"] = max(e["hi"] for e in p["wind_waves"])
        p["format"] = p["format"] or "windwave_swell"
    for s in _SWELL_SENT.finditer(text):
        for c in _SWELL_COMP.finditer(s.group(1)):
            ht = int(c.group("ht2") or c.group("ht"))
            p["swell"].append({"dir": (c.group("dir") or "").upper() or None, "ft": ht,
                               "period_s": int(c.group("per")) if c.group("per") else None})
    if p["swell"]:
        p["swell_max_ft"] = max(e["ft"] for e in p["swell"])
        p["format"] = p["format"] or "windwave_swell"
    return p


def parse_marine_forecast(text):
    """NWS marine zone forecast page -> zone, update time, headlines, periods.

    ``periods`` is a list in page order. Each period carries the wind entries
    in the order stated (``wind``), the highest upper bound and its direction
    (``wind_max_kt``/``wind_max_dir``), gusts, every "Seas" range
    (``seas``/``seas_max_ft``) and the "Wave detail" components. Pages written
    in the pre-2024 wording carry ``wind_waves`` and ``swell`` instead of
    ``seas``; ``format`` says which.
    """
    t = _flat(text)
    out = {"source": "marine_forecast", "zone_id": None, "zone_name": None, "issued_by": None,
           "last_update": None, "headlines": [], "periods": [], "problems": []}
    m = re.search(r"NWS Forecast for: (.*?) ?\(([A-Z]{3}\d{3})\)", t)
    if m:
        out["zone_name"], out["zone_id"] = m.group(1).strip(), m.group(2)
    m = re.search(r"Issued by: (.*?) Last Update", t)
    if m:
        out["issued_by"] = m.group(1).strip()
    m = re.search(r"Last Update: (\d{3,4} [AP]M [A-Z]{3,4} [A-Z][a-z]{2} [A-Z][a-z]{2} \d{1,2} \d{4})", t)
    if not m:
        out["problems"].append("no 'Last Update' line")
        return out
    out["last_update"] = m.group(1)
    body = t[m.end():]
    end = re.search(r"Zone Forecast:|Visit your local NWS|US Dept of Commerce", body)
    if end:
        body = body[:end.start()]
    marks = list(_PERIOD_RE.finditer(body))
    if not marks:
        out["problems"].append("no forecast periods found")
        return out
    out["headlines"] = _HAZARD_RE.findall(body[:marks[0].start()])
    for i, mk in enumerate(marks):
        stop = marks[i + 1].start() if i + 1 < len(marks) else len(body)
        out["periods"].append(_parse_period(mk.group(1), body[mk.end():stop].strip()))
    first = out["periods"][0]
    if first["wind_max_kt"] is None:
        out["problems"].append("first period wind not parsed")
    if first["seas_max_ft"] is None and first["swell_max_ft"] is None and first["wind_wave_max_ft"] is None:
        out["problems"].append("first period sea state not parsed")
    return out


# --------------------------------------------------------------------------
# USCG bar observations (NWS Portland bar pages)
# --------------------------------------------------------------------------

BAR_NAMES = ("Quillayute River", "Grays Harbor", "Cape Disappointment", "Tillamook Bay", "Depoe Bay",
             "Yaquina Bay", "Siuslaw River", "Umpqua River", "Coos Bay", "Coquille River", "Rogue River",
             "Chetco River", "Crescent City Harbor", "Humboldt Bay", "Noyo River", "Morro Bay")

_NUMWORDS = {w: i for i, w in enumerate(
    "ZERO ONE TWO THREE FOUR FIVE SIX SEVEN EIGHT NINE TEN ELEVEN TWELVE THIRTEEN FOURTEEN "
    "FIFTEEN SIXTEEN SEVENTEEN EIGHTEEN NINETEEN TWENTY".split())}
_N = r"(?:\d+(?:\.\d+)?|(?<![A-Z])(?:" + "|".join(sorted(_NUMWORDS, key=len, reverse=True)) + r")(?![A-Z]))"
_FT = r"(?:FEET|FOOT|FETT|FEEET|FT\b|')"
# a height: "4 TO 6 FEET", "4-6FT", "3-TO-5-FOOT", "LESS THAN ONE FOOT", "8 FOOT", and bare "12-14"
_HEIGHT = re.compile(
    r"(?P<less>LESS THAN |UNDER |UP TO )?(?<![\d.])(?P<a>" + _N + r")"
    r"(?:\s*-?\s*(?:TO|-|–)\s*-?\s*(?P<b>" + _N + r"))?\s*-?\s*(?P<unit>" + _FT + r")?")
# what may follow a height to say which waves it describes: "8 FEET ON THE LULL",
# "12 FEET ON THE SERIES", and with a describing word in between,
# "10 TO 14 FEET STEEP ON THE SERIES", "18-TO-20-FOOT BREAKS ON THE SERIES"
_HEIGHT_TAG = re.compile(
    r"\s*(?P<extra>(?:STEEP|BREAKS?|BREAKING|BREAKERS?|SWELLS?|SEAS|WAVES?|CHOP)\s+)?"
    r"(?:ON|IN|DURING|FOR)?\s*(?:THE\s+)?(?P<kind>SERIES|SETS?|LULLS?)\b")
_LOC = re.compile(r"(IN THE MOUTH|AT THE MOUTH|THE MOUTH|MAIN CHANNEL(?:,)? (?:AND|&)(?: THE)? B(?:UO|OU)Y ?LINE|"
                  r"MAIN CHANNEL|B(?:UO|OU)Y ?LINE)")
_WIND_ANY = re.compile(r"\bWIN+D[A-Z]{0,2}\b")
# "WIND CHOP", "WIND WAVES", "WIND DRIVEN SWELL" describe the sea, not the wind. Such a WIND
# does not start the wind sentence and does not end the heights of a location. CHOP is also
# read with a letter doubled ("WIND CHOOP", 3 Dec 2026).
_WIND_WORD = _WIND_ANY.pattern + r"(?![\s-]+(?:CHO+P+[A-Z]*|WAVES?|SWELLS?|SEAS?|DRIVEN|BLOWN|GENERATED)\b)"
_WIND_START = re.compile(_WIND_WORD)
_SEAS_STOP = re.compile(_WIND_WORD + r"|\bVIS[A-Z]*\b|RESTRICT|RESTRICIT|\bBAR IS\b|\bBAR CLOS|DETERIORAT")
_WIND_STOP = re.compile(r"\bVIS[A-Z]*\b|RESTRICT|RESTRICIT|\bBAR IS\b|\bBAR CLOS|IN THE MOUTH|MAIN CHANNEL|B(?:UO|OU)Y ?LINE")
_KT = r"(?:KNOTS?|KTS?\b)"
_WIND_RANGE = re.compile(r"(?P<a>" + _N + r")\s*-?\s*(?:TO|-|–)\s*-?\s*(?P<b>" + _N + r")\s*-?\s*" + _KT)
_WIND_SINGLE = re.compile(r"(?P<a>" + _N + r")\s*-?\s*" + _KT)
# a range without units, "WINDS 10-15 FROM THE SOUTH". A range in feet is a height, not a wind.
_WIND_BARE_RANGE = re.compile(r"(?P<a>\d+)\s*(?:TO|-|–)\s*(?P<b>\d+)(?!\d)(?!\s*-?\s*" + _FT + r")")
# "GUSTING TO 30", "GUSTS UP TO 35 KNOTS", and the speed named first: "30 KNOT GUSTS", "35 KNOTS OF GUSTS".
# In "20 KNOTS GUSTING TO 30" the 20 is the wind and the 30 the gust (9 Dec 2026), so a speed is not
# taken with the GUST that follows it when that GUST goes on to name a speed of its own.
_WIND_GUST = re.compile(r"GUST(?:S|ING)?(?: UP)?(?: TO| OF| AT)?\s*(" + _N + r")\s*(?:" + _KT + r")?"
                        r"|(" + _N + r")\s*-?\s*" + _KT + r"\s*(?:OF\s+)?GUSTS?"
                        r"(?!(?:ING)?(?: UP)?(?: TO| OF| AT)?\s*\d)")
_WIND_DIR = re.compile(r"(?<![A-Z'])(" + _DIR_WORD + r")(?![A-Z'])")
_CALM = re.compile(r"LIGHT (?:AND|&|/) ?VARIABLE|LIGHT/VARIABLE|VARIABLE AND LIGHT|\bCALM\b|LIGHT AIRS?|\bLIGHT\b|\bVARIABLE\b")
_OBS_DATE = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})/(\d{4})(?!\d)")
_OBS_TIME_S = re.compile(r"(?<![\d/:])(\d{1,2}):(\d{2}):(\d{2})(?![\d:])")
_OBS_TIME_M = re.compile(r"(?<![\d/:])(\d{1,2}):(\d{2})(?![\d:])(?:\s*PT\b,?)?")
_STATUS = re.compile(r"No Restrictions|Unrestricted|Restricted|COTP Closure|Closure|Closed")


def _n(tok):
    if tok is None:
        return None
    tok = tok.upper()
    return _NUMWORDS[tok] if tok in _NUMWORDS else _num(tok)


# Some observations reach the page with e-mail "quoted-printable" leftovers:
# "=C2=A0" for a space, and "= " where a line was folded, sometimes mid-word
# ("F= EET", "SOUTHWES= T") and sometimes between words ("WINDS= ARE").
_QP_JOINED = set(
    "FEET FOOT KNOTS KNOT WINDS WIND SOUTHWEST SOUTHEAST NORTHWEST NORTHEAST SOUTH NORTH EAST WEST "
    "OCCASIONAL CHANNEL BUOY LINE MOUTH SERIES VISIBILITY RESTRICTIONS RESTRICTED BREAKS SWELLS SWELL "
    "TO THE AND MAIN NAUTICAL MILES RECREATIONAL UNINSPECTED PASSENGER VESSELS VESSEL VARIABLE LIGHT".split())


def _fix_quoted_printable(text):
    text = re.sub(r"=C2=A0|=A0|=20", " ", text)

    def fold(m):
        a, b = m.group(1), m.group(2)
        return a + b if (a + b).upper() in _QP_JOINED else a + " " + b
    text = re.sub(r"([A-Za-z]+)= ?([A-Za-z]+)", fold, text)
    return text.replace("=", " ")


def _unglue(value):
    """'510' -> (5, 10): a range whose dash was lost before the page was captured."""
    s = str(int(value))
    picks = []
    for cut in range(1, len(s)):
        if s[cut] == "0":
            continue
        a, b = int(s[:cut]), int(s[cut:])
        if 0 < a < b <= 99 and b - a <= 15:
            picks.append((a, b))
    fives = [p for p in picks if p[0] % 5 == 0 and p[1] % 5 == 0]
    return (fives or picks or [None])[0]


def _parse_bar_wind(cond, problems):
    """The wind of a report: speed or "calm"/"light and variable", direction, gusts.

    A report can hold the word WIND more than once, and the first one is not always the wind
    sentence ("IN THE MOUTH 2 TO 4 FEET WITH A WIND SLOP. MAIN CHANNEL ... WINDS ARE 10 TO 15
    KNOTS"). The first WIND whose words give a speed, or say calm or light, is the wind sentence.
    When that is not the first WIND of the report, ``problems`` says so, for a person to check.
    If none gives a speed, the first one is kept as it is, and the caller reports that the wind
    was not read. A WIND that ``_WIND_START`` knows as a word about the sea ("WIND CHOP") is not
    looked at here at all. A report that gives a speed in knots without the word WIND is read by
    ``_wind_without_the_word``.
    """
    first = None
    for m in _WIND_START.finditer(cond):
        notes = []
        w = _read_wind_clause(cond, m, notes)
        if w["hi_kt"] is not None or w["category"] is not None:
            problems.extend(notes)
            if first is not None:
                problems.append("wind read from a later sentence, check it: '%s' gave no speed" % first[0]["text"])
            return w
        if first is None:
            first = (w, notes)
    unnamed = _wind_without_the_word(cond, problems)
    if unnamed is not None:
        return unnamed
    if first is None:
        return _no_wind()
    problems.extend(first[1])
    return first[0]


def _wind_without_the_word(cond, problems):
    """The wind of a report that gives a speed in knots without saying WIND.

    "... 8 TO 10 FEET ON THE SERIES.5 TO 10 KNOTS EAST. VISIBILITY ..." (4 Dec 2026). In these
    reports knots are used for the wind and for nothing else. The direction is the one named
    after the speed, or else the one named just before it in the same sentence. ``problems``
    asks a person to check the reading. None when the report holds no such speed.
    """
    gusts = [g.span() for g in _WIND_GUST.finditer(cond)]
    speed = None
    for pattern in (_WIND_RANGE, _WIND_SINGLE):
        speed = next((r for r in pattern.finditer(cond)
                      if not any(a < r.end() and r.start() < b for a, b in gusts)), None)
        if speed is not None:
            break
    if speed is None:
        return None
    stop = _WIND_STOP.search(cond, speed.end())
    notes = []
    w = _read_wind_words(cond[speed.start():stop.start() if stop else len(cond)], 0, notes)
    if w["hi_kt"] is None:
        return None
    if w["dir"] is None:
        # "... 8-10 FEET ON THE SERIES, OUT OF THE SOUTH AT 10-15 KNOTS": the words between the
        # last height or place named and the speed. A single letter is not taken for a direction here.
        before = cond[:speed.start()]
        cut = max([before.rfind(".") + 1] + [m.end() for m in re.finditer(_FT, before)] + [m.end() for m in _LOC.finditer(before)])
        named = [d for d in _WIND_DIR.findall(before[cut:]) if len(d) > 1]
        typo = re.findall(r"\b(SOUT|NORT|EAS|WES)\b", before[cut:])
        if named:
            w["dir_raw"], w["dir"] = named[-1], compass_abbrev(named[-1])
        elif typo:
            w["dir_raw"], w["dir"] = typo[-1], typo[-1][0]
            notes.append("wind direction read from a misspelling: '%s'" % typo[-1])
    problems.extend(notes)
    problems.append("wind read from a speed in knots without the word WIND, check it: '%s'" % w["text"])
    return w


def _no_wind():
    return {"text": None, "category": None, "lo_kt": None, "hi_kt": None, "gust_kt": None,
            "dir": None, "dir_raw": None, "reconstructed": False}


def _read_wind_clause(cond, m, problems):
    """Read the words from the WIND at match ``m`` up to the next subject of the report."""
    rest = cond[m.start():]
    stop = _WIND_STOP.search(rest, len(m.group(0)))
    return _read_wind_words(rest[:stop.start()] if stop else rest, len(m.group(0)), problems)


def _read_wind_words(clause, lead, problems):
    """Speed, gusts and direction from ``clause``. The direction is looked for after its first ``lead`` characters."""
    w = _no_wind()
    w["text"] = clause.strip(" ,.")
    gusts = [_n(a or b) for a, b in _WIND_GUST.findall(clause)]
    gusts = [g for g in gusts if g is not None]
    if gusts:
        w["gust_kt"] = _int_if_whole(max(gusts))
    body = _WIND_GUST.sub(" ", clause)
    r = _WIND_RANGE.search(body)
    if r:
        w["lo_kt"], w["hi_kt"] = _int_if_whole(_n(r.group("a"))), _int_if_whole(_n(r.group("b")))
    else:
        s = _WIND_SINGLE.search(body)
        if s:
            w["lo_kt"] = w["hi_kt"] = _int_if_whole(_n(s.group("a")))
        else:
            b = _WIND_BARE_RANGE.search(body)
            if b:
                w["lo_kt"], w["hi_kt"] = int(b.group("a")), int(b.group("b"))
    if w["hi_kt"] is not None and w["hi_kt"] >= 100:
        pair = _unglue(w["hi_kt"])
        if pair:
            problems.append("wind '%s KNOTS' read as %d to %d (dash missing on the page)" % (w["hi_kt"], pair[0], pair[1]))
            w["lo_kt"], w["hi_kt"], w["reconstructed"] = pair[0], pair[1], True
        else:
            problems.append("implausible wind speed %s" % w["hi_kt"])
            w["lo_kt"] = w["hi_kt"] = None
    if w["hi_kt"] is None:
        c = _CALM.search(body)
        if c:
            w["category"] = "CALM" if "CALM" in c.group(0) else "LIGHT/VARIABLE"
    after = body[lead:]
    d = _WIND_DIR.search(after)
    if d:
        w["dir_raw"] = d.group(1)
        w["dir"] = compass_abbrev(d.group(1))
    else:
        typo = re.search(r"\b(SOUT|NORT|EAS|WES)\b", after)  # "OUT OF THE SOUT AT 20 KNOTS"
        if typo:
            w["dir_raw"] = typo.group(1)
            w["dir"] = typo.group(1)[0]
            problems.append("wind direction read from a misspelling: '%s'" % typo.group(1))
    return w


def _where(key):
    if "MOUTH" in key:
        return "mouth"
    if "CHANNEL" in key and "LINE" in key:
        return "main_channel_and_buoy_line"
    return "main_channel" if "CHANNEL" in key else "buoy_line"


def _parse_bar_heights(cond, notes=None):
    """One entry per location named in the report.

    ``lo_ft``/``hi_ft`` is the first range given (the "lull" when one is named),
    ``series_hi_ft`` the highest value said to be "on the series" (or in sets),
    ``occasional_hi_ft`` the highest value introduced by "occasional".

    ``notes``, when given, collects what a person should look at: a series
    height read from unusual wording, or a report that mentions the series
    without a height that could be read as one.
    """
    locs = []
    marks = list(_LOC.finditer(cond))
    for i, mk in enumerate(marks):
        seg_end = marks[i + 1].start() if i + 1 < len(marks) else len(cond)
        stop = _SEAS_STOP.search(cond, mk.end(), seg_end)
        if stop:
            seg_end = stop.start()
        # a speed in knots is the wind, also where the report does not say WIND
        knots = _WIND_RANGE.search(cond, mk.end(), seg_end) or _WIND_SINGLE.search(cond, mk.end(), seg_end)
        if knots:
            seg_end = knots.start()
        seg = cond[mk.end():seg_end]
        entry = {"where": _where(mk.group(1)), "lo_ft": None, "hi_ft": None, "less_than": False,
                 "series_hi_ft": None, "occasional_hi_ft": None, "units_missing": False,
                 "text": (mk.group(1) + seg).strip(" ,.")}
        found = [h for h in _HEIGHT.finditer(seg)]
        any_unit = any(h.group("unit") for h in found)
        # "ON THE LULL 10-12 FEET ON THE SERIES 12-14 FEET": the words come
        # before each height. Otherwise they follow it.
        words_first = bool(found) and bool(re.search(r"SERIES|SETS?\b|LULLS?", seg[:found[0].start()]))
        prev_end = 0
        used = 0
        for j, h in enumerate(found):
            a, b = _n(h.group("a")), _n(h.group("b"))
            before = seg[prev_end:h.start()]
            nxt = found[j + 1].start() if j + 1 < len(found) else len(seg)
            after = seg[h.end():nxt]
            prev_end = h.end()
            tag = None
            unusual = False
            lead = None if words_first else _HEIGHT_TAG.match(after)
            if lead:
                tag = "series" if lead.group("kind").startswith("SE") else "lull"
                unusual = bool(lead.group("extra")) and tag == "series"
                # the words just read belong to this height, not to the next one
                prev_end = h.end() + lead.end()
            else:
                words = re.findall(r"SERIES|SETS?\b|OCC[A-Z]*|LULLS?", before)
                if words:
                    last = words[-1]
                    tag = "occasional" if last.startswith("OCC") else "series" if last.startswith("SE") else "lull"
            # a number counts as a height if it has units, is a range ("12-14"),
            # follows "less than", or is tagged ("OCCASIONAL 8")
            if not (h.group("unit") or b is not None or h.group("less") or tag in ("series", "occasional")):
                continue
            lo, hi = (a, b) if b is not None else (a, a)
            if hi is None or hi > 60:
                continue
            if h.group("less"):
                lo = 0
            used += 1
            if tag == "series":
                if entry["series_hi_ft"] is None or hi > entry["series_hi_ft"]:
                    entry["series_hi_ft"] = _int_if_whole(hi)
                if unusual and notes is not None and entry["where"] != "mouth":
                    notes.append("series height read from unusual wording, check it: '%s'"
                                 % (h.group(0) + after[:lead.end()]).strip())
            elif tag == "occasional":
                if entry["occasional_hi_ft"] is None or hi > entry["occasional_hi_ft"]:
                    entry["occasional_hi_ft"] = _int_if_whole(hi)
            elif entry["hi_ft"] is None:
                entry.update(lo_ft=_int_if_whole(lo), hi_ft=_int_if_whole(hi), less_than=bool(h.group("less")),
                             units_missing=not h.group("unit"))
            elif tag is None and (entry["occasional_hi_ft"] is None or hi > entry["occasional_hi_ft"]) and hi > entry["hi_ft"]:
                entry["occasional_hi_ft"] = _int_if_whole(hi)  # an unlabelled second, larger height
        if (notes is not None and entry["where"] != "mouth" and entry["series_hi_ft"] is None and used >= 2
                and re.search(r"\bSERIES\b|\bSETS\b", seg)):
            notes.append("the report mentions the series, but no height could be read as the series height: '%s'"
                         % entry["text"])
        locs.append(entry)
    return locs


def _read_bar_block(blk, out):
    """Fill ``out`` from the text of one bar's observation.

    In ``-layout`` text the header cells (time, status, restrictions) are
    interleaved with the conditions text, so each header token is cut out
    wherever it sits; what remains is the conditions text.
    """
    cut = []
    d = _OBS_DATE.search(blk)
    if d:
        mo, dd, yy = (int(x) for x in d.groups())
        try:
            out["obs_date"] = date(yy, mo, dd).isoformat()
        except ValueError:
            out["problems"].append("observation date not valid: %s" % d.group(0))
        cut.append(d.span())
    masked = _OBS_DATE.sub(lambda mm: " " * len(mm.group(0)), blk)
    tm = _OBS_TIME_S.search(masked) or _OBS_TIME_M.search(masked[:90])
    if tm:
        sec = int(tm.group(3)) if tm.re is _OBS_TIME_S else 0
        if int(tm.group(1)) < 24 and int(tm.group(2)) < 60:
            out["obs_time"] = "%02d:%02d:%02d" % (int(tm.group(1)), int(tm.group(2)), sec)
            cut.append(tm.span())
    if out["obs_date"] and out["obs_time"]:
        out["obs_datetime"] = out["obs_date"] + "T" + out["obs_time"]
    st = list(_STATUS.finditer(blk))
    if st:
        out["status"] = st[0].group(0)
        cut.extend(s.span() for s in st)
    rec = re.search(r"Recreational:\s*([^/]*?)\s*/", blk)
    # the Coast Guard writes the cell as "ALL" on most days and as "All" on some (27 Dec 2026)
    upv = re.search(r"Passenger\s+Vessels:\s*((?:(?i:ALL)|\d+)(?:\s*(?:FEET|FOOT|FT)\b)?)", blk)
    if rec:
        out["restriction_recreational"] = rec.group(1).strip() or None
        cut.append(rec.span())
    if upv:
        out["restriction_upv"] = upv.group(1).strip()
        cut.append(upv.span())
    un = re.search(r"Uninspected", blk)
    if un:
        cut.append(un.span())
    if rec or upv:
        out["restrictions"] = "Recreational:%s / Uninspected Passenger Vessels:%s" % (
            out["restriction_recreational"] or "?", out["restriction_upv"] or "?")
    elif out["status"] == "No Restrictions":
        out["restrictions"] = "No Restrictions"

    chars = list(blk)
    for a, b in cut:
        for k in range(a, b):
            chars[k] = " "
    cond = _flat("".join(chars))
    cond = re.sub(r"^(?:(?:TIME|STATUS|RESTRICTIONS|Report|Time|Status|Restrictions|Conditions)\b[ ,]*)+", "", cond).strip()
    out["conditions"] = cond or None
    if out["status"] is None:
        out["problems"].append("status not found")
    if out["obs_datetime"] is None:
        out["problems"].append("observation time not found")
    if not cond:
        out["problems"].append("no conditions text")
        return out
    cu = _fix_quoted_printable(cond).upper()
    out["wind"] = _parse_bar_wind(cu, out["problems"])
    notes = []
    out["heights"] = _parse_bar_heights(cu, notes)
    out["problems"].extend(notes)
    outer = [h for h in out["heights"] if h["where"] != "mouth"]
    out["channel_buoy_hi_ft"] = max((h["hi_ft"] for h in outer if h["hi_ft"] is not None), default=None)
    out["channel_buoy_series_hi_ft"] = max((h["series_hi_ft"] for h in outer if h["series_hi_ft"] is not None), default=None)
    out["channel_buoy_occasional_hi_ft"] = max((h["occasional_hi_ft"] for h in outer if h["occasional_hi_ft"] is not None), default=None)
    out["mouth_hi_ft"] = max((h["hi_ft"] for h in out["heights"] if h["where"] == "mouth" and h["hi_ft"] is not None), default=None)
    if out["wind"].get("hi_kt") is None and out["wind"].get("category") is None:
        out["problems"].append("wind not parsed")
    if out["channel_buoy_hi_ft"] is None and out["channel_buoy_series_hi_ft"] is None:
        out["problems"].append("main channel / buoy line height not parsed")
    elif any(h["units_missing"] for h in outer):
        out["problems"].append("height read from a number written without units")
    return out


def _bar_result(bar):
    return {"source": "bar_report", "bar": bar, "page": None, "obs_date": None, "obs_time": None,
            "obs_datetime": None, "status": None, "restrictions": None, "restriction_recreational": None,
            "restriction_upv": None, "conditions": None, "wind": {}, "heights": [],
            "channel_buoy_hi_ft": None, "channel_buoy_series_hi_ft": None,
            "channel_buoy_occasional_hi_ft": None, "mouth_hi_ft": None, "problems": []}


def parse_bar_report(text, bar="Quillayute River Bar"):
    """Single-bar page ("Bar Camera Images") -> time, status, restrictions, conditions.

    The conditions are free text typed at the Coast Guard station, with
    varying wording, typos and sometimes missing units, so the numeric fields
    are a best-effort reading. ``conditions`` always holds the text as
    captured and ``problems`` says what did not parse or was inferred, so a
    reviewer can see where each number came from.
    """
    t = _flat(text)
    out = _bar_result(bar)
    out["page"] = "barcams"
    m = re.search(r"US COAST GUARD OBSERVATION(.*)$", t)
    if not m:
        out["problems"].append("no 'US COAST GUARD OBSERVATION' block")
        return out
    name = re.search(r"([A-Z][A-Za-z ]+? (?:River )?Bar)\s+Current Conditions", t)
    if name:
        out["bar"] = name.group(1).strip()
    blk = m.group(1)
    furniture = re.search(r"Sorry[.,] ?Image|Follow us on|SORRY, NO RECENT", blk)
    if furniture and (_LOC.search(blk[:furniture.start()].upper()) or _WIND_ANY.search(blk[:furniture.start()].upper())):
        blk = blk[:furniture.start()]
    else:  # an empty observation block: only page furniture and the column labels are left
        blk = re.sub(r"Sorry[.,] ?Image ?(?:Unavailable)?|Follow us on(?: X| Facebook| YouTube)?|Unavailable|Facebook|PQR RSS Feed|SORRY, NO RECENT.*$", " ", blk)
    end = re.search(r"NOTE: Due to routine|Bar Camera Images|Weather\.gov >", blk)
    if end:
        blk = blk[:end.start()]
    return _read_bar_block(blk.strip(), out)


def parse_all_bars(text, bar="Quillayute River"):
    """All-bars table page ("Local Bar Observations") -> the row for one bar.

    Same result shape as ``parse_bar_report``. Used when the single-bar page
    was captured with an empty observation block.
    """
    t = _flat(text)
    out = _bar_result(bar)
    out["page"] = "allbars"
    head = re.search(r"Bar Name", t)
    start = re.search(re.escape(bar), t[head.end():] if head else t)
    if not head or not start:
        out["problems"].append("bar '%s' not found in the table" % bar)
        return out
    rest = t[head.end() + start.end():]
    nxt = [m.start() for m in (re.search(re.escape(n), rest) for n in BAR_NAMES if n != bar) if m]
    stop = re.search(r"Follow us on|US Dept of Commerce", rest)
    ends = nxt + ([stop.start()] if stop else [])
    blk = rest[:min(ends)] if ends else rest
    return _read_bar_block(blk.strip(), out)


# --------------------------------------------------------------------------
# NDBC station page (46041 Cape Elizabeth buoy, DESW1 Destruction Island)
# --------------------------------------------------------------------------

_ND_ROW = re.compile(r"^\s*(\d{4}-\d{2}-\d{2})\s+(\S.*?)\s*$")
_ND_TIME = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*([ap]m)\b", re.I)
_ND_WAVE_ROW = re.compile(
    r"^\s*(\d{4}-\d{2}-\d{2})\s+(\d{1,2}):(\d{2})\s*([ap]m)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)",
    re.I)
_ND_COLS = ["WDIR", "WSPD", "GST", "WVHT", "DPD", "APD", "MWD", "PRES", "PTDY", "ATMP", "WTMP", "DEWP", "SAL", "VIS", "TIDE"]


def _clock12(h, mi, ap):
    h = int(h) % 12 + (12 if ap.lower() == "pm" else 0)
    return "%02d:%02d" % (h, int(mi))


def _kv(t, label, unit, span=170):
    """First '<number> <unit>' within ``span`` characters after a label."""
    m = re.search(re.escape(label), t)
    if not m:
        return None
    v = re.search(r"(-?\d+(?:\.\d+)?)\s*" + unit, t[m.end():m.end() + span])
    return _num(v.group(1)) if v else None


def _kv_dir(t, label, span=200):
    m = re.search(label, t)
    if not m:
        return None, None
    v = re.search(r"\b([NSEW]{1,3})\s*\(\s*(\d{1,3})\s*deg true\s*\)", t[m.end():m.end() + span])
    return (v.group(1), int(v.group(2))) if v else (None, None)


def _ndbc_wind(t):
    """Current wind speed and gust in knots.

    On the 2023-24 captures a map legend is printed across the labels, so the
    label can be broken up ("Wind with Speed (WSPD):") and both values can
    follow both labels; the values still come in page order, speed then gust.
    """
    ws = re.search(r"\(WSPD\):", t)
    if not ws:
        return None, None
    gs = re.search(r"\(GST\):", t[ws.end():ws.end() + 260])
    vals = [(m.start(), _num(m.group(1))) for m in re.finditer(r"(-?\d+(?:\.\d+)?)\s*kts", t[ws.end():ws.end() + 330])]
    if not vals:
        return None, None
    if not gs:
        return vals[0][1], None
    before = [v for pos, v in vals if pos < gs.start()]
    after = [v for pos, v in vals if pos > gs.start()]
    if before:
        return before[0], (after[0] if after else None)
    return after[0], (after[1] if len(after) > 1 else None)


def parse_ndbc_station(text):
    """NDBC station page -> current conditions, wave summary, table rows.

    Speeds are in knots and heights in feet as the page shows them (the
    captures use the page's "Imperial" setting). ``rows`` and ``wave_rows``
    are read only from ``-layout`` text; a row hidden behind another page
    element comes back with ``complete=False`` and only its leading columns.
    """
    t = _flat(text)
    out = {"source": "ndbc", "station": None, "obs_gmt": None, "obs_local": None, "tz_shown": None,
           "wdir": None, "wdir_deg": None, "wspd_kt": None, "gst_kt": None, "wvht_ft": None,
           "dpd_s": None, "apd_s": None, "wave_obs_gmt": None, "wave_wvht_ft": None,
           "swh_ft": None, "swp_s": None, "swd": None, "wwh_ft": None, "wwp_s": None, "wwd": None,
           "steepness": None, "rows": [], "wave_rows": [], "rows_max_wspd_kt": None,
           "rows_max_gst_kt": None, "rows_max_wvht_ft": None, "wave_rows_max_swh_ft": None,
           "wave_rows_max_wvht_ft": None, "problems": []}
    m = re.search(r"Conditions at (\w+) as of", t)
    if not m:
        out["problems"].append("no 'Conditions at' block")
        return out
    out["station"] = m.group(1)
    head = t[m.end():m.end() + 160]
    g = re.search(r"(\d{4}) GMT on (\d{2})/(\d{2})/(\d{4})", head)
    if g:
        hhmm, mo, dd, yy = g.groups()
        out["obs_gmt"] = "%s-%s-%sT%s:%sZ" % (yy, mo, dd, hhmm[:2], hhmm[2:])
    loc = re.search(r"\(\s*(\d{1,2}:\d{2}\s*[ap]m)\s*([A-Z]{2,4})", head, re.I)
    if loc:
        out["obs_local"], out["tz_shown"] = loc.group(1), loc.group(2)
    if out["obs_gmt"] is None:
        out["problems"].append("observation time not found")

    out["wdir"], out["wdir_deg"] = _kv_dir(t, r"\(WDIR\):")
    out["wspd_kt"], out["gst_kt"] = _ndbc_wind(t)
    wv = re.search(r"(?<!Significant )Wave Height \(WVHT\):\s*(-?\d+(?:\.\d+)?)\s*ft", t)
    out["wvht_ft"] = _num(wv.group(1)) if wv else None
    out["dpd_s"] = _kv(t, "Dominant Wave Period (DPD):", "sec", 60)
    out["apd_s"] = _kv(t, "Average Period (APD):", "sec", 60)
    if out["wspd_kt"] is None:
        out["problems"].append("wind speed not found")

    # wave summary box: its heading can overlap a table row, so go by the labels
    stamps = re.findall(r"(\d{4}) GMT on (\d{2})/(\d{2})/(\d{4})", t)
    if len(stamps) > 1:
        hhmm, mo, dd, yy = stamps[1]
        out["wave_obs_gmt"] = "%s-%s-%sT%s:%sZ" % (yy, mo, dd, hhmm[:2], hhmm[2:])
    out["wave_wvht_ft"] = _kv(t, "Significant Wave Height (WVHT):", "ft", 60)
    out["swh_ft"] = _kv(t, "Swell Height (SwH):", "ft", 60)
    out["swp_s"] = _kv(t, "Swell Period (SwP):", "sec", 60)
    out["wwh_ft"] = _kv(t, "Wind Wave Height (WWH):", "ft", 60)
    out["wwp_s"] = _kv(t, "Wind Wave Period (WWP):", "sec", 60)
    sd = re.search(r"Swell Direction \(SwD\):\s*([NSEW]{1,3})\b", t)
    wd = re.search(r"Wind Wave Direction \(WWD\):\s*([NSEW]{1,3})\b", t)
    stp = re.search(r"Wave Steepness \(STEEPNESS\):\s*([A-Z_]+)", t)
    out["swd"] = sd.group(1) if sd else None
    out["wwd"] = wd.group(1) if wd else None
    out["steepness"] = stp.group(1) if stp else None

    # tables (layout text only)
    lines = (text or "").translate(_ZERO_WIDTH).splitlines()
    for i, line in enumerate(lines):
        w = _ND_WAVE_ROW.match(line)
        if w:
            d, h, mi, ap = w.group(1), w.group(2), w.group(3), w.group(4)
            vals = [w.group(k) for k in range(5, 14)]
            row = {"date": d, "time": _clock12(h, mi, ap), "wvht_ft": _num(vals[0]), "swh_ft": _num(vals[1]),
                   "swp_s": _num(vals[2]), "swd": vals[3], "wwh_ft": _num(vals[4]), "wwp_s": _num(vals[5]),
                   "wwd": vals[6], "steepness": vals[7], "apd_s": _num(vals[8])}
            if row["wvht_ft"] is not None and row["swh_ft"] is not None:
                out["wave_rows"].append(row)
            continue
        r = _ND_ROW.match(line)
        if not r:
            continue
        toks = r.group(2).split()
        if not toks or not re.match(r"^(?:[NSEW]{1,3}|-|\d)", toks[0]):
            continue
        tm = None
        for nxt in lines[i + 1:i + 3]:
            if nxt.strip():
                tm = _ND_TIME.match(nxt)
                break
        row = {"date": r.group(1), "time": _clock12(*tm.groups()) if tm else None, "complete": len(toks) >= 13}
        for name, tok in zip(_ND_COLS, toks):
            row[name.lower()] = tok if name in ("WDIR", "MWD") else _num(tok)
        if row.get("wdir") == "-":
            row["wdir"] = None
        # a row needs at least a plausible wind speed to be kept
        if isinstance(row.get("wspd"), float) or len(toks) >= 3:
            out["rows"].append(row)

    def _mx(rows, key):
        v = [x[key] for x in rows if isinstance(x.get(key), (int, float))]
        return max(v) if v else None
    out["rows_max_wspd_kt"] = _mx(out["rows"], "wspd")
    out["rows_max_gst_kt"] = _mx(out["rows"], "gst")
    out["rows_max_wvht_ft"] = _mx(out["rows"], "wvht")
    out["wave_rows_max_swh_ft"] = _mx(out["wave_rows"], "swh_ft")
    out["wave_rows_max_wvht_ft"] = _mx(out["wave_rows"], "wvht_ft")
    return out


# --------------------------------------------------------------------------
# NWPS river gauge page (BOGW1)
# --------------------------------------------------------------------------

_MONTHS = {m: i + 1 for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}


def parse_river_gauge(text):
    """NWPS gauge page -> observed stage and time, thresholds, alerts.

    ``observed_ft`` is the hydrograph's "Latest observed value" (or, on the
    late-2026 layout, the "Latest Value" stage in the datum table).
    ``chart_flags_ft`` are the values flagged on the hydrograph: the highest
    and lowest points of what is plotted, observed or forecast. A flag at or
    above flood stage therefore means "the plotted window reaches flood
    stage", not "flood stage is forecast"; it cannot say when.

    Two kinds of capture carry no stage at all: the 2023-24 captures of the
    older AHPS page (the hydrograph is an image), and captures taken while the
    NWPS page was still loading.
    """
    t = _flat(text)
    out = {"source": "river_gauge", "gauge": None, "name": None, "page_updated": None,
           "observed_ft": None, "observed_time": None, "observed_tz": None, "latest_value_ft": None,
           "flood_stage_ft": None, "action_ft": None, "minor_ft": None, "moderate_ft": None,
           "major_ft": None, "forecast_issued": None, "chart_flags_ft": [],
           "alerts": [], "page_kind": None, "problems": []}
    m = re.search(r"NWSLI:\s*([A-Z0-9]{5})", t) or re.search(r"\b(BOGW1)\b", t)
    if m:
        out["gauge"] = m.group(1)
    m = re.search(r"(Bogachiel River[A-Za-z ]*?)(?= Last updated| Latest| NWSLI)", t)
    if m:
        out["name"] = m.group(1).strip()
    m = re.search(r"Last updated: ([A-Z][a-z]{2} \d{1,2}, \d{4}, \d{1,2}:\d{2} [AP]M UTC)", t)
    if m:
        out["page_updated"] = m.group(1)
    has_stage_text = "Latest observed value" in t or "Observed (OBS)" in t or "Latest Value" in t
    if "Advanced Hydrologic Prediction Service" in t and not has_stage_text:
        out["page_kind"] = "ahps_image"
    elif not has_stage_text and re.search(r"\bloading\.\.\.", t) and "Last updated" not in t:
        out["page_kind"] = "nwps_loading"
    else:
        out["page_kind"] = "nwps"
    out["alerts"] = sorted(set(re.findall(
        r"\b(Flood Warning|Flood Watch|Flood Advisory|Flash Flood Warning|Flash Flood Watch|Coastal Flood (?:Warning|Watch|Advisory))\b", t[:900])))

    stamp = r"(\d{1,2}:\d{2} [AP]M) ([A-Z]{2,4}) (\d{1,2})-([A-Z][a-z]{2})-(\d{4})"
    m = re.search(r"Latest observed value:\s*(-?\d+(?:\.\d+)?)\s*ft", t)
    if m:
        out["observed_ft"] = _num(m.group(1))
        when = re.search(stamp, t[m.end():m.end() + 90])
        if when:
            try:
                dt = datetime.strptime("%s %s %s %s" % (when.group(3), when.group(4), when.group(5), when.group(1)), "%d %b %Y %I:%M %p")
                out["observed_time"] = dt.strftime("%Y-%m-%dT%H:%M")
                out["observed_tz"] = when.group(2)
            except ValueError:
                pass
    obs = re.search(r"Observed \(OBS\) (\d{1,2})/(\d{1,2})/(\d{4}) (\d{1,2}:\d{2} [AP]M) ?([A-Z]{2,4})?", t)
    if obs and out["observed_time"] is None:
        try:
            dt = datetime.strptime("%s/%s/%s %s" % obs.groups()[:4], "%m/%d/%Y %I:%M %p")
            out["observed_time"] = dt.strftime("%Y-%m-%dT%H:%M")
            out["observed_tz"] = obs.group(5)
        except ValueError:
            pass
    m = re.search(r"Latest Value (-?\d+(?:\.\d+)?) ft (-?\d+(?:\.\d+)?) ft", t)
    if m:
        out["latest_value_ft"] = _num(m.group(2))  # second column is stage; the first is NAVD88 elevation
    if out["observed_ft"] is None:
        if out["latest_value_ft"] is not None:
            out["observed_ft"] = out["latest_value_ft"]
        else:
            m = re.search(r"(-?\d+(?:\.\d+)?) ft ?[❯>]", t)
            if m:
                out["observed_ft"] = _num(m.group(1))

    m = (re.search(r"Flood Stage is ?(?:[A-Z0-9]{5},)? ?(\d+(?:\.\d+)?) ft", t)
         or re.search(r"(?<!Major )(?<!Moderate )Flood Stage:? (\d+(?:\.\d+)?)", t))
    if m:
        out["flood_stage_ft"] = _num(m.group(1))
    for key, pat in (("action_ft", r"Action(?: Stage)?:? (\d+(?:\.\d+)?)(?: ft)?"),
                     ("minor_ft", r"Minor(?: Flooding)?:? (\d+(?:\.\d+)?) ft"),
                     ("moderate_ft", r"Moderate(?: Flooding)?:? (\d+(?:\.\d+)?) ft"),
                     ("major_ft", r"Major(?: Flooding| Flood Stage)?:? (\d+(?:\.\d+)?)(?: ft)?")):
        m = re.search(pat, t)
        if m:
            out[key] = _num(m.group(1))
    if out["flood_stage_ft"] is None and out["minor_ft"] is not None:
        out["flood_stage_ft"] = out["minor_ft"]

    m = re.search(r"Official Forecast \(FCST\) (\d{1,2}/\d{1,2}/\d{4}) (\d{1,2}:\d{2} [AP]M)", t)
    if m:
        try:
            out["forecast_issued"] = datetime.strptime(m.group(1) + " " + m.group(2), "%m/%d/%Y %I:%M %p").strftime("%Y-%m-%dT%H:%M")
        except ValueError:
            pass
    seg = re.search(r"OBSERVED(.{0,260}?)(?:12 am|Site Time|Scale to Flood)", t)
    if seg:
        chart = re.sub(r"Latest observed value:\s*-?\d+(?:\.\d+)?\s*ft|(?:Minor|Action|Moderate|Major):? \d+(?:\.\d+)? ft|Flood Stage is ?(?:[A-Z0-9]{5},)? ?\d+(?:\.\d+)? ft", " ", seg.group(1))
        flags = sorted(set(_num(x) for x in re.findall(r"(\d+\.\d{2}) ft", chart)))
        out["chart_flags_ft"] = flags

    if out["page_kind"] == "ahps_image":
        out["problems"].append("older AHPS page: stage is in an image, not in the text")
    elif out["page_kind"] == "nwps_loading":
        out["problems"].append("page was still loading when captured: no data on it")
    elif out["observed_ft"] is None:
        out["problems"].append("observed stage not found")
    return out


# --------------------------------------------------------------------------
# combining the two text modes of one capture
# --------------------------------------------------------------------------

def merge_parsed(primary, secondary):
    """Fill gaps in ``primary`` from ``secondary`` (same parser, other text mode).

    Scalars are taken from ``secondary`` only when ``primary`` has None; lists
    are taken when ``primary``'s list is empty or shorter. ``problems`` keeps
    only what both readings failed on.
    """
    if not secondary:
        return primary
    if not primary:
        return secondary
    out = dict(primary)
    for k, v in secondary.items():
        if k == "problems":
            continue
        cur = out.get(k)
        if cur is None or cur == {} or cur == "":
            out[k] = v
        elif isinstance(cur, list) and isinstance(v, list) and len(v) > len(cur):
            out[k] = v
        elif isinstance(cur, dict) and isinstance(v, dict) and k == "wind":
            if cur.get("hi_kt") is None and cur.get("category") is None and (v.get("hi_kt") is not None or v.get("category")):
                out[k] = v
    out["problems"] = [p for p in primary.get("problems", []) if p in secondary.get("problems", [])]
    return out
