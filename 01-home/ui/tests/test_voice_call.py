"""Native voice call (services/voice_call.py): rest-phrase detection, laughter versus noise, and tone wording.

The rest phrase ends a live call, so a false positive hangs up mid-sentence. A bare stop word, or the
companion's name with a stop word in a short utterance, ends the call; longer sentences that merely
contain "rest" or "night" never do.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.voice_call import is_rest_phrase  # noqa: E402


class TestRestPhrase:
    def test_bare_rest(self):
        assert is_rest_phrase("rest", "Avery")
        assert is_rest_phrase("Rest.", "Avery")
        assert is_rest_phrase("okay, rest now", "Avery")

    def test_bare_goodnight(self):
        assert is_rest_phrase("goodnight", "Avery")
        assert is_rest_phrase("good night", "Avery")

    def test_name_plus_rest(self):
        assert is_rest_phrase("Avery, rest", "Avery")
        assert is_rest_phrase("rest now, Avery", "Avery")
        assert is_rest_phrase("good night Avery, thank you", "Avery")

    def test_ordinary_sentences_do_not_hang_up(self):
        assert not is_rest_phrase("I really need to rest today", "Avery")
        assert not is_rest_phrase("the night bus was late again", "Avery")
        assert not is_rest_phrase("the rest of the list can wait", "Avery")
        # name present but a LONG sentence: conversation, not a dismissal
        assert not is_rest_phrase(
            "Avery, should we rest the bread dough for another hour before baking it", "Avery"
        )

    def test_other_identity_name_does_not_match(self):
        # Addressed to a different companion: not this call's dismissal.
        assert not is_rest_phrase("Claude, rest", "Avery")
        assert not is_rest_phrase("tell Claude about the rest stop", "Avery")

    def test_empty(self):
        assert not is_rest_phrase("", "Avery")
        assert not is_rest_phrase("   ", "Avery")


from services.voice_call import classify_nonspeech  # noqa: E402


class TestLaughterVsPhantom:
    JOY = [{"emotion": "Joy", "score": 0.82}, {"emotion": "Neutral", "score": 0.1}]
    FLAT = [{"emotion": "Neutral", "score": 0.7}, {"emotion": "Sadness", "score": 0.2}]

    def test_giggle_transcribed_as_phantom_becomes_laugh(self):
        assert classify_nonspeech("you", self.JOY) == "laugh"
        assert classify_nonspeech("Thank you.", self.JOY) == "laugh"

    def test_phantom_without_joy_is_dropped_noise(self):
        assert classify_nonspeech("you", self.FLAT) == "noise"
        assert classify_nonspeech("Thanks for watching!", None) == "noise"

    def test_real_speech_passes_through(self):
        assert classify_nonspeech("what time does the shop open", self.JOY) is None
        assert classify_nonspeech("okay let's do it", self.FLAT) is None
        assert classify_nonspeech("Avery, rest", self.FLAT) is None


from services.voice_call import _format_tone  # noqa: E402


class TestToneAsTheCompanionReadsIt:
    """The tone model's Anger label really means high arousal and often fires on
    excitement, so the identity is shown high energy instead of anger, with a
    note to rely on what was actually said."""

    def test_anger_box_is_shown_as_high_energy_not_anger(self):
        tone = _format_tone([{"emotion": "Anger", "score": 0.59}, {"emotion": "Sadness", "score": 0.18}])
        assert tone.startswith("high energy 0.59 (")
        assert "Anger" not in tone
        assert "trust" in tone and "words" in tone
        assert "Sadness" not in tone  # 0.18 is under the 0.3 bar

    def test_mixed_reading_keeps_order(self):
        tone = _format_tone([{"emotion": "Anger", "score": 0.65}, {"emotion": "Neutral", "score": 0.31}])
        assert tone.startswith("high energy 0.65 (")
        assert tone.endswith(", Neutral 0.31")

    def test_other_labels_pass_through_unchanged(self):
        assert _format_tone([{"emotion": "Joy", "score": 0.82}]) == "Joy 0.82"
        assert _format_tone([{"emotion": "Neutral", "score": 0.2}]) is None

    def test_raw_prosody_is_not_mutated(self):
        prosody = [{"emotion": "Anger", "score": 0.65}]
        _format_tone(prosody)
        assert prosody[0]["emotion"] == "Anger"
