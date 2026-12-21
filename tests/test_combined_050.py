"""Tests of the combined reply (signal version 0.50): an acknowledgment burst and the acknowledging station's own next message frame in one transmission."""

import numpy as np  # numerical arrays
import pytest  # running each test with both kinds of station

from link import Path, run_link  # a simulated path, and a simulated contact
from link.station import PythonStation, Station  # the reference station, and the compiled one when the library is in use
from modem import ACK_OK  # the verdict "received"
from modem import burst as B  # the acknowledgment bursts
from modem.params import FS  # sample rate

KINDS = [PythonStation, Station]  # both implementations of the link rules
GOOD = Path(5.0)  # a strong, steady path


def _chat(make, mine, theirs, combine=True, seed=5):  # a whole contact with messages both ways
    """Return (events, a, b) of a contact in which Q1AAAA beacons with `mine` messages waiting and Q2BB answers with `theirs`."""
    a, b = make("Q1AAAA", "EM92"), make("Q2BB", "FN31")  # the two stations
    a.combine = b.combine = combine  # with or without the combined reply
    a.beacon()  # A calls
    b.listen()  # B answers
    for i in range(mine):  # A's messages
        a.queue(f"LINE {i + 1} FROM THE CALLER")  # one
    for i in range(theirs):  # B's messages
        b.queue(f"LINE {i + 1} FROM THE ANSWERER")  # one
    return run_link(a, b, GOOD, GOOD, seed=seed), a, b  # the contact


def test_a_burst_that_announces_a_frame_is_its_own_pattern():  # the signal
    """The burst saying "a frame follows" has tones of its own, is recognized as itself, and is never taken for the plain burst (nor the plain one for it)."""
    plain, more = B.BurstSays(1234, 56, 0, ACK_OK, 3), B.BurstSays(1234, 56, 0, ACK_OK, 3, True)  # the same acknowledgment, without and with a frame to follow
    assert B.seed_of(plain) != B.seed_of(more) and not np.array_equal(B.pattern(plain), B.pattern(more))  # different seeds and tones
    rng = np.random.default_rng(50)  # repeatable
    for sent, other in ((more, plain), (plain, more)):  # each sent in turn
        x = np.concatenate([np.zeros(FS), B.build_burst(sent, level=2), np.zeros(4 * FS)]) + rng.normal(0.0, 0.05, 5 * FS + int(B.burst_seconds(level=2) * FS))  # the burst a second in, in light noise
        got = B.heard(x, [plain, more], 0, int(B.BURST_LATEST_S * FS))  # looked for as either
        assert got is not None and got.burst and got.fields["more"] is sent.more  # recognized, saying what was sent
        assert B.recognize(x, [other], 0, int(B.BURST_LATEST_S * FS), level=2) is None  # and not taken for the other


@pytest.mark.parametrize("make", KINDS)  # both kinds of station
def test_messages_both_ways_go_as_combined_replies(make):  # the exchange
    """With messages waiting both ways every one is delivered, combined replies are used, and no turn is offered."""
    events, a, b = _chat(make, 3, 3)  # three each way
    assert len(a.delivered) == 3 and len(b.delivered) == 3 and len(a.inbox) == 3 and len(b.inbox) == 3  # everything arrived, both ways
    combined = [e for e in events if e["kind"] == "message" and e["note"].startswith("after ")]  # the combined replies
    assert len(combined) >= 4  # most messages rode behind an acknowledgment
    assert not [e for e in events if e["kind"] == "offer"]  # nobody had to offer the turn
    assert a.state == b.state == "RELEASED"  # and the contact closed properly


@pytest.mark.parametrize("make", KINDS)  # both kinds of station
def test_combined_replies_use_fewer_transmissions_and_less_time(make):  # what it is for
    """The same chat takes fewer transmissions and less time with the combined reply than without."""
    with_it, _, _ = _chat(make, 3, 3, combine=True)  # with
    without, _, _ = _chat(make, 3, 3, combine=False)  # without
    end = lambda events: events[-1]["t"] + events[-1]["seconds"]  # when the last transmission ended
    assert len(with_it) < len(without) and end(with_it) < end(without)  # fewer, and sooner


@pytest.mark.parametrize("make", KINDS)  # both kinds of station
def test_one_way_traffic_is_unchanged(make):  # nothing to combine
    """With messages one way only, no combined reply is sent and everything is delivered as before."""
    events, a, b = _chat(make, 4, 0)  # four from the caller, none back
    assert len(a.delivered) == 4 and len(b.inbox) == 4  # all arrived
    assert not [e for e in events if e["note"].startswith("after ")]  # no combined reply
    assert a.state == b.state == "RELEASED"  # closed properly


@pytest.mark.parametrize("make", KINDS)  # both kinds of station
def test_a_plain_burst_says_nothing_is_waiting(make):  # the end of a chat
    """A station whose message is acknowledged by a plain burst takes it that its partner has nothing to send, and closes without offering the turn."""
    events, a, b = _chat(make, 2, 2)  # two each way
    kinds = [e["kind"] for e in events]  # what was sent, in order
    assert "offer" not in kinds and kinds[-2:] == ["final", "final"]  # straight to the goodbyes
    assert len(a.delivered) == 2 and len(b.delivered) == 2  # with everything delivered


@pytest.mark.parametrize("make", KINDS)  # both kinds of station
def test_the_sender_waits_for_the_announced_frame(make):  # the station that hears "a frame follows"
    """A station whose message is acknowledged by a burst saying a frame follows sends nothing until that frame has come (or its time has run out)."""
    a, b = make("Q1AAAA", "EM92"), make("Q2BB", "FN31")  # the two stations
    a.beacon()  # A calls
    b.listen()  # B answers
    a.queue("FIRST FROM THE CALLER")  # A's messages
    a.queue("SECOND FROM THE CALLER")  # (two, so it has more to send)
    b.queue("ONE FROM THE ANSWERER")  # B's message
    events = run_link(a, b, GOOD, GOOD, seed=6)  # the contact
    first = next(i for i, e in enumerate(events) if e["note"].startswith("after "))  # the first combined reply
    assert events[first]["heard"] and events[first + 1]["sender"] != events[first]["sender"]  # it was heard whole, and the other station spoke only after it
    assert len(a.delivered) == 2 and len(b.delivered) == 1  # everything delivered


@pytest.mark.parametrize("make", KINDS)  # both kinds of station
def test_a_missed_burst_does_not_lose_the_message_behind_it(make):  # the burst is lost, the frame is read
    """A station waiting for an acknowledgment that reads its partner's message frame instead takes the message, and sends its own frame again with the reply."""
    a, b = make("Q1AAAA", "EM92"), make("Q2BB", "FN31")  # the two stations
    a.beacon()  # A calls
    b.listen()  # B answers
    a.queue("FROM THE CALLER")  # A's message
    b.queue("FROM THE ANSWERER")  # B's message
    t = 0.0  # the clock
    tx = a.poll(t)  # A's beacon
    answer = b.handle(b.hear(tx.audio), t + tx.seconds + 1.0)  # B answers the beacon
    t += tx.seconds + 1.0 + answer.seconds + 1.0  # the beacon and the answer pass
    confirm = a.handle(a.hear(answer.audio), t)  # A confirms the lock
    t += confirm.seconds + 1.0  # the confirmation passes
    assert b.handle(B.heard(np.concatenate([confirm.audio, np.zeros(FS)]), answer.listen, 0, int(B.BURST_LATEST_S * FS)), t) is None  # B hears it and waits for A's traffic
    a.report_at = t  # A's full report has gone lately (in a longer contact it has), so its acknowledgments are bursts
    message = a.poll(t)  # A's message
    assert message.kind == "message"  # a message frame
    t += message.seconds + 1.0  # it passes
    reply = b.handle(b.hear(message.audio), t)  # B's reply
    assert reply.kind == "message" and reply.lead_kind == "burst"  # a combined reply: burst, then B's own message
    t += len(reply.lead) / FS + reply.seconds + 1.0  # it passes; A misses the burst but reads the frame
    again = a.handle(a.hear(reply.audio), t)  # A, still waiting for its acknowledgment, reads B's message
    assert "FROM THE ANSWERER" in a.inbox  # the message was taken, not thrown away
    assert again is not None and again.kind == "message" and again.lead_kind == "burst"  # and A acknowledges it and sends its own frame again in one transmission


@pytest.mark.parametrize("make", KINDS)  # both kinds of station
def test_python_and_compiled_stations_agree_on_a_combined_chat(make):  # one set of rules
    """The contact runs the same, transmission for transmission, whichever station runs it."""
    events, _, _ = _chat(make, 3, 2, seed=9)  # this kind
    reference, _, _ = _chat(PythonStation, 3, 2, seed=9)  # the reference
    assert [(e["sender"], e["kind"], e["level"], e["note"].startswith("after ")) for e in events] == [(e["sender"], e["kind"], e["level"], e["note"].startswith("after ")) for e in reference]  # the same story


@pytest.mark.parametrize("make", KINDS)  # both kinds of station
def test_a_damaged_announced_frame_is_asked_for_again_and_nothing_is_sent_over_it(make):  # found in the live timing study
    """A station that hears "a frame follows" and then reads that frame damaged asks for it again, and sends nothing of its own while its partner sends it again."""
    from modem import RxResult  # the receiver's report
    from modem.params import FRAME_TYPE_LINK  # a message frame
    a, b = make("Q1AAAA", "EM92"), make("Q2BB", "FN31")  # the two stations
    a.beacon()  # A calls
    b.listen()  # B answers
    a.queue("FIRST FROM THE CALLER")  # A's messages
    a.queue("SECOND FROM THE CALLER")  # (a second one, which must wait)
    b.queue("FROM THE ANSWERER")  # B's message
    t = 0.0  # the clock
    tx = a.poll(t)  # A's beacon
    answer = b.handle(b.hear(tx.audio), t + tx.seconds + 1.0)  # B answers it
    t += tx.seconds + 1.0 + answer.seconds + 1.0  # both pass
    confirm = a.handle(a.hear(answer.audio), t)  # A confirms the lock
    t += confirm.seconds + 1.0  # it passes
    b.handle(B.heard(np.concatenate([confirm.audio, np.zeros(FS)]), answer.listen, 0, int(B.BURST_LATEST_S * FS)), t)  # B hears the confirmation
    a.report_at = t  # A's full report has gone lately, so its acknowledgments are bursts
    message = a.poll(t)  # A's first message
    t += message.seconds + 1.0  # it passes
    reply = b.handle(b.hear(message.audio), t)  # B's combined reply
    burst = B.heard(np.concatenate([reply.lead, np.zeros(FS)]), message.listen, 0, int(B.BURST_LATEST_S * FS))  # A recognizes its burst
    assert burst is not None and burst.fields["more"]  # "received, a frame follows"
    t += len(reply.lead) / FS  # the burst passes
    assert a.handle(burst, t) is None and a.poll(t + 0.1) is None  # A waits for the frame
    t += reply.seconds + 1.0  # the frame passes, damaged on the way
    again = a.handle(RxResult(ok=False, reason="body check failed", frame_type=FRAME_TYPE_LINK, level=reply.level, link=a.link, part=0, snr_db=-9.0, fade_index=0.5), t)  # A reads it damaged
    assert again is not None and again.kind == "ack"  # and asks for it again
    assert a.poll(t + again.seconds + 0.5) is None and a.poll(t + again.seconds + 3.0) is None  # then stays silent while B sends it again: its own second message waits


def test_the_study_behind_it_still_says_what_it_said():  # tools/schedule_study.py
    """The model that led to the combined reply: fixed windows are much slower than taking turns when traffic goes one way, and windows are a little quicker in a two-way chat."""
    import os  # file paths
    import sys  # the import path
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))  # the tools folder
    import schedule_study as study  # the model
    one_way = [study.run(kind, 2, 5, 0, 30, 0.0, 1, 1) for kind in ("current", "fixed", "elastic")]  # five messages one way at L2, nothing lost
    assert one_way[1] > 1.5 * one_way[0] and one_way[2] > one_way[0]  # windows cost time when one station has nothing to send
    chat = [study.run(kind, 2, 3, 2, 30, 0.0, 1, 1) for kind in ("current", "elastic")]  # three and two
    assert chat[1] < chat[0]  # and save a little when both have


@pytest.mark.parametrize("make", KINDS)  # both kinds of station
def test_a_report_made_without_an_snr_reading_does_not_say_its_age(make):  # the sending side of the 0.49 fault
    """A station whose last frame heard gave no SNR reading reports the bottom of the scale with the age not said, so its partner does not take -30 dB for a measurement."""
    from live.runner import has_reading  # the receiving side's test for a report with a reading
    from modem import RxResult, receive  # the receiver's report, and the receiver
    from modem.params import FRAME_TYPE_LINK  # a message frame
    s = make("Q1AAAA", "EM92")  # a station
    s.state, s.partner, s.link, s.allowed, s.report_at = "LOCKED", "Q2BB", 77, [0, 1, 2], -1e9  # in a contact, its full report due
    tx = s.handle(RxResult(ok=True, frame_type=FRAME_TYPE_LINK, level=2, link=77, msg_id=5, part=0, parts=1, text="HELLO", want_level=2), 100.0)  # a message frame read, but with no SNR reading: its acknowledgment is a frame, since the full report is due
    report = receive(tx.audio).fields["report"]  # as the partner reads it
    assert report.snr_db == -30.0 and report.age_s != report.age_s and not has_reading(report)  # bottom of the scale, age not said: not a reading
