"""Door guards for the owner's private page (sticker book and coloring drawer).

Sticker reasons are personal notes and coloring pages are the owner's own
work, so these doors must stay shut no matter what is built later:

1. Nothing from the comfort page, the sticker book or the coloring drawer
   may ever be added to the public carve-out list in core/middleware.py. If a
   page will not load on a smart display or in a Discord embed, the fix is to
   copy the finished page out when the owner taps "hang it up", never to open
   the drawer to the internet.

2. Sticker and coloring code never calls the remote hub (_remote_hub_request /
   _remote_hub_enabled). HUB_API_BASE may be blank, but it is one setting away
   from being used; the sticker book stays in the local file.

3. Nothing from the comfort page, the sticker book or the coloring drawer is
   ever stored in data/images. That folder is served to the open internet.
   Pages and paint live under data/coloring, behind the login.

4. The studio's making tools never carry these pages. The receipt door for
   things the companions make (studio_ledger.append_made, and the studio
   modules that call it) has no comfort road; the drawer's pages reach the
   ledger only through the drawer's own append_drop. No studio_* module
   imports the sticker or coloring code or names the drawer's folders. The
   ledger itself (data/studio, which records who a thing was for and the
   words it was made from) is never added to the public carve-out list.

5. Sticker reasons and paint are never posted anywhere on their own. No
   sticker or coloring module may reach Discord (or any webhook or DM path).
   A sticker lands in the book and stays there; a page leaves the drawer only
   when the owner taps "hang it up", and hang_up already refuses "discord" as
   a destination (tests/test_coloring_drawer.py::test_hang_up_is_the_only_road_out).

If one of these fails, do not loosen the test; fix the code that broke the door.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_PUBLIC = ("comfort", "sticker", "coloring", "colouring")


def _public_block() -> str:
    src = (ROOT / "core" / "middleware.py").read_text(encoding="utf-8")
    start = src.index("public = (")
    end = src.index("if not public", start)
    return src[start:end]


def test_public_block_is_found():
    block = _public_block()
    # Sanity: the block we parse really is the carve-out list.
    assert '"/auth/"' in block
    assert '"/api/images/file/"' in block


def test_no_comfort_carve_out():
    block = _public_block().lower()
    for word in FORBIDDEN_PUBLIC:
        assert word not in block, (
            f"'{word}' appeared in the public carve-out list in core/middleware.py. "
            "The sticker book and coloring drawer stay behind the login. "
            "Copy a finished page out on 'hang it up' instead."
        )


def _comfort_modules():
    names = ("sticker", "coloring", "colouring")
    for folder in ("services", "api"):
        for path in (ROOT / folder).glob("*.py"):
            if any(n in path.name.lower() for n in names):
                yield path


def test_comfort_code_never_touches_remote_hub():
    remote = re.compile(r"_remote_hub_(request|enabled)|HUB_API_BASE")
    for path in _comfort_modules():
        text = path.read_text(encoding="utf-8")
        assert not remote.search(text), (
            f"{path.relative_to(ROOT)} reaches for the remote hub. "
            "Stickers and paint stay in the local file only."
        )


def test_comfort_code_never_names_the_public_images_folder():
    # Source check: no comfort module reaches for config.IMAGES_DIR at all.
    for path in _comfort_modules():
        text = path.read_text(encoding="utf-8")
        assert "IMAGES_DIR" not in text, (
            f"{path.relative_to(ROOT)} names IMAGES_DIR. data/images is public; "
            "pages and paint stay under data/coloring."
        )


def test_coloring_drawer_lives_outside_data_images():
    # Resolve check: wherever the drawer actually writes, it is not inside data/images.
    import config
    from services import coloring_drawer

    images = Path(config.IMAGES_DIR).resolve()
    for d in (coloring_drawer.COLORING_DIR, coloring_drawer.PAGES_DIR):
        resolved = Path(d).resolve()
        assert resolved != images and images not in resolved.parents, (
            f"The coloring drawer writes to {resolved}, inside the public images folder."
        )


# ─── 4. The studio's making tools never carry the drawer's pages ──────────────

def _studio_modules():
    # studio_ledger, studio_hands and anything else named studio_* once it exists.
    return sorted((ROOT / "services").glob("studio*.py"))


def test_studio_modules_are_found():
    names = {p.name for p in _studio_modules()}
    assert "studio_ledger.py" in names


def test_making_door_has_no_comfort_road():
    from services import studio_ledger

    for road in studio_ledger.MADE_ROADS:
        for word in FORBIDDEN_PUBLIC:
            assert word not in road.lower(), (
                f"MADE_ROADS gained '{road}'. Drawer pages enter the ledger only through "
                "the drawer's own append_drop, never through the making tools."
            )


def test_studio_code_never_reaches_into_the_drawer():
    reach = re.compile(
        r"^\s*(from|import)\s+[\w.]*(sticker|coloring|colouring|comfort)"
        r"|from\s+services\s+import\s+[^\n]*(sticker|coloring|colouring|comfort)"
        r"|COLORING_DIR|PAGES_DIR|STICKER",
        re.MULTILINE,
    )
    for path in _studio_modules():
        text = path.read_text(encoding="utf-8")
        hit = reach.search(text)
        assert not hit, (
            f"{path.relative_to(ROOT)} reaches into the sticker book or coloring drawer "
            f"({hit.group(0).strip()!r}). The studio files what the companions make; "
            "drawer pages move only when the owner taps 'hang it up'."
        )


def test_studio_ledger_is_not_public():
    block = _public_block().lower()
    for word in ("studio", "ledger"):
        assert word not in block, (
            f"'{word}' appeared in the public carve-out list. The ledger names who "
            "each thing was for and what it was made from; it stays behind the login."
        )


# ─── 5. Sticker reasons and paint are never posted on their own ───────────────

def test_comfort_modules_are_found():
    names = {p.name for p in _comfort_modules()}
    assert "sticker_book.py" in names and "coloring_drawer.py" in names


def test_comfort_code_never_reaches_discord():
    posting = re.compile(
        r"discord|webhook|send_dm|mentions_bridge|platform_bridge",
        re.IGNORECASE,
    )
    for path in _comfort_modules():
        text = path.read_text(encoding="utf-8")
        hit = posting.search(text)
        assert not hit, (
            f"{path.relative_to(ROOT)} names {hit.group(0)!r}. Sticker reasons are "
            "personal notes; they stay in the book. Nothing from the drawer is ever "
            "posted on its own. A page leaves only when the owner taps 'hang it up'."
        )
