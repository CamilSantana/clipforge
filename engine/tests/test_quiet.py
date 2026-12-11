import subprocess
import sys

from clipforge import quiet


def test_noop_outside_windows(monkeypatch):
    monkeypatch.setattr(quiet, "_installed", False)
    monkeypatch.setattr(sys, "platform", "linux")
    assert quiet.hide_child_consoles() is False


def test_adds_no_window_flag_on_windows(monkeypatch):
    seen = {}

    def fake_init(self, *args, **kwargs):
        seen.update(kwargs)

    monkeypatch.setattr(quiet, "_installed", False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess.Popen, "__init__", fake_init)
    assert quiet.hide_child_consoles() is True
    subprocess.Popen(["ffmpeg"])
    assert seen["creationflags"] & 0x08000000
    seen.clear()
    subprocess.Popen(["x"], creationflags=0x10)  # consola nueva pedida a propósito
    assert seen["creationflags"] == 0x10
