"""Compare a filter-bank multicarrier spread-spectrum (FBMC-SS) style waveform with Kestrel's own frames, band by band.

A study only: nothing here is part of the Kestrel signal. FBMC-SS (Wasden,
Moradi and Farhang-Boroujeny; Laraway and others for HF) sends every symbol
on K non-overlapping subcarriers at once, each shaped by a root-Nyquist
filter, and the receiver weighs the subcarriers by how well each came
through, so a subcarrier covered by another station counts for little.

The test waveform is that idea fitted to what a Kestrel station has: one
2.4 kHz audio channel of an ordinary SSB transceiver.

  * 16 subcarriers 150 Hz apart, 375 to 2625 Hz (300 to 2700 Hz in all),
    75 symbols a second, root-raised-cosine shaping with roll-off 1;
  * the same symbol on every subcarrier, each turned by a fixed phase chosen
    for a low peak-to-average power;
  * known (pilot) symbols for the first second and then every fourth symbol;
  * two-level (BPSK) data symbols, each coded bit repeated across the frame.

Each FBMC-SS frame carries exactly what the Kestrel frame beside it carries,
coded with the same code, in the same airtime and with the same average
power: the "short" class is an L0 message frame of 38 characters (402 data
bits, Kestrel's LDPC code), the "long" class is the long frame (76 field
bits, Kestrel's convolutional code). So the comparison is of the waveforms
and their receivers alone.

The FBMC-SS receiver is given the frame's exact start and frequency, which a
real one would have to find; Kestrel's receiver has to find its own frame,
with the frequency error seen on the air. The FBMC-SS receiver estimates each
subcarrier's channel from the pilots, weighs and adds the subcarriers
(maximum-ratio combining, with each subcarrier's own noise level, measured
over the last two seconds), decodes, and tries again with the first pass's
soft decisions as extra pilots, for three smoothing times. That favors
FBMC-SS; where it still does not win, a real one would not either.

The scenarios are taken from the author's on-air logs of November 2026 on a
135-mile path (see SCENARIOS) and, with --pool20/--pool40/--pool80, use real
band noise cut from receive recordings made on each band
(tools/make_noise_pool.py). Run from the repository root:

    python tools/fbmc_study.py --trials 100 --pool80 <folder> --pool40 <folder> --pool20 <folder>

It writes results/fbmc_study.csv and prints, for every scenario, how many
frames in a hundred each waveform delivered at each SNR.
"""

import argparse  # reads the command-line options
import csv  # writes the results table
import os  # file paths and folders
import sys  # lets us add the repository root to the import path
import time  # timing
from functools import lru_cache  # things worked out once and kept
from multiprocessing import Pool  # runs trials on several processor cores at once

import numpy as np  # numerical arrays
from scipy.signal import fftconvolve  # fast filtering

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # the repository root (one level above tools/)
sys.path.insert(0, ROOT)  # make "modem" and "sim" importable when run as a script

from modem import LEVELS, build_frame, ldpc, receive  # levels, transmitter, the LDPC code, receiver  # noqa: E402
from modem import longbeacon  # the long frame  # noqa: E402
from modem.crc import crc16  # the body check value  # noqa: E402
from modem.fec import conv_encode, viterbi_decode  # the long frame's code  # noqa: E402
from modem.params import FRAME_TYPE_LONG  # the long frame's type number  # noqa: E402
from sim.channel import FS, NoisePool, _analytic, add_noise, add_pool_noise, watterson  # the channel's parts  # noqa: E402

K = 16  # subcarriers
RS = 75  # symbols a second on each subcarrier
SPS = FS // RS  # samples per symbol (160)
F0 = 375.0  # the lowest subcarrier's center, in hertz
DF = 150.0  # subcarrier spacing, in hertz (twice the symbol rate: with roll-off 1 the subcarriers just touch)
SPAN = 8  # the shaping filter's length, in symbols
TAPS = SPAN * SPS  # and in samples (1280: the FFT of that length has a bin on every subcarrier's center)
BIN0 = int(round(F0 * TAPS / FS))  # the FFT bin of the lowest subcarrier (40)
BIN_STEP = int(round(DF * TAPS / FS))  # bins between subcarriers (16)
PREAMBLE = RS  # known symbols at the start of a frame (one second)
PILOT_EVERY = 4  # after that, every fourth symbol is known
SMOOTH_S = (1.0, 0.4, 2.5)  # channel smoothing times tried, in seconds (typical, fast and slow fading)
NOISE_S = 2.0  # each subcarrier's noise level is measured over this long
TEXT = "NEXT FRAME STUDY 12" * 2  # 38 characters: the 50-character class, like the on-air test messages
SHORT_BITS = 402  # data bits of that frame's body, check value included (the k = 402 LDPC code)
CALL, GRID = "Q1AAAA", "EM93ub"  # the long frame's made-up contents
LEAD = FS  # a second of quiet before and after every frame
OFFSET_HZ = 1.2  # Kestrel frames arrive up to this far off frequency, either way (on the air: -0.8 to +1.4 Hz)
INTERFERER_DB = 0.0  # another station in the passband is this strong, as an SNR in 2.5 kHz (an ordinary FT8 signal)
KESTREL_HZ = (1440.0, 1550.0)  # where an interferer "on Kestrel's frequency" is placed (inside the L0 and long frames' tones, 1420 to 1575 Hz)

# The scenarios. Channel figures are (Doppler spread in Hz, delay between the two paths in ms, second path's power in dB, its frequency shift in Hz), or None for a steady path.
# On-air basis (135 miles, November 2026): 80 m - 184 frames, Doppler spread 0.1 / 0.5 / 1.5 Hz (10th / 50th / 90th percentile), fading index 0.5, heard at -10 to +4 dB one way and reported at -30 to -16 dB the other;
# 40 m - 20 frames, spread 0.1 Hz (4.6 Hz at the 90th percentile), fading index 0.0, +1 to +6 dB one way and -14 to -11 dB the other; 20 m - only long beacons read, at -32 to -24 dB, with 32 signatures too weak to read.
SCENARIOS = (  # name, band, channel, interference
    ("80 m typical (0.5 Hz, 1 ms)", "80", (0.5, 1.0, 0.0, 0.0), None),  # the median 80 m frame
    ("80 m slow NVIS (0.3 Hz, 0.8 ms, uneven paths)", "80", (0.3, 0.8, -4.0, 0.2), None),  # realistic near-vertical incidence: slow fades that take a whole short frame
    ("80 m disturbed (1.5 Hz, 3 ms)", "80", (1.5, 3.0, 0.0, 0.0), None),  # the 90th-percentile spread, with a long echo
    ("40 m quiet (0.1 Hz, 0.5 ms)", "40", (0.1, 0.5, 0.0, 0.0), None),  # the median 40 m frame
    ("40 m typical sky wave (0.5 Hz, 1 ms)", "40", (0.5, 1.0, 0.0, 0.0), None),  # ITU-R F.1487 mid-latitude moderate
    ("40 m flutter (4.6 Hz, 2 ms)", "40", (4.6, 2.0, 0.0, 0.0), None),  # the 90th-percentile spread
    ("20 m steady weak path", "20", None, None),  # inside the skip zone: a weak, steady ground-wave or scatter signal
    ("20 m sky wave (0.5 Hz, 1 ms)", "20", (0.5, 1.0, 0.0, 0.0), None),  # a longer path, ITU-R F.1487 mid-latitude moderate
    ("20 m scatter (3 Hz, 2 ms)", "20", (3.0, 2.0, 0.0, 0.0), None),  # back-scatter inside the skip zone: fast flutter
    ("80 m typical + two FT8 stations in the passband", "80", (0.5, 1.0, 0.0, 0.0), "ft8_any"),  # others anywhere in the 2.4 kHz
    ("80 m typical + FT8 station on Kestrel's frequency", "80", (0.5, 1.0, 0.0, 0.0), "ft8_on"),  # the worst case for a narrow signal
    ("80 m typical + carrier on Kestrel's frequency", "80", (0.5, 1.0, 0.0, 0.0), "carrier_on"),  # a steady carrier there
    ("40 m quiet + two FT8 stations in the passband", "40", (0.1, 0.5, 0.0, 0.0), "ft8_any"),  # the same three on 40 m
    ("40 m quiet + FT8 station on Kestrel's frequency", "40", (0.1, 0.5, 0.0, 0.0), "ft8_on"),  # (continued)
    ("40 m quiet + carrier on Kestrel's frequency", "40", (0.1, 0.5, 0.0, 0.0), "carrier_on"),  # (continued)
    ("20 m sky wave + two FT8 stations in the passband", "20", (0.5, 1.0, 0.0, 0.0), "ft8_any"),  # and on 20 m
    ("20 m sky wave + FT8 station on Kestrel's frequency", "20", (0.5, 1.0, 0.0, 0.0), "ft8_on"),  # (continued)
    ("20 m sky wave + carrier on Kestrel's frequency", "20", (0.5, 1.0, 0.0, 0.0), "carrier_on"),  # (continued)
)  # end of the scenarios
SNRS = {"short": tuple(range(-24, -9, 2)), "long": tuple(range(-32, -17, 2))}  # SNRs tried for each class of frame (2.5 kHz)
SNRS_INTERFERENCE = {"short": (-20, -16, -12, -8), "long": (-28, -24, -20, -16)}  # fewer points for the interference scenarios
_POOLS = {}  # band -> its noise pool, opened once per worker
_POOL_FOLDERS = {}  # band -> the folder of its noise pool (none: white noise)


@lru_cache(maxsize=None)  # worked out once
def pulse():  # the shaping filter
    """Return the root-raised-cosine filter (roll-off 1, TAPS samples, unit energy), sampled half a sample off center so that it is symmetric."""
    t = (np.arange(TAPS) - TAPS / 2 + 0.5) / SPS  # time of each tap, in symbols
    g = 4.0 * np.cos(2.0 * np.pi * t) / (np.pi * (1.0 - 16.0 * t * t))  # the roll-off 1 form (its two singular points fall between taps)
    return g / np.sqrt(np.sum(g * g))  # unit energy


def composite(gains):  # every subcarrier's pulse, added
    """Return the complex pulse a symbol is sent as: the shaping filter on all K subcarriers at once, each turned by its gain."""
    m = np.arange(TAPS)  # tap numbers
    carriers = np.exp(2j * np.pi * np.outer(F0 + DF * np.arange(K), m) / FS)  # each subcarrier's carrier over the pulse
    return pulse() * (gains[:, None] * carriers).sum(axis=0)  # shaped and added


def envelope_papr_db(c):  # peak-to-average power of a complex signal
    """Return the peak envelope power of `c` over its average power, in dB (what a transmitter's peak limit sees)."""
    p = np.abs(c) ** 2  # envelope power
    return float(10.0 * np.log10(p.max() / p.mean()))  # the ratio


@lru_cache(maxsize=None)  # worked out once per process
def gains():  # the subcarriers' fixed phases
    """Return K unit gains chosen for a low peak-to-average power: Newman's quadratic phases, improved by a short repeatable random search."""
    rng = np.random.default_rng(20261130)  # repeatable
    test = 1.0 - 2.0 * rng.integers(0, 2, 256)  # a stretch of random symbols to measure on
    up = np.zeros(len(test) * SPS, dtype=complex)  # room for them at the sample rate
    up[::SPS] = test  # one symbol every SPS samples

    def papr(g):  # the measure
        return envelope_papr_db(fftconvolve(up, composite(g))[TAPS:-TAPS])  # of the steady part

    best = np.exp(1j * np.pi * np.arange(K) ** 2 / K)  # Newman phases
    best_db = papr(best)  # their figure
    for _ in range(150):  # a short search around them
        trial = best * np.exp(1j * rng.normal(0.0, 0.5, K))  # nudged phases
        got = papr(trial)  # measured
        if got < best_db:  # better
            best, best_db = trial, got  # kept
    return best  # the gains


@lru_cache(maxsize=None)  # one plan per frame shape
def plan(samples, coded_bits):  # where everything goes in a frame
    """Return the layout of an FBMC-SS frame no longer than `samples` carrying `coded_bits` coded bits.

    A dict: nsym (symbols), pilot (True where a symbol is known), known (the
    known symbols' values, +1 or -1), scramble (the data symbols' signs),
    bit_of (for each data symbol, the coded bit it carries), repeats.
    """
    rng = np.random.default_rng(1973 + coded_bits)  # repeatable
    nsym = (samples - TAPS) // SPS  # symbols that fit
    pilot = np.zeros(nsym, dtype=bool)  # known symbols
    pilot[:PREAMBLE] = True  # the first second
    pilot[PREAMBLE::PILOT_EVERY] = True  # then every fourth
    data_pos = np.flatnonzero(~pilot)  # the rest carry data
    repeats = len(data_pos) // coded_bits  # how often each coded bit goes
    spare = data_pos[repeats * coded_bits:]  # data places left over
    pilot[spare] = True  # are known symbols too
    data_pos = data_pos[:repeats * coded_bits]  # the data places used
    order = rng.permutation(len(data_pos))  # each repeat lands somewhere else in the frame (time diversity)
    return {"nsym": nsym, "pilot": pilot, "known": 1.0 - 2.0 * rng.integers(0, 2, nsym), "scramble": 1.0 - 2.0 * rng.integers(0, 2, nsym),  # (continued)
            "data_pos": data_pos, "bit_of": order % coded_bits, "repeats": repeats}  # the layout


def fb_build(coded, samples, power):  # the FBMC-SS transmitter
    """Return (audio, peak-to-average power in dB) of a frame carrying the coded bits `coded`: `samples` long, average power `power` over that length."""
    lay = plan(samples, len(coded))  # where everything goes
    sym = np.where(lay["pilot"], lay["known"], 0.0)  # the known symbols
    sym[lay["data_pos"]] = (1.0 - 2.0 * coded[lay["bit_of"]]) * lay["scramble"][lay["data_pos"]]  # the data symbols: 0 -> +1, 1 -> -1, scrambled
    up = np.zeros(lay["nsym"] * SPS, dtype=complex)  # at the sample rate
    up[::SPS] = sym  # one symbol every SPS samples
    c = fftconvolve(up, composite(gains()))  # every symbol as its composite pulse
    x = np.zeros(samples)  # the frame
    x[:len(c)] = c.real[:samples]  # the audio is the real part
    return x * np.sqrt(power / np.mean(x * x)), envelope_papr_db(c[TAPS:-TAPS])  # at the wanted power, and its peak-to-average figure


def _smooth(values, kernel):  # smooth along time
    """Return `values` (symbols by subcarriers) smoothed along time with `kernel`."""
    return fftconvolve(values, kernel[:, None], mode="same")  # every subcarrier at once


def fb_soft(y, start, lay):  # the filter bank
    """Return the matched-filter output of every subcarrier at every symbol (symbols by subcarriers), with the fixed phases taken off."""
    frames = np.lib.stride_tricks.sliding_window_view(y[start:], TAPS)[::SPS][:lay["nsym"]]  # the stretch of audio under each symbol's pulse
    bins = np.fft.rfft(frames * pulse(), axis=1)[:, BIN0 + BIN_STEP * np.arange(K)]  # shaped, then one FFT bin per subcarrier
    return bins * np.conj(gains())  # the transmitter's phases removed


def fb_llrs(u, lay, coded_bits, smooth_s, extra=None):  # soft coded bits from the filter bank's output
    """Return the soft value of each coded bit (positive = probably 0).

    The channel of each subcarrier is estimated from the known symbols
    (and, when `extra` gives soft values of the coded bits from an earlier
    pass, from the data symbols too), smoothed over `smooth_s` seconds; the
    subcarriers are added weighted by channel over noise.
    """
    ref = np.where(lay["pilot"], lay["known"], 0.0)  # what was sent, where known
    weight = lay["pilot"].astype(float)  # how far each symbol is trusted as a reference
    if extra is not None:  # an earlier pass's soft decisions
        soft = np.tanh(extra[lay["bit_of"]] / 2.0)  # each data symbol's likely value, -1 to +1
        ref[lay["data_pos"]] = np.sign(soft) * lay["scramble"][lay["data_pos"]]  # its likely sign
        weight[lay["data_pos"]] = np.abs(soft)  # trusted as far as the decision is sure
    size = max(3, int(smooth_s * RS) | 1)  # the smoothing window, an odd number of symbols
    kernel = np.hanning(size + 2)[1:-1]  # its shape
    if extra is not None:  # data symbols are references now
        kernel[size // 2] = 0.0  # so a symbol must not help estimate its own channel
    seen = u * (ref * weight)[:, None]  # the references' outputs, turned to the channel's phase
    h = _smooth(seen, kernel) / np.maximum(_smooth(np.tile(weight[:, None], (1, K)), kernel), 1e-9)  # each subcarrier's channel at each symbol
    known = lay["pilot"][:, None]  # the known symbols only, for the noise
    error = np.where(known, np.abs(u * lay["known"][:, None] - h) ** 2, 0.0)  # what is left of each known symbol after the channel
    box = np.ones(int(NOISE_S * RS) | 1)  # the noise window
    noise = _smooth(error, box) / np.maximum(_smooth(np.tile(lay["pilot"].astype(float)[:, None], (1, K)), box), 1e-9)  # each subcarrier's noise over the last two seconds
    noise = np.maximum(noise, 1e-3 * np.median(noise))  # never trusted as noiseless
    combined = (np.conj(h) * u / noise).sum(axis=1).real  # the subcarriers added, each by channel over noise
    data = 4.0 * combined[lay["data_pos"]] * lay["scramble"][lay["data_pos"]]  # the data symbols' soft values, unscrambled
    return np.bincount(lay["bit_of"], weights=data, minlength=coded_bits)  # every repeat of a coded bit added


def fb_receive(y, start, samples, coded_bits, decode):  # the FBMC-SS receiver
    """Return (bits or None, which try read it) for a frame starting at sample `start` of `y`; `decode` turns soft coded bits into checked data bits or None."""
    lay = plan(samples, coded_bits)  # where everything is
    u = fb_soft(y, start, lay)  # the filter bank's output
    for smooth_s in SMOOTH_S:  # each smoothing time
        llrs = fb_llrs(u, lay, coded_bits, smooth_s)  # from the known symbols alone
        bits = decode(llrs)  # try it
        if bits is not None:  # read
            return bits, f"{smooth_s:g} s"  # done
        llrs = fb_llrs(u, lay, coded_bits, smooth_s, extra=llrs)  # again, with the soft decisions as references
        bits = decode(llrs)  # try that
        if bits is not None:  # read
            return bits, f"{smooth_s:g} s, second pass"  # done
    return None, ""  # not read


def decode_short(llrs):  # the short class's code
    """Return the 402 data bits when the LDPC code's checks and the check value both pass, else None."""
    bits, ok = ldpc.decode(llrs, SHORT_BITS)  # Kestrel's body code
    return bits if ok and np.array_equal(crc16(bits[:-16]), bits[-16:]) else None  # both checks


def decode_long(llrs):  # the long class's code
    """Return the 92 data bits when the check value passes, else None."""
    bits = np.asarray(viterbi_decode(llrs))[:longbeacon.FIELD_BITS + 16]  # Kestrel's long-frame code
    return bits if np.array_equal(crc16(bits[:-16]), bits[-16:]) else None  # the check


def ft8_like(n, hz, power, rng):  # another station's signal
    """Return `n` samples of an FT8-like signal near `hz`: eight tones 6.25 Hz apart, 0.16 s each, 12.64 s on in every 15 s, at `power` while on."""
    out = np.zeros(n)  # silence
    begin = -int(rng.integers(0, 15 * FS))  # where in its 15-second cycle the stretch starts
    phase = 2.0 * np.pi * rng.random()  # a running phase, so tones join smoothly
    while begin < n:  # each transmission
        tones = hz + 6.25 * rng.integers(0, 8, 79)  # its 79 tones
        freq = np.repeat(tones, 1920)  # each 0.16 s long
        ph = phase + 2.0 * np.pi * np.cumsum(freq) / FS  # continuous phase
        wave = np.sqrt(2.0 * power) * np.cos(ph)  # the signal
        lo, hi = max(begin, 0), min(begin + len(wave), n)  # the part inside the stretch
        if hi > lo:  # some of it is
            out[lo:hi] = wave[lo - begin:hi - begin]  # placed
        begin += 15 * FS  # the next cycle
    return out  # the interferer


def interference(n, kind, noise_power, rng):  # the scenario's other signals
    """Return `n` samples of the interference `kind`, each signal INTERFERER_DB above the noise in 2.5 kHz."""
    power = noise_power * 10.0 ** (INTERFERER_DB / 10.0)  # each signal's power
    if kind == "ft8_any":  # two stations anywhere in the passband
        return ft8_like(n, rng.uniform(400.0, 2550.0), power, rng) + ft8_like(n, rng.uniform(400.0, 2550.0), power, rng)  # both
    if kind == "ft8_on":  # one on Kestrel's own tones
        return ft8_like(n, rng.uniform(*KESTREL_HZ) - 22.0, power, rng)  # centered there
    if kind == "carrier_on":  # a steady carrier there
        return np.sqrt(2.0 * power) * np.cos(2.0 * np.pi * rng.uniform(*KESTREL_HZ) * np.arange(n) / FS + 2.0 * np.pi * rng.random())  # the carrier
    return np.zeros(n)  # none


def channel(x, snr, cond, kind, band, rng, offset_hz=0.0):  # one pass through a scenario
    """Return `x` with a second of quiet either side, after the scenario's fading, a frequency offset, interference and the band's noise."""
    power = float(np.mean(x * x))  # the clean signal's power
    y = np.concatenate([np.zeros(LEAD), x, np.zeros(LEAD)])  # quiet either side
    if cond is not None or offset_hz:  # fading or an offset
        a = _analytic(y)  # the complex form
        if cond is not None:  # fading
            a = watterson(a, cond[0], cond[1], rng, FS, cond[2], cond[3])  # two paths
        y = (a * np.exp(2j * np.pi * offset_hz * np.arange(len(a)) / FS)).real  # shifted, and real again
    noise_power = power / 10.0 ** (snr / 10.0)  # the noise in 2.5 kHz
    if kind:  # other signals
        y = y + interference(len(y), kind, noise_power, rng)  # added
    folder = _POOL_FOLDERS.get(band)  # the band's noise pool, if one was given
    if folder:  # real band noise
        if band not in _POOLS:  # first use in this worker
            _POOLS[band] = NoisePool(folder)  # opened
        return add_pool_noise(y, snr, power, rng, _POOLS[band])  # from the pool
    return add_noise(y, snr, power, rng)  # white noise


def one(job):  # one trial: a Kestrel frame and an FBMC-SS frame through the same scenario
    """Return a dict of outcomes for one trial."""
    index, cls, snr, seed, folders = job  # what to try
    _POOL_FOLDERS.update(folders)  # the pools' folders (each worker is told)
    name, band, cond, kind = SCENARIOS[index]  # the scenario
    rng = np.random.default_rng(seed)  # random numbers
    row = {"scenario": name, "band": band, "class": cls, "snr": snr, "seed": seed, "kes": False, "kes_known": "", "fb": False, "fb_how": "", "fb_wrong": False}  # the outcome so far
    offset = float(rng.uniform(-OFFSET_HZ, OFFSET_HZ))  # the Kestrel frame's frequency error
    if cls == "short":  # an L0 message frame
        tx = build_frame(TEXT, 0)  # Kestrel's frame
        y = channel(tx, snr, cond, kind, band, rng, offset)  # through the scenario
        got = receive(y, long_beacons=False)  # found and read by the full receiver
        row["kes"] = bool(got.ok and got.text == TEXT)  # delivered?
        told = receive(y, long_beacons=False, candidates=[({"start": float(LEAD), "offset_hz": offset, "quality": 1.0}, LEVELS[0])])  # read with its start and frequency given
        row["kes_known"] = bool(told.ok and told.text == TEXT)  # delivered then?
        data = rng.integers(0, 2, SHORT_BITS - 16).astype(np.uint8)  # the same amount of data
        data = np.concatenate([data, crc16(data)])  # with its check value
        coded, decode = ldpc.encode(data), decode_short  # the same code
    else:  # a long frame
        tx = longbeacon.build_long_beacon(CALL, GRID)  # Kestrel's frame
        y = channel(tx, snr, cond, kind, band, rng, offset)  # through the scenario
        got = receive(y)  # found and read by the full receiver
        row["kes"] = bool(got.ok and got.frame_type == FRAME_TYPE_LONG and (got.fields or {}).get("origin") == CALL)  # delivered?
        data = longbeacon.pack(CALL, GRID)  # the same fields
        data = np.concatenate([data, crc16(data)])  # with their check value
        coded, decode = conv_encode(data), decode_long  # the same code
    fb, papr = fb_build(coded, len(tx), float(np.mean(tx * tx)))  # the FBMC-SS frame: same airtime, same average power
    y = channel(fb, snr, cond, kind, band, rng)  # through the same scenario (its own fading and noise)
    bits, how = fb_receive(y, LEAD, len(tx), len(coded), decode)  # read with its start and frequency given
    row["fb"] = bool(bits is not None and np.array_equal(bits, data))  # delivered?
    row["fb_wrong"] = bool(bits is not None and not np.array_equal(bits, data))  # passed its checks with wrong bits?
    row["fb_how"], row["papr"] = how, round(papr, 2)  # which try, and the frame's peak-to-average power
    return row  # the trial


def reach(points, need=0.9):  # the weakest SNR that still works
    """Return the lowest SNR at which at least `need` of the frames got through, with every stronger point as good; None if none. `points` is {snr: share}."""
    best = None  # none yet
    for snr in sorted(points, reverse=True):  # from the strongest down
        if points[snr] >= need:  # good here
            best = snr  # so far
        else:  # not good
            break  # stop at the last good one
    return best  # the reach


def main():  # the command line
    """Run the trials, write the table and print the comparison."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])  # options
    ap.add_argument("--trials", type=int, default=100, help="trials per scenario, class and SNR")  # how many
    ap.add_argument("--pool80", default="", help="noise pool folder for the 80 m scenarios (default: white noise)")  # real 80 m noise
    ap.add_argument("--pool40", default="", help="noise pool folder for the 40 m scenarios")  # real 40 m noise
    ap.add_argument("--pool20", default="", help="noise pool folder for the 20 m scenarios")  # real 20 m noise
    ap.add_argument("--only", default="", help="run only scenarios whose name contains this text")  # a subset
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 2), help="processes")  # how many cores
    ap.add_argument("--out", default=os.path.join(ROOT, "results", "fbmc_study.csv"), help="the results table")  # where to write
    args = ap.parse_args()  # read them
    folders = {band: folder for band, folder in (("80", args.pool80), ("40", args.pool40), ("20", args.pool20)) if folder}  # the pools given
    for band, folder in folders.items():  # check each before starting
        print(f"{band} m noise pool: {NoisePool(folder).seconds / 60:.1f} minutes of real band noise")  # it exists
    jobs = []  # every trial
    for index, (name, _band, _cond, kind) in enumerate(SCENARIOS):  # each scenario
        if args.only and args.only.lower() not in name.lower():  # not asked for
            continue  # skipped
        for cls in ("short", "long"):  # each class of frame
            for snr in (SNRS_INTERFERENCE if kind else SNRS)[cls]:  # each SNR
                jobs += [(index, cls, snr, 44000000 + 100000 * index + 1000 * (snr + 40) + 500 * (cls == "long") + i, folders) for i in range(args.trials)]  # its trials
    t0 = time.time()  # timing
    with Pool(args.workers, maxtasksperchild=200) as pool:  # several cores (workers renewed now and then, to keep memory down)
        rows = pool.map(one, jobs, chunksize=1)  # run
    print(f"{len(jobs)} trials in {time.time() - t0:.0f} s")  # timing
    papr = float(np.median([r["papr"] for r in rows]))  # the FBMC-SS frames' peak-to-average power
    os.makedirs(os.path.dirname(args.out), exist_ok=True)  # the results folder
    table = []  # one line per scenario, class and SNR
    for index, (name, band, _cond, _kind) in enumerate(SCENARIOS):  # each scenario
        for cls in ("short", "long"):  # each class
            mine = [r for r in rows if r["scenario"] == name and r["class"] == cls]  # its trials
            if not mine:  # not run
                continue  # skipped
            share = {"kes": {}, "kes_known": {}, "fb": {}}  # share delivered at each SNR
            for snr in sorted({r["snr"] for r in mine}):  # each SNR
                here = [r for r in mine if r["snr"] == snr]  # its trials
                for key in share:  # each receiver
                    values = [r[key] for r in here if r[key] != ""]  # its outcomes
                    share[key][snr] = float(np.mean(values)) if values else float("nan")  # the share delivered
                table.append({"scenario": name, "band": band, "class": cls, "snr_db": snr, "trials": len(here), "kestrel": round(100 * share["kes"][snr]),  # (continued)
                              "kestrel_start_given": "" if cls == "long" else round(100 * share["kes_known"][snr]), "fbmc_ss": round(100 * share["fb"][snr]), "fbmc_ss_wrong": sum(r["fb_wrong"] for r in here)})  # the line
            line = "  ".join(f"{snr:+d}: {round(100 * share['kes'][snr]):3d} / {round(100 * share['fb'][snr]):3d}" for snr in sorted(share["kes"]))  # Kestrel / FBMC-SS at each SNR
            k_reach, f_reach = reach(share["kes"]), reach(share["fb"])  # nine in ten
            say = lambda v: "none" if v is None else f"{v:+d} dB"  # noqa: E731 - a reach in words
            print(f"{name} [{cls}]\n    delivered in 100, Kestrel / FBMC-SS:  {line}\n    nine in ten from: Kestrel {say(k_reach)}, FBMC-SS {say(f_reach)} (equal average power); FBMC-SS at equal peak power {say(None if f_reach is None else int(round(f_reach + papr)))}")  # the scenario
    with open(args.out, "w", newline="") as handle:  # the table
        writer = csv.DictWriter(handle, fieldnames=list(table[0]))  # by column
        writer.writeheader()  # names
        writer.writerows(table)  # lines
    print(f"FBMC-SS frames' peak-to-average power: {papr:.1f} dB (a Kestrel frame: 0 dB); wrong frames passed by the FBMC-SS receiver: {sum(r['fb_wrong'] for r in rows)}")  # the peak figure and false decodes
    print(f"table: {args.out}")  # where it is
    return 0  # done


if __name__ == "__main__":  # run as a program
    sys.exit(main())  # run and report
