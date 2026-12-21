"""Compare Kestrel's turn-taking exchange (0.48) with a timed-window exchange, transmission by transmission.

A model, not the live program: each transmission is placed on a timeline
with its real airtime (modem/frame.py, modem/burst.py), the measured
turnaround between stations, and the link layer's own wait rules
(link/params.py). Each transmission is lost at random with probability
--loss, the same for every kind, so both ways of working face exactly the
same band. Three ways of working are timed:

  current  - 0.48: send, wait for the acknowledgment burst, resend after
             the reply deadline; a turn offer hands the frequency over.
  fixed    - timed windows of fixed length, taking turns: each window holds
             an acknowledgment burst for the partner's last window and, if
             there is one, this station's next message; the window is sized
             for the largest frame of the size class in use.
  elastic  - the same windows, but each ends where its transmission ends
             (the frame header says its length); a window heard empty is
             waited out at its full length.

Run from the repository root:

    python tools/schedule_study.py            # the standard table
    python tools/schedule_study.py --check    # the current model against the live timing study's 0.48 figures
"""

import argparse  # command-line options
import os  # file paths
import sys  # the import path

import numpy as np  # random numbers and averages

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # let the tool import the modem and link packages from the repository root

from modem.burst import burst_seconds  # an acknowledgment burst's airtime at a given level's tones
from modem.frame import control_seconds, frame_seconds  # a control frame's and a message frame's airtime
from modem.params import FRAME_TYPE_ACK, SIZE_CLASSES  # the acknowledgment frame type and the frame sizes
from link.params import REPLY_MARGIN_S, TURNAROUND_S  # the reply deadline's pieces

SWITCH_S = 0.8  # measured in tools/timing_study.py timelines: from one station's transmitter off to the other's on
GAP_S = 0.3  # in a timed window, the pause between the acknowledgment burst and the message that follows it


def burst_s(level, slower=0):  # the acknowledgment burst used at a traffic level (0.48 rule)
    """Return the airtime of the burst acknowledging traffic sent at `level`: the tones of one level below (L0's for L0 and L1), `slower` levels slower again."""
    return burst_seconds(level=max(level - 1 - slower, 0))  # one level below, never under L0


def message_s(level, chars):  # a message frame's airtime
    """Return the airtime of the smallest frame size that holds `chars` characters, at `level`."""
    size = min((c for c in SIZE_CLASSES if c >= chars), default=max(SIZE_CLASSES))  # the smallest size class that holds the text
    return frame_seconds(SIZE_CLASSES.index(size), level)  # its airtime


def current(rng, level, a_msgs, b_msgs, chars, loss):  # 0.48's turn-taking exchange
    """Return the seconds from the lock until the last message's acknowledgment is heard, under 0.48's rules."""
    M = message_s(level, chars)  # one message frame
    offer = control_seconds(FRAME_TYPE_ACK, level)  # a turn offer: an acknowledgment frame
    ack_frame = offer  # the frame that answers a repeated message ("already have it")
    queues = [a_msgs, b_msgs]  # messages still to deliver, station A then B
    holder, t, slower = 0, 0.0, 0  # who holds the turn, the clock, and how many steps slower bursts have become
    while queues[0] + queues[1] > 0:  # until everything is delivered
        if queues[holder] == 0:  # the turn holder has nothing left: offer the turn
            t += offer  # the offer goes out
            if rng.random() < loss:  # lost
                t += TURNAROUND_S + M + REPLY_MARGIN_S  # wait for the longest reply, then offer again
                continue  # try again
            t += SWITCH_S  # the other station's transmitter comes on
            holder = 1 - holder  # it holds the turn now
            continue  # and sends its message
        B = burst_s(level, slower)  # the burst that will answer
        t += M  # the message frame
        if rng.random() < loss:  # the message is lost: the partner stays silent
            t += TURNAROUND_S + B + REPLY_MARGIN_S  # the sender waits out its reply deadline
            continue  # and sends it again
        t += SWITCH_S  # the partner's transmitter comes on
        repeat = getattr(current, "_repeat", False)  # the partner already holds this message (its acknowledgment was lost last time)
        reply = ack_frame if repeat else B  # a repeated message is answered with a frame (since 0.44R2)
        if rng.random() < loss:  # the acknowledgment is lost
            t += max(TURNAROUND_S + B + REPLY_MARGIN_S - SWITCH_S, reply)  # the sender waits out its deadline (counted from the message's end)
            current._repeat = True  # the next copy is a repeat at the partner
            slower = min(slower + 1, level)  # and the partner's later bursts go a step slower (since 0.48)
            continue  # the sender sends the message again
        t += reply  # the acknowledgment is heard
        current._repeat = False  # nothing repeated now
        queues[holder] -= 1  # delivered, and the sender knows it
        if queues[0] + queues[1] > 0:  # more to come
            t += SWITCH_S  # back to a transmitter
    return t  # from the lock to the last acknowledgment heard


def timed(rng, level, a_msgs, b_msgs, chars, loss, elastic):  # the timed-window exchange
    """Return the seconds from the lock until the last message's acknowledgment is heard, with windows taken in turn (fixed length, or `elastic`)."""
    M = message_s(level, chars)  # a message frame of the size in use
    B = burst_s(level)  # the acknowledgment / keep-alive burst at the start of every window
    full = SWITCH_S + B + GAP_S + M  # a window's full length: switch, burst, pause and the largest frame of the size in use
    queues = [a_msgs, b_msgs]  # messages not yet confirmed to their sender
    sent = [False, False]  # whether each station's last window carried a message (still unconfirmed)
    heard = [False, False]  # whether each station heard its partner's last message
    t, who = 0.0, 0  # the clock, and whose window it is (A sends first)
    first = True  # the first window carries no acknowledgment burst to make
    while True:  # window after window
        other = 1 - who  # the partner
        burst_ok = (not first) and rng.random() >= loss  # this window's burst reaches the partner (the first window has none)
        if burst_ok and sent[other] and heard[who]:  # it tells the partner its last message arrived
            queues[other] -= 1  # confirmed to its sender
            sent[other] = False  # nothing outstanding
            if queues[0] + queues[1] == 0:  # that was the last one
                return t + SWITCH_S + B  # done when this burst ends
        elif burst_ok and sent[other]:  # it tells the partner its message did not arrive
            sent[other] = False  # to be sent again
        elif sent[other] and not burst_ok:  # the partner hears nothing about its message
            sent[other] = False  # it sends it again (the copy may arrive twice; the duplicate is discarded)
        heard[who] = False  # this station's report is made
        carries = queues[who] > 0  # whether this window carries a message
        msg_ok = carries and rng.random() >= loss  # it reaches the partner
        if carries:  # one goes
            sent[who] = True  # awaiting confirmation
            heard[other] = msg_ok  # whether the partner has it
        length = (SWITCH_S + (0 if first else B) + (GAP_S + M if carries else 0.0)) if elastic else full  # how long this window lasts
        if elastic and ((carries and not msg_ok) or (not carries and not burst_ok)):  # an elastic window whose frame (and so its length) was not heard
            length = full  # is waited out at its full length
        t += length  # the window passes
        first = False  # every later window opens with a burst
        who = other  # the partner's window next


def run(kind, level, a_msgs, b_msgs, chars, loss, trials, seed):  # many contacts of one kind
    """Return the mean seconds from lock to last acknowledgment over `trials` contacts."""
    rng = np.random.default_rng(seed)  # the same random numbers for every way of working
    out = []  # each contact's time
    for _ in range(trials):  # each contact
        current._repeat = False  # a fresh contact
        if kind == "current":  # 0.48
            out.append(current(rng, level, a_msgs, b_msgs, chars, loss))  # timed
        else:  # timed windows
            out.append(timed(rng, level, a_msgs, b_msgs, chars, loss, elastic=(kind == "elastic")))  # timed
    return float(np.mean(out))  # the average


PATHS = [("good (L4)", 4), ("fair (L3)", 3), ("weak (L2)", 2), ("very weak (L0)", 0)]  # the traffic level each path settles on (timing_study.py: good L4, fading L3/L2, -11 dB L2)
TRAFFIC = [("one way, 5 messages", 5, 0), ("chat, 3 and 2", 3, 2)]  # who has what to send


def main(argv=None):  # the command line
    """Print the comparison table (or, with --check, the current model against the live study); return 0."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])  # the options
    parser.add_argument("--chars", type=int, default=30, help="characters per message (default 30: a chat line, sent in the 36-character frame)")  # the message size
    parser.add_argument("--trials", type=int, default=4000, help="contacts per cell")  # how many
    parser.add_argument("--check", action="store_true", help="time the live study's contact (3 and 2 messages of 7 characters, no losses) with the current model")  # the calibration check
    args = parser.parse_args(argv)  # read them
    if args.check:  # the calibration check
        live = {4: 34.0, 3: 62.5, 2: 83.6}  # results/timing_study_0.48.csv: lock to last delivery (good, fading, weak; the fading path mixes L3 and L2)
        for level, seconds in live.items():  # each path
            print(f"L{level}: model {run('current', level, 3, 2, 7, 0.0, 1, 1):5.1f} s, live program {seconds:5.1f} s")  # side by side
        return 0  # done
    for name, a, b in TRAFFIC:  # each traffic pattern
        print(f"\n{name}, {args.chars}-character messages: seconds from lock to last acknowledgment (change from current)")  # the heading
        print(f"{'path':16s} {'loss':>5s} {'current':>9s} {'fixed':>16s} {'elastic':>16s}")  # the column titles
        for pname, level in PATHS:  # each path
            for loss in (0.0, 0.10, 0.25):  # each loss rate
                cur = run("current", level, a, b, args.chars, loss, args.trials, 7)  # 0.48
                fix = run("fixed", level, a, b, args.chars, loss, args.trials, 7)  # fixed windows
                ela = run("elastic", level, a, b, args.chars, loss, args.trials, 7)  # elastic windows
                pct = lambda x: f"{x:7.1f} ({100 * (x - cur) / cur:+4.0f}%)"  # a time and its change from current
                print(f"{pname:16s} {loss:5.0%} {cur:9.1f} {pct(fix):>16s} {pct(ela):>16s}")  # one row
    return 0  # done


if __name__ == "__main__":  # run from the command line
    sys.exit(main())  # with its exit code
