"""Time each word without changing what Whisper transcribes.

faster-whisper's word_timestamps option also moves the decoding window to the
estimated end of the last word, so a poor estimate drops or rewords speech.
This model decodes as if the option were off and aligns words on the side.

The overridden methods are faster-whisper internals; pyproject.toml pins the
version they were written against.
"""
from __future__ import annotations

from collections import deque

from faster_whisper import WhisperModel
from faster_whisper.transcribe import Word

# The defaults of WhisperModel.transcribe.
PREPEND_PUNCTUATIONS = "\"'“¿([{-"
APPEND_PUNCTUATIONS = "\"'.。,，!！?？:：”)]}、"


class WordTimedWhisperModel(WhisperModel):
    def generate_segments(self, *args, **kwargs):
        self._timed: deque[tuple[list[int], list[dict]]] = deque()
        self._last_speech = 0.0
        for segment in super().generate_segments(*args, **kwargs):
            # Whisper skips blank segments, so discard timings until this one's.
            tokens, words = self._timed.popleft()
            while tokens is not segment.tokens:
                tokens, words = self._timed.popleft()
            segment.words = [Word(**word) for word in words]
            # Alignment can hand a word to a neighboring segment, or find none.
            # Keep the text exact and time the segment as a single word.
            if "".join(word.word for word in segment.words) != segment.text:
                segment.words = [Word(segment.start, segment.end, segment.text, 0.0)]
            yield segment

    def generate_with_fallback(self, encoder_output, *args, **kwargs):
        self._encoder_output = encoder_output
        return super().generate_with_fallback(encoder_output, *args, **kwargs)

    def _split_segments_by_timestamps(self, *, tokenizer, segment_size, **kwargs):
        result = super()._split_segments_by_timestamps(
            tokenizer=tokenizer, segment_size=segment_size, **kwargs
        )
        # The aligner fails on a window of one 10 ms frame.
        if segment_size < 2:
            self._timed.extend((segment["tokens"], []) for segment in result[0])
            return result
        # Alignment rewrites segment times, so it works on copies.
        copies = [dict(segment) for segment in result[0]]
        self._last_speech = self.add_word_timestamps(
            [copies],
            tokenizer,
            self._encoder_output,
            segment_size,
            PREPEND_PUNCTUATIONS,
            APPEND_PUNCTUATIONS,
            last_speech_timestamp=self._last_speech,
        )
        self._timed.extend((copy["tokens"], copy["words"]) for copy in copies)
        return result
