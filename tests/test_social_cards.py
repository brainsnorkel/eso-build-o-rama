"""Social cards (src/eso_build_o_rama/social_cards.py, bead nww.14).

Each card type is drawn from typical, long and empty data and measured on the
finished image: text stays inside the safe margins and off the art band, stays
above the footer, and every text colour keeps AA contrast with what is behind it.
Page wiring (every page's og:image resolves) is in test_page_render.py.
"""

import sys
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.eso_build_o_rama import social_cards as sc  # noqa: E402

ART = ROOT / "static" / "social-backgrounds"
LONG = "Perfected Slivers of the Null Arca of the Extremely Long Night and Day"

BUILD = {
    "kind": "build",
    "lines": [{"name": "Curative Runeforms", "padded": True}, {"name": "Herald of the Tome", "padded": False},
              {"name": "Soldier of Apocrypha", "padded": False}],
    "role": "Healer", "class_text": "Arcanist", "where": "Kyne's Aegis › Lord Falgravn",
    "sets": ["Perfected Pillager's Profit", "Spell Power Cure"],
    "mythic": {"name": "Spaulder of Ruin", "worn_by": 3, "total": 8},
    "metric": "125.0K", "metric_unit": "HPS", "player": "@Somebody", "players": 8, "reports": 6,
    "update_label": "Update 51", "art": [str(ART / "kynesaegis.png")],
}
LONG_BUILD = dict(
    BUILD,
    lines=[{"name": "Curative Runeforms Extraordinary", "padded": True},
           {"name": "Herald of the Tome and Many Other Things", "padded": False},
           {"name": "Soldier of Apocrypha Supreme", "padded": True}],
    class_text="Arcanist, subclassed with Assassination, Dawn's Wrath and Herald of the Tome",
    where="The Halls of Fabrication › The Refabrication Committee and Friends",
    sets=[LONG, LONG + " Again"],
    mythic={"name": "Velothi Ur-Mage's Amulet of Very Long Names Indeed", "worn_by": 117, "total": 121},
    metric="1.25M", metric_unit="DPS", player="@AVeryLongHandleNameThatGoesOnAndOnAndOn_123456",
    players=12345, reports=6789,
)
AGGREGATED = dict(BUILD, kind="aggregated", where=None,
                  trials=["Ossein Cage", "Lucent Citadel", "Sanity's Edge", "Dreadsail Reef", "Rockgrove",
                          "Kyne's Aegis", "Sunspire"],          # newest first, as the analyzer orders them
                  art=[str(ART / "top-builds.png")])
TRIAL = {
    "kind": "trial", "trial": "Ossein Cage", "builds": 65,
    "bosses": ["Red Witch Gedna Relvel", "Hall of Fleshcraft", "Tortured Ranyu", "Jynorah and Skorkhif",
               "Blood Drinker Thisa", "Overfiend Kazpian"],
    "trash": True,
    "top": {"role": "DPS", "name": "Bone Tyrant / Grave Lord / Living Death",
            "sets": ["Corpseburster", "Perfected Slivers of the Null Arca"],
            "bosses": ["Jynorah and Skorkhif", "Blood Drinker Thisa", "Overfiend Kazpian"], "every": False},
    "update_label": "Update 51", "art": [str(ART / "ossein_cage.png")],
}
SITE = [
    {"kind": "home", "builds": 617, "trials": 14, "update_label": "Update 51",
     "art": [str(ART / "site_banner_characterload1200x250.png")]},
    {"kind": "top_builds", "builds": 20, "trials": 14, "update_label": "Update 51", "art": [str(ART / "top-builds.png")]},
    {"kind": "finder", "builds": 617, "classes": 7, "roles": 3, "update_label": "Update 51",
     "art": [str(ART / f"{n}.png") for n in ("ossein_cage", "lucentcitadel", "sanitysedge")]},
    {"kind": "about", "update_label": "Update 51", "art": [str(ROOT / "static" / "banners" / "about_banner.png")]},
    {"kind": "site", "art": [str(ART / "site_banner_characterload1200x250.png")]},
]
EMPTY = [{"kind": k} for k in sc.RENDERERS] + [
    {"kind": "build", "lines": None, "role": None, "class_text": None, "where": None, "sets": None,
     "mythic": None, "metric": None, "metric_unit": None, "player": None, "players": None,
     "reports": None, "update_label": None, "art": None},
    {"kind": "trial", "trial": None, "builds": None, "bosses": None, "top": None, "art": ["/nonexistent.png"]},
    {"kind": "trial", "trial": "Sunspire", "builds": 0, "bosses": [], "top": {"name": None}, "art": []},
]
MASTERIES = ["Above and Beyond", "An Eye for Exploitation"]
# a real Ossein Cage card whose two-line title, at its largest size, left the
# masteries line 2px short of room; one player used the build, so its mythic
# has no "worn by" (the one-player rule)
TANK = dict(BUILD, lines=[{"name": "Daedric Summoning"}, {"name": "Dark Magic"}, {"name": "Storm Calling"}],
            role="Tank", class_text="Sorcerer", where="Ossein Cage › Blood Drinker Thisa",
            sets=["Perfected Lucent Echoes", "Turning Tide"],
            mythic={"name": "Cryptcanon Vestments", "worn_by": None, "total": None},
            metric="60", metric_unit="CPM", player="@MasteredTank", players=1, reports=2,
            masteries=["Calculated Defense", "Sphere of Influence"], art=[str(ART / "ossein_cage.png")])
CARDS = [BUILD, LONG_BUILD, AGGREGATED, TRIAL] + SITE + EMPTY + [
    dict(BUILD, masteries=MASTERIES, player="@Mastered"),
    dict(LONG_BUILD, masteries=[LONG, LONG], player="@MasteredLong"),
    dict(BUILD, lines=[{"name": "Ardent"}, {"name": "Herald"}, {"name": "Shadow"}], masteries=MASTERIES,
         player="@MasteredOneLine"),
    TANK,
]


def _id(card):
    return f"{card['kind']}-{card.get('trial') or card.get('player') or len(card)}"


@pytest.mark.parametrize("card", CARDS, ids=[_id(c) for c in CARDS])
def test_card_layout(card, tmp_path):
    out = tmp_path / "card.png"
    result = sc.render_card(card, str(out))
    with Image.open(out) as im:
        assert im.size == (1200, 630) and im.format == "PNG" and im.mode == "P"
    audit = sc.audit(result)
    assert audit["text_outside_safe"] == []
    assert audit["art_px_under_text"] == 0
    assert audit["min_contrast"] >= 4.5
    footer_top = sc.BOTTOM - sc.FOOT_LH
    assert result.content_end in (sc.CONTENT_END, sc.BOTTOM)
    for (x0, y0, x1, y1), _colour, text in result.texts:
        if result.content_end == sc.BOTTOM or y0 < footer_top:     # BOTTOM: no footer line
            assert y1 <= result.content_end + 2, f"{text!r} runs into the footer"
    # no text box overlaps another (2px: runs set side by side touch at the join)
    boxes = [t.box for t in result.texts]
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            assert a[2] - 2 <= b[0] or b[2] - 2 <= a[0] or a[3] - 2 <= b[1] or b[3] - 2 <= a[1], (a, b)


def test_long_text_is_ellipsized_not_clipped():
    result = sc.render_card(LONG_BUILD)
    texts = [t.text for t in result.texts]
    assert any(t.endswith("…") for t in texts)
    assert all(t.box[2] <= sc.RIGHT + 1 for t in result.texts)


def test_cards_are_deterministic(tmp_path):
    a, b = tmp_path / "a.png", tmp_path / "b.png"
    sc.render_card(BUILD, str(a))
    sc._band.cache_clear()
    sc.render_card(BUILD, str(b))
    assert a.read_bytes() == b.read_bytes()


def test_missing_art_draws_the_header_strip():
    result = sc.render_card(dict(BUILD, art=["/nonexistent.png"]))
    assert not result.has_art and result.band_h == sc.NO_ART_BAND


def test_names_without_glyphs_are_left_out():
    result = sc.render_card(dict(BUILD, player="Дракон 龍"))
    assert all("龍" not in t.text for t in result.texts)
    assert sc.renderable("@Daphnée-Jolibois") and not sc.renderable("龍")


def test_lists_with_and_in_a_name_use_dots():
    assert sc.join_and(["Lokkestiiz", "Yolnahkriin"]) == "Lokkestiiz and Yolnahkriin"
    assert sc.join_and(["Overfiend Kazpian", "Jynorah and Skorkhif"]) == "Overfiend Kazpian · Jynorah and Skorkhif"
    result = sc.render_card(TRIAL)
    label = next(t.text for t in result.texts if t.text.startswith("Most common"))
    assert " and Skorkhif" in label and ", Jynorah" not in label


def test_unknown_kind_raises():
    with pytest.raises(KeyError):
        sc.render_card({"kind": "nope"})


def test_fonts_are_bundled():
    for weight in ("Regular", "Medium", "SemiBold", "Bold"):
        assert (sc.FONTS_DIR / f"Inter-{weight}.ttf").is_file()
    assert "Open Font License" in (sc.FONTS_DIR / "LICENSE.txt").read_text(encoding="utf-8")


def _line_ends(result):
    """The last text run of each line (runs whose vertical centres are within 12px)."""
    lines = []
    for t in sorted(result.texts, key=lambda t: (t.box[1] + t.box[3]) / 2):
        mid = (t.box[1] + t.box[3]) / 2
        if lines and abs(mid - lines[-1][0]) <= 12:
            lines[-1][1].append(t)
        else:
            lines.append((mid, [t]))
    return [max(ts, key=lambda t: t.box[2]).text for _, ts in lines]


def test_a_crowded_trial_card_shortens_the_boss_list_cleanly():
    """Too many bosses for two lines and the room: one line ending in an ellipsis,
    never a dangling separator, and nothing in the footer."""
    card = dict(TRIAL, trial="The Halls of Fabrication of the Very Long Name",
                bosses=[f"Boss Supercalifragilistic {i}" for i in range(12)],
                top=dict(TRIAL["top"], name="Curative Runeforms / Herald of the Tome / Soldier of Apocrypha"))
    result = sc.render_card(card)
    ends = _line_ends(result)
    assert not any(t.rstrip().endswith("·") for t in ends), ends
    boss_lines = {t.box[3] for t in result.texts if t.text.startswith("Boss")}
    assert len(boss_lines) == 1
    assert any(t.endswith("…") for t in ends)
    audit = sc.audit(result)
    assert audit["text_outside_safe"] == [] and audit["art_px_under_text"] == 0


def test_dropping_removes_a_whole_group():
    """Too tall: the most optional group goes whole (both of its rows), before
    anything less optional, and nothing dropped is painted."""
    painted = []

    def row(name, h, optional=0):
        return sc.Row(h, lambda y: painted.append(name), 0, optional)

    rows = [row("title", 250), row("a1", 80, 1), row("a2", 80, 1), row("keep", 20)]
    result = sc._compose(sc.Setter(), {"kind": "site", "art": [str(ART / "top-builds.png")]}, rows, None)
    assert result.dropped == 2 and painted == ["title", "keep"]
    painted.clear()
    rows = [row("title", 250), row("a", 60, 1), row("b1", 60, 2), row("b2", 60, 2)]
    result = sc._compose(sc.Setter(), {"kind": "site", "art": [str(ART / "top-builds.png")]}, rows, None)
    assert result.dropped == 2 and painted == ["title", "a"]


def test_a_wrapped_boss_list_has_no_dangling_separator():
    result = sc.render_card(TRIAL)
    mids = sorted((t.box[1] + t.box[3]) / 2 for t in result.texts if t.text in TRIAL["bosses"] + ["Trash"])
    assert mids[-1] - mids[0] > 20                   # the list takes two lines
    assert not any(t.rstrip().endswith("·") for t in _line_ends(result)), _line_ends(result)


def _ends_badly(short: str) -> bool:
    body = short.rstrip("…")
    last = body.split()[-1].lower() if body.split() else ""
    return last in sc._DANGLING or body.endswith(("·", ",", "/"))


def test_shortened_text_never_ends_on_a_joining_word():
    f = sc._font("SemiBold", 24)
    text = "Healer · Dragonknight, subclassed with Animal Companions, Curative Runeforms and Daedric Summoning"
    for w in range(200, int(f.getlength(text)), 7):
        short = sc.ellipsize(text, f, w)
        assert not _ends_badly(short), short


def test_a_lone_joining_word_is_never_what_is_left():
    """When only a joining word or a separator would fit before the ellipsis,
    the text is cut inside the next word instead ("from to…", not "from…")."""
    s = sc.Setter()
    def lines(text, size, w, n):
        return ["".join(t for t, _ in ln) for ln in s.wrap_ellipsized(sc.words(text, sc.Style("Regular", size, sc.TEXT)), w, n)]
    for out in (lines("Elder Scrolls of Supercalifragilisticexpialidocious Online", 32, 200, 2),
                lines("from top-scoring reports by the best", 64, 306, 1),
                lines("/ Tortured Ranyu Hall of Fleshcraft", 64, 265, 1)):
        assert out[-1].endswith("…") and not _ends_badly(out[-1]) and out[-1] != "…", out
    for text in ("The Halls of Fabrication", "from top-scoring reports", "of the Null Arca"):
        for size in (24, 32, 64):
            f = sc._font("Regular", size)
            for w in range(int(f.getlength("M…")) + 1, int(f.getlength(text)), 3):
                short = sc.ellipsize(text, f, w)
                assert f.getlength(short) <= w and short != "…" and not _ends_badly(short), (text, size, w, short)


def test_a_separator_inside_the_last_piece_goes_before_the_ellipsis():
    s = sc.Setter()
    st, dot = sc.Style("Medium", 28, sc.TEXT), sc.Style("Medium", 28, sc.MUTED)
    pieces = [sc.Piece((("Alpha", st), (" ·", dot)), st), sc.Piece((("Beta,", st), (" ·", dot)), st),
              sc.Piece((("Gamma Delta Epsilon", st),), st)]
    out = ["".join(t for t, _ in ln) for ln in s.wrap_ellipsized(pieces, 215, 1)]
    assert out == ["Alpha · Beta…"], out


def test_a_wrapped_text_never_ends_on_a_joining_word():
    """Titles, ledes and boss lists that overflow their lines are cut by
    wrap_ellipsized, under the same rule as ellipsize."""
    s = sc.Setter()
    st = sc.Style("Bold", 48, sc.HEADING)
    text = "Sea of Ghosts / Soldier of Apocrypha and the Lords of the Deep / Herald of the Tome for the Ages"
    cut = 0
    for w in range(300, int(s.font(st).getlength(text)) // 2 + 200, 9):
        lines = s.wrap_ellipsized(sc.words(text, st), w, 2)
        tail = "".join(t for t, _ in lines[-1])
        if tail.endswith("…"):
            cut += 1
            assert not _ends_badly(tail), (w, tail)
    assert cut > 20


def test_a_label_uses_dots_only_for_the_names_it_shows():
    s = sc.Setter()
    st = sc.Style("SemiBold", 26, sc.MUTED)
    bosses = ["Exarchanic Yaseyla", "Archwizard Twelvane and Chimera", "Ansuul the Tormentor"]
    lead = "Most common DPS build on "
    width = s.font(st).getlength(lead + "Exarchanic Yaseyla and 2 more bosses") + 2
    label = s.fit_list(lead, bosses, lambda k: sc.plural(k, "more boss", "more bosses"), st, width)
    assert label == lead + "Exarchanic Yaseyla and 2 more bosses"
    wide = s.fit_list(lead, bosses, lambda k: sc.plural(k, "more boss", "more bosses"), st, 5000)
    assert " · " in wide           # all shown: "and" in a name, so dots


def test_a_strip_of_art_runs_edge_to_edge_in_equal_slices():
    arts = [str(ART / f"{n}.png") for n in ("ossein_cage", "lucentcitadel", "sanitysedge",
                                            "dreadsail_reef", "rockgrove", "kynesaegis")]
    band = sc._band_rgb(arts, 200)
    gaps = [x for x in range(sc.W) if all(band.getpixel((x, y)) == sc.SURFACE for y in range(0, band.height, 7))]
    runs = []                       # art slices between the white gaps
    start = 0
    for x in gaps + [sc.W]:
        if x > start:
            runs.append(x - start)
        start = x + 1
    assert len(runs) == 6 and max(runs) - min(runs) <= 1, runs
    assert sc.W - 1 not in gaps


def test_dotted_underline_skips_descenders(monkeypatch):
    s = sc.Setter()
    st = sc.Style("Bold", 60, sc.MUTED, dotted=True)
    dots = []
    real = s.draw.rectangle

    def record(box, **kw):
        dots.append(box)
        return real(box, **kw)

    monkeypatch.setattr(s.draw, "rectangle", record)
    s.draw_runs(100, 300, [("Bone Tyrant gyp", st)])
    ink = Image.new("L", (sc.W, sc.H))
    from PIL import ImageDraw
    ImageDraw.Draw(ink).text((100, 300), "Bone Tyrant gyp", font=s.font(st), fill=255, anchor="ls")
    assert dots
    for x0, y0, x1, y1 in dots:
        assert ink.crop((x0, y0, x1 + 1, y1 + 1)).getbbox() is None, (x0, y0)


def test_build_columns_end_on_one_baseline():
    """The stats column's last line sits level with the last set row."""
    result = sc.render_card(BUILD)
    pop = next(t for t in result.texts if t.text.startswith("8 players"))
    mythic = next(t for t in result.texts if t.text.startswith("Spaulder"))
    assert abs(pop.box[3] - mythic.box[3]) <= 3, (pop.box, mythic.box)


def test_short_cards_give_the_room_to_the_art():
    """Text ends about the same distance above the footer on every card (the
    band takes what the content leaves); the site card, which has no footer
    line, runs its text down to the safe margin instead."""
    for card in SITE + [BUILD, TRIAL, dict(SITE[0], kind="updates", updates=4, scope="from Update 48 to Update 51")]:
        result = sc.render_card(card)
        assert result.band_h < sc.BAND_MAX, card["kind"]
        body = [t for t in result.texts if result.content_end == sc.BOTTOM or t.box[1] < sc.BOTTOM - sc.FOOT_LH]
        last = max(t.box[3] for t in body)
        assert result.content_end - last <= sc.BAND_STEP + 12, (card["kind"], last)


def test_a_card_without_a_footer_line_leaves_no_empty_strip():
    site = sc.render_card(SITE[-1])
    assert site.content_end == sc.BOTTOM
    assert max(t.box[3] for t in site.texts) >= sc.BOTTOM - sc.BAND_STEP - 12
    labelled = sc.render_card(dict(SITE[-1], update_label="Update 51"))   # a footer: the usual end
    assert labelled.content_end == sc.CONTENT_END
    assert [t.text for t in labelled.texts if t.box[1] >= sc.BOTTOM - sc.FOOT_LH] == ["Update 51"]


def test_a_card_titled_with_the_site_names_it_once(monkeypatch):
    """The site card's title is the site's name and About's contains it, so
    neither the footer nor the no-art header strip repeats it. Counted from
    the drawing calls: the strip's name is not a text box."""
    from PIL import ImageDraw
    drawn = []
    real = ImageDraw.ImageDraw.text
    def record(self, xy, text, *a, **kw):
        drawn.append(str(text))
        return real(self, xy, text, *a, **kw)
    monkeypatch.setattr(ImageDraw.ImageDraw, "text", record)
    for card in (SITE[-1], SITE[3]):
        for variant in (card, dict(card, art=[])):
            drawn.clear()
            sc.render_card(variant)
            assert sum("esobuild.com" in d.lower() for d in drawn) == 1, (card["kind"], drawn)
    drawn.clear()
    sc.render_card(dict(SITE[0], art=[]))       # other cards keep the strip's name and the footer
    assert sum("esobuild.com" in d.lower() for d in drawn) == 2, drawn


def test_updates_card():
    card = {"kind": "updates", "updates": 4, "scope": "from Update 48 to Update 51", "update_label": "Update 51",
            "art": [str(ART / "site_banner_characterload1200x250.png")]}
    text = " ".join(" ".join(t.text for t in sc.render_card(card).texts).split())
    assert text.startswith("Updates 4 updates") and "from Update 48 to Update 51." in text


def test_counts_of_one_are_singular():
    runs = [t.text.strip() for t in sc.render_card(dict(SITE[1], builds=1, trials=1)).texts]
    stats = [(runs[i], runs[i + 1]) for i in range(len(runs) - 1) if runs[i].isdigit()]
    assert stats == [("1", "build"), ("1", "trial")]


def test_top_builds_card_names_the_range():
    result = sc.render_card(dict(SITE[1], scope="from Sunspire to Ossein Cage"))
    text = " ".join(t.text for t in result.texts)
    assert "from Sunspire to Ossein Cage." in text and "every trial" not in text


def test_masteries_sit_under_the_class_line():
    """Seen masteries go under the class line; a two-line title keeps them and
    gives up only the divider. Without masteries the card is unchanged."""
    plain = sc.render_card(BUILD)
    result = sc.render_card(dict(BUILD, masteries=MASTERIES))
    shown = [t for t in result.texts if t.text.startswith("Masteries: ")]
    assert [t.text for t in shown] == ["Masteries: Above and Beyond · An Eye for Exploitation"]
    cls = next(t for t in result.texts if t.text == "Healer · Arcanist")
    where = next(t for t in result.texts if t.text.startswith("Kyne"))
    assert cls.box[3] <= shown[0].box[1] and shown[0].box[3] <= where.box[1]
    assert plain.dropped == 0 and result.dropped == 1          # the divider, nothing else
    assert not any("Masteries" in t.text for t in plain.texts)
    one_line = sc.render_card(dict(BUILD, lines=[{"name": "Ardent"}, {"name": "Herald"}, {"name": "Shadow"}],
                                   masteries=MASTERIES))
    assert one_line.dropped == 0 and any(t.text.startswith("Masteries: ") for t in one_line.texts)


def test_a_two_line_title_shrinks_before_the_masteries_go():
    """The masteries line is never dropped for want of room: the alt names the
    masteries, so the card must too. A title that leaves too little room steps
    down a size, and only the divider goes."""
    result = sc.render_card(TANK)
    assert [t.text for t in result.texts if t.text.startswith("Masteries: ")] == \
        ["Masteries: Calculated Defense and Sphere of Influence"]
    assert result.dropped == 1                                  # the divider
    title = [t for t in result.texts if t.text.startswith(("Daedric", "Dark", "Storm"))
             and t.box[1] < 300]
    assert {t.text for t in title} >= {"Daedric Summoning", "Storm Calling"}
    assert len({t.box[1] for t in title if t.text in ("Daedric Summoning", "Storm Calling")}) == 2
    plain = sc.render_card(dict(TANK, masteries=[]))             # no masteries: the title keeps its size
    assert max(t.box[3] - t.box[1] for t in plain.texts if t.text == "Daedric Summoning") >= \
        max(t.box[3] - t.box[1] for t in title if t.text == "Daedric Summoning")
