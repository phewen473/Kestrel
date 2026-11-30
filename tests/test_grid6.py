"""Tests: six-character grid locators (signal version 0.45) in beacons, answers, long beacons and the panel's distances."""
import numpy as np  # arrays
import pytest  # the test runner

from modem import control, native  # the fields, and the compiled library
from modem.params import CONTROL_BITS, FRAME_TYPE_ANSWER, FRAME_TYPE_BEACON, GRID_BITS  # frame sizes


def test_tidy_grid_accepts_four_or_six_and_writes_the_usual_form():  # what Settings and the contact book accept
    assert control.tidy_grid(" em93UB ") == "EM93ub"  # any case in; field and square in capitals, subsquare small
    assert control.tidy_grid("fn31") == "FN31"  # four characters still accepted
    for bad in ("EM9", "EM93u", "EM93yz", "SS00aa", "EM9a", "EM93ub1", ""):  # wrong length, letters past X, field past R, a letter for a digit, too long, nothing
        with pytest.raises(ValueError):  # refused
            control.tidy_grid(bad)  # tried


def test_grid_field_is_25_bits_and_keeps_four_or_six_characters():  # the field itself
    assert GRID_BITS == 25 and CONTROL_BITS[FRAME_TYPE_BEACON] == 111 and CONTROL_BITS[FRAME_TYPE_ANSWER] == 157  # the 0.45 sizes
    for grid, back in (("EM93ub", "EM93ub"), ("em94", "EM94"), ("AA00aa", "AA00aa"), ("RR99xx", "RR99xx")):  # six, four, the lowest and the highest
        bits = control.grid_to_bits(grid)  # packed
        assert len(bits) == GRID_BITS and control.bits_to_grid(bits) == back  # 25 bits, and back unchanged
    assert control.bits_to_int(control.grid_to_bits("RR99xx")) < (1 << GRID_BITS) - 1  # the highest locator stays below "no locator"


def test_beacon_and_answer_carry_six_characters_compiled_and_python():  # both programs pack the same bits
    report = control.ChannelReport(-12.0, 0.1, 2.0, 1)  # any report
    beacon = control.pack_beacon("Q1AA", "EM93ub", (0, 1, 2), rig=1035, watts=50)  # a beacon (compiled when the library is in use)
    answer = control.pack_answer("Q1AA", "Q2BB", report, (0, 1), grid="FM05ow")  # an answer
    assert control.unpack(FRAME_TYPE_BEACON, beacon)["grid"] == "EM93ub" and control.unpack(FRAME_TYPE_ANSWER, answer)["grid"] == "FM05ow"  # read back
    saved, native._lib = native._lib, None  # the pure Python reference
    try:  # always put the library back
        assert np.array_equal(control.pack_beacon("Q1AA", "EM93ub", (0, 1, 2), rig=1035, watts=50), beacon)  # the same beacon bits from Python
        assert np.array_equal(control.pack_answer("Q1AA", "Q2BB", report, (0, 1), grid="FM05ow"), answer)  # and the same answer bits
        assert control.unpack(FRAME_TYPE_BEACON, beacon)["grid"] == "EM93ub"  # Python reads the six characters too
    finally:  # whatever happened
        native._lib = saved  # the library back


def test_long_beacon_carries_six_characters_and_long_notes_still_read():  # the long frame, 76 field bits since 0.45
    from modem import longbeacon, longnote  # the long frame and the notes sent in it
    from modem.crc import crc16  # the long frame's check value
    from modem.longbeacon import decode_energies  # the long frame's decoder

    def strong(fields):  # the tone energies of a clearly received long frame carrying `fields`
        tones = longbeacon.body_tones(np.concatenate([fields, crc16(fields)]))  # its body tones (fields and check value)
        energies = np.ones((len(tones), 32)) * 0.5  # a quiet band ...
        energies[np.arange(len(tones)), tones] = 40.0  # ... with the frame's tones strong
        return energies  # ready to decode
    assert longbeacon.FIELD_BITS == 76 and abs(longbeacon.SECONDS - 64.17) < 0.01  # 76 bits, 64.2 s
    fields, _ = decode_energies(strong(longbeacon.pack("Q1AAAA", "EM93ub")))  # a long beacon, read
    assert fields["origin"] == "Q1AAAA" and fields["grid"] == "EM93ub"  # the six characters arrived
    note = longnote.framed(longnote.pack_callup("Q1AAAA", "Q2BB", "call"))  # a long call-up in the long frame
    assert len(note) == 76 and note[-1] == 1 and not note[65:75].any()  # 65 bits, ten spare zeros, the flag last
    fields, _ = decode_energies(strong(note))  # read
    assert fields is not None and fields["origin"] == "Q1AAAA"  # still read as a long call-up
    bad = note.copy()  # the same frame ...
    bad[70] = 1  # ... with a spare bit set (damage that a check could let through)
    assert decode_energies(strong(bad))[0] is None  # refused: the spare bits are always 0


def test_distance_text_marks_four_character_distances_as_rough():  # what the panel shows
    from live.contacts import approximate, distance_text  # the panel's distance helpers
    assert distance_text("EM93", "EM94") == "≈69 mi (4-char grid)" and approximate("EM93ub", "EM94")  # neighboring squares: only roughly known
    firm = distance_text("EM93ub", "EM94ww")  # both six characters
    assert firm.endswith(" mi") and "≈" not in firm and not approximate("EM93ub", "EM94ww")  # a firm distance
    assert distance_text("EM93ub", "EM94ww", bearing=True).startswith(firm + ", bearing ")  # with the bearing when asked
    assert distance_text("EM93", "nonsense") == ""  # not a locator: nothing shown
