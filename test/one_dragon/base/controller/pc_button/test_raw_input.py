import ctypes
import struct
from threading import Event, current_thread

import pytest
import win32gui
from pynput import keyboard, mouse

from one_dragon.base.controller.pc_button import raw_input as raw
from one_dragon.base.controller.pc_button.pc_button_listener import (
    PcButtonListener,
    _button_name,
)


@pytest.fixture
def devices(monkeypatch: pytest.MonkeyPatch) -> dict[int, int]:
    owners = {}

    def register(usage: int, hwnd: int, *, remove: bool) -> None:
        assert current_thread() is raw._receiver.thread
        if remove:
            assert owners.pop(usage) == hwnd
        else:
            assert usage not in owners
            owners[usage] = hwnd

    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail('不应构造全局钩子')

    monkeypatch.setattr(raw, '_change', register)
    monkeypatch.setattr(keyboard, 'Listener', forbidden)
    monkeypatch.setattr(mouse, 'Listener', forbidden)
    return owners


def packet(kind: int, body: bytes) -> bytes:
    return struct.pack('@IIPP', kind, raw._HEADER.size + len(body), 0, 0) + body


def test_decode() -> None:
    decoder = raw._Decoder()
    for vk, scan, flags, expected in [(0x77, 0, 0, 'f8'), (0x11, 0, 2, 'ctrl_r'),
                                      (0x10, 54, 0, 'shift_r'), (0x12, 0, 0, keyboard.Key.alt_l.name)]:
        for release in (0, 1):
            data = packet(1, struct.pack('<4HII', scan, flags | release, 0, vk, 0, 0))
            (usage, key, down), = decoder.decode(data)
            assert (usage, _button_name(key), down) == (6, expected, not release)
    for vk, char, name in [(96, None, 'numpad_0'), (105, None, 'numpad_9'), (254, None, 'vk_254'),
                           (65, 'A', 'A'), (49, '1', '1'), (191, '?', '?')]:
        assert _button_name(keyboard.KeyCode(vk=vk, char=char)) == name
    data = packet(0, struct.pack('<IHHiiii', 0, 0x7ff, 0, 0, 5, 8, 0))
    assert decoder.decode(data) == [(2, f'mouse_{button}', down) for button in ('left', 'right', 'middle', 'x1', 'x2')
                                    for down in (True, False)]
    for bad in (data[:-1], b'', packet(1, b''), packet(2, bytes(24)), packet(0, bytes(24)),
                packet(0, struct.pack('<IH18x', 0, 0x400))):
        assert decoder.decode(bad) == []


def test_shared_delivery_and_self_stop(devices: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    data = packet(1, struct.pack('<4HII', 0, 0, 0, 0x77, 0, 0))

    def read(handle: int, command: int, buffer: object, size: object, header: int) -> int:
        if not handle:
            return -1
        ctypes.memmove(buffer, data, len(data))
        return len(data)

    monkeypatch.setattr(raw, '_read', read)
    captured = []
    done = Event()
    slow = Event()
    resume = Event()
    fast = Event()

    def record(key: str) -> None:
        captured.append(key)
        temporary.stop()
        done.set()

    def action(key: str) -> None:
        if not slow.is_set():
            slow.set()
            resume.wait(3)
        else:
            fast.set()

    main = PcButtonListener(action, True, True)
    temporary = PcButtonListener(record, True, ordered=True)
    try:
        main.start()
        main.start()
        temporary.start()
        thread = raw._receiver.thread
        assert devices[6] == devices[2]
        win32gui.PostMessage(devices[6], 255, 1, 0)
        win32gui.PostMessage(devices[6], 255, 1, 1)
        assert done.wait(2) and slow.wait(2)
        win32gui.PostMessage(devices[6], 255, 1, 1)
        assert fast.wait(2)
        assert captured == ['f8']
    finally:
        resume.set()
        temporary.stop()
        main.stop()
        main.stop()
    assert not devices and not thread.is_alive()
    assert not win32gui.IsWindow(raw._receiver.window.result())


def test_rollback_and_restart(devices: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    register = raw._change

    def fail(usage: int, hwnd: int, *, remove: bool) -> None:
        if usage == 2:
            raise OSError('设备占用')
        register(usage, hwnd, remove=remove)

    listener = PcButtonListener(lambda key: None, True, True)
    with monkeypatch.context() as patch:
        patch.setattr(raw, '_change', fail)
        with pytest.raises(OSError, match='设备占用'):
            listener.start()
    assert not devices and raw._receiver.thread is None
    for _ in range(2):
        listener.start()
        assert set(devices) == {2, 6}
        listener.stop()
        assert not devices
