"""Listening for an acknowledgment burst after a frame that awaits one (since 0.43).

The continuous receiver (live/listener.py) finds frames by their signature
pattern; an acknowledgment burst has none. It is 24 tones in an order the
waiting station already knows (modem/burst.py), so after each frame that
awaits one (Transmission.listen) the runner keeps the audio that follows and
searches it for the burst. A recognized burst is handed to the station as an
acknowledgment.

Since 0.46 the audio is searched as it arrives, a stretch of possible starts
at a time, for both kinds of burst (the slow one of L0 tones and the fast one
of modem/burst.py; since 0.48 every kind, L0 to L3 tones), and the wait
ends as soon as one is recognized. Until
then the audio was searched once, 18.1 s after the frame, however early the
burst had come: with a fast burst the acknowledgment is now in hand about
four seconds after the frame instead of eighteen. Every possible start is
still looked at exactly once, so searching as the audio arrives makes noise
no likelier to be taken for a burst; searching four kinds instead of two
(since 0.48) about doubles it, to about two searches in 1,000.
"""

import numpy as np  # numerical arrays

from modem.burst import BURST_EARLIEST_S, BURST_LATEST_S, BURST_TONES, SPEC, THRESHOLD, THRESHOLDS, TONE_LEVELS, as_ack, recognize  # the bursts and their search
from modem.levels import LEVELS  # each level's tones (a burst may use L0 to L3's, since 0.48)
from modem.params import FS  # sample rate

SEARCH_AT_S = BURST_LATEST_S + BURST_TONES * SPEC.seconds + 0.5  # the wait ends once this much audio has come in after the frame's audio ended (18.1 s): the latest slow burst the partner could send, all of it, and a little over
SEARCH_EVERY_S = 0.5  # a new stretch of starts is searched once it is at least this long (since 0.46)


class BurstWatch:  # waits for one burst at a time
    """Arm with a transmission that awaits a burst; feed it the audio received after it; check() hands back the burst, once, as an acknowledgment."""

    def __init__(self):  # nothing awaited
        """Start with nothing awaited."""
        self.listen = None  # what the burst could say (modem.burst.BurstSays), or None
        self.miss = None  # (best score, best rival's score, start in s) of the last wait that found nothing (since 0.44R2)
        self.miss_needed = THRESHOLD  # the score that fit would have had to beat (that kind of burst's, since 0.46)
        self.center_hz = 0.0  # where to look for it
        self.kept = []  # the audio received since the frame ended, in pieces
        self.count = 0  # samples kept
        self.done = {level: 0 for level in TONE_LEVELS}  # for each kind of burst, by the level of its tones: the first start, in samples, not yet searched (since 0.46; every kind since 0.48)

    def arm(self, tx, since_end=None):  # a frame has just been sent
        """Await the burst `tx` asks for (its listen and listen_hz), or nothing if it asks for none; the audio kept so far is dropped.

        `since_end`: audio received since the frame's audio actually ended
        (while the transmitter was being switched off and the transmission
        logged, about 1.3 s on the author's station), kept so a burst that began
        then is heard from its start (since 0.44R2: until then that audio was
        thrown away with the station's own signal, and so was the start of
        every burst the partner sent).
        """
        listen = getattr(tx, "listen", None)  # what it awaits
        self.listen = list(listen) if listen else None  # kept, or nothing awaited
        self.center_hz = float(getattr(tx, "listen_hz", 0.0) or 0.0)  # where to look
        self.kept, self.count = [], 0  # the clock starts at the frame's end
        self.done = {level: int(BURST_EARLIEST_S * FS) for level in TONE_LEVELS}  # nothing searched yet
        self.miss = None  # the best score of the last wait that found nothing (since 0.44R2)
        if since_end is not None:  # audio from the frame's end until now
            self.feed(since_end)  # kept

    def disarm(self):  # the wait is over another way
        """Await nothing (a frame from the partner was read, the radio moved, or the station stopped)."""
        self.listen, self.kept, self.count = None, [], 0  # forgotten

    @property  # computed
    def waiting(self):  # is a burst awaited?
        """True while a burst is awaited."""
        return self.listen is not None  # armed

    def feed(self, chunk):  # audio received
        """Keep `chunk` (received audio) while a burst is awaited."""
        if self.listen is not None and len(chunk):  # awaited, and something arrived
            self.kept.append(np.asarray(chunk, dtype=np.float64))  # kept
            self.count += len(chunk)  # counted

    def check(self):  # the search, as the audio comes in
        """Return the burst as an acknowledgment (an RxResult with burst=True) as soon as it is recognized in the audio so far; None otherwise. The wait ends when a burst is found, or when the latest one the partner could send would have arrived."""
        if self.listen is None:  # nothing awaited
            return None  # nothing
        latest = int(BURST_LATEST_S * FS)  # the last sample a burst may start at
        final = self.count >= SEARCH_AT_S * FS  # everything that could hold a burst has arrived
        x = None  # the audio since the frame, joined only when there is something to search
        for kind in reversed(TONE_LEVELS):  # the shortest burst first: it is complete soonest
            spec = LEVELS[kind]  # its tones
            first = self.done[kind]  # where this kind's search stopped
            last = min(latest, self.count - (BURST_TONES + 1) * spec.samples)  # the last start whose whole burst, and a tone more, has arrived
            if last < first or (last - first < SEARCH_EVERY_S * FS and last < latest and not final):  # nothing new to search, or too little to be worth it yet
                continue  # later
            x = np.concatenate(self.kept) if x is None else x  # the audio
            found = recognize(x, self.listen, first, last, self.center_hz, level=kind)  # recognized among these starts, or None
            self.done[kind] = last + 1  # searched this far
            if found is not None:  # there
                tone = spec.samples  # a start near the stretch's edge may be a little off: look again a tone either side
                better = recognize(x, self.listen, max(found.start - tone, 0), found.start + tone, self.center_hz, level=kind)  # the best fit around it
                self.disarm()  # the wait is over
                return as_ack(x, better if better is not None else found)  # as an acknowledgment
        if final:  # the latest burst would have arrived by now: nothing came. How close was the best fit? (since 0.44R2, for the signal log)
            x = np.concatenate(self.kept) if x is None else x  # the audio
            listen, center = self.listen, self.center_hz  # what was looked for, and where
            self.disarm()  # the wait is over
            fits = [(recognize(x, listen, int(BURST_EARLIEST_S * FS), latest, center, threshold=-1.0, margin=0.0, level=kind), THRESHOLDS[kind]) for kind in TONE_LEVELS]  # the best fit of each kind, whatever its score
            fits = [(best, limit) for best, limit in fits if best is not None]  # those there are
            if fits:  # at least one
                best, self.miss_needed = max(fits, key=lambda pair: pair[0].score - pair[1])  # the one that came closest to its threshold
                self.miss = (best.score, best.runner_up, best.start / FS)  # its score, the best rival's, and where it started
        return None  # nothing recognized
