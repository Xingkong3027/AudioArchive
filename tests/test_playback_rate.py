import math
import unittest

import numpy as np

from backupstudio.audio import PlaybackFrames
from backupstudio.memory_audio import PCM
from backupstudio.playback_rate import RateFrames


RATE = 44100


def tone(frames, frequency=440):
    samples = (18000 * np.sin(np.arange(frames) * 2 * np.pi * frequency / RATE)).astype(np.int16)
    return PCM(np.column_stack((samples, -samples)).tobytes())


def render(renderer, chunk):
    result = bytearray()
    while block := renderer.fill(chunk, False):
        result.extend(block)
    return bytes(result)


class PlaybackRateTests(unittest.TestCase):
    def test_output_length_and_source_position_at_speed_limits(self):
        length = 3721
        pcm = tone(length)
        for speed in (1, 10, 75, 125, 1200):
            for linked in (True, False):
                with self.subTest(speed=speed, linked=linked):
                    renderer = RateFrames(PlaybackFrames(None, pcm, RATE), RATE, speed, linked)
                    self.assertEqual(len(render(renderer, 733)) // 4, math.ceil(length * 100 / speed))
                    self.assertEqual(renderer.position, length)

    def test_linked_pitch_and_preserved_pitch(self):
        pcm = tone(RATE)
        for speed in (50, 125, 200, 1200):
            for linked in (True, False):
                with self.subTest(speed=speed, linked=linked):
                    audio = RateFrames(PlaybackFrames(None, pcm, RATE), RATE, speed, linked)
                    samples = np.frombuffer(render(audio, 777), dtype=np.int16)[::2]
                    frequency = np.argmax(np.abs(np.fft.rfft(samples * np.hanning(len(samples))))) * RATE / len(samples)
                    self.assertAlmostEqual(frequency, 440 * speed / 100 if linked else 440, delta=16)

    def test_block_size_independent_and_seek_starts_on_source_timeline(self):
        pcm = tone(13002)
        for linked in (True, False):
            raw_a, raw_b = (PlaybackFrames(None, pcm, RATE) for _ in range(2))
            for raw in (raw_a, raw_b):
                raw.seek(2917)
            audio_a, audio_b = (RateFrames(raw, RATE, 109, linked) for raw in (raw_a, raw_b))
            self.assertEqual(audio_a.position, 2917)
            self.assertEqual(render(audio_a, 89), render(audio_b, 2410))

    def test_loop_fills_output_without_silence_padding(self):
        pcm = tone(13007)
        for linked in (True, False):
            alone = RateFrames(PlaybackFrames(None, pcm, RATE), RATE, 200, linked)
            expected = render(alone, 2048)
            looped = RateFrames(PlaybackFrames(None, pcm, RATE), RATE, 200, linked)
            self.assertEqual(looped.fill(len(expected) // 4 + 47, True), expected + expected[:47 * 4])
            self.assertEqual(looped.position, 94)

