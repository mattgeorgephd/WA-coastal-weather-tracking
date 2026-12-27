"""One fixture per page type: the text pdftotext gives for a public page capture."""

from conftest import LIGHT_WIND_BAR, LOADING_RIVER, fixture_text

from fishable_days import captures, parsers


def parse(name, source):
    parsed, _first_only = captures.parse_capture_text(source, fixture_text(name, "plain"), fixture_text(name, "layout"))
    return parsed


def test_marine_forecast_page():
    p = parse("20251210_090025 AM_NOAA_Forecast.pdf", "forecast")
    assert p["zone_id"] == "PZZ150"
    assert p["last_update"] == "205 AM PST Wed Dec 10 2025"
    assert p["headlines"] == ["Gale Warning", "Small Craft Advisory"]
    assert p["problems"] == []
    first = p["periods"][0]
    assert first["label"] == "Today"
    # "SW wind 10 to 15 kt, rising to 15 to 20 kt this afternoon. Seas 9 to 11 ft."
    assert [(w["dir"], w["lo"], w["hi"]) for w in first["wind"]] == [("SW", 10, 15), ("SW", 15, 20)]
    assert (first["wind_first_dir"], first["wind_max_kt"]) == ("SW", 20)
    assert first["seas"] == [{"lo": 9, "hi": 11}]
    assert [(c["dir"], c["ft"], c["period_s"]) for c in first["wave_detail"]] == [("SW", 8, 9), ("W", 11, 11)]
    assert [x["label"] for x in p["periods"][:4]] == ["Today", "Tonight", "Thu", "Thu Night"]


def test_bar_report_page_with_a_restriction():
    p = parse("20251210_090016 AM_Quillayute_River_Bar_Report.pdf", "bar")
    assert p["page"] == "barcams"
    assert p["status"] == "Restricted"
    assert p["restrictions"] == "Recreational:30 / Uninspected Passenger Vessels:30"
    assert p["obs_datetime"] == "2025-12-10T07:46:07"
    assert (p["wind"]["lo_kt"], p["wind"]["hi_kt"], p["wind"]["dir"]) == (5, 5, "S")
    # "MAIN CHANNEL AND BUOY LINE 8 TO 10 FEET OCCASIONAL 12 FOOT"
    assert (p["channel_buoy_hi_ft"], p["channel_buoy_occasional_hi_ft"], p["mouth_hi_ft"]) == (10, 12, 4)
    assert p["conditions"].startswith("IN THE MOUTH 2 TO 4 FEET")
    assert p["problems"] == []


def test_bar_report_page_with_light_and_variable_wind():
    p = parse(LIGHT_WIND_BAR, "bar")
    assert p["status"] == "No Restrictions" and p["restrictions"] == "No Restrictions"
    assert p["wind"]["category"] == "LIGHT/VARIABLE" and p["wind"]["hi_kt"] is None
    assert p["channel_buoy_hi_ft"] == 4
    assert p["problems"] == []


def test_all_bars_page_row_for_the_quillayute_bar():
    p = parse("20251210_090026 AM_Coastal_Bar_Reports.pdf", "allbars")
    assert p["page"] == "allbars"
    assert p["status"] == "Restricted"
    assert p["obs_datetime"] == "2025-12-10T07:46:07"
    assert (p["wind"]["hi_kt"], p["wind"]["dir"], p["channel_buoy_hi_ft"]) == (5, "S", 10)


def test_buoy_page():
    p = parse("20251210_090012 AM_Cape_Elizabeth_Buoy.pdf", "buoy")
    assert p["station"] == "46041"
    assert p["obs_gmt"] == "2025-12-10T16:30Z"
    assert (p["wdir"], p["wspd_kt"], p["gst_kt"]) == ("SW", 21.4, 27.2)
    assert (p["swh_ft"], p["wave_wvht_ft"], p["wwh_ft"]) == (7.9, 11.2, 7.5)
    assert len(p["rows"]) == 12 and len(p["wave_rows"]) == 21  # the tables come from the -layout text
    assert p["rows_max_gst_kt"] == 29.1
    assert p["problems"] == []


def test_buoy_tables_need_the_layout_text():
    plain_only = parsers.parse_ndbc_station(fixture_text("20251210_090012 AM_Cape_Elizabeth_Buoy.pdf", "plain"))
    assert plain_only["wave_rows"] == [] and plain_only["wspd_kt"] == 21.4


def test_destruction_island_station_page():
    p = parse("20251210_090006 AM_DI_Station.pdf", "di")
    assert p["station"] == "DESW1"
    assert p["obs_gmt"] == "2025-12-10T16:00Z"
    assert (p["wspd_kt"], p["gst_kt"]) == (22.0, 26.0)
    assert p["swh_ft"] is None  # a shore station: no waves
    assert p["rows_max_wspd_kt"] == 31.0
    assert p["problems"] == []


def test_river_gauge_page_with_a_flood_warning():
    p = parse("20251210_090031 AM_Bogachiel_River.pdf", "river")
    assert p["page_kind"] == "nwps" and p["gauge"] == "BOGW1"
    assert p["observed_ft"] == 35.5
    assert (p["observed_time"], p["observed_tz"]) == ("2025-12-10T08:30", "PST")
    assert p["flood_stage_ft"] == 37.0
    assert p["alerts"] == ["Flood Warning"]
    assert p["problems"] == []


def test_river_page_captured_while_still_loading():
    p = parse(LOADING_RIVER, "river")
    assert p["page_kind"] == "nwps_loading" and p["observed_ft"] is None
    assert p["problems"] == ["page was still loading when captured: no data on it"]


def test_pages_as_they_looked_at_the_start_of_the_2026_season():
    fc = parse("20261130_090538 PM_NOAA_Forecast.pdf", "forecast")
    assert fc["zone_id"] == "PZZ150" and fc["periods"][0]["wind_max_kt"] is not None and fc["problems"] == []
    bar = parse("20261130_090531 PM_Quillayute_River_Bar_Report.pdf", "bar")
    assert bar["status"] in ("Restricted", "No Restrictions") and bar["obs_datetime"] and bar["problems"] == []
    buoy = parse("20261130_090537 PM_Cape_Elizabeth_Buoy.pdf", "buoy")
    assert buoy["station"] == "46041" and buoy["wspd_kt"] is not None and buoy["swh_ft"] is not None
    di = parse("20261130_090533 PM_DI_Station.pdf", "di")
    assert di["station"] == "DESW1" and di["wspd_kt"] is not None
    river = parse("20261130_090536 PM_Bogachiel_River.pdf", "river")
    assert river["page_kind"] == "nwps" and river["observed_ft"] is not None and river["problems"] == []


def test_merge_takes_gaps_from_the_second_reading():
    a = {"x": None, "rows": [], "wind": {"hi_kt": None, "category": None}, "problems": ["p1", "p2"]}
    b = {"x": 3, "rows": [1, 2], "wind": {"hi_kt": 10}, "problems": ["p2"]}
    merged = parsers.merge_parsed(a, b)
    assert merged["x"] == 3 and merged["rows"] == [1, 2] and merged["wind"] == {"hi_kt": 10}
    assert merged["problems"] == ["p2"]  # only what both readings failed on


def test_compass_abbreviations():
    assert [parsers.compass_abbrev(s) for s in ("SOUTHEAST", "South-East", "northwesterly", "se", "up")] == \
        ["SE", "SE", "NW", "SE", None]


# ---------------------------------------------------- bar report: series heights

def heights(text):
    notes = []
    outer = [h for h in parsers._parse_bar_heights(text, notes) if h["where"] != "mouth"]
    top = lambda key: max((h[key] for h in outer if h[key] is not None), default=None)
    return (top("hi_ft"), top("series_hi_ft"), top("occasional_hi_ft")), notes


def test_series_height_in_the_usual_wording_needs_no_note():
    got, notes = heights("MAIN CHANNEL AND BUOY LINE 6-8 FEET ON THE LULL AND 8-10 FEET ON THE SERIES, WINDS 5 KNOTS")
    assert got == (8, 10, None) and notes == []
    got, notes = heights("MAIN CHANNEL AND BUOY LINE IS 6 TO 8 FEET WITH 10 TO 12 FEET ON THE SERIES. WINDS 5 KNOTS")
    assert got == (8, 12, None) and notes == []


def test_series_height_with_a_describing_word_is_read_and_noted():
    # the wording of 1 Dec 2026, which used to lose the series height without a word
    got, notes = heights("IN THE MOUTH 2 TO 4 FEET. MAIN CHANNEL AND BUOY LINE IS 6 TO 8 FEET ON THE LULL "
                         "AND 10 TO 14 FEET STEEP ON THE SERIES. WINDS ARE 10 TO 15 KNOTS OUT OF THE NORTHWEST.")
    assert got == (8, 14, None)
    assert notes == ["series height read from unusual wording, check it: '10 TO 14 FEET STEEP ON THE SERIES'"]
    got, notes = heights("MAIN CHANNEL 16 TO 18 FEET WITH 18-TO-20-FOOT BREAKS ON THE SERIES. BUOY LINE 16 TO 18 FEET.")
    assert got == (18, 20, None) and len(notes) == 1


def test_breaks_on_the_series_without_a_height_is_not_a_series_height():
    got, notes = heights("MAIN CHANNEL 14 TO 16 FEET WITH BREAKS ON THE SERIES. BUOY LINE 16 TO 18 FEET. WINDS 20 KNOTS")
    assert got == (18, None, None) and notes == []


def test_words_before_each_height():
    got, notes = heights("MAIN CHANNEL AND BUOY LINE ON THE LULL 10-12 FEET ON THE SERIES 12-14 FEET "
                         "OCCASIONAL 16 FEET BREAKS. WINDS OUT OF THE SOUTH 20-25 KNOTS.")
    assert got == (12, 14, 16) and notes == []


def test_a_series_height_that_cannot_be_told_apart_is_reported():
    got, notes = heights("MAIN CHANNEL AND BUOY LINE IS 6 TO 8 FEET ON THE LULL AND 10 TO 14 FEET "
                         "CLOSING OUT ON THE SERIES. WINDS 5 KNOTS")
    assert got[1] is None
    assert len(notes) == 1 and notes[0].startswith("the report mentions the series, but no height could be read")


def test_bar_report_page_of_1_dec_2026():
    p = parse("2026-12-01_090038_Quillayute_River_Bar_Report.pdf", "bar")
    assert p["status"] == "Restricted"
    assert p["restrictions"] == "Recreational:40 / Uninspected Passenger Vessels:40"
    assert p["obs_datetime"] == "2026-12-01T07:39:43"
    assert (p["wind"]["hi_kt"], p["wind"]["dir"]) == (15, "NW")
    assert (p["channel_buoy_hi_ft"], p["channel_buoy_series_hi_ft"]) == (8, 14)
    assert p["problems"] == ["series height read from unusual wording, check it: '10 TO 14 FEET STEEP ON THE SERIES'"]


# ---------------------------------------------------- bar report: the wind sentence

NINE_AM_3_DEC_2026 = ("IN THE MOUTH 2 TO 4 FEET WITH WIND CHOP. MAIN CHANNEL AND BOUY LINE 4 TO 6 FEET WITH "
                      "OCCASIONAL 8 FOOT STEEP. WINDS 10 TO 15 KNOTS OUT OF THE SOUTHEAST. VISIBILITY IS 5 "
                      "NAUTICAL MILES. RESTRICTIONS 16 RECREATIONAL / 0 UNINSPECTED PASANGER VESSELS")
ELEVEN_AM_3_DEC_2026 = ("IN THE MOUTH 2 TO 4 FEET WIND CHOOP. MAIN CHANNEL AND BUOY LINE 4 TO 6 FEET OCCASIONAL "
                        "STEEP. WINDS ARE 10 TO 15 KNOTS FROM THE SOUTHEAST. VISIBILITY IS 5 NAUTICAL MILES. "
                        "RESTRICTIONS NONE.")


def wind(text):
    problems = []
    w = parsers._parse_bar_wind(text, problems)
    return (w["lo_kt"], w["hi_kt"], w["dir"], w["category"]), problems


def mouth(text):
    return [h["hi_ft"] for h in parsers._parse_bar_heights(text) if h["where"] == "mouth"]


def test_wind_chop_in_the_mouth_sentence_is_not_the_wind():
    # both reports of 3 Dec 2026: the first WIND describes the sea, and MAIN CHANNEL follows it,
    # so the wind sentence further on used to be left unread
    for text in (NINE_AM_3_DEC_2026, ELEVEN_AM_3_DEC_2026):
        assert wind(text) == ((10, 15, "SE", None), [])
        assert mouth(text) == [4]
    assert heights(NINE_AM_3_DEC_2026) == ((6, None, 8), [])
    assert heights(ELEVEN_AM_3_DEC_2026) == ((6, None, None), [])


def test_wind_chop_at_the_end_of_the_heights():
    # the wording of 11 Jan 2026
    text = ("IN THE MOUTH IS 2 TO 4 FEET. MAIN CHANNEL AND BUOY LINE IS 6 TO 8 FEET WITH OCCASIONAL 10 FOOT "
            "WIND CHOP. WINDS ARE 25 TO 30 KNOTS FROM THE SOUTHWEST. VISIBILITY IS 5 NAUTICAL MILES.")
    assert wind(text) == ((25, 30, "SW", None), [])
    assert heights(text) == ((8, None, 10), [])


def test_other_words_for_a_sea_raised_by_the_wind():
    for sea in ("WIND WAVES", "WIND WAVE", "WIND SWELL", "WIND-DRIVEN SWELL", "WIND DRIVEN CHOP", "WIND BLOWN SEAS",
                "WIND GENERATED WAVES", "WIND CHOPPY", "WINDS CHOP"):
        text = "IN THE MOUTH 2 TO 4 FEET WITH %s. MAIN CHANNEL AND BUOY LINE 4 TO 6 FEET. WINDS 20 KT FROM THE WEST." % sea
        assert wind(text) == ((20, 20, "W", None), []), sea
        assert heights(text) == ((6, None, None), []) and mouth(text) == [4], sea


def test_heights_written_after_the_sea_words_are_read():
    text = "IN THE MOUTH WIND CHOP 1 TO 2 FEET. MAIN CHANNEL AND BUOY LINE WIND WAVES 4 TO 6 FEET. WINDS 10 KNOTS FROM THE WEST."
    assert wind(text) == ((10, 10, "W", None), [])
    assert heights(text) == ((6, None, None), []) and mouth(text) == [2]


def test_the_wind_sentence_is_found_after_a_word_that_is_not_known_and_noted():
    text = "IN THE MOUTH 2 TO 4 FEET WITH A WIND SLOP. MAIN CHANNEL AND BUOY LINE 4 TO 6 FEET. WINDS ARE LIGHT AND VARIABLE."
    assert wind(text) == ((None, None, None, "LIGHT/VARIABLE"),
                          ["wind read from a later sentence, check it: 'WIND SLOP' gave no speed"])
    text = "IN THE MOUTH 2 TO 4 FEET WIND CHPO. MAIN CHANNEL 4 TO 6 FEET. BUOY LINE 6 TO 8 FEET. WINDS 15-20 KTS OUT OF THE SOUTH."
    assert wind(text) == ((15, 20, "S", None), ["wind read from a later sentence, check it: 'WIND CHPO' gave no speed"])
    assert heights(text) == ((8, None, None), []) and mouth(text) == [4]
    # where no location name stands between the two, they are one sentence to the parser: no note
    assert wind("MAIN CHANNEL 4 TO 6 FEET WITH A WIND SLOP. WINDS 15-20 KTS OUT OF THE SOUTH.") == ((15, 20, "S", None), [])


def test_a_height_is_not_read_as_a_wind_speed():
    # a range without units is a wind speed only where it is not a height in feet
    assert wind("WINDS 10-15 FROM THE SOUTH. VISIBILITY 5 NAUTICAL MILES") == ((10, 15, "S", None), [])
    assert wind("WINDS 10 TO 15. VISIBILITY 5 NAUTICAL MILES") == ((10, 15, None, None), [])
    assert wind("IN THE MOUTH WIND SLOP 2 TO 4 FEET. MAIN CHANNEL 4 TO 6 FEET. VISIBILITY 5 NAUTICAL MILES") == \
        ((None, None, None, None), [])
    assert wind("WINDS LIGHT. SEAS 12 TO 14 FEET. VISIBILITY 5 NAUTICAL MILES") == ((None, None, None, "LIGHT/VARIABLE"), [])


def test_a_report_without_a_wind_sentence_says_so():
    for text in ("IN THE MOUTH 2 TO 4 FEET WITH WIND CHOP. MAIN CHANNEL AND BUOY LINE 4 TO 6 FEET. VISIBILITY IS 5 NAUTICAL MILES.",
                 "IN THE MOUTH 2 TO 4 FEET. MAIN CHANNEL AND BUOY LINE 4 TO 6 FEET. WINDS OUT OF THE SOUTH. VISIBILITY IS 5 NAUTICAL MILES."):
        out = parsers._read_bar_block("12/3/2026 7:41:04 Restricted " + text, parsers._bar_result("Quillayute River Bar"))
        assert out["channel_buoy_hi_ft"] == 6 and out["problems"] == ["wind not parsed"], text


def test_bar_report_page_of_3_dec_2026():
    p = parse("2026-12-03_090039_Quillayute_River_Bar_Report.pdf", "bar")
    assert p["status"] == "Restricted"
    assert p["restrictions"] == "Recreational:16 / Uninspected Passenger Vessels:0"
    assert p["obs_datetime"] == "2026-12-03T07:41:04"
    assert p["conditions"] == NINE_AM_3_DEC_2026
    assert (p["wind"]["lo_kt"], p["wind"]["hi_kt"], p["wind"]["dir"]) == (10, 15, "SE")
    assert p["wind"]["text"] == "WINDS 10 TO 15 KNOTS OUT OF THE SOUTHEAST"
    assert (p["channel_buoy_hi_ft"], p["channel_buoy_series_hi_ft"], p["channel_buoy_occasional_hi_ft"]) == (6, None, 8)
    assert p["mouth_hi_ft"] == 4
    assert p["problems"] == []


# ------------------------------------- bar report: a speed in knots without the word WIND

NINE_AM_4_DEC_2026 = ("IN THE MOUTH 2 TO 4 FEET. MAIN CHANNEL AND BUOY LINE 4 TO 6 FEET, 8 TO 10 FEET ON THE SERIES.5 TO 10 "
                      "KNOTS EAST. VISIBILITY 6 NAUTICAL MILES. RESTRICTIONS 26 RECREATIONAL / 26 UNINSPECTED PASSENGER "
                      "VESSEL.")
NO_WORD = "wind read from a speed in knots without the word WIND, check it: '%s'"


def test_a_speed_in_knots_without_the_word_wind_is_read_and_noted():
    # the report of 4 Dec 2026 never says WIND; until then every report had
    assert wind(NINE_AM_4_DEC_2026) == ((5, 10, "E", None), [NO_WORD % "5 TO 10 KNOTS EAST"])
    assert heights(NINE_AM_4_DEC_2026) == ((6, 10, None), []) and mouth(NINE_AM_4_DEC_2026) == [4]
    text = "MAIN CHANNEL AND BUOY LINE 4 TO 6 FEET. 20 KTS NW GUSTING 30. VISIBILITY 6 NAUTICAL MILES."
    problems = []
    w = parsers._parse_bar_wind(text, problems)
    assert (w["lo_kt"], w["hi_kt"], w["dir"], w["gust_kt"]) == (20, 20, "NW", 30)
    assert problems == [NO_WORD % "20 KTS NW GUSTING 30"]


def test_without_the_word_wind_the_direction_may_stand_before_the_speed():
    text = ("IN THE MOUTH 1-3 FEET, MAIN CHANNEL AND BUOY LINE 6-8 FEET ON THE LULL AND 8-10 FEET ON THE SERIES, "
            "OUT OF THE SOUTH AT 10-15 KNOTS, VISIBILITY OF 2 NAUTICAL MILES.")
    assert wind(text) == ((10, 15, "S", None), [NO_WORD % "10-15 KNOTS"])
    assert heights(text) == ((8, 10, None), [])
    # a single letter before the speed is not taken for a direction
    assert wind("MAIN CHANNEL 4 TO 6 FEET W/ BREAKS, 10 KNOTS. VISIBILITY 5 NAUTICAL MILES")[0] == (10, 10, None, None)


def test_a_speed_in_knots_ends_the_heights_of_a_location():
    # with a space after the full stop, "5 TO 10" used to be taken for a second, larger height
    text = ("IN THE MOUTH 2 TO 4 FEET. MAIN CHANNEL AND BUOY LINE 4 TO 6 FEET, 8 TO 10 FEET ON THE SERIES. 15 TO 20 "
            "KNOTS EAST. VISIBILITY 6 NAUTICAL MILES.")
    assert heights(text) == ((6, 10, None), [])
    assert wind(text)[0] == (15, 20, "E", None)


def test_what_is_not_taken_for_the_wind_without_the_word():
    # a gust alone, a range without knots, and a report with no speed at all stay unread
    for text in ("MAIN CHANNEL AND BUOY LINE 4 TO 6 FEET. GUSTS TO 25 KNOTS. VISIBILITY 6 NAUTICAL MILES.",
                 "IN THE MOUTH 6-8 WITH BREAKS, MAIN CHANNEL AND BUOY LINE 12-14, 30-35 OUT THE SOUTH, VISIBILITY IS 1 NAUTICAL MILE.",
                 "IN THE MOUTH 2 TO 4 FEET. MAIN CHANNEL AND BUOY LINE 4 TO 6 FEET. VISIBILITY 6 NAUTICAL MILES."):
        assert wind(text) == ((None, None, None, None), []), text
    # where the report says WIND, that sentence is read as before and nothing is noted
    assert wind("MAIN CHANNEL 4 TO 6 FEET. WINDS ARE 10 TO 15 KNOTS OUT OF THE SOUTHEAST. VISIBILITY 5 NAUTICAL MILES") == \
        ((10, 15, "SE", None), [])


def test_bar_report_page_of_4_dec_2026():
    p = parse("2026-12-04_090032_Quillayute_River_Bar_Report.pdf", "bar")
    assert p["status"] == "Restricted"
    assert p["restrictions"] == "Recreational:26 / Uninspected Passenger Vessels:26"
    assert p["obs_datetime"] == "2026-12-04T07:40:18"
    assert p["conditions"] == NINE_AM_4_DEC_2026
    assert (p["wind"]["lo_kt"], p["wind"]["hi_kt"], p["wind"]["dir"]) == (5, 10, "E")
    assert (p["channel_buoy_hi_ft"], p["channel_buoy_series_hi_ft"], p["channel_buoy_occasional_hi_ft"]) == (6, 10, None)
    assert p["mouth_hi_ft"] == 4
    assert p["problems"] == [NO_WORD % "5 TO 10 KNOTS EAST"]


# 9 Dec 2026: the wind with its gust after it. The 20 was taken for the gust and no wind was left.
NINE_AM_9_DEC_2026 = ("IN THE MOUTH 4 TO 6 FEET. MAIN CHANNEL AND BUOY LINE 8 TO 10 ON THE LULL, 12 TO 14 ON THE SERIES. "
                      "WINDS ARE 20 KNOTS GUSTING TO 30 FROM THE SOUTH. VISIBILITY IS 1 NAUTICAL MILE. RESTRICTIONS ALL "
                      "RECREATIONAL / ALL UNINSPECTED PASSENGER VESSELS.")


def test_a_wind_with_its_gust_after_it():
    assert wind(NINE_AM_9_DEC_2026) == ((20, 20, "S", None), [])
    p = []
    assert parsers._parse_bar_wind(NINE_AM_9_DEC_2026, p)["gust_kt"] == 30
    for text, want, gust in (("WINDS ARE 20 KNOTS GUSTING TO 30 KNOTS FROM THE SOUTH.", (20, 20, "S", None), 30),
                             ("WINDS 15 TO 20 KTS GUSTING 30 OUT OF THE SW.", (15, 20, "SW", None), 30),
                             ("WINDS ARE 20 KNOTS WITH GUSTS UP TO 30 FROM THE SOUTH.", (20, 20, "S", None), 30),
                             # the speed named first still counts as the gust where no other follows
                             ("WINDS OUT OF THE SOUTH AT 20 KNOTS WITH 30 KNOTS OF GUSTS.", (20, 20, "S", None), 30),
                             ("WINDS OUT OF THE SOUTH AT 5 TO 10 KNOTS WITH 20 KNOT GUSTS.", (5, 10, "S", None), 20)):
        assert wind(text) == (want, []), text
        assert parsers._parse_bar_wind(text, [])["gust_kt"] == gust, text


def test_bar_report_page_of_9_dec_2026():
    p = parse("2026-12-09_090005_Quillayute_River_Bar_Report.pdf", "bar")
    assert p["status"] == "Restricted"
    assert p["restrictions"] == "Recreational:ALL / Uninspected Passenger Vessels:ALL"
    assert p["obs_datetime"] == "2026-12-09T07:39:59"
    assert p["conditions"] == NINE_AM_9_DEC_2026
    assert (p["wind"]["lo_kt"], p["wind"]["hi_kt"], p["wind"]["dir"], p["wind"]["gust_kt"]) == (20, 20, "S", 30)
    assert (p["channel_buoy_hi_ft"], p["channel_buoy_series_hi_ft"], p["channel_buoy_occasional_hi_ft"]) == (10, 14, None)
    assert p["mouth_hi_ft"] == 6
    assert p["problems"] == ["height read from a number written without units"]


def test_bar_report_page_of_27_dec_2026_written_in_mixed_case():
    # the whole report, the restrictions cell included, was typed in mixed case that day
    p = parse("2026-12-27_090026_Quillayute_River_Bar_Report.pdf", "bar")
    assert p["status"] == "Restricted"
    assert (p["restriction_recreational"], p["restriction_upv"]) == ("All", "All")
    assert p["restrictions"] == "Recreational:All / Uninspected Passenger Vessels:All"
    assert p["obs_datetime"] == "2026-12-27T08:32:58"
    assert p["conditions"].startswith("In the mouth 2-4 feet. Main channel and buoy line 10-12 feet")
    assert "Vessels:" not in p["conditions"]
    assert (p["wind"]["lo_kt"], p["wind"]["hi_kt"], p["wind"]["dir"]) == (20, 25, "SE")
    assert (p["channel_buoy_hi_ft"], p["channel_buoy_series_hi_ft"], p["channel_buoy_occasional_hi_ft"]) == (12, 16, None)
    assert p["mouth_hi_ft"] == 4
    assert p["problems"] == ["series height read from unusual wording, check it: '14-16 FOOT BREAKS ON THE SERIES'"]
