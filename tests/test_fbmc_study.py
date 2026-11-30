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


def test_multicode_patterns_are_orthogonal_and_labeled_apart():  # the multicode patterns
    """The 16 spreading patterns are orthogonal, every gain has size 1, and no two stand for the same bits."""
    patterns, labels = F.codes()  # the patterns and their bits
    assert np.allclose(patterns @ np.conj(patterns).T, F.K * np.eye(F.K)) and np.allclose(np.abs(patterns), 1.0)  # orthogonal, unit gains
    assert len({tuple(row) for row in labels}) == F.K and labels.shape == (F.K, F.MC_BITS)  # sixteen different four-bit labels


def test_multicode_frames_read_back_clean():  # multicode transmitter and receiver agree
    """With no noise, a multicode frame of either layout and either class is read back exactly on the first try, has the power asked for and a peak-to-average power under 6.5 dB."""
    data, coded = _short()  # the short class
    fields = F.longbeacon.pack(F.CALL, F.GRID)  # the long class
    ldata = np.concatenate([fields, F.crc16(fields)])  # with its check value
    for pilot_every in F.MC_PILOTS:  # each layout
        for sent, bits_in, samples, decode in ((data, coded, 88 * F.FS, F.decode_short), (ldata, F.conv_encode(ldata), 64 * F.FS, F.decode_long)):  # each class
            x, papr = F.mc_build(bits_in, samples, 0.5, pilot_every)  # the frame
            assert abs(float(np.mean(x * x)) - 0.5) < 1e-9 and papr < 6.5  # the power, and the peak figure
            y = np.concatenate([np.zeros(F.LEAD), x, np.zeros(F.LEAD)])  # quiet either side
            bits, how = F.mc_receive(y, F.LEAD, samples, len(bits_in), decode, pilot_every)  # read
            assert bits is not None and np.array_equal(bits, sent) and how == "1 s"  # exactly, first try


def test_multicode_trial_does_not_depend_on_what_else_runs():  # the multicode part's own random numbers
    """The multicode part of a trial gives the same outcome run alone as it does twice over."""
    job = (6, "long", -16, 123, {}, "multicode")  # a steady-path long frame, strong enough to read
    first, second = F.one(job), F.one(job)  # the same trial twice
    assert first["mc9"] is True and first["mc4"] is True and first == second  # read, and repeatable
    assert first["kes"] == "" and first["fb"] == ""  # the other waveforms were not run
