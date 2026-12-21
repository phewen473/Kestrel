"""Tests of who sends first after a call by name, and of how an offered turn is declined (signal 0.47)."""

import pytest  # running each test with both kinds of station

from link import Path, run_link  # a simulated path, and a simulated contact
from link.params import OFFER_REPLY, OFFER_TURN  # the two things a lock confirmation can say
from link.station import PythonStation, Station  # the reference station, and the compiled one when the library is in use
from modem import LEVELS  # the speed levels
from modem import burst as B  # the acknowledgment bursts

KINDS = [PythonStation, Station]  # both implementations of the link rules
LONGEST_BURST_S = B.burst_seconds() + 0.5  # nothing longer than this is a burst (the slow one is the longer of the two)
GOOD = Path(5.0)  # a strong, steady path


def _pair(make):  # two stations, one about to call the other without having heard it
    """Return (caller, called): Q1AAAA calling Q2BB by name, and Q2BB listening."""
    a, b = make("Q1AAAA", "EM92"), make("Q2BB", "FN31")  # the two stations
    a.call_station("Q2BB")  # A calls B by name
    b.listen()  # B is listening
    return a, b  # ready to run


def _responding(make):  # two stations, one about to respond to the other's beacon
    """Return (caller, called, start time): Q1AAAA has just heard Q2BB's beacon and calls it by name, so its call carries a fresh reading of Q2BB."""
    a, b = make("Q1AAAA", "EM92"), make("Q2BB", "FN31")  # the two stations
    b.listen()  # B listens...
    b.beacon_once()  # ...and beacons once
    a.listen()  # A listens, answering by hand
    a.answer_beacons = False  # (so it stays silent until its operator responds)
    beacon = b.poll(0.0)  # B's beacon
    a.handle(a.hear(beacon.audio), beacon.seconds + 1.0)  # A hears it, and keeps the reading
    a.call_once("Q2BB")  # A's operator responds: a call by name
    return a, b, beacon.seconds + 5.0  # ready to run from just after the beacon


@pytest.mark.parametrize("make", KINDS)  # both kinds of station
def test_a_call_listens_for_both_confirmations(make):  # the caller cannot know which it will get
    a, _ = _pair(make)  # a calling station
    call = a.poll(0.0)  # its call
    assert call.kind == "call"  # a call by name
    assert {says.part for says in call.listen} == {OFFER_TURN, OFFER_REPLY}  # "the turn is yours", or "locked: my traffic follows"
    assert len(call.listen) == 2 * len(LEVELS)  # each of them at any level the called station may ask for


@pytest.mark.parametrize("make", KINDS)  # both kinds of station
def test_called_station_with_traffic_sends_first(make):  # the point of 0.47: no turn handed over and back
    a, b, start = _responding(make)  # the caller has just heard the called station
    b.queue("This was waiting for you.", to="Q1AAAA")  # the called station has a message for its caller
    events = run_link(a, b, GOOD, GOOD, seed=31, start_s=start)  # the contact
    kinds = [event["kind"] for event in events]  # what was sent, in order
    first = kinds.index("message")  # where the first message is
    assert kinds[:2] == ["call", "confirm"] and not {"offer", "reply"} & set(kinds[:first])  # the call, the confirmation, and no turn passed about before the message
    assert all(event["sender"] == "Q2BB" for event in events[1:first + 1])  # everything from the confirmation to the message is the called station's
    assert events[1]["seconds"] <= LONGEST_BURST_S and "burst" in events[1]["note"]  # the confirmation is a burst
    assert events[first]["level"] >= 2  # and the message went at a fast level: the call said what the caller could read
    assert a.inbox == ["This was waiting for you."] and b.delivered == ["This was waiting for you."]  # delivered and acknowledged
    assert any("sending first" in line for line in b.log)  # and the called station's log says why it went first
    assert a.state == b.state == "RELEASED"  # the contact closed properly


@pytest.mark.parametrize("make", KINDS)  # both kinds of station
def test_both_sides_with_traffic_each_get_their_message(make):  # the called station first, the caller after it
    a, b, start = _responding(make)  # the caller has just heard the called station
    a.queue("From the caller.", to="Q2BB")  # the caller's message
    b.queue("From the called station.", to="Q1AAAA")  # the called station's message
    events = run_link(a, b, GOOD, GOOD, seed=32, start_s=start)  # the contact
    messages = [event["sender"] for event in events if event["kind"] == "message"]  # who sent messages, in order
    assert messages[0] == "Q2BB" and "Q1AAAA" in messages  # the called station went first, and the caller had its turn
    assert a.inbox == ["From the called station."] and b.inbox == ["From the caller."]  # both arrived


@pytest.mark.parametrize("make", KINDS)  # both kinds of station
def test_called_station_asks_first_when_the_call_gives_no_level(make):  # a call from a station that has not heard this one
    a, b = _pair(make)  # the caller has never heard the called station
    b.queue("This was waiting for you.", to="Q1AAAA")  # the called station has a message for its caller
    events = run_link(a, b, GOOD, GOOD, seed=36)  # the contact
    assert [event["kind"] for event in events][:3] == ["call", "confirm", "reply"]  # the turn is handed over and comes straight back...
    assert events[2]["seconds"] <= LONGEST_BURST_S and "burst" in events[2]["note"]  # ...as a burst, which says what level the caller can read
    message = next(event for event in events if event["kind"] == "message")  # the called station's message
    assert message["sender"] == "Q2BB" and message["level"] >= 2  # sent at a fast level, not at the slowest for want of a reading
    assert a.inbox == ["This was waiting for you."]  # and it arrived
    assert not any("sending first" in line for line in b.log)  # the called station did not go first


@pytest.mark.parametrize("make", KINDS)  # both kinds of station
def test_called_station_with_nothing_still_hands_the_caller_the_turn(make):  # unchanged: the caller goes first
    a, b, start = _responding(make)  # the caller has just heard the called station
    a.queue("From the caller.", to="Q2BB")  # only the caller has something
    events = run_link(a, b, GOOD, GOOD, seed=33, start_s=start)  # the contact
    kinds = [event["kind"] for event in events]  # what was sent, in order
    first = kinds.index("message")  # where the first message is
    assert kinds[:2] == ["call", "confirm"] and events[first]["sender"] == "Q1AAAA"  # call, confirmation, and the caller's message first
    assert all(event["sender"] == "Q1AAAA" for event in events[2:first + 1])  # nothing from the called station in between
    assert b.inbox == ["From the caller."] and not any("sending first" in line for line in b.log)  # it arrived, and the called station did not keep the turn


@pytest.mark.parametrize("make", KINDS)  # both kinds of station
def test_an_offered_turn_is_declined_with_a_burst_after_a_call(make):  # nobody has anything: no long frame to say so
    a, b = _pair(make)  # caller and called, neither with a message
    events = run_link(a, b, GOOD, GOOD, seed=34)  # the contact
    assert [event["kind"] for event in events][:3] == ["call", "confirm", "reply"]  # the call, the turn handed over, the turn declined
    reply = events[2]  # the caller's "nothing here either"
    assert reply["sender"] == "Q1AAAA" and reply["heard"]  # sent by the caller, and recognized by the called station
    assert reply["seconds"] <= LONGEST_BURST_S and "burst" in reply["note"]  # a burst, not a frame


@pytest.mark.parametrize("make", KINDS)  # both kinds of station
def test_an_offered_turn_is_declined_with_a_burst_in_a_contact(make):  # the same after a beacon and a message
    a, b = make("Q1AAAA", "EM92"), make("Q2BB", "FN31")  # two stations
    a.beacon()  # A beacons
    b.listen()  # B listens, and will answer
    a.queue("One message, then the turn is offered.")  # A's only message
    a.combine = b.combine = False  # the offer itself is under test: with the combined reply of 0.50 a plain burst already says B has nothing to send, and no offer is made
    events = run_link(a, b, GOOD, GOOD, seed=35)  # the contact
    offers = [index for index, event in enumerate(events) if event["kind"] == "offer"]  # where A offered the turn
    assert offers and b.inbox == ["One message, then the turn is offered."]  # the message arrived and the turn was offered
    reply = events[offers[0] + 1]  # what B said to the offer
    assert reply["kind"] == "reply" and reply["sender"] == "Q2BB" and reply["heard"]  # "nothing here either", recognized by A
    assert reply["seconds"] <= LONGEST_BURST_S and "burst" in reply["note"]  # as a burst
    assert a.state == b.state == "RELEASED"  # and the contact closed properly
