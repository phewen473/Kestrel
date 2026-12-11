"""Bursts matched to the partner's level (signal version 0.48): L1 and L3 tones join the slow L0 burst and the fast L2 one."""

import numpy as np  # numerical arrays

from link.station import PythonStation, Station  # the stations
from live.burstwatch import BurstWatch  # the live wait for a burst
from modem import ACK_HAVE_IT, ACK_OK, ACK_RESEND, build_frame, receive  # verdicts, transmitter, receiver
from modem import burst as B  # the bursts
from modem.params import FS  # sample rate
from sim.channel import _analytic, add_noise, watterson  # the channel's parts

SAYS = B.BurstSays(1234, 56, 2, ACK_OK, 4)  # part 2 of message 56 received; send at L4
CANDS = [B.BurstSays(1234, 56, 2, s, w) for s in (ACK_OK, ACK_HAVE_IT) for w in range(5)] + [B.BurstSays(1234, 0, 2, ACK_RESEND, w) for w in range(5)]  # what the waiting station listens for


def _through(audio, delay_s, snr, rng, pad_s=12.0, spread=0.5):  # a burst arriving
    """Return `audio` starting `delay_s` into a stretch of received audio, through two-path fading of `spread` Hz (none for 0) and white noise at `snr` dB."""
    y = np.concatenate([np.zeros(int(delay_s * FS)), audio, np.zeros(int(pad_s * FS))])  # in its place
    if spread > 0:  # fading
        y = watterson(_analytic(y), spread, 1.0, rng).real  # two paths 1 ms apart
    return add_noise(y, snr, float(np.mean(audio ** 2)), rng)  # and noise


def test_each_level_asked_for_has_its_burst():  # the rule
    """The burst goes one level slower than the level the partner asked for, between L0 and L3, and the four bursts last 9.6, 3.24, 2.16 and 1.08 s."""
    assert [B.burst_level(asked) for asked in range(5)] == [0, 0, 1, 2, 3]  # L0 for L0 and L1, then one level slower
    for level, seconds in zip(B.TONE_LEVELS, (9.6, 3.24, 2.16, 1.08)):  # each kind
        assert abs(B.burst_seconds(level=level) - seconds) < 1e-9 and abs(len(B.build_burst(SAYS, level=level)) / FS - seconds) < 1e-9  # its length, said and built
    assert B.tone_level(fast=True) == B.FAST_LEVEL and B.tone_level() == 0 and B.burst_seconds(True) == B.burst_seconds(level=2)  # the two kinds of 0.46 are still named the old way
    assert B.listen_levels(4) == (0, 1, 2, 3) and B.listen_levels(2) == (0, 1) and B.listen_levels(0) == (0,)  # the bursts a station asking for each level could hear


def test_new_bursts_are_recognized_as_themselves():  # receiver
    """An L1 burst at -14 dB and an L3 burst at -8 dB, in moderate fading, are recognized with what they say and as their own kind, and no other kind of burst is taken for them."""
    rng = np.random.default_rng(11)  # repeatable
    for level, snr in ((1, -14.0), (3, -8.0)):  # each new burst, at about the weakest signal it is sent on
        x = _through(B.build_burst(SAYS, level=level), 2.0, snr, rng)  # through the channel
        r = B.heard(x, CANDS, 0, int(B.BURST_LATEST_S * FS))  # looked for as every kind
        assert r is not None and r.burst and r.level == level and r.fields["status"] == ACK_OK and r.fields["report"].want_level == 4, level  # recognized, kind, verdict and level right
        assert abs(r.start - 2.0 * FS) < B.LEVELS[level].samples, level  # placed where it began
        for other in B.TONE_LEVELS:  # every other kind
            if other != level:  # not its own
                assert B.recognize(x, CANDS, 0, int(B.BURST_LATEST_S * FS), level=other) is None, (level, other)  # not taken for it


def test_watch_hands_over_the_new_bursts_quickly():  # the live wait
    """The live wait hands over an L3 burst that began 1.5 s after the frame within 4 s of the frame, and an L1 burst within 6 s."""
    class Tx:  # a transmission awaiting a burst
        listen, listen_hz = CANDS, 0.0  # what it awaits, and where
    rng = np.random.default_rng(12)  # repeatable
    for level, snr, within in ((3, -6.0, 4.0), (1, -10.0, 6.0)):  # each new burst, and how soon it must be in hand
        x = _through(B.build_burst(SAYS, level=level), 1.5, snr, rng, pad_s=20.0)  # the audio after the frame
        watch = BurstWatch()  # the wait
        watch.arm(Tx())  # a frame went
        got, at = None, None  # nothing yet
        for begin in range(0, len(x), 2400):  # a fifth of a second at a time, as a sound card delivers it
            watch.feed(x[begin:begin + 2400])  # audio
            got = watch.check()  # searched as far as the audio allows
            if got is not None or not watch.waiting:  # found, or given up
                at = (begin + 2400) / FS  # when
                break  # done
        assert got is not None and got.level == level and at is not None and at < within, (level, at)  # in hand early, as its own kind


def test_a_repeated_frame_slows_later_bursts():  # the safety net
    """When the partner sends a message frame this contact already has (it missed the acknowledgment), later bursts go one level slower, the same in both stations."""
    first = receive(build_frame("HELLO THERE", 3, link=77, msg_id=9, want_level=4))  # a message frame asking for L4
    second = receive(build_frame("AND AGAIN", 3, link=77, msg_id=10, want_level=4))  # the next one
    for make in (PythonStation, Station):  # the reference, and the compiled station when the library is in use
        s = make("Q1AAAA", "EM92")  # a station
        s.link, s.state, s.report_at, s.partner, s.allowed = 77, "LOCKED", 0.0, "Q2BB", [0, 1, 2, 3, 4]  # locked to Q2BB, its last full report just sent
        tx = s.handle(first, 10.0)  # the first frame
        assert tx.note.startswith("L3 burst") and tx.level == 3, (make.__name__, tx.note)  # acknowledged with an L3 burst: the partner asked for L4
        tx = s.handle(first, 40.0)  # the same frame again: the burst was missed
        assert not tx.note.startswith("L") or "burst" not in tx.note, (make.__name__, tx.note)  # "already have it" goes as a frame (since 0.44R2)
        tx = s.handle(second, 70.0)  # the next message
        assert tx.note.startswith("L2 burst") and tx.level == 2, (make.__name__, tx.note)  # one level slower from now on
