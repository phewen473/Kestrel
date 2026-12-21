"""Tests for 0.49: a partner's report that carries no reading is not taken as one (live/runner.py their_report).

On December 10, 2026 (80 m, the two test stations) a contact locked at 21:44, and 12 s later
the station closed it and sent its two short chat lines as long notes, about 37 minutes of
transmitting. The partner's answer carried no reading of the station: on the air that is the bottom of
the scale (-30 dB), the largest fading value and an age that is not said. The age not said
was taken as "just measured", so the station believed it was heard at -30 dB.
"""

import math  # NaN

from types import SimpleNamespace  # a stand-in station

from link.station import PythonStation  # a station with an outbox
from live.runner import has_reading, their_report, traffic_too_weak  # a report with a reading, the partner's report, and the switch to long notes
from modem.control import ChannelReport  # a channel report
from modem.frame import RxResult  # the receiver's report
from modem.params import FRAME_TYPE_ANSWER  # the answer frame

NO_READING = ChannelReport(-30.0, 1.75, 0.0, 0, math.nan, math.nan)  # the partner's answer at 21:44:10 UTC-5 on December 10: no reading of this station


def _answer(report):  # an answer frame to Q1AAAA carrying `report`
    return RxResult(ok=True, frame_type=FRAME_TYPE_ANSWER, fields={"dest": "Q1AAAA", "origin": "Q2BB", "report": report})  # as the receiver hands it over


def test_a_report_with_no_reading_is_not_a_report():  # the age not said means the partner had not heard this station
    station = SimpleNamespace(partner="Q2BB", link=302)  # in a contact
    assert their_report(station, _answer(NO_READING), "Q1AAAA") is None  # nothing about how the partner hears this station


def test_a_lock_made_on_an_empty_report_keeps_its_short_messages():  # the December 10 contact, as the live loop runs it
    s = PythonStation("Q1AAAA", "EM93")  # this station
    s.state, s.partner = "LOCKED", "Q2BB"  # locked with the partner
    s.queue("new signal processor is working a lot better!", "Q2BB")  # the chat lines waiting
    s.queue("Q1AAAA Name FN00aa", "Q2BB")  # (continued)
    got = their_report(s, _answer(NO_READING), "Q1AAAA")  # what the live loop keeps from the answer
    reported = None if got is None else (1000.0 - got[2], got[0], got[1])  # dated as live/runner.py dates it
    assert traffic_too_weak(s, object(), reported, 1000.0) is None  # the lock stays and the lines go as short frames


def test_a_real_weak_reading_still_moves_traffic_to_long_notes():  # the rule itself is kept
    s = PythonStation("Q1AAAA", "EM93")  # this station
    s.state, s.partner = "LOCKED", "Q2BB"  # locked with the partner
    s.queue("WAITING", "Q2BB")  # traffic for the partner
    got = their_report(s, _answer(ChannelReport(-26.0, 0.5, 0.0, 0, 0.0, -20.0)), "Q1AAAA")  # a real reading, made just now
    assert got == (-26.0, 0, 0.0)  # kept
    assert traffic_too_weak(s, object(), (1000.0 - got[2], got[0], got[1]), 1000.0) is None  # weak, but one report on a working link: short frames go on (since 0.50)
    assert traffic_too_weak(s, object(), (1000.0 - got[2], got[0], got[1]), 1000.0, 2) == "Q2BB"  # borne out by a second weak report: long notes


def test_has_reading_tells_an_empty_report_from_a_measurement():  # one rule for the runner, the contact bar and the prediction check
    assert not has_reading(NO_READING)  # age not said: no reading
    assert not has_reading(None)  # no report at all
    assert not has_reading(ChannelReport(math.nan, 0.5, 0.0, 0, 0.0, -20.0))  # no SNR
    assert has_reading(ChannelReport(-30.0, 0.5, 0.0, 0, 0.0, -20.0))  # a real -30 dB, just measured
    assert has_reading(ChannelReport(-18.0, 0.75, 0.0, 0, 480.0, math.nan))  # a real reading 8 minutes old


def test_panel_ignores_an_empty_report():  # the contact bar and the prediction check (tools/kestrel_panel.py)
    from types import SimpleNamespace as NS  # a stand-in panel
    from tests.test_receiver_044 import panel_module  # the panel's module, loaded as the other tests load it
    panel = panel_module()  # the module
    fake = NS(station=None, settings={"call": "Q1AAAA"}, their_report=None)  # just what note_their_report reads
    panel.Panel.note_their_report(fake, _answer(NO_READING))  # the December 10 answer
    assert fake.their_report is None  # nothing kept: the bar does not say "they hear you -30 dB"
