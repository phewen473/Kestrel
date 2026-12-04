"""Tests of the + and - buttons at the ends of the panel's level sliders (since 0.47)."""

import os  # paths
import sys  # the import path

import pytest  # skipping the window test where no window can be made

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))  # the panel lives in tools/
import kestrel_panel as kp  # the panel


class Coarse:  # a stand-in sound device that only takes every fifth percent
    def __init__(self, level):  # start at a level
        self.level = level  # where it is

    def get(self):  # the level, as Windows would report it
        return self.level  # as it stands

    def set(self, level):  # ask for a level
        self.level = round(level * 20) / 20  # it rounds to its own coarse steps


class Fine:  # a stand-in sound device that takes any level
    def __init__(self, level):  # start at a level
        self.level = level  # where it is

    def get(self):  # the level
        return self.level  # as it stands

    def set(self, level):  # ask for a level
        self.level = level  # taken exactly


def test_one_press_is_one_exact_step():  # the arithmetic of a press
    assert kp.stepped(0.25, 1, kp.TX_STEP) == 0.255 and kp.stepped(0.25, -1, kp.TX_STEP) == 0.245  # half a percent of drive each way
    assert kp.stepped(0.2537, 1, kp.TX_STEP) == 0.26 and kp.stepped(0.2537, -1, kp.TX_STEP) == 0.25  # from between steps (after a drag): onto a whole step, the right way
    assert kp.stepped(0.999, 1, kp.TX_STEP) == 1.0 and kp.stepped(0.001, -1, kp.TX_STEP) == 0.0  # never past either end
    value = 0.25  # ten presses up and ten down...
    for sign in [1] * 10 + [-1] * 10:  # ...one after another
        value = kp.stepped(value, sign, kp.TX_STEP)  # each a step
    assert value == 0.25  # ...end exactly where they began: no drift


def test_receive_level_moves_one_percent_a_press():  # an ordinary sound device
    device = Fine(0.5)  # at half
    assert kp.step_device(device, 1) == pytest.approx(0.51) and kp.step_device(device, -1) == pytest.approx(0.50)  # up one percent, and back
    assert kp.step_device(Fine(0.4567), 1) == pytest.approx(0.47)  # from between steps: to the next whole percent
    assert kp.step_device(Fine(1.0), 1) == 1.0 and kp.step_device(Fine(0.0), -1) == 0.0  # the ends stay put, without going round in circles


def test_a_coarse_device_still_moves_on_every_press():  # a device that rounds small changes away
    device = Coarse(0.5)  # at half, taking only 45 %, 50 %, 55 %...
    assert kp.step_device(device, 1) == pytest.approx(0.55)  # one press reaches the next level it takes
    assert kp.step_device(device, -1) == pytest.approx(0.50) and kp.step_device(device, -1) == pytest.approx(0.45)  # and each press down likewise


def test_buttons_fit_beside_the_meters_and_work():  # the controls themselves, in a window that is never shown
    import tkinter as tk  # the windows
    from tkinter import ttk  # themed controls
    from live import theme  # the themes
    try:  # a window may not be possible here
        root = tk.Tk()  # the window
    except tk.TclError:  # no display
        pytest.skip("no display for a window")  # nothing to test
    try:  # whatever happens, close the window
        root.withdraw()  # never shown
        panel = kp.Panel.__new__(kp.Panel)  # a panel without its start-up
        panel.root, panel.settings, panel.sink, panel.level_check = root, {"gain": "0.250", "audio_in": ""}, None, 0.0  # the few things the meters need
        theme.apply(root, "dark")  # the styles, the small buttons' among them
        panel.colors = theme.palette("dark")  # and the colors the meters are drawn in
        saved = []  # each time the settings were saved
        panel.save_settings = lambda: saved.append(panel.settings["gain"])  # note it
        found, kp.mixer.find = kp.mixer.find, lambda name, kind: None  # no Windows level control to begin with
        try:  # put the real search back afterwards
            holder = ttk.Panedwindow(root, orient="horizontal")  # what the meters are added to
            holder.pack()  # placed
            panel._meters(holder)  # build the meters, sliders and buttons
        finally:  # always
            kp.mixer.find = found  # the real search again
        root.update_idletasks()  # let Tk work the sizes out
        assert panel.rx_slider.master.winfo_reqheight() <= panel.rx_meter.winfo_reqheight()  # buttons and slider need no more height than the meter beside them
        assert all("disabled" in button.state() for button in panel.rx_steps)  # no Windows control: the receive buttons are grayed out
        panel.step_press(panel.rx_steps[0], panel.rx_step, 1)  # and pressing one...
        assert panel.step_job is None  # ...starts nothing
        panel.rx_level = Coarse(0.5)  # a device appears
        panel.rx_step(1)  # one press up
        assert panel.rx_value.get() == pytest.approx(0.55)  # the slider shows where the device went
        panel.tx_step(1)  # one press of the transmit +
        assert panel.tx_value.get() == pytest.approx(0.255) and panel.settings["gain"] == "0.255"  # half a percent more drive
        panel.step_press(panel.tx_steps[1], panel.tx_step, -1)  # the transmit - goes down: one step at once
        assert panel.tx_value.get() == pytest.approx(0.25) and panel.step_job is not None  # and a repeat is waiting
        panel.step_release(panel.save_settings)  # let go
        assert panel.step_job is None and saved == ["0.250"]  # no repeat left, and the level remembered
    finally:  # always
        root.destroy()  # close the window
