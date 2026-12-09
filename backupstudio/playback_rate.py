"""Streaming rehearsal-speed processing on the original audio timeline."""

import math

import numpy as np


from .audio import NORMAL_SPEED


class SourceWindow:
    """Retain only the decoded samples required by the next output block."""

    def __init__(self, reader):
        self.reader = reader
        self.first = int(reader.position)
        self.samples = np.empty((0, 2), dtype=np.int16)
        self.end = None

    def read(self, first, stop):
        # Both transforms request ranges in increasing order between seeks.
        missing = stop - self.reader.position
        if self.end is None and missing > 0:
            decoded = np.frombuffer(self.reader.read(missing), dtype=np.int16).reshape(-1, 2)
            if len(decoded) < missing:
                self.end = self.reader.position
            self.samples = np.concatenate((self.samples, decoded))
        offset = min(len(self.samples), max(0, first - self.first))
        if offset:
            self.samples = self.samples[offset:]
            self.first += offset
        return self.samples


class RateFrames:
    """Render stereo PCM at a different speed and report source-frame positions."""

    def __init__(self, reader, rate, speed, change_pitch):
        self.reader = reader
        self.speed = speed
        self.change_pitch = change_pitch
        self._reset()
        if change_pitch:
            # Windowed sinc interpolation. Limit bandwidth before downsampling
            # so high frequencies do not fold into the audible range at 12×.
            cutoff = min(1, NORMAL_SPEED / speed)
            half = math.ceil(12 / cutoff)
            self.offsets = np.arange(1 - half, half + 1, dtype=np.int64)
            distance = self.offsets - np.arange(NORMAL_SPEED)[:, None] / NORMAL_SPEED
            sinc = np.sinc(distance * cutoff) * np.sinc(distance / half)
            self.kernels = (sinc / sinc.sum(axis=1, keepdims=True)).astype(np.float32)
        else:
            self.hop = rate // 50
            self.overlap = rate // 80
            self.search = rate // 125
            self.fade = np.linspace(0, 1, self.overlap, dtype=np.float32)[:, None]

    def _reset(self):
        self.source = SourceWindow(self.reader)
        self.phase = self.source.first * NORMAL_SPEED
        self.start = self.source.first
        self.ready = None
        self.tail = None

    @property
    def position(self):
        return self.phase / NORMAL_SPEED

    def _available(self, requested):
        if self.source.end is None:
            return requested
        remaining = self.source.end * NORMAL_SPEED - self.phase
        return min(requested, max(0, (remaining + self.speed - 1) // self.speed))

    def _resample(self, count):
        phases = self.phase + np.arange(count, dtype=np.int64) * self.speed
        centers, remainders = np.divmod(phases, NORMAL_SPEED)
        samples = self.source.read(max(self.start, int(centers[0] + self.offsets[0])),
                                   int(centers[-1] + self.offsets[-1] + 1))
        count = self._available(count)
        if not count:
            return samples[:0]
        indices = centers[:count, None] + self.offsets - self.source.first
        indices.clip(0, len(samples) - 1, out=indices)
        if self.speed % NORMAL_SPEED == 0:
            return np.einsum('t,ntc->nc', self.kernels[0], samples[indices], dtype=np.float32)
        return np.einsum('nt,ntc->nc', self.kernels[remainders[:count]], samples[indices],
                         dtype=np.float32, optimize=False)

    def _align(self, samples, last, nominal):
        if self.tail is None or last <= 0:
            return min(nominal, last)
        block = samples[:last + self.overlap].astype(np.float32)
        correlation = np.correlate(block[:, 0], self.tail[:, 0])
        correlation += np.correlate(block[:, 1], self.tail[:, 1])
        energy = np.concatenate(([0.], np.cumsum(np.sum(block * block, axis=1), dtype=np.float64)))
        tail_energy = float(np.sum(self.tail * self.tail))
        norm = np.sqrt(np.maximum(1., (energy[self.overlap:] - energy[:-self.overlap]) * tail_energy))
        scores = correlation / norm - .02 * np.abs(np.arange(last + 1) - nominal) / self.search
        return int(np.argmax(scores))

    def _next_grain(self):
        # Waveform-similarity overlap-add with a bounded search around the
        # nominal source position. Matching stereo grains retain their pitch.
        center = self.phase // NORMAL_SPEED
        first = max(self.start, center - self.search)
        width = self.hop + self.overlap
        hop_end = (self.phase + self.hop * self.speed + NORMAL_SPEED - 1) // NORMAL_SPEED
        samples = self.source.read(first, max(center + self.search + width, hop_end))
        if not len(samples) or not self._available(1):
            return
        last = max(0, min(center + self.search - self.source.first, len(samples) - width))
        nominal = max(0, center - self.source.first)
        offset = self._align(samples, last, nominal)
        grain = samples[offset:offset + width].astype(np.float32)
        if len(grain) < width:
            grain = np.pad(grain, ((0, width - len(grain)), (0, 0)), mode='wrap')
        if self.tail is not None:
            grain[:self.overlap] = self.tail * (1 - self.fade) + grain[:self.overlap] * self.fade
        self.tail = grain[self.hop:]
        self.ready = grain[:self.hop]

    def fill(self, frames, loop):
        output = bytearray()
        rewound = False
        while frames > 0:
            count = self._available(min(frames, 2048))
            if count and self.change_pitch:
                samples = self._resample(count)
            elif count:
                if self.ready is None or not len(self.ready):
                    self._next_grain()
                samples = self.source.samples[:0] if self.ready is None else self.ready[:self._available(count)]
                if self.ready is not None:
                    self.ready = self.ready[len(samples):]
            else:
                samples = self.source.samples[:0]
            count = len(samples)
            if count:
                output.extend(np.clip(np.rint(samples), -32768, 32767).astype(np.int16).tobytes())
                self.phase += count * self.speed
                if self.source.end is not None:
                    self.phase = min(self.phase, self.source.end * NORMAL_SPEED)
                frames -= count
                rewound = False
            elif loop and not rewound:
                self.reader.seek(0)
                self._reset()
                rewound = True
            else:
                break
        return bytes(output)

