"""Tests for the quicker exchanges of signal version 0.46: short frame sizes, fast acknowledgment bursts, and a burst search that keeps up with the audio."""

import os  # environment variables
import subprocess  # a second Python without the compiled library
import sys  # this Python

import numpy as np  # numerical arrays
import pytest  # skipping a test that needs the compiled library

from link.station import PythonStation, Station  # the stations
from live.burstwatch import SEARCH_AT_S, BurstWatch  # the live wait for a burst
from modem import ACK_HAVE_IT, ACK_LINK, ACK_OK, ACK_RESEND, LEVELS, build_frame, frame_seconds, native, receive  # verdicts, levels, transmitter, receiver
from modem import burst as B  # the bursts
from modem.frame import FRAME_TONES, body_layout  # a frame's fixed tones, and a body's shape
from modem.params import FS, SHORT_FROM, SIZE_CLASSES  # sample rate, and the frame sizes
from modem.plan import plan_at_level  # the planner
from modem.text import pick_size_class  # which size a text takes
from sim.channel import _analytic, add_noise, watterson  # the channel's parts

SAYS = B.BurstSays(1234, 56, 2, ACK_OK, 3)  # part 2 of message 56 received; send at L3
CANDS = [B.BurstSays(1234, 56, 2, s, w) for s in (ACK_OK, ACK_HAVE_IT) for w in range(5)] + [B.BurstSays(1234, 0, 2, ACK_RESEND, w) for w in range(5)]  # what the waiting station listens for
LINES = ("OK", "HOW COPY? K", "GOOD EVENING FROM EM93", "THE RAIN HAS STOPPED HERE AT LAST")  # chat lines for the four short sizes


def _through(audio, delay_s, snr, rng, pad_s=12.0, spread=0.5):  # a burst arriving
    """Return `audio` starting `delay_s` into a stretch with `pad_s` seconds after it, faded and noisy."""
    y = np.concatenate([np.zeros(int(delay_s * FS)), audio, np.zeros(int(pad_s * FS))])  # in its place
    y = watterson(_analytic(y), spread, 1.0, rng).real  # fading
    return add_noise(y, snr, float(np.mean(audio ** 2)), rng)  # noise


def test_short_sizes_take_short_texts():  # the size table and who gets which size
    """Texts of up to 8, 16, 24 and 36 characters take the four short sizes; longer ones the sizes they always took; and a short frame is as much shorter as its body."""
    assert SIZE_CLASSES == (50, 100, 150, 200, 8, 16, 24, 36) and SHORT_FROM == 4  # the four ordinary sizes, then the four short ones
    assert [pick_size_class("#" * n) for n in (0, 8, 9, 16, 17, 24, 25, 36, 37, 50, 51, 200)] == [4, 4, 5, 5, 6, 6, 7, 7, 0, 0, 1, 3]  # boundaries land in the right size
    assert [FRAME_TONES + body_layout(c)["total"] for c in (4, 5, 6, 7, 0)] == [95, 119, 142, 179, 220]  # tones in a whole frame of each size
    assert [round(frame_seconds(c), 1) for c in (4, 5, 6, 7, 0)] == [38.0, 47.6, 56.8, 71.6, 88.0]  # at L0: a short line no longer takes 88 seconds


def test_short_frames_come_back_at_every_level():  # transmitter and receiver agree
    """A chat line of each short size is sent in its short frame and read back exactly, at every level, with its link and message numbers."""
    rng = np.random.default_rng(46)  # repeatable noise
    for level in range(len(LEVELS)):  # every speed level
        for text in LINES:  # every short size
            size = pick_size_class(text)  # the size it takes
            audio = build_frame(text, level, link=77, msg_id=9, want_level=2)  # the frame
            assert size >= SHORT_FROM and len(audio) == (FRAME_TONES + body_layout(size)["total"]) * LEVELS[level].samples  # a short size, and exactly that long
            got = receive(np.concatenate([np.zeros(FS), audio, np.zeros(FS)]) + 0.01 * rng.standard_normal(len(audio) + 2 * FS), long_beacons=False)  # read in light noise
            assert got.ok and got.text == text and got.size_class == size and not got.steps, (level, text, got.reason)  # the same line, its size named, and no power steps claimed
            assert (got.link, got.msg_id, got.level) == (77, 9, level)  # with its numbers


def test_long_texts_are_sent_as_before():  # nothing changes for the ordinary sizes
    """A 200-character message still takes the largest size, and at L0 is still cut into 50-character pieces."""
    assert pick_size_class("#" * 200) == 3  # the 200-character size
    pieces = plan_at_level("#" * 200, 0)  # the plan at L0
    assert [len(p["text"]) for p in pieces] == [50, 50, 50, 50]  # four frames of the 50-character size, never a short one


def test_python_and_compiled_transmitters_agree_on_short_frames(tmp_path):  # the two implementations
    """The compiled transmitter and the Python one make the same audio for a short frame."""
    if native._lib is None:  # no compiled library here
        pytest.skip("the compiled library is not in use")  # nothing to compare
    out = tmp_path / "frame.npy"  # where the other Python writes its frame
    code = "import numpy as np; from modem import build_frame; np.save(r'%s', build_frame('HOW COPY? K', 3, link=77, msg_id=9, want_level=2))" % out  # build the same frame
    subprocess.run([sys.executable, "-c", code], check=True, env=dict(os.environ, KESTREL_NATIVE="0"), cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # without the library
    assert np.allclose(np.load(out), build_frame("HOW COPY? K", 3, link=77, msg_id=9, want_level=2), atol=1e-6)  # the same audio, to rounding


def test_fast_burst_is_short_and_recognized():  # the fast burst itself
    """A fast burst is 2.16 s long, is recognized in fading at -8 dB with what it says, and neither kind of burst is taken for the other."""
    fast = B.build_burst(SAYS, fast=True)  # the fast burst
    assert abs(len(fast) / FS - 2.16) < 1e-9 and abs(B.burst_seconds(True) - 2.16) < 1e-9 and abs(B.burst_seconds() - 9.6) < 1e-9  # 2.16 s against 9.6 s
    rng = np.random.default_rng(7)  # repeatable
    x = _through(fast, 2.0, -8.0, rng)  # through the channel
    r = B.heard(x, CANDS, 0, int(B.BURST_LATEST_S * FS))  # looked for as either kind
    assert r is not None and r.burst and r.level == B.FAST_LEVEL and r.fields["status"] == ACK_OK and r.fields["report"].want_level == 3  # recognized as a fast burst, verdict and level right
    assert abs(r.start - 2.0 * FS) < B.FAST_SPEC.samples  # and placed where it began
    assert B.recognize(x, CANDS, 0, int(B.BURST_LATEST_S * FS)) is None  # not taken for a slow burst
    slow = _through(B.build_burst(SAYS), 2.0, -8.0, rng)  # a slow burst through the channel
    assert B.recognize(slow, CANDS, 0, int(B.BURST_LATEST_S * FS), fast=True) is None  # nor a slow one for a fast one
    assert B.heard(slow, CANDS, 0, int(B.BURST_LATEST_S * FS)).level == 0  # which is still recognized as itself


def _watch(x):  # feed a watch as a sound card would
    """Arm a watch, feed it `x` a fifth of a second at a time; return (the watch, what it handed back, seconds of audio fed when it stopped waiting)."""
    class Tx:  # a transmission awaiting a burst
        listen, listen_hz = CANDS, 0.0  # what it awaits, and where
    watch = BurstWatch()  # the watch
    watch.arm(Tx())  # a frame went
    for begin in range(0, len(x), 2400):  # a fifth of a second at a time
        watch.feed(x[begin:begin + 2400])  # audio
        got = watch.check()  # searched as far as the audio allows
        if got is not None or not watch.waiting:  # found, or given up
            return watch, got, (begin + 2400) / FS  # when
    return watch, None, len(x) / FS  # never


def test_watch_hands_over_a_burst_as_soon_as_it_is_in():  # the live wait keeps up with the audio
    """A fast burst that began 1.5 s after the frame is in hand within 6 s, a slow one within 13 s (18.1 s before 0.46); noise alone ends the wait at 18.1 s with the best fit noted."""
    rng = np.random.default_rng(8)  # repeatable
    watch, got, at = _watch(_through(B.build_burst(SAYS, fast=True), 1.5, -8.0, rng, pad_s=20.0))  # a fast burst
    assert got is not None and got.level == B.FAST_LEVEL and got.fields["status"] == ACK_OK and not watch.waiting and at < 6.0  # handed over early, as an acknowledgment
    assert abs(got.start - 1.5 * FS) < B.FAST_SPEC.samples  # and placed where it began
    watch, got, at = _watch(_through(B.build_burst(SAYS), 1.5, -10.0, rng, pad_s=20.0))  # a slow burst
    assert got is not None and got.level == 0 and got.fields["status"] == ACK_OK and at < 13.0 < SEARCH_AT_S  # sooner than the single search of old
    watch, got, at = _watch(rng.standard_normal(int((SEARCH_AT_S + 2.0) * FS)))  # noise alone
    assert got is None and not watch.waiting and abs(at - SEARCH_AT_S) < 0.3 and watch.miss is not None and watch.miss[0] < watch.miss_needed  # the wait ends on time, with how close it came


def test_stations_acknowledge_fast_when_asked_for_a_fast_level():  # who sends which burst
    """A message's acknowledgment is a burst one level slower than the partner asked this station for (since 0.48): L3 tones for L4, L2 tones (the fast burst of 0.46) for L3, L1 tones for L2, the slow L0 burst below that; a lock confirmation follows the same rule."""
    expected = ((4, 3, 1.08), (3, 2, 2.16), (2, 1, 3.24), (1, 0, 9.6), (0, 0, 9.6))  # level asked for, the burst's tones, its seconds
    for make in (PythonStation, Station):  # the reference, and the compiled station when the library is in use
        s = make("Q1AAAA", "EM92")  # a station
        s.link, s.want, s.report_at = 5, 2, 0.0  # in a contact, its last full report just sent
        for level, tones, seconds in expected:  # each level it could be asked for
            s.tx_level = level  # asked for it
            tx = s._ack(1.0, 9, 0, ACK_OK, "ack")  # acknowledge a message frame
            assert tx.note.startswith(f"L{tones} burst" if tones else "burst") and abs(tx.seconds - seconds) < 1e-9 and tx.level == tones, (make.__name__, level, tx.note)  # the right burst
    for level, tones, seconds in expected:  # a lock confirmation follows the same rule (since 0.46R1; always slow before)
        s = PythonStation("Q1AAAA", "EM92")  # the reference station
        s.link, s.want, s.tx_level = 5, 2, level  # asked for that level by the answer just read
        tx = s._ack(1.0, 0, 1, ACK_LINK, "confirm", burst=True)  # a lock confirmation
        assert tx.note.startswith(f"L{tones} burst" if tones else "burst") and abs(tx.seconds - seconds) < 1e-9, (level, tx.note)  # as short as the path allows