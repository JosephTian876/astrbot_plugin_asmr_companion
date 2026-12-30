"""Regression guards for ASMR Companion mobile dialog scroll-lock, cover dialog overflow, and touch breakpoints."""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = REPO_ROOT / "pages" / "陪伴ASMR"


def test_dialog_scroll_lock_backdrop_and_overscroll_containment() -> None:
    css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")

    # All 9 modal/drawer dialogs remain native <dialog> elements
    assert len(re.findall(r"<dialog\b", html)) >= 9

    # Document root and body lock scroll when any dialog is open
    assert re.search(
        r"html:has\(dialog\[open\]\),\s*body:has\(dialog\[open\]\)\s*\{[^}]*overflow:\s*hidden;[^}]*overscroll-behavior:\s*none;",
        css,
        flags=re.S,
    )

    # Backdrop isolates touch gestures and scroll chaining
    assert re.search(
        r"dialog::backdrop\s*\{[^}]*touch-action:\s*none;[^}]*overscroll-behavior:\s*none;",
        css,
        flags=re.S,
    )

    # Scrollable dialog bodies contain overscroll locally
    assert re.search(r"\.search-results\s*\{[^}]*overscroll-behavior:\s*contain;", css, flags=re.S)
    assert re.search(r"\.drawer-body\s*\{[^}]*overscroll-behavior:\s*contain;", css, flags=re.S)


def test_cover_and_confirm_dialogs_scroll_without_clipping_actions() -> None:
    css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")

    assert 'id="regenerateCoverDialog"' in html
    assert 'id="uploadCoverDialog"' in html

    confirm_dialog_rule = re.search(r"\.confirm-dialog\s*\{([^}]+)\}", css)
    assert confirm_dialog_rule is not None
    assert "max-height: 92dvh;" in confirm_dialog_rule.group(1)
    # Closed <dialog> must not get unconditional display: flex
    assert "display: flex" not in confirm_dialog_rule.group(1)

    assert re.search(
        r"\.confirm-dialog\[open\]\s*\{[^}]*display:\s*flex;[^}]*flex-direction:\s*column;",
        css,
        flags=re.S,
    )
    assert re.search(
        r"\.confirm-body\s*\{[^}]*min-height:\s*0;[^}]*overflow-y:\s*auto;[^}]*overscroll-behavior:\s*contain;",
        css,
        flags=re.S,
    )


def test_touch_and_860px_breakpoint_lifts_search_dialog_cap_and_enforces_44px_targets() -> None:
    css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")

    touch_match = re.search(
        r"@media\s*\(max-width:\s*860px\),\s*\(hover:\s*none\),\s*\(pointer:\s*coarse\)\s*\{([\s\S]+?)\n\}",
        css,
    )
    assert touch_match is not None
    block = touch_match.group(1)

    assert re.search(r"\.search-dialog\s*\{[^}]*max-height:\s*92dvh;", block, flags=re.S)
    for selector in (".scope-chip", ".btn-sm", ".recipe-del-btn"):
        assert selector in block
    assert "min-height: 44px;" in block
    assert "min-width: 44px;" in block
    assert re.search(r"\.recipe-del-btn\s*\{[^}]*width:\s*44px;[^}]*height:\s*44px;", block, flags=re.S)
