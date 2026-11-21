"""Custom words reach the voice with the pronunciation saved beside them in a PolyGlot
dictionary (services/house_tongue_voice.py). Every custom word here is invented for the test."""

import zipfile

import pytest

from services import house_tongue_voice as htv

_XML = """<?xml version="1.0" encoding="UTF-8"?>
<dictionary><lexicon>
<word><wordId>1</wordId><conWord>zorva</conWord><pronunciation>ZOR-vah</pronunciation></word>
<word><wordId>2</wordId><conWord>kelim</conWord><pronunciation>KEH-leem</pronunciation></word>
<word><wordId>3</wordId><conWord>luna</conWord><pronunciation>LOO-nah</pronunciation></word>
<word><wordId>4</wordId><conWord>tashi</conWord><pronunciation>TAH-shee</pronunciation></word>
<word><wordId>5</wordId><conWord>tashi orrin</conWord><pronunciation>TAH-shee OR-rin</pronunciation></word>
<word><wordId>6</wordId><conWord>dorané</conWord><pronunciation>doh-rah-NAY</pronunciation></word>
<word><wordId>7</wordId><conWord>nopron</conWord><pronunciation></pronunciation></word>
</lexicon></dictionary>"""


def _reset():
    htv._cache.update(key=None, pattern=None, table={}, folded={}, real=frozenset())


@pytest.fixture
def pgd(tmp_path, monkeypatch):
    path = tmp_path / "custom-words.pgd"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("PGDictionary.xml", _XML)
    monkeypatch.setattr(htv, "_pgd_path", lambda: path)
    # "luna" is a real Spanish word that this dictionary also holds; it stays whole.
    monkeypatch.setattr(htv, "_LEAVE_ALONE", frozenset({"luna"}))
    _reset()
    yield path
    _reset()


def test_custom_words_get_their_pronunciation(pgd):
    out = htv.speak_house_words("Luna saw the Kelim near a zorva.")
    assert out == "Luna saw the KEH-leem near a ZOR-vah."


def test_a_left_alone_real_word_is_kept(pgd):
    assert htv.speak_house_words("luna llena") == "luna llena"


def test_longest_phrase_wins(pgd):
    assert htv.speak_house_words("River, tashi orrin.") == "River, TAH-shee OR-rin."
    assert htv.speak_house_words("Tashi!") == "TAH-shee!"


def test_accented_word_and_partial_words(pgd):
    assert htv.speak_house_words("the dorané") == "the doh-rah-NAY"
    # Inside a longer word it is not a custom word.
    assert htv.speak_house_words("zorvas tashis") == "zorvas tashis"


def test_expression_tags_untouched(pgd):
    assert htv.speak_house_words("[says zorva] zorva") == "[says zorva] ZOR-vah"


def test_missing_dictionary_speaks_as_written(tmp_path, monkeypatch):
    monkeypatch.setattr(htv, "_pgd_path", lambda: tmp_path / "nope.pgd")
    _reset()
    assert htv.speak_house_words("zorva") == "zorva"


def _save(pgd, extra_words):
    xml = _XML.replace("</lexicon>", extra_words + "</lexicon>")
    with zipfile.ZipFile(pgd, "w") as zf:
        zf.writestr("PGDictionary.xml", xml)


def test_new_word_saved_is_picked_up(pgd):
    assert htv.speak_house_words("Pelundor") == "Pelundor"
    _save(pgd, "<word><wordId>8</wordId><conWord>pelundor</conWord>"
               "<pronunciation>PEL-un-dor</pronunciation></word>")
    assert htv.speak_house_words("a Pelundor") == "a PEL-un-dor"


# A word saved with an accent mark must reach the voice however it is typed.
_ZELIMA_WITH_ACCENT = (
    "<word><wordId>20</wordId><conWord>Zelíma</conWord><pronunciation>zeh-LEE-mah</pronunciation></word>"
    "<word><wordId>21</wordId><conWord>zelímara</conWord><pronunciation>zeh-LEE-mah-rah</pronunciation></word>"
)


def test_accented_word_spoken_typed_with_or_without_the_accent(pgd):
    _save(pgd, _ZELIMA_WITH_ACCENT)
    assert htv.speak_house_words("Zelíma, again.") == "zeh-LEE-mah, again."
    assert htv.speak_house_words("zelima") == "zeh-LEE-mah"
    assert htv.speak_house_words("ZELÍMA") == "zeh-LEE-mah"
    # Longest still wins with the mark in play.
    assert htv.speak_house_words("the zelimara") == "the zeh-LEE-mah-rah"


def test_accent_sent_as_two_characters_still_matches(pgd):
    _save(pgd, _ZELIMA_WITH_ACCENT)
    decomposed = "zelíma"  # i + combining acute, as some keyboards send it
    assert htv.speak_house_words(decomposed) == "zeh-LEE-mah"


def test_plain_saved_word_spoken_when_typed_with_an_accent(pgd):
    _save(pgd, "<word><wordId>20</wordId><conWord>zelima</conWord>"
               "<pronunciation>zeh-LEE-mah</pronunciation></word>")
    assert htv.speak_house_words("Zelíma.") == "zeh-LEE-mah."


def test_split_words_are_left_alone(pgd):
    _save(pgd, _ZELIMA_WITH_ACCENT)
    assert htv.speak_house_words("ze lima, then zelímas") == "ze lima, then zelímas"


def test_text_around_accented_words_is_kept_exactly(pgd):
    _save(pgd, _ZELIMA_WITH_ACCENT)
    out = htv.speak_house_words("down the old road, zelíma, at dusk")
    assert out == "down the old road, zeh-LEE-mah, at dusk"


def test_two_words_that_fold_alike_keep_their_own_voices(pgd):
    _save(pgd, "<word><wordId>30</wordId><conWord>ké</conWord><pronunciation>KAY</pronunciation></word>"
               "<word><wordId>31</wordId><conWord>ke</conWord><pronunciation>KEH</pronunciation></word>")
    assert htv.speak_house_words("ké ke") == "KAY KEH"
    # A third spelling that could be either is left as written.
    assert htv.speak_house_words("kè") == "kè"


# Folding runs both ways, so a SHORT bare custom word could fold onto a real
# accented word and start respelling it. A real word typed with its real accents
# is never respelled by a fold.
def test_bare_custom_word_does_not_respell_the_real_accented_word(pgd, monkeypatch):
    monkeypatch.setattr(htv, "_REAL_WORDS", frozenset({"está", "más"}))
    _save(pgd, "<word><wordId>40</wordId><conWord>esta</conWord><pronunciation>ES-tah</pronunciation></word>"
               "<word><wordId>41</wordId><conWord>mas</conWord><pronunciation>MAHS</pronunciation></word>")
    _reset()
    # The custom words, typed bare, still get their sound.
    assert htv.speak_house_words("esta, mas") == "ES-tah, MAHS"
    # The real Spanish words keep their real spelling for the voice.
    assert htv.speak_house_words("Está, más.") == "Está, más."


def test_real_roots_named_in_the_etymology_are_protected(pgd):
    xml = _XML.replace(
        "</lexicon>",
        "<word><wordId>50</wordId><conWord>jardin</conWord><pronunciation>zhar-DEEN</pronunciation></word>"
        "</lexicon><etymologyCollection><EtymologyChildToExternalsNode>50<EtymologyExternalWordNode>"
        "<EtymologyExternalWordValue>jardín</EtymologyExternalWordValue>"
        "<EtymologyExternalWordOrigin>Spanish</EtymologyExternalWordOrigin>"
        "</EtymologyExternalWordNode></EtymologyChildToExternalsNode></etymologyCollection>",
    )
    with zipfile.ZipFile(pgd, "w") as zf:
        zf.writestr("PGDictionary.xml", xml)
    assert htv.speak_house_words("the jardin") == "the zhar-DEEN"
    assert htv.speak_house_words("a Spanish jardín") == "a Spanish jardín"


def test_exact_custom_spelling_still_wins_over_a_real_word(pgd, monkeypatch):
    monkeypatch.setattr(htv, "_REAL_WORDS", frozenset({"está"}))
    _save(pgd, "<word><wordId>60</wordId><conWord>está</conWord><pronunciation>es-TAH</pronunciation></word>")
    _reset()
    assert htv.speak_house_words("está") == "es-TAH"


def test_collision_report_names_the_risky_words(pgd, monkeypatch):
    monkeypatch.setattr(htv, "_REAL_WORDS", frozenset({"está"}))
    _save(pgd, "<word><wordId>40</wordId><conWord>esta</conWord><pronunciation>ES-tah</pronunciation></word>")
    _reset()
    found = htv.real_word_collisions()
    assert ("esta", "está") in found
    # Zelíma folds onto nothing real.
    assert not any(word.startswith("zel") for word, _ in found)


def test_clean_for_speech_uses_it(pgd):
    from services.elevenlabs_tts import _clean_for_speech

    assert _clean_for_speech("[softly] **Zorva.**") == "[softly] ZOR-vah."
