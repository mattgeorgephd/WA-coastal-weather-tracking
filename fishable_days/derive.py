"""Turn one day's parsed captures into the values of the fishable-days table.

``day`` is a dict of lists, one list per source, each ordered by capture time::

    {"forecast": [...], "bar": [...], "allbars": [...], "buoy": [...], "di": [...], "river": [...]}

where the items are the dicts returned by ``fishable_days.parsers``
(``allbars`` is optional: the all-bars page, used when the single-bar page
was captured with an empty observation).

Every table column has several *candidate rules* in ``RULES``; each is a plain
function ``rule(day) -> value``. ``DEFAULT_RULES`` names the rule that best
reproduced the hand-filled 2025-26 table (see ``tools/validate_2025_26.py`` and
``data/validation/``). The other candidates are kept so the choice can be
re-tested, and so a different convention can be switched on in one place.

Table columns (sheet "LaPush"):

    D E F G   NOAA forecast: max wind kt, direction, "max swell", "max wind wave"
    I J K L N USCG bar report: max wind kt, direction, "max swell", wind wave, restrictions
    O P Q     Cape Elizabeth buoy: wind kt, direction, seas ft
    R S       Destruction Island: wind kt, direction
    T         Bogachiel River at flood level (YES/NO)

H = F + G and M = K + L are formulas in the sheet and are not derived here.

How the 2025-26 table was filled by hand (37 days, Dec 1 to Jan 6), as far as
the captures show. Match counts are days out of 37.

    D   upper bound of the FIRST wind range in the first forecast period;
        later "becoming / rising to" ranges and gusts are not used   36
    E   direction of that first range                                37
    F,G one is the upper bound of the FIRST "Seas" range, the other a
        "Wave detail" height (the largest on 36 days). Which of the two
        went in F and which in G varied: F = Seas, G = detail on 32 days  32, 32
    I,J upper wind bound and direction in the FIRST bar report of the day
        (the 9 am capture); "LIGHT/VARIABLE" as text                 37, 35
    K   main channel / buoy line height in that report, taking the
        "on the series" value when one is given                      34
    N   RESTRICTED if either of the day's reports is restricted      37
    O,P current wind speed and direction on the buoy page            35, 36
    Q   Swell Height (SwH) in the buoy's wave summary: swell only,
        not the significant wave height                              35
    R   current wind speed on the Destruction Island page            37
    T   YES when the stage is at flood stage or the page carries a
        Flood Warning                                                35

So the column headers say MAX, but the hand values are the first-stated
forecast range and a single morning reading, not the day's maximum; and
H = F + G adds a wave component to a "Seas" figure that already includes it.
``DEFAULT_RULES`` reproduces the hand method. The alternative rules
(``period_max``, ``seas_max``, ``wvht_current`` ...) are there for whoever
decides the method should change.
"""

FLOOD_STAGE_FT = 37.0  # Bogachiel River near La Push (BOGW1), NWS minor flood stage

__all__ = ["RULES", "DEFAULT_RULES", "derive_day", "fishable_by_criteria", "FLOOD_STAGE_FT"]


def _first(items):
    return items[0] if items else None


def _last(items):
    return items[-1] if items else None


def _whole(x):
    if isinstance(x, float) and x.is_integer():
        return int(x)
    return x


def _mx(values):
    v = [x for x in values if isinstance(x, (int, float))]
    return _whole(max(v)) if v else None


# ---------------------------------------------------------------- forecast

def _fc_period(day, n=0):
    fc = _first(day.get("forecast") or [])
    if not fc or len(fc.get("periods") or []) <= n:
        return None
    return fc["periods"][n]


def fc_wind_first_period_max(day):
    p = _fc_period(day)
    return p and p["wind_max_kt"]


def fc_wind_first_period_first_entry(day):
    p = _fc_period(day)
    return p["wind"][0]["hi"] if p and p["wind"] else None


def fc_wind_first_period_with_gusts(day):
    p = _fc_period(day)
    return _mx([p["wind_max_kt"], p["gust_kt"]]) if p else None


def fc_wind_two_periods_max(day):
    return _mx([p["wind_max_kt"] for p in (_fc_period(day, 0), _fc_period(day, 1)) if p])


def fc_dir_of_max(day):
    p = _fc_period(day)
    return p and p["wind_max_dir"]


def fc_dir_first(day):
    p = _fc_period(day)
    return p and p["wind_first_dir"]


def fc_seas_max(day):
    """Upper bound of the first period's "Seas" ranges: NWS combined seas."""
    p = _fc_period(day)
    return p and p["seas_max_ft"]


def fc_seas_first(day):
    """Upper bound of the first "Seas" range stated (before any "building to")."""
    p = _fc_period(day)
    return p["seas"][0]["hi"] if p and p["seas"] else None


def fc_seas_two_periods_max(day):
    return _mx([p["seas_max_ft"] for p in (_fc_period(day, 0), _fc_period(day, 1)) if p])


def _detail(day):
    p = _fc_period(day)
    return (p or {}).get("wave_detail") or []


def fc_detail_max(day):
    return _mx([c["ft"] for c in _detail(day)])


def fc_detail_min(day):
    d = [c["ft"] for c in _detail(day)]
    return min(d) if d else None


def fc_detail_first(day):
    d = _detail(day)
    return d[0]["ft"] if d else None


def fc_detail_last(day):
    d = _detail(day)
    return d[-1]["ft"] if d else None


def fc_detail_longest_period(day):
    """Height of the longest-period component: the swell."""
    d = _detail(day)
    return max(d, key=lambda c: (c["period_s"], c["ft"]))["ft"] if d else None


def fc_detail_shortest_period(day):
    """Height of the shortest-period component: the wind wave, when two are listed."""
    d = _detail(day)
    return min(d, key=lambda c: (c["period_s"], -c["ft"]))["ft"] if len(d) > 1 else None


def fc_old_swell_max(day):
    p = _fc_period(day)
    return p and p["swell_max_ft"]


def fc_old_wind_wave_max(day):
    p = _fc_period(day)
    return p and p["wind_wave_max_ft"]


def fc_swell_any_format(day):
    """Swell height: longest-period wave-detail component, or the older "swell" value."""
    v = fc_detail_longest_period(day)
    return v if v is not None else fc_old_swell_max(day)


def fc_wind_wave_any_format(day):
    v = fc_detail_shortest_period(day)
    return v if v is not None else fc_old_wind_wave_max(day)


# -------------------------------------------------------------- bar report

def _bar_reports(day):
    """The day's bar observations in capture order.

    The single-bar page is used; when it was captured with an empty
    observation block, the all-bars page captured the same morning stands in.
    """
    bars = [b for b in (day.get("bar") or []) if b.get("conditions")]
    if not bars:
        bars = [b for b in (day.get("allbars") or []) if b.get("conditions")]
    return bars


def _bar_pick(day, which):
    bars = _bar_reports(day)
    if not bars:
        return []
    return bars[:1] if which == "first" else bars[-1:] if which == "last" else bars


def _bar_wind_value(b):
    w = b.get("wind") or {}
    return w["hi_kt"] if w.get("hi_kt") is not None else w.get("category")


def _bar_wind(day, which):
    vals = [_bar_wind_value(b) for b in _bar_pick(day, which)]
    nums = [v for v in vals if isinstance(v, (int, float))]
    if nums:
        return _whole(max(nums))
    cats = [v for v in vals if v]
    return cats[0] if cats else None


def bar_wind_first(day):
    """Upper wind bound in the first report of the day; text when light/variable or calm."""
    return _bar_wind(day, "first")


def bar_wind_last(day):
    return _bar_wind(day, "last")


def bar_wind_max(day):
    return _bar_wind(day, "all")


def _bar_dir(day, which):
    best = None
    for b in _bar_pick(day, which):
        w = b.get("wind") or {}
        if w.get("hi_kt") is not None and (best is None or w["hi_kt"] > best[0]):
            best = (w["hi_kt"], w.get("dir"))
    return best[1] if best else None


def bar_dir_first(day):
    return _bar_dir(day, "first")


def bar_dir_last(day):
    return _bar_dir(day, "last")


def bar_dir_of_max(day):
    return _bar_dir(day, "all")


def _bar_h(day, which, keys):
    return _mx([b.get(k) for b in _bar_pick(day, which) for k in keys])


_BASE = ("channel_buoy_hi_ft",)
_SERIES = ("channel_buoy_hi_ft", "channel_buoy_series_hi_ft")
_ALL = ("channel_buoy_hi_ft", "channel_buoy_series_hi_ft", "channel_buoy_occasional_hi_ft")


def bar_channel_first(day):
    """Upper bound of the main channel / buoy line range, first report."""
    return _bar_h(day, "first", _BASE)


def bar_channel_last(day):
    return _bar_h(day, "last", _BASE)


def bar_channel_max(day):
    return _bar_h(day, "all", _BASE)


def bar_series_first(day):
    """Main channel / buoy line, first report: the "on the series" height when one is given."""
    return _bar_h(day, "first", _SERIES)


def bar_series_last(day):
    return _bar_h(day, "last", _SERIES)


def bar_series_max(day):
    return _bar_h(day, "all", _SERIES)


def bar_series_occasional_first(day):
    return _bar_h(day, "first", _ALL)


def bar_series_occasional_max(day):
    return _bar_h(day, "all", _ALL)


def bar_anywhere_first(day):
    return _bar_h(day, "first", _BASE + ("mouth_hi_ft",))


def _bar_status(day, which):
    st = [(b.get("status") or "").upper() for b in _bar_pick(day, which)]
    st = [x for x in st if x]
    if not st:
        return None
    if any("CLOS" in x for x in st):  # "COTP Closure": Captain of the Port has closed the bar
        return "CLOSED"
    return "RESTRICTED" if "RESTRICTED" in st else "NO RESTRICTIONS"


def bar_status_any(day):
    """RESTRICTED if any of the day's reports is restricted."""
    return _bar_status(day, "all")


def bar_status_first(day):
    return _bar_status(day, "first")


def bar_status_last(day):
    return _bar_status(day, "last")


def bar_restriction_text(day):
    """Restriction wording of the day's reports, for the cell comment."""
    seen = []
    for b in _bar_pick(day, "all"):
        r = b.get("restrictions")
        if r and r != "No Restrictions" and r not in seen:
            seen.append(r)
    return "; ".join(seen) or None


# ------------------------------------------------------------ NDBC stations

def _st(day, key):
    return _first(day.get(key) or [])


def buoy_wspd_current(day):
    s = _st(day, "buoy")
    return s and _whole(s["wspd_kt"])


def buoy_gst_current(day):
    s = _st(day, "buoy")
    return s and _whole(s["gst_kt"])


def buoy_wspd_max_shown(day):
    s = _st(day, "buoy")
    return _mx([s["wspd_kt"], s["rows_max_wspd_kt"]]) if s else None


def buoy_dir_current(day):
    s = _st(day, "buoy")
    return s and s["wdir"]


def buoy_swh_current(day):
    """Swell Height (SwH) in the wave summary box."""
    s = _st(day, "buoy")
    return s and _whole(s["swh_ft"])


def buoy_wvht_current(day):
    """Significant Wave Height (WVHT): the buoy's combined sea state."""
    s = _st(day, "buoy")
    if not s:
        return None
    return _whole(s["wave_wvht_ft"] if s["wave_wvht_ft"] is not None else s["wvht_ft"])


def buoy_swh_max_shown(day):
    s = _st(day, "buoy")
    return _mx([s["swh_ft"], s["wave_rows_max_swh_ft"]]) if s else None


def buoy_wvht_max_shown(day):
    s = _st(day, "buoy")
    return _mx([s["wave_wvht_ft"], s["wvht_ft"], s["rows_max_wvht_ft"], s["wave_rows_max_wvht_ft"]]) if s else None


def di_wspd_current(day):
    s = _st(day, "di")
    return s and _whole(s["wspd_kt"])


def di_gst_current(day):
    s = _st(day, "di")
    return s and _whole(s["gst_kt"])


def di_wspd_max_shown(day):
    s = _st(day, "di")
    return _mx([s["wspd_kt"], s["rows_max_wspd_kt"]]) if s else None


def di_gst_max_shown(day):
    s = _st(day, "di")
    return _mx([s["gst_kt"], s["rows_max_gst_kt"]]) if s else None


def di_dir_current(day):
    s = _st(day, "di")
    return s and s["wdir"]


# -------------------------------------------------------------------- river

def _river(day):
    return _first(day.get("river") or [])


def river_observed_at_flood(day):
    """YES only when the stage on the page is at or above flood stage."""
    g = _river(day)
    if not g or g.get("observed_ft") is None:
        return None
    return "YES" if g["observed_ft"] >= FLOOD_STAGE_FT else "NO"


def river_observed_or_warning(day):
    """YES when the stage is at flood stage or the page carries a Flood Warning."""
    g = _river(day)
    if not g or g.get("observed_ft") is None:
        return None
    return "YES" if g["observed_ft"] >= FLOOD_STAGE_FT or "Flood Warning" in (g.get("alerts") or []) else "NO"


def river_observed_or_chart_flag(day):
    """YES when the stage or any value flagged on the hydrograph reaches flood stage."""
    g = _river(day)
    if not g or g.get("observed_ft") is None:
        return None
    top = max([g["observed_ft"]] + list(g.get("chart_flags_ft") or []))
    return "YES" if top >= FLOOD_STAGE_FT else "NO"


def none_rule(day):
    return None


RULES = {
    "D": {"first_range": fc_wind_first_period_first_entry, "period_max": fc_wind_first_period_max,
          "period_max_with_gusts": fc_wind_first_period_with_gusts, "two_periods_max": fc_wind_two_periods_max},
    "E": {"first_dir": fc_dir_first, "dir_of_max": fc_dir_of_max},
    "F": {"seas_first": fc_seas_first, "seas_max": fc_seas_max, "detail_max": fc_detail_max,
          "detail_longest_period": fc_detail_longest_period, "detail_first": fc_detail_first,
          "detail_last": fc_detail_last, "swell_any_format": fc_swell_any_format},
    "G": {"detail_max": fc_detail_max, "seas_first": fc_seas_first, "seas_max": fc_seas_max,
          "detail_shortest_period": fc_detail_shortest_period, "detail_first": fc_detail_first,
          "detail_last": fc_detail_last, "wind_wave_any_format": fc_wind_wave_any_format},
    "I": {"first_report": bar_wind_first, "last_report": bar_wind_last, "max_of_reports": bar_wind_max},
    "J": {"first_report": bar_dir_first, "last_report": bar_dir_last, "dir_of_max": bar_dir_of_max},
    "K": {"series_first_report": bar_series_first, "series_last_report": bar_series_last,
          "series_max_of_reports": bar_series_max, "channel_first_report": bar_channel_first,
          "channel_last_report": bar_channel_last, "channel_max_of_reports": bar_channel_max,
          "series_occasional_first_report": bar_series_occasional_first,
          "series_occasional_max_of_reports": bar_series_occasional_max,
          "anywhere_first_report": bar_anywhere_first},
    "L": {"blank": none_rule},
    "N": {"restricted_if_any": bar_status_any, "last_report": bar_status_last, "first_report": bar_status_first},
    "O": {"wspd_current": buoy_wspd_current, "wspd_max_shown": buoy_wspd_max_shown, "gst_current": buoy_gst_current},
    "P": {"wdir_current": buoy_dir_current},
    "Q": {"swh_current": buoy_swh_current, "wvht_current": buoy_wvht_current,
          "swh_max_shown": buoy_swh_max_shown, "wvht_max_shown": buoy_wvht_max_shown},
    "R": {"wspd_current": di_wspd_current, "gst_current": di_gst_current,
          "wspd_max_shown": di_wspd_max_shown, "gst_max_shown": di_gst_max_shown},
    "S": {"wdir_current": di_dir_current},
    "T": {"observed_or_warning": river_observed_or_warning, "observed_at_flood": river_observed_at_flood,
          "observed_or_chart_flag": river_observed_or_chart_flag},
}

# The rule that best reproduced the technician's 2025-26 entries, per column.
# Match counts are in data/validation/column_rules.csv.
DEFAULT_RULES = {
    "D": "first_range", "E": "first_dir", "F": "seas_first", "G": "detail_max",
    "I": "first_report", "J": "first_report", "K": "series_first_report", "L": "blank",
    "N": "restricted_if_any", "O": "wspd_current", "P": "wdir_current", "Q": "swh_current",
    "R": "wspd_current", "S": "wdir_current", "T": "observed_or_warning",
}


def derive_day(day, rules=None):
    """Apply one rule per column. Returns {"D": value, ..., "N_comment": text}."""
    rules = dict(DEFAULT_RULES, **(rules or {}))
    out = {col: RULES[col][name](day) for col, name in rules.items()}
    out["N_comment"] = bar_restriction_text(day)
    return out


def fishable_by_criteria(combined_seas_ft, wind_kt, river_at_flood):
    """The weather clause of the agreement, applied to the numbers given.

    "A day when the combined swell and sea height is 12 feet or less; and the
    wind speed is 25 knots or less; and the Bogachiel River level is less than
    flood stage (37 feet)." Returns True/False, or None if an input is missing.
    The agreement does not say which source supplies the sea height and the
    wind speed, so the caller decides which numbers to pass. The landings
    clause (500 lb or more by one fisher) is not weather and is not handled.
    """
    if isinstance(wind_kt, str):  # "LIGHT/VARIABLE", "CALM"
        wind_kt = 0
    if combined_seas_ft is None or wind_kt is None or river_at_flood is None:
        return None
    return combined_seas_ft <= 12 and wind_kt <= 25 and str(river_at_flood).upper() != "YES"
