"""Is the sound in the microphone the app's own voice?

Without headphones the microphone hears every reply from the speakers. That is
speech, as loud as the user, so loudness alone cannot tell the two apart: Live
took its own first words for the user talking over it and dropped the rest of
the reply.

This one knows what is being played. It compares 20 ms slices of both sounds in
a few frequency bands: how much later a reply comes back (`lag`) and how strong
it is in each band (`gain`) are learned while replies play, so for every slice
it can say how loud the reply can be there. Sound above that in several bands
is somebody else. Plain Python: the brain has no numpy unless the on-device
speech engine is installed. It is not an echo canceller; the audio itself is
never changed."""

import array
import math
from bisect import bisect_left
from collections import deque
from operator import mul

RATE = 24_000
STEP = 480  # samples in one slice at 24 kHz (20 ms)
STEP_S = STEP / RATE
SMALL = STEP // 3  # the same slice at 8 kHz
# Band edges in Hz: where speech is and small speakers still play.
EDGES = (250, 450, 650, 900, 1200, 1600, 2100, 2700, 3500)
BANDS = len(EDGES) - 1
FLOOR = -90.0  # dB, silence
QUIET = -52.0  # dB in one band: nothing anybody would call speech
SILENCE = (FLOOR,) * BANDS
PRIOR = 3.0  # dB: assumed until it is learned, a reply comes back as loud as it was sent
_PRIORS = [PRIOR] * BANDS


def _tables():
    """For each band the windowed sine and cosine of a few of its frequencies."""
    window = [0.5 - 0.5 * math.cos(2 * math.pi * (i + 0.5) / SMALL) for i in range(SMALL)]
    out = []
    for lo, hi in zip(EDGES, EDGES[1:]):
        n = max(2, round((hi - lo) / 130))
        waves = []
        for k in range(n):
            w = 2 * math.pi * (lo + (hi - lo) * (k + 0.5) / n) / (RATE / 3)
            waves.append(tuple([g * f(w * i) for i, g in enumerate(window)] for f in (math.cos, math.sin)))
        out.append(waves)
    return out


_TABLES = _tables()
_SCALE = (4 / SMALL / 32768) ** 2 / 2


def slices(pcm: bytes) -> list[tuple[float, ...]]:
    """The level in dB of each band, for every whole 20 ms of 24 kHz PCM16."""
    a = array.array("h")
    a.frombytes(pcm[: len(pcm) // 2 * 2])
    out = []
    for at in range(0, len(a) - STEP + 1, STEP):
        s = a[at : at + STEP]
        x = [p + q + r for p, q, r in zip(s[::3], s[1::3], s[2::3])]
        row = []
        for waves in _TABLES:
            power = 0.0
            for c, d in waves:
                power += sum(map(mul, x, c)) ** 2 + sum(map(mul, x, d)) ** 2
            row.append(max(FLOOR, 10 * math.log10(power * _SCALE / 9 + 1e-12)))
        out.append(tuple(row))
    return out


class Echo:
    KEEP = 300  # slices of microphone to learn from while replies play (6 s)
    LAGS = 40  # a reply may come back this many slices late (0.8 s: Bluetooth)
    LEARN = 40  # slices of a playing reply before the lag counts as known
    FADE = 2.0  # dB a room loses in one slice
    EARLY = 3  # slices the two clocks may disagree
    MARGIN = 6.0  # dB above the loudest the reply can be there
    OTHERS = 2  # bands above it that make a slice somebody else's
    SAME = 0.45  # a stretch of sound this much like the reply is the reply, however loud
    SETTLE = 0.7  # seconds of a reply before there is enough of it to compare with
    FIRST = 100  # slices of the session's first reply before what was learned is trusted

    def __init__(self) -> None:
        # What was sent to the speakers, one entry a slice: when it starts, its
        # levels, and its levels with the room ringing on after them. Pauses
        # are filled with silence, so a step back in the list is 20 ms.
        self._at: list[float] = []
        self._ref: list[tuple[float, ...]] = []
        self._ring: list[tuple[float, ...]] = []
        self._rest = b""
        self._end = -math.inf
        self._began = -math.inf
        self._mic: deque[tuple[float, tuple[float, ...]]] = deque(maxlen=self.KEEP)
        self._heard_to: float | None = None  # end of the microphone sound so far
        self.lag = 0
        self.gain: list[float] | None = None  # dB per band, None until learned
        self._new = 0

    # ------------------------------------------------------------- the reply
    def played(self, pcm: bytes, start: float) -> None:
        """Voice the client was sent, and when it starts to play."""
        if start > self._end + STEP_S:
            self._rest = b""
        data = self._rest + pcm
        whole = len(data) // (STEP * 2) * (STEP * 2)
        self.add(slices(data[:whole]), start - len(self._rest) / 2 / RATE)
        self._rest = data[whole:]
        self._end = start + len(pcm) / 2 / RATE

    def add(self, rows: list[tuple[float, ...]], t: float) -> None:
        if not self._at or t - self._at[-1] > 0.3:
            self._began = t
        if self._at and t - self._at[-1] > 1.5 * STEP_S:
            for k in range(min(self.LAGS + 20, round((t - self._at[-1]) / STEP_S) - 1), 0, -1):
                self._put(t - k * STEP_S, SILENCE)
        for i, row in enumerate(rows):
            self._put(t + i * STEP_S, row)
        self._end = max(self._end, t + len(rows) * STEP_S)

    def _put(self, t: float, row: tuple[float, ...]) -> None:
        fade, last = self.FADE, self._ring[-1] if self._ring else SILENCE
        self._at.append(t)
        self._ref.append(row)
        self._ring.append(tuple([v if v > w - fade else w - fade for v, w in zip(row, last)]))

    def dropped(self, now: float) -> None:
        """The rest of the reply will not play."""
        i = bisect_left(self._at, now)
        del self._at[i:], self._ref[i:], self._ring[i:]
        self._rest, self._end = b"", min(self._end, now)

    def sounding(self, now: float) -> bool:
        """The last of a reply can still be in the microphone."""
        return now < self._end + (self.lag if self.gain else 10) * STEP_S + 0.2

    # -------------------------------------------------------- the microphone
    def time(self, now: float, seconds: float) -> float:
        """When microphone sound that arrived `now` began. The Mac hands it
        over in bursts, so it is counted by its length and only drawn slowly
        towards the clock."""
        end = now if self._heard_to is None else self._heard_to + seconds
        if abs(now - end) > 0.25:
            end = now
        self._heard_to = end + 0.02 * (now - end)
        return self._heard_to - seconds

    def others(self, t: float, row: tuple[float, ...]) -> int:
        """In how many bands this microphone slice (begun at `t`) is louder
        than the reply can be there. Learns from the slice as well."""
        old = bisect_left(self._at, t - (self.KEEP + self.LAGS + 20) * STEP_S)
        if old > 200:
            del self._at[:old], self._ref[:old], self._ring[:old]
        self._mic.append((t, row))
        self._new += 1
        if self._new >= 15:
            self._new = 0
            self._learn()
        top, over = self._reach(self._index(t)), self.MARGIN
        return sum(m > QUIET and m > r + g + over for m, r, g in zip(row, top, self.gain or _PRIORS))

    def same(self, n: int) -> bool:
        """The last `n` microphone slices rise and fall like the reply does:
        it is the reply, louder than before (the volume was turned up). Also
        while too little of the reply was heard to tell."""
        near = list(self._mic)[-n:]
        if near and 0 < near[-1][0] - self._began - self.lag * STEP_S < self.SETTLE:
            return True
        if len(self._mic) < self.FIRST:
            return True
        at = [self._index(t) - self.lag for t, _ in near]
        best = 0.0
        for step in range(-self.EARLY, self.EARLY + 1):
            a, b = [], []
            for (_, row), i in zip(near, at):
                if 0 <= i + step < len(self._ring):
                    a.append(row)
                    b.append(self._ring[i + step])
            if len(a) < n // 2:
                continue
            x = [
                max(v, QUIET) - m
                for band in zip(*a)
                for m in [sum(max(v, QUIET) for v in band) / len(band)]
                for v in band
            ]
            y = [
                max(v, QUIET) - m
                for band in zip(*b)
                for m in [sum(max(v, QUIET) for v in band) / len(band)]
                for v in band
            ]
            best = max(best, _alike(x, y))
        return best > self.SAME

    def _index(self, t: float) -> int:
        """The played slice nearest to the time `t` (it may be outside)."""
        return bisect_left(self._at, t - STEP_S / 2)

    def _reach(self, i: int) -> tuple[float, ...]:
        """How loud what was played can be, per band, in the microphone slice
        made at the played slice `i`, before the gain. While the lag is not
        known: the loudest of all lags."""
        first = i - (self.lag + self.EARLY if self.gain else self.LAGS)
        last = i - (self.lag - self.EARLY if self.gain else 0)
        rows = self._ring[max(0, first) : max(0, last + 1)]
        return tuple(map(max, zip(*rows))) if rows else SILENCE

    def _learn(self) -> None:
        near = [(self._index(t), row) for t, row in self._mic]
        near = [(i, row) for i, row in near if 0 < i < len(self._at) + self.LAGS]
        if len(near) < self.LEARN:
            return
        ref = [sum(r) / BANDS for r in self._ref]
        mic = [sum(r) / BANDS for _, r in near]
        best = (-1.0, self.lag)
        for lag in range(self.LAGS + 1):
            pairs = [(m, ref[i - lag]) for m, (i, _) in zip(mic, near) if 0 <= i - lag < len(ref)]
            if len(pairs) >= self.LEARN:
                best = max(best, (_alike(*zip(*pairs)) + (0.02 if lag == self.lag else 0.0), lag))
        self.lag, known = best[1], self.gain or _PRIORS
        self.gain = known  # `_reach` looks at this lag alone from now on
        rows = [(row, self._reach(i)) for i, row in near]
        gain = []
        for b in range(BANDS):
            loud = max(max(top[b] for _, top in rows) - 25, QUIET)
            seen = sorted([row[b] - top[b] for row, top in rows if top[b] > loud])
            gain.append(known[b] if len(seen) < self.LEARN // 2 else min(PRIOR + 20, seen[int(len(seen) * 0.85)]))
        self.gain = gain


def _alike(a, b) -> float:
    """The correlation of two rows of numbers."""
    n = len(a)
    ma, mb = sum(a) / n, sum(b) / n
    ab = sum(map(mul, a, b)) - n * ma * mb
    aa, bb = sum(map(mul, a, a)) - n * ma * ma, sum(map(mul, b, b)) - n * mb * mb
    return ab / math.sqrt(aa * bb) if aa > 1e-9 and bb > 1e-9 else 0.0
