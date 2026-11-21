"""Regression checks for editable seeded autowake schedules."""

from pathlib import Path


ROOT = Path(__file__).parents[1]


def test_nightly_consolidation_is_a_selectable_schedule_type():
    settings_html = (ROOT / "static" / "settings.html").read_text(encoding="utf-8")

    assert '<option value="nightly_consolidation">Nightly Consolidation</option>' in settings_html


def test_schedule_editor_preserves_unknown_existing_types_and_reports_save_errors():
    settings_js = (ROOT / "static" / "js" / "settings.js").read_text(encoding="utf-8")

    assert "option.value === typeValue" in settings_js
    assert "option.value = typeValue" in settings_js
    assert "error.textContent = err?.message" in settings_js


def test_schedules_render_as_one_time_sorted_list_with_a_resting_fold():
    # There are no category groups ("Wake-up", "Free Time", "Night"). Every live hour
    # renders in one list sorted by clock, the sleeping ones
    # fold under a single "N resting" <details> at the foot, the card titles come from
    # _hourTitle (render, don't rewrite the DB names), and Del lives in the Edit sheet.
    settings_js = (ROOT / "static" / "js" / "settings.js").read_text(encoding="utf-8")

    assert "schedule-group-title" not in settings_js
    assert "fold.className = 'schedule-fold'" in settings_js
    assert "`${resting.length} resting`" in settings_js
    assert "_hourTitle(s) {" in settings_js
    assert "schedule-delete-btn" not in settings_js
    assert "del.className = 'action-btn secondary modal-delete'" in settings_js


def test_schedule_editor_offers_and_saves_chatgpt_provider_override():
    settings_html = (ROOT / "static" / "settings.html").read_text(encoding="utf-8")
    settings_js = (ROOT / "static" / "js" / "settings.js").read_text(encoding="utf-8")

    assert 'id="modal-provider"' in settings_html
    assert '<option value="chatgpt">ChatGPT bridge</option>' in settings_html
    assert "provider: document.getElementById('modal-provider').value || ''" in settings_js
    assert "existing.provider || ''" in settings_js
