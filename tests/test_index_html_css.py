"""Plan-11 review remediation step 25: five successive editors of
index.html left CSS drift -- `class="badge amber"` and `class="card"`
referenced rules that were never defined (`--amber` is a CSS variable, not
a class; only `.narr-card`/`.thesis-card` exist), so the "weakening"
sector-quadrant pill and the held-pullback cards rendered unstyled.
Acceptance: every `class="..."` in index.html resolves to a defined rule."""
from __future__ import annotations

import re
from pathlib import Path

INDEX_HTML = (
    Path(__file__).resolve().parent.parent
    / "screener" / "web" / "static" / "index.html"
)
RECO_HTML = INDEX_HTML.parent / "reco.html"


def _defined_css_classes(html: str) -> set[str]:
    style = re.search(r"<style>(.*?)</style>", html, re.S).group(1)
    return set(re.findall(r"\.([A-Za-z][\w-]*)(?=[\s.,{:])", style))


def _used_class_tokens(html: str) -> set[str]:
    """Every token inside a literal `class="..."` attribute, with any JS
    template-literal interpolation (`${...}`) stripped out first -- the
    static portions (e.g. "badge" in `class="badge ${cls}"`) are still
    checked; only the truly dynamic portion is skipped."""
    tokens: set[str] = set()
    for raw in re.findall(r'class="([^"]*)"', html):
        # Drop each WHOLE whitespace-delimited token that contains a JS
        # template-literal interpolation (e.g. "a-${esc(...)}") rather
        # than just the "${...}" part -- otherwise a static prefix like
        # "a-" is left dangling as a bogus token.
        static = re.sub(r"\S*\$\{[^}]*\}\S*", "", raw)
        tokens.update(t for t in static.split() if t)
    return tokens


def test_every_static_class_attribute_resolves_to_a_defined_css_rule():
    html = INDEX_HTML.read_text(encoding="utf-8")
    defined = _defined_css_classes(html)
    used = _used_class_tokens(html)
    unresolved = used - defined
    assert not unresolved, f"class(es) with no CSS rule: {sorted(unresolved)}"


def test_sector_quadrant_badge_classes_are_all_defined():
    """The specific step-25 regression: 'weakening' used to map to the
    undefined 'amber' class."""
    html = INDEX_HTML.read_text(encoding="utf-8")
    defined = _defined_css_classes(html)
    m = re.search(r"const quadrantClass = \{([^}]*)\}", html)
    assert m, "quadrantClass map not found"
    values = re.findall(r":\s*'([\w-]+)'", m.group(1))
    assert len(values) == 4
    for v in values:
        assert v in defined, f"quadrant badge class {v!r} has no CSS rule"


def test_legend_flatten_comment_and_sort_list_agree_on_seven_stage_health_metrics():
    """Plan 11 review remediation step 25: `pullback_quality` is a real,
    backend-emitted 7th stage-health metric (rendered in the narrative
    card and consumed by cli.py), but the 6-metric legend, the flatten
    comment, and the sort dropdown all still said six -- the UI was the
    stale side."""
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert "Pullback Quality" in html
    assert "seven stage-health metrics" in html
    assert "six stage-health metrics" not in html
    assert 'value="sh_pullback_quality"' in html
    assert "sh_pullback_quality: sh.pullback_quality" in html


def test_long_term_chip_renders_the_daily_derived_basis_tag():
    """Plan 11 review remediation step 27: the "Long-term" chip must be
    able to self-label as daily-derived (a thin ~400-day fallback
    resampled to monthly, not a genuine long history) rather than always
    presenting as a real long-term read."""
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert "trend_long_basis" in html
    assert "daily-derived" in html
    assert "_chip('Long-term', n.trend_long, n.trend_long_basis)" in html


def test_regime_warning_sits_under_the_regime_controls_not_the_sector_table():
    html = INDEX_HTML.read_text(encoding="utf-8")
    regime_select_pos = html.index('id="regime-override"')
    regime_warning_pos = html.index('id="regime-warning"')
    sector_table_pos = html.index('id="sector-table"')
    assert regime_select_pos < regime_warning_pos < sector_table_pos


def test_every_reco_html_class_attribute_resolves_to_a_defined_css_rule():
    """Same guard as index.html, extended to reco.html because the Tier-1
    action list (specs/recommendation-analyzer-revamp.md) introduced a batch of
    new classes -- .acard/.aline/.axes/.thin/.uncal/.chg and friends. reco.html
    was previously unchecked, so a typo'd class rendered silently unstyled."""
    html = RECO_HTML.read_text(encoding="utf-8")
    defined = _defined_css_classes(html)
    used = _used_class_tokens(html)
    unresolved = used - defined
    assert not unresolved, f"class(es) with no CSS rule: {sorted(unresolved)}"


def test_reco_call_classes_and_order_are_all_styled():
    """Every call in CALL_ORDER must have a badge class, and every badge class
    must resolve to a real rule -- otherwise a whole action group renders
    unstyled or, worse, renders nowhere."""
    html = RECO_HTML.read_text(encoding="utf-8")
    defined = _defined_css_classes(html)
    order = re.search(r"const CALL_ORDER = \[(.*?)\];", html, re.S).group(1)
    calls = re.findall(r"'([^']+)'", order)
    assert len(calls) == 11, calls

    cls_map = re.search(r"const CALL_CLASS = \{(.*?)\};", html, re.S).group(1)
    mapped = dict(re.findall(r"'([^']+)':'(\w+)'", cls_map))
    for call in calls:
        assert call in mapped, f"{call!r} has no CALL_CLASS badge class"
        assert mapped[call] in defined, f"badge class {mapped[call]!r} has no CSS rule"


def test_reco_tier1_sits_above_the_detailed_view_disclosure():
    """The action list is the above-the-fold surface; the metrics table must be
    inside the collapsed disclosure below it, not competing with it."""
    html = RECO_HTML.read_text(encoding="utf-8")
    # anchor on the disclosure's own summary, not the phrase "Detailed view",
    # which also appears in the Tier-1 prose pointing readers down to it
    disclosure = html.index("<summary>Detailed view (all metrics")
    assert html.index('id="changed"') < html.index('id="actions"') < disclosure
    assert disclosure < html.index('id="results"') < html.index('id="analytics"')


def test_reco_tier1_discloses_thin_data_and_lack_of_calibration_as_text():
    """Hiding the score is the point of Tier 1; hiding that a call rests on one
    period of data, or on judgement that was never back-tested, is not. Both
    must be visible text, not a title tooltip."""
    html = RECO_HTML.read_text(encoding="utf-8")
    assert "conviction_basis === 'single-period'" in html
    assert "no multi-year record available" in html
    assert 'class="thin"' in html
    assert "r.call_calibrated ? '' :" in html
    assert 'class="uncal"' in html
    assert "not a measured" in html


def test_microcap_panel_states_the_separate_cohort_caveat_as_visible_text():
    """Plan 12 Phase 4: the Microcap 250 is now a subset of the main scan's
    Nifty Total Market universe, so the panel must say -- in visible text,
    not a tooltip -- that this screen's cohort is separate and that a name
    can be absent from the momentum picks purely because
    `universe.min_adtv_crore` rejected it there."""
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert "Separate cohort from the picks above" in html
    assert "universe.min_adtv_crore" in html


def test_microcap_call_verbs_map_only_onto_already_defined_badge_classes():
    """resolve_microcap_call only emits a subset of CALL_ORDER's verbs
    (plan 12 Phase 2); index.html has no CALL_ORDER/CALL_CLASS map of its
    own (that lives in reco.html), so MC_CALL_CLASS must map each emitted
    verb onto a badge class index.html already defines -- never mint a
    new one."""
    html = INDEX_HTML.read_text(encoding="utf-8")
    defined = _defined_css_classes(html)
    m = re.search(r"const MC_CALL_CLASS = \{(.*?)\};", html, re.S)
    assert m, "MC_CALL_CLASS map not found"
    mapped = dict(re.findall(r"'([^']+)':\s*'([\w-]+)'", m.group(1)))
    assert set(mapped) == {"BUY NOW", "BUY IN PARTS", "WATCH", "AVOID", "SKIP"}
    for verb, cls in mapped.items():
        assert cls in defined, f"MC_CALL_CLASS[{verb!r}] = {cls!r} has no CSS rule"


def test_reco_tier1_card_shows_the_headline_not_the_numeric_reason():
    """Tier 1 is the no-jargon surface: the one-line card must render
    `call_headline` (short, number-free) and the full numeric `call_reason`
    must appear only inside the "Why?" disclosure."""
    html = RECO_HTML.read_text(encoding="utf-8")
    card = html[html.index("function actionCard"):html.index("function renderActions")]
    aline = card[card.index('class="aline"'):card.index("</div>")]
    assert "call_headline" in aline, "Tier-1 line does not use call_headline"
    why = card[card.index('class="awhy"'):]
    assert "call_reason" in why, "the numeric reason is not shown under Why?"
    assert "scoreStory" in why and "axesSentence" in why
