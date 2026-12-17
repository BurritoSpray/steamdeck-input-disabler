"""Simulated check of which input devices the keyboard/mouse option reacts to.

Runs anywhere, no Deck or udev needed:

    python3 -m unittest discover tests

Devices are fakes that mirror the sysfs parent chain and udev properties of the
real ones. The parent chains for uhid and hidp come from the kernel's
drivers/hid/uhid.c and net/bluetooth/hidp/core.c.
"""
import logging
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_decky = types.ModuleType("decky")
_decky.DECKY_PLUGIN_DIR = ROOT
_decky.DECKY_PLUGIN_SETTINGS_DIR = tempfile.gettempdir()
_decky.logger = logging.getLogger("decky-test")
_decky.logger.addHandler(logging.NullHandler())
_decky.logger.propagate = False
sys.modules["decky"] = _decky
sys.path.insert(0, ROOT)

import main  # noqa: E402


class FakeDevice:
    """The parts of pyudev.Device that main.py uses."""

    def __init__(self, sys_name, subsystem, parent=None, props=None, vendor=None):
        self.sys_name = sys_name
        self.subsystem = subsystem
        self.parent = parent
        self.attributes = {"idVendor": vendor.encode()} if vendor else {}
        self._props = props or {}

    def get(self, key, default=None):
        return self._props.get(key, default)


def chain(*nodes):
    """Build a parent chain from (sys_name, subsystem[, idVendor]), outermost first."""
    parent = None
    for sys_name, subsystem, *vendor in nodes:
        parent = FakeDevice(sys_name, subsystem, parent, vendor=vendor[0] if vendor else None)
    return parent


def input_device(product, kinds, parent, sys_name="input30"):
    props = {"PRODUCT": product, "NAME": '"test"', "ID_INPUT": "1"}
    props.update({f"ID_INPUT_{k}": "1" for k in kinds})
    return FakeDevice(sys_name, "input", parent, props)


def uhid(hid_id):
    return chain(("uhid", "misc"), (hid_id, "hid"))


def hidp(hid_id, *above):
    return chain(*above, ("hci0", "bluetooth"), ("hci0:11", "bluetooth"), (hid_id, "hid"))


def usb(hid_id, vendor):
    return chain(
        ("0000:04:00.3", "pci"),
        ("usb1", "usb", "1d6b"),
        ("1-1", "usb", "05e3"),
        ("1-1.1", "usb", vendor),
        ("1-1.1:1.0", "usb"),
        (hid_id, "hid"),
    )


KEYBOARD = ("KEY", "KEYBOARD")
MOUSE = ("MOUSE",)

EXTERNAL = {
    # The keyboard from WayneBosworth's log in issue 2.
    "bluetooth keyboard, uhid": input_device(
        "5/4e8/7021/11b", KEYBOARD, uhid("0005:04E8:7021.000A")),
    "bluetooth mouse, uhid": input_device(
        "5/46d/b023/15", MOUSE, uhid("0005:046D:B023.000B")),
    "bluetooth keyboard, kernel hidp, UART adapter": input_device(
        "5/4e8/7021/11b", KEYBOARD, hidp("0005:04E8:7021.000A", ("serial0-0", "serial"))),
    "bluetooth mouse, kernel hidp, USB adapter": input_device(
        "5/46d/b023/15", MOUSE,
        hidp("0005:046D:B023.000B", ("usb1", "usb", "1d6b"), ("1-4", "usb", "0bda"))),
    "usb keyboard": input_device("3/3434/110/111", KEYBOARD, usb("0003:3434:0110.0007", "3434")),
    "usb mouse": input_device("3/46d/c08b/111", MOUSE, usb("0003:046D:C08B.0008", "046d")),
}

INTERNAL = {
    "deck lizard keyboard": input_device(
        "3/28de/1205/110", KEYBOARD, usb("0003:28DE:1205.0002", "28de")),
    "deck lizard mouse": input_device(
        "3/28de/1205/110", MOUSE, usb("0003:28DE:1205.0001", "28de")),
    "deck gamepad": input_device(
        "3/28de/1205/110", ("JOYSTICK",), usb("0003:28DE:1205.0003", "28de")),
    "steam virtual pad": input_device(
        "3/28de/11ff/1", ("JOYSTICK",), chain(("input", None))),
    "virtual pad id with keyboard and mouse flags": input_device(
        "3/28de/11ff/1", KEYBOARD + MOUSE, chain(("input", None))),
    "i2c touchscreen": input_device(
        "18/2808/1015/100", ("TOUCHSCREEN",),
        chain(("i2c-0", "i2c"), ("i2c-FTS3528:00", "i2c"), ("0018:2808:1015.0004", "hid"))),
    "i2c touchscreen flagged as mouse": input_device(
        "18/2808/1015/100", MOUSE,
        chain(("i2c-0", "i2c"), ("i2c-FTS3528:00", "i2c"), ("0018:2808:1015.0004", "hid"))),
    "acpi power button": input_device(
        "19/0/1/0", ("KEY",), chain(("LNXSYSTM:00", "acpi"), ("LNXPWRBN:00", "acpi"))),
    "acpi button flagged as keyboard": input_device(
        "19/0/1/0", KEYBOARD, chain(("LNXSYSTM:00", "acpi"), ("LNXPWRBN:00", "acpi"))),
    "at keyboard controller": input_device(
        "11/1/1/ab41", KEYBOARD, chain(("i8042", "platform"), ("serio0", "serio"))),
    # BlueZ's media-key device for headsets: Bluetooth bus, but udev doesn't
    # tag it as a keyboard.
    "bluetooth headset media keys": input_device("5/54c/d58/0", ("KEY",), chain(("input", None))),
    # Left to the Steam Controller support.
    "valve device over bluetooth, uhid": input_device(
        "5/28de/1303/1", KEYBOARD + MOUSE, uhid("0005:28DE:1303.000C")),
    "no product": input_device(None, KEYBOARD, chain(("input", None))),
    "malformed product": input_device("zz/1", KEYBOARD, chain(("input", None))),
}


class KbmDetection(unittest.TestCase):
    def setUp(self):
        self.plugin = main.Plugin()
        self.plugin._settings = {"enabled": True, "kbm_enabled": True}
        for name in ("_unbind_deck", "_rebind_deck"):
            patcher = mock.patch.object(main, name)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

    def test_external_devices_are_recognised(self):
        for label, device in EXTERNAL.items():
            with self.subTest(label):
                result = self.plugin._classify_device(device)
                self.assertIsNotNone(result)
                self.assertEqual(result[0], "kbm")

    def test_internal_devices_are_ignored(self):
        for label, device in INTERNAL.items():
            with self.subTest(label):
                self.assertIsNone(self.plugin._classify_device(device))

    def test_option_off_ignores_external_devices(self):
        self.plugin._settings["kbm_enabled"] = False
        for label, device in EXTERNAL.items():
            with self.subTest(label):
                self.assertIsNone(self.plugin._classify_device(device))

    def test_bluetooth_keyboard_disables_then_restores_the_deck_pad(self):
        keyboard = EXTERNAL["bluetooth keyboard, uhid"]
        self.plugin._handle_device_event("add", keyboard)
        self._unbind_deck.assert_called_once()
        self._rebind_deck.assert_not_called()
        # The hid parent is gone by the time udev reports the removal.
        gone = FakeDevice("input30", "input", chain(("uhid", "misc")), keyboard._props)
        self.plugin._handle_device_event("remove", gone)
        self._rebind_deck.assert_called_once()
        self.assertEqual(self.plugin._connected, {})


if __name__ == "__main__":
    unittest.main()
