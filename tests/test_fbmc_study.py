"""Tests for tools/fbmc_study.py, the FBMC-SS comparison study (a study tool: nothing in it is part of the Kestrel signal)."""

import os  # paths
import sys  # the import path

import numpy as np  # numerical arrays

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))  # the study tools' folder

import fbmc_study as F  # the tool under test  # noqa: E402


def _short():  # the short class's data and coded bits
    """Return (data bits with their check value, coded bits) of a short-class frame."""
    data = np.random.default_rng(3).integers(0, 2, F.SHORT_BITS - 16).astype(np.uint8)  # random data
    data = np.concatenate([data, F.crc16(data)])  # with its check value
    return data, F.ldpc.encode(data)  # and coded


def test_frame_keeps_to_its_band_and_power():  # the transmitter
    """An FBMC-SS frame has the power asked for, stays inside 300 to 2700 Hz, and its peak-to-average power is under 6 dB."""
    _data, coded = _short()  # something to send
    samples = 20 * F.FS  # twenty seconds is enough
    x, papr = F.fb_build(coded[:100], samples, 0.5)  # a frame
    assert abs(float(np.mean(x * x)) - 0.5) < 1e-9 and papr < 6.0  # the power, and the peak figure
    spectrum = np.abs(np.fft.rfft(x)) ** 2  # its spectrum
    freq = np.fft.rfftfreq(len(x), 1.0 / F.FS)  # each bin's frequency
    assert spectrum[(freq >= 300) & (freq <= 2700)].sum() / spectrum.sum() > 0.999  # nearly all of it in band


def test_both_classes_read_back_clean():  # transmitter and receiver agree
    """With no noise, the short and the long class are read back exactly, on the first try."""
    data, coded = _short()  # the short class
    samples = 88 * F.FS  # an L0 frame's length
    x, _papr = F.fb_build(coded, samples, 0.5)  # the frame
    y = np.concatenate([np.zeros(F.LEAD), x, np.zeros(F.LEAD)])  # quiet either side
    bits, how = F.fb_receive(y, F.LEAD, samples, len(coded), F.decode_short)  # read
    assert bits is not None and np.array_equal(bits, data) and how == "1 s"  # exactly, first try
    fields = F.longbeacon.pack(F.CALL, F.GRID)  # the long class
    ldata = np.concatenate([fields, F.crc16(fields)])  # with its check value
    lcoded = F.conv_encode(ldata)  # coded
    x, _papr = F.fb_build(lcoded, 64 * F.FS, 0.5)  # the frame
    y = np.concatenate([np.zeros(F.LEAD), x, np.zeros(F.LEAD)])  # quiet either side
    bits, _how = F.fb_receive(y, F.LEAD, 64 * F.FS, len(lcoded), F.decode_long)  # read
    assert bits is not None and np.array_equal(bits, ldata)  # exactly


def test_noise_alone_is_not_read():  # no false frames
    """Noise alone passes neither class's checks."""
    rng = np.random.default_rng(9)  # repeatable
    y = rng.standard_normal(90 * F.FS)  # noise
    assert F.fb_receive(y, F.LEAD, 88 * F.FS, 2 * F.SHORT_BITS, F.decode_short)[0] is None  # nothing read


def test_reach_is_the_last_good_point_from_the_top():  # the summary's measure
    assert F.reach({-10: 1.0, -12: 0.95, -14: 0.8, -16: 0.92}) == -12  # a good point below a bad one does not count
    assert F.reach({-10: 0.5}) is None  # none good
