from upstream_pipeline.names import parse_facility_name, similarity


def test_parse_strips_plumbing_and_expands_abbreviations():
    p = parse_facility_name("INTAKE 1 - LK ALAN HENRY")
    assert p.text == "LAKE ALAN HENRY"
    assert p.distinctive == {"ALAN", "HENRY"}
    assert p.hint == "lake"


def test_parse_river_hint():
    p = parse_facility_name("MISSISSIPPI RIVER INTAKE")
    assert p.text == "MISSISSIPPI RIVER"
    assert p.hint == "river"


def test_generic_names_are_not_useful():
    assert not parse_facility_name("RAW WATER PS #2").useful
    assert not parse_facility_name("RIVER INTAKE").useful
    assert not parse_facility_name("WELL 7").useful


def test_similarity_requires_identifying_words():
    p = parse_facility_name("MISSISSIPPI RIVER INTAKE")
    assert similarity(p, "Mississippi River") >= 95
    assert similarity(p, "Red River") == 0
    assert similarity(parse_facility_name("RIVER INTAKE"), "Red River") == 0


def test_similarity_with_prefixes_and_typos():
    assert similarity(parse_facility_name("CRMWA LAKE MEREDITH"), "Lake Meredith") >= 85
    assert similarity(parse_facility_name("LK MEREDTH INTAKE"), "Lake Meredith") >= 80
    assert similarity(parse_facility_name("LAKE HAVASU - NEAR WHITSETT INTAKE"), "Lake Havasu") >= 85


def test_partial_feature_names_score_lower():
    p = parse_facility_name("NORTH FORK CACHE LA POUDRE")
    full = similarity(p, "North Fork Cache la Poudre River")
    partial = similarity(p, "Cache Creek")
    assert full > partial


def test_ids_and_noise_words_are_ignored():
    p = parse_facility_name("KENSICO RESERVOIR (30573 MG) DEL17")
    assert p.distinctive == frozenset({"KENSICO"})
    assert similarity(parse_facility_name("NEW CROTON RESERVOIR"), "New Croton Reservoir") >= 95
    hill = parse_facility_name("HILL RESERVOIR (900MG)")
    assert hill.distinctive == frozenset({"HILL"})
    assert similarity(hill, "Hill Reservoir") > similarity(hill, "Hillview Reservoir")


def test_clipped_words_match_weakly():
    amer = similarity(parse_facility_name("AMER RIVER LAB TAP"), "American River")
    assert 82 <= amer < 88  # good enough nearby, not for the long-range search
    assert similarity(parse_facility_name("LANIER FP INTAKE"), "Lake Sidney Lanier") >= 82
    assert similarity(parse_facility_name("HANDCOX SWTP / LAKE TRAVIS"), "Lake Travis") >= 95


def test_extra_words_in_facility_names_dont_block_a_match():
    assert similarity(parse_facility_name("LOCH RAVEN (BALTIMORE PIPE)"), "Loch Raven Reservoir") >= 95
    assert similarity(parse_facility_name("SUSQUEHANNA (BALTIMORE PIPE)"), "Susquehanna River") >= 95
    assert similarity(parse_facility_name("MISSISSIPPI RIVER"), "Mississippi Lake") < 82
    assert similarity(parse_facility_name("EL CAPITAN RESERVOIR"), "El Capitan Lake") >= 95
