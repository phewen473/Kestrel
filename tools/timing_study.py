"""Time a whole Kestrel contact as the live program runs it, in simulation (since 0.48).

Two live stations (live/runner.py run_station, the very loop the control
panel runs) are driven against each other on a simulated band, on a
simulated clock, so a contact that takes minutes on the air takes seconds
here and gives the same answer every time. Each station has its own
continuous receiver, acknowledgment-burst watch, turnaround pauses and
reply slots, exactly as on the air; only the sound cards, the radios and
the wall clock are stand-ins. Computing time is not counted (the clock
stands still while a station computes), so the figures are what the
signal and the link rules cost, not what a slow computer adds.

It measures the three timings the operator sees:

1. Identification: how long after a frame's last tone leaves the air the
   receiving station has read it (and how long after the frame began).
2. Recognition to lock: from the moment the answering station has read
   the beacon to the moment both stations are locked.
3. Locked message exchange: from the end of one message frame to the
   start of the next, and the whole time from the lock until every
   message has been delivered.

Run from the repository root, for example:

    python tools/timing_study.py                     # the standard set of paths
    python tools/timing_study.py --snr 0 --condition moderate --seeds 3

The figures go to the screen; --csv FILE also writes one row per run.
"""

import argparse  # command-line options
import csv  # the optional table of results
import os  # file paths
import sys  # the import path and the exit code
import threading  # one thread per simulated station

import numpy as np  # numerical arrays

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # let the tool import the modem, link and live packages from the repository root

from modem.params import FS  # the sample rate
from sim.channel import REF_BANDWIDTH_HZ, run_channel  # the reference noise bandwidth and the radio path (fading, offset)


class Clock:  # a simulated clock shared by both stations
    """Time that moves only when every station thread is asleep: it then jumps to the earliest wake-up.

    Each station thread calls sleep() whenever the live loop would nap;
    while any thread is computing, time stands still, so a search that
    takes a second of computing on this machine takes no simulated time.
    """

    def __init__(self, threads):  # set up for a given number of station threads
        self.t = 1000.0  # the simulated time in seconds (started well above zero so no wait is cut short by a zero start)
        self.cv = threading.Condition()  # guards the clock and wakes sleepers
        self.active = threads  # station threads still running
        self.sleeping = {}  # thread id -> the time it wakes
        self.baton = threading.Lock()  # only the thread holding this runs: the compiled modem keeps one receiver per program, so two stations must not compute at once

    def monotonic(self):  # stands in for time.monotonic
        """Return the simulated time in seconds."""
        return self.t  # as it stands

    def begin(self):  # a station thread starts
        """Take the baton before running (called once by each station thread)."""
        self.baton.acquire()  # wait for a turn to run

    def sleep(self, seconds):  # stands in for time.sleep
        """Block the calling thread until `seconds` of simulated time have passed."""
        me = threading.get_ident()  # this thread
        with self.cv:  # one thread at a time
            wake = self.t + max(float(seconds), 1e-6)  # when it wakes (a zero nap still lets time move)
            self.sleeping[me] = wake  # asleep until then
            self._advance()  # if every station is now asleep, move time on
        self.baton.release()  # let the other station run meanwhile
        with self.cv:  # wait for the time
            while self.t < wake:  # not yet time
                self.cv.wait()  # wait for time to move
            self.sleeping.pop(me, None)  # awake again
        self.baton.acquire()  # and wait for a turn to run

    def done(self):  # a station thread has finished
        """Take the calling thread out of the count, so time can move without it."""
        with self.cv:  # one thread at a time
            self.active -= 1  # one fewer to wait for
            self.sleeping.pop(threading.get_ident(), None)  # it sleeps no more
            self._advance()  # the others may all be asleep
        self.baton.release()  # the other station may run

    def _advance(self):  # move time on when everyone is asleep (called holding the lock)
        asleep = [wake for wake in self.sleeping.values() if wake > self.t]  # threads still asleep (one already due but not yet running counts as awake)
        if self.active and len(asleep) >= self.active:  # every running station is asleep
            self.t = min(asleep)  # jump to the earliest wake-up
            self.cv.notify_all()  # and wake whoever is due


class TimeShim:  # what live/runner.py sees as its `time` module during a study
    """The two functions of `time` the live loop uses, on the simulated clock."""

    def __init__(self, clock):  # bound to a clock
        self.clock = clock  # the simulated clock

    def monotonic(self):  # time.monotonic
        """The simulated time."""
        return self.clock.monotonic()  # from the clock

    def sleep(self, seconds):  # time.sleep
        """A nap on the simulated clock."""
        self.clock.sleep(seconds)  # on the clock


class Air:  # the simulated band both stations share
    """Every transmission, as each station hears it, on one timeline."""

    def __init__(self, clock, paths, seed):  # set up
        self.clock = clock  # the shared clock
        self.paths = paths  # sender callsign -> (SNR in dB, fading condition, offset in hertz) of its signal at the far end
        self.rng = np.random.default_rng(seed)  # the path's random numbers (fading, noise)
        self.lock = threading.Lock()  # guards the list below
        self.sent = []  # (sender, start time, end time, audio as the far end hears it, transmission) for every transmission

    def transmit(self, sender, audio, tx):  # a station's transmitter puts audio on the air now
        """Put `audio` on the air from `sender`, starting now; return its length in seconds."""
        snr_db, condition, offset_hz = self.paths[sender]  # the path to the far end
        with self.lock:  # one at a time (the random numbers are shared)
            heard = run_channel(np.asarray(audio, dtype=float), None, self.rng, condition, offset_hz=offset_hz, lead_s=0.0, tail_s=0.0)  # faded and shifted, without noise (the far end's receiver adds its own steady noise)
            power = float(np.mean(np.square(audio)))  # the clean signal's power, which the SNR is measured against
            heard = heard * np.sqrt(10 ** (snr_db / 10))  # scaled so that, against a noise of unit power in the reference band per unit signal power, the SNR comes out as asked
            start = self.clock.monotonic()  # it starts now
            self.sent.append((sender, start, start + len(audio) / FS, heard / np.sqrt(max(power, 1e-30)), tx))  # kept, normalized so the signal has unit power before the SNR scale
        return len(audio) / FS  # its length


class Source:  # one station's receiver audio (stands in for audio.AudioIn)
    """Steady noise plus the other station's signal, read in pieces as simulated time passes."""

    def __init__(self, air, call, seed):  # set up
        self.air = air  # the shared band
        self.call = call  # this station's callsign
        self.rng = np.random.default_rng(seed)  # its own noise
        self.sigma = np.sqrt((FS / 2) / REF_BANDWIDTH_HZ)  # white noise of unit power in the reference band
        self.at = int(round(air.clock.monotonic() * FS))  # the sample number of the next sample to hand over
        self.samples = 0  # the timeline's count of samples handed over (as recorder.TimedSource keeps it)

    def _span(self, first, last):  # the audio from sample `first` up to `last`
        n = max(0, last - first)  # how many samples
        x = self.sigma * self.rng.standard_normal(n)  # the noise
        with self.air.lock:  # read the list safely
            sent = list(self.air.sent)  # a copy
        for sender, start, end, heard, _tx in sent:  # every transmission
            s0 = int(round(start * FS))  # its first sample
            if sender == self.call:  # this station's own: the radio's receiver is muted while it transmits
                lo, hi = max(s0, first), min(s0 + len(heard), last)  # the overlap
                if lo < hi:  # some
                    x[lo - first:hi - first] = 0.0  # silence
                continue  # nothing else to add
            lo, hi = max(s0, first), min(s0 + len(heard), last)  # the overlap with the other station's signal
            if lo < hi:  # some of it falls here
                x[lo - first:hi - first] += heard[lo - s0:hi - s0]  # added to the noise
        return x  # the stretch

    def read(self):  # everything received since the last read
        """Return the audio received since the last read."""
        now = int(round(self.air.clock.monotonic() * FS))  # the sample number now
        x = self._span(self.at, now)  # the stretch
        self.at = now  # the next read starts here
        self.samples += len(x)  # counted
        return x.astype("float32")  # as a sound card gives it

    def flush(self):  # throw away what came in during a transmission
        """Discard what has arrived."""
        self.read()  # taken and dropped


class Sink:  # one station's sound output (stands in for audio.AudioOut)
    """Puts the audio on the simulated band and waits while it plays."""

    def __init__(self, air, call, clock):  # set up
        self.air, self.call, self.clock = air, call, clock  # the band, this station, the clock
        self.current = None  # the transmission being sent (set by on_transmit)

    def play(self, audio):  # send audio
        """Play `audio`: it goes on the air now and the call returns when it has finished."""
        seconds = self.air.transmit(self.call, audio, self.current)  # on the air
        self.clock.sleep(seconds)  # playing takes its airtime


class Ptt:  # the transmit switch
    """Keying takes `key_s` and unkeying `unkey_s` of simulated time (the radio and its interface)."""

    def __init__(self, clock, key_s, unkey_s):  # set up
        self.clock, self.key_s, self.unkey_s = clock, key_s, unkey_s  # the clock and the two delays

    def key(self):  # transmitter on
        """Key the transmitter."""
        self.clock.sleep(self.key_s)  # the radio takes a moment

    def unkey(self):  # transmitter off
        """Unkey the transmitter."""
        self.clock.sleep(self.unkey_s)  # the radio and the logging take a moment


def run_contact(snr_ab, snr_ba, condition="awgn", seed=1, messages=("HELLO 1", "HELLO 2", "HELLO 3"), replies=("ROGER 1", "ROGER 2"), limit_s=900.0, key_s=0.1, unkey_s=0.3, offset_hz=0.4, python=False, combine=True):  # one contact, beacon to close
    """Run one contact between a beaconing station Q1AAAA and an answering station Q2BBBB; return the timeline and the measurements.

    `snr_ab` is the SNR at which Q2BBBB hears Q1AAAA, `snr_ba` the other
    way. Q1AAAA queues `messages` for its partner and Q2BBBB queues
    `replies`. `python` runs the Python reference stations in place of the
    compiled ones.
    """
    import live.runner as runner  # the live loop (its `time` is swapped for the simulated clock below)
    from link.station import PythonStation, Station  # the link rules: the reference and the compiled station
    clock = Clock(2)  # two station threads
    shim = TimeShim(clock)  # the simulated `time`
    saved = runner.time  # the real one, put back afterwards
    runner.time = shim  # the live loop now runs on simulated time
    make = PythonStation if python else Station  # which kind of station
    a, b = make("Q1AAAA", "EM92"), make("Q2BBBB", "EM73")  # the two stations
    a.combine = b.combine = combine  # with the combined reply of 0.50, or without it (as 0.48 and 0.49 worked)
    a.beacon()  # Q1AAAA calls
    b.listen()  # Q2BBBB listens and answers
    for text in messages:  # Q1AAAA's messages
        a.queue(text)  # waiting for a partner
    for text in replies:  # Q2BBBB's messages
        b.queue(text)  # waiting for a partner
    air = Air(clock, {"Q1AAAA": (snr_ab, condition, offset_hz), "Q2BBBB": (snr_ba, condition, -offset_hz)}, seed)  # the band
    log = []  # (time, callsign, what, detail) for everything that happens
    locked = {}  # callsign -> when it became locked
    errors = []  # anything that went wrong inside a station thread

    def runner_for(station, other, seed_rx):  # one station's thread
        sink = Sink(air, station.call, clock)  # its sound output
        source = Source(air, station.call, seed_rx)  # its receiver audio

        def on_transmit(tx, on):  # the transmitter comes on or goes off
            if on:  # coming on
                sink.current = tx  # what is being sent
            log.append((clock.monotonic(), station.call, "tx on" if on else "tx off", f"{tx.kind} L{tx.level} {tx.seconds:.1f}s"))  # kept

        def on_frame(result):  # every report the receiver makes
            if result.ok:  # read
                log.append((clock.monotonic(), station.call, "heard", f"type {result.frame_type} L{result.level}"))  # kept

        def on_tick(st, now):  # once a loop
            if st.state in ("LOCKED", "DEGRADED") and st.call not in locked:  # just locked
                locked[st.call] = clock.monotonic()  # when

        def should_stop():  # ten times a second
            return clock.monotonic() - start > limit_s or (station.state == "RELEASED" and other.state == "RELEASED")  # time up, or both finished

        clock.begin()  # wait for a turn to run
        try:  # whatever happens
            runner.run_station(station, source, sink, Ptt(clock, key_s, unkey_s), say=lambda line: log.append((clock.monotonic(), station.call, "say", line)), should_stop=should_stop, on_transmit=on_transmit, on_frame=on_frame, on_tick=on_tick, listen_first=False)  # the live loop
        except Exception as exc:  # a fault
            errors.append(repr(exc))  # kept
        finally:  # always
            clock.done()  # this thread no longer holds time back

    start = clock.monotonic()  # the start of the run
    threads = [threading.Thread(target=runner_for, args=(a, b, seed + 101)), threading.Thread(target=runner_for, args=(b, a, seed + 202))]  # one thread each
    try:  # run them
        for th in threads:  # start both
            th.start()  # off it goes
        for th in threads:  # wait for both
            th.join()  # finished
    finally:  # always
        runner.time = saved  # the real clock back
    log.sort(key=lambda item: item[0])  # in time order
    return measure(log, air, locked, start, a, b, errors)  # the figures


def measure(log, air, locked, start, a, b, errors):  # the three timings from one run
    """Return a dict of measurements (seconds) and the timeline."""
    heard = [(t, call, what) for t, call, kind, what in log if kind == "heard"]  # every frame read, by whom and when
    out = {"errors": errors, "delivered_a": list(a.delivered), "delivered_b": list(b.delivered), "log": log}  # the raw material
    beacons = [(s, e) for sender, s, e, _h, tx in air.sent if tx is not None and tx.kind == "beacon"]  # every beacon on the air
    beacon_heard = next((t for t, call, what in heard if call == "Q2BBBB" and what.startswith("type 2 ")), None)  # when the answering station read a beacon (frame type 2)
    if beacon_heard is not None:  # it did
        s, e = max(((s, e) for s, e in beacons if s <= beacon_heard), default=(None, None))  # the beacon it read
        out["beacon_s"] = e - s  # the beacon's airtime
        out["identify_after_start_s"] = beacon_heard - s  # from its first tone to read
        out["identify_after_end_s"] = beacon_heard - e  # from its last tone to read (negative: read before it ended)
        out["lock_s"] = max(locked.values()) - beacon_heard if len(locked) == 2 else float("nan")  # beacon read to both stations locked
        out["callup_s"] = (max(locked.values()) - beacons[0][0]) if len(locked) == 2 else float("nan")  # from the first beacon's start to both locked
    delays = []  # identification delays of every frame read (not only beacons)
    for t, call, what in heard:  # each frame read
        frames = [(s0, e0) for sender, s0, e0, _h, _tx in air.sent if sender != call and s0 <= t]  # the other station's transmissions started by then
        if frames:  # one
            delays.append(t - max(frames)[1])  # read this long after the latest of them ended
    out["identify_all_after_end_s"] = float(np.median(delays)) if delays else float("nan")  # typical, over all frames read
    messages = [(s, e) for sender, s, e, _h, tx in air.sent if tx is not None and tx.kind == "message"]  # every message frame on the air
    gaps = [messages[i + 1][0] - messages[i][1] for i in range(len(messages) - 1)]  # from the end of one to the start of the next
    out["messages_sent"] = len(messages)  # how many message frames went
    out["message_gap_s"] = float(np.median(gaps)) if gaps else float("nan")  # typical gap between message frames
    out["message_gap_mean_s"] = float(np.mean(gaps)) if gaps else float("nan")  # the mean gap
    out["message_airtime_s"] = float(np.mean([e - s for s, e in messages])) if messages else float("nan")  # typical message frame length
    if len(locked) == 2:  # the lock was made
        done = [t for t, call, kind, what in log if kind == "say" and "delivered" in what]  # every delivery the stations reported
        out["traffic_s"] = (max(done) - max(locked.values())) if done else float("nan")  # from the lock to the last delivery
    out["total_s"] = (max(e0 for _x, _s0, e0, _h, _tx in air.sent) - start) if air.sent else float("nan")  # from the start to the last transmission's end
    return out  # the figures


SCENARIOS = [  # the standard paths: (name, SNR Q1->Q2, SNR Q2->Q1, fading condition)
    ("good, steady", 5.0, 5.0, "awgn"),  # both ways strong (L4 traffic)
    ("fair, moderate fading", -4.0, -4.0, "moderate"),  # the middle levels, fading
    ("weak, steady", -11.0, -11.0, "awgn"),  # near L1/L2
]  # end of the list


def main(argv=None):  # the command line
    """Run the chosen contacts and print their timings; return 0."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])  # the options
    parser.add_argument("--snr", type=float, default=None, help="one SNR for both directions, in dB (default: the standard set of paths)")  # a single path
    parser.add_argument("--condition", default="awgn", help="fading condition with --snr: awgn, good, moderate or poor")  # its fading
    parser.add_argument("--seeds", type=int, default=2, help="runs per path, each with its own random numbers")  # repeats
    parser.add_argument("--python", action="store_true", help="run the Python reference stations instead of the compiled ones")  # which stations
    parser.add_argument("--plain", action="store_true", help="turn the combined reply of 0.50 off (acknowledgments and messages as separate transmissions, as in 0.48)")  # the comparison
    parser.add_argument("--each", type=int, default=0, help="messages each way, of about 30 characters (default: the standard three one way and two back, of 7 characters)")  # a chat
    parser.add_argument("--csv", default=None, help="also write one row per run to this CSV file")  # the table
    parser.add_argument("--verbose", action="store_true", help="print every run's timeline")  # detail
    args = parser.parse_args(argv)  # read them
    scenarios = [(f"{args.snr:+.0f} dB {args.condition}", args.snr, args.snr, args.condition)] if args.snr is not None else SCENARIOS  # which paths
    keys = ["total_s", "beacon_s", "identify_after_start_s", "identify_after_end_s", "identify_all_after_end_s", "lock_s", "callup_s", "message_airtime_s", "message_gap_s", "message_gap_mean_s", "traffic_s", "messages_sent"]  # the columns
    rows = []  # every run's figures
    for name, ab, ba, condition in scenarios:  # each path
        for seed in range(1, args.seeds + 1):  # each run
            traffic = {"messages": tuple(f"LINE {i + 1} FROM THE CALLING STATION" for i in range(args.each)), "replies": tuple(f"LINE {i + 1} FROM THE ANSWERING ONE" for i in range(args.each))} if args.each else {}  # a chat of longer lines, when asked for
            out = run_contact(ab, ba, condition, seed=seed, python=args.python, combine=not args.plain, **traffic)  # one contact
            row = {"path": name, "seed": seed, **{k: out.get(k, float("nan")) for k in keys}, "delivered": len(out["delivered_a"]) + len(out["delivered_b"]), "errors": ";".join(out["errors"])}  # its figures
            rows.append(row)  # kept
            print(f"{name:24s} seed {seed}: " + ", ".join(f"{k} {row[k]:.1f}" for k in keys if isinstance(row[k], float)) + f", delivered {row['delivered']}/{2 * args.each or 5}" + (f", ERRORS {row['errors']}" if row["errors"] else ""))  # one line
            if args.verbose:  # the whole timeline
                for t, call, kind, what in out["log"]:  # each entry
                    if kind != "heard":  # the transmitter and the log lines say enough
                        print(f"    {t - 1000.0:8.1f}  {call}  {kind:6s}  {what}")  # one line
    print("\nmeans over the runs of each path:")  # the summary
    for name, _, _, _ in scenarios:  # each path
        mine = [row for row in rows if row["path"] == name]  # its runs
        print(f"{name:24s} " + ", ".join(f"{k} {np.nanmean([row[k] for row in mine]):.1f}" for k in ("identify_after_end_s", "lock_s", "callup_s", "message_gap_s", "message_gap_mean_s", "traffic_s", "total_s")) + f", delivered {sum(row['delivered'] for row in mine)}/{(2 * args.each or 5) * len(mine)}")  # one line: the averages
    if args.csv:  # a table is wanted
        with open(args.csv, "w", newline="") as f:  # the file
            writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))  # its columns
            writer.writeheader()  # the heading
            writer.writerows(rows)  # the rows
    return 0  # done


if __name__ == "__main__":  # run from the command line
    sys.exit(main())  # with its exit code
