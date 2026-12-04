"""Tests for reading a frame as soon as its body has arrived (live/listener.py, since 0.46R1).

A frame carries its pattern and a header copy at both ends. One found from
its first pattern, its header read from the first copy, is decoded when its
body is in, without waiting for the second pattern and header copy; the
listener says how much of the frame is still on the air, and the frame is
handed over once only.
"""

import numpy as np  # numerical arrays
import pytest  # the test runner

from modem import native  # is the compiled library there?
from modem.params import FS  # the sample rate

KINDS = [False] + ([True] if native.available() else [])  # the Python listener, and the compiled one when it is built


def _stream(level, gap_s=6.0, seed=3):  # a beacon in light noise, with quiet before and after
    from modem import build_beacon  # the transmitter
    from modem.levels import LEVELS  # the speed levels

    rng = np.random.default_rng(seed)  # repeatable noise
    frame = build_beacon("Q2BB", "FN31AB", level=level)  # the beacon
    audio = np.concatenate([np.zeros(int(gap_s * FS)), frame, np.zeros(int((gap_s + 12.0) * FS))])  # with room either side
    audio = audio + 0.02 * rng.standard_normal(len(audio))  # a little noise, so the receiver has a floor to measure
    return audio, int(gap_s * FS), len(frame), LEVELS[level].samples  # the stream, where the frame begins, its length and its tone length


@pytest.mark.parametrize("compiled", KINDS)  # both listeners
@pytest.mark.parametrize("level", [0, 2])  # the two call-up levels
def test_a_beacon_is_handed_over_before_its_end(compiled, level):  # the point of it
    from live.listener import Listener  # the continuous receiver

    audio, begins, length, tone = _stream(level)  # a beacon
    listener, found, block = Listener(compiled=compiled), [], FS // 10  # a receiver, what it hears, and a tenth of a second at a time (as the live loop feeds it)
    for at in range(0, len(audio), block):  # the stream, as it arrives
        for heard in listener.feed(audio[at:at + block]):  # frames completed
            found.append((at + block, heard))  # with how much audio had been fed by then
    beacons = [(fed, heard) for fed, heard in found if heard.result.ok]  # those read
    assert len(beacons) == 1, f"{len(beacons)} frames handed over (compiled={compiled}, L{level})"  # once only, not again from the pattern at its end
    fed, heard = beacons[0]  # the one
    assert heard.result.origin == "Q2BB"  # read right
    tail = 24 * tone  # the pattern and header copy at the frame's end
    assert fed < begins + length, "handed over only after the whole frame had arrived"  # before its end
    assert fed <= begins + length - tail + FS // 2, "handed over later than half a second after the body ended"  # and promptly: a search is made when the body is in
    assert 0 < heard.remaining <= tail  # it says how much is still on the air
    assert abs((fed + heard.remaining) - (begins + length)) <= FS // 5  # and that leads to the frame's true end


@pytest.mark.parametrize("compiled", KINDS)  # both listeners
def test_a_frame_after_an_early_one_is_still_read(compiled):  # the cut made when the first frame's end arrives takes nothing else
    from live.listener import Listener  # the continuous receiver
    from modem import build_beacon  # the transmitter

    rng = np.random.default_rng(5)  # repeatable noise
    one, two = build_beacon("Q2BB", "FN31AB", level=2), build_beacon("Q3CCC", "EM93", level=2)  # two beacons
    audio = np.concatenate([np.zeros(4 * FS), one, np.zeros(3 * FS), two, np.zeros(16 * FS)])  # one after the other
    audio = audio + 0.02 * rng.standard_normal(len(audio))  # a little noise
    listener, calls = Listener(compiled=compiled), []  # a receiver and who it hears
    for at in range(0, len(audio), FS // 10):  # the stream, as it arrives
        calls += [heard.result.origin for heard in listener.feed(audio[at:at + FS // 10]) if heard.result.ok]  # each frame read
    assert calls == ["Q2BB", "Q3CCC"]  # both, once each, in order


def _report(*frames):  # a listener's progress report
    """Return a progress report with one frame per (seconds in all, seconds arrived, header read?) given."""
    return {"frames": [{"header": {"frame_type": 2} if read else None, "total_s": total, "arrived_s": arrived} for total, arrived, read in frames]}  # as live/listener.py reports them


def test_a_chance_header_is_not_waited_for():  # the hold while a frame arrives has a limit (since 0.46R1)
    from live.runner import ARRIVING_MOST_S, still_arriving  # how long the frames arriving will take

    assert still_arriving({}) == 0.0  # nothing followed
    assert still_arriving(_report((50.0, 20.0, False))) == 0.0  # a pattern whose header has not been read: its length is not known
    assert abs(still_arriving(_report((50.0, 20.0, True))) - 30.0) < 1e-9  # a beacon 20 s into its 50: 30 s to come
    assert abs(still_arriving(_report((50.0, 20.0, True), (88.0, 10.0, True))) - 78.0) < 1e-9  # two frames: the one that ends last
    assert 91.0 < ARRIVING_MOST_S < 100.0  # the longest frame there is, and a little over
    assert still_arriving(_report((267.2, 20.0, True))) == 0.0  # a header claiming a 267 s frame, which no station sends: not waited for
