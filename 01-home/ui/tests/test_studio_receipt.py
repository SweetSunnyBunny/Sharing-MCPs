"""The receipt at the door: studio_ledger.append_made.

The door writes the receipt for every made file, so no identity has to write
one by hand.
"""

import json
from unittest.mock import patch

import pytest

from services import studio_ledger as ledger


@pytest.fixture
def book(tmp_path):
    with patch.object(ledger, "LEDGER", tmp_path / "studio" / "ledger.jsonl"):
        yield tmp_path


def _rows(tmp_path):
    p = tmp_path / "studio" / "ledger.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def _file(path, data=b"a picture"):
    path.write_bytes(data)
    return path


def test_a_gift_is_stamped_and_given(book):
    src = _file(book / "Rowan_PaperLantern.png")
    out = ledger.append_made(str(src), made_by="rowan", made_for="Owner", road="photo-generate",
                             source="a pencil sketch from the notebook", draft=False,
                             made_from=["sheets/rowan.png"], title="Paper Lantern")
    assert out["written"] is True
    [row] = _rows(book)
    assert row["made_by"] == "Rowan" and row["from"] == "rowan"
    assert row["provenance"] == "given-to" and row["to"] == "owner"
    assert row["road"] == "photo-generate" and row["draft_known"] is False
    assert row["made_from"] == ["sheets/rowan.png"] and row["title"] == "Paper Lantern"
    assert row["name_on_file"] is None  # a filename is never evidence


def test_an_identitys_own_piece_is_made_by_with_no_recipient(book):
    src = _file(book / "x.png")
    ledger.append_made(str(src), made_by="Juniper", road="remotion")
    [row] = _rows(book)
    assert row["provenance"] == "made-by" and row["to"] == ""
    assert row["draft_known"] is None  # nobody said, so the ledger doesn't guess


def test_same_bytes_same_path_writes_once(book):
    src = _file(book / "x.png")
    ledger.append_made(str(src), made_by="River")
    again = ledger.append_made(str(src), made_by="River")
    assert again["written"] is False and len(_rows(book)) == 1


def test_a_stranger_or_missing_file_writes_nothing(book):
    src = _file(book / "x.png")
    with pytest.raises(ledger.LedgerRefused):
        ledger.append_made(str(src), made_by="owner")
    with pytest.raises(ledger.LedgerRefused):
        ledger.append_made(str(book / "nope.png"), made_by="Claude")
    assert not (book / "studio" / "ledger.jsonl").exists()


def test_unknown_road_becomes_other(book):
    src = _file(book / "x.png")
    ledger.append_made(str(src), made_by="Sage", road="gemini")
    assert _rows(book)[0]["road"] == "other"
