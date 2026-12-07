"""共用枚举与记录。"""

from __future__ import annotations

from infinity_filesystem.filesystem.capabilities import ClockKind, FileInfo, FileKind, MtimeInfo


def test_clock_kind_values() -> None:
    assert {kind.value for kind in ClockKind} == {'wall', 'logical', 'unknown'}


def test_file_kind_values() -> None:
    assert {kind.value for kind in FileKind} == {'file', 'directory', 'other'}


def test_mtime_info_defaults() -> None:
    mtime = MtimeInfo()
    assert mtime.clock is ClockKind.UNKNOWN
    assert mtime.resolution_ns is None
    assert mtime.settable is False


def test_file_info_holds_per_call_values() -> None:
    info = FileInfo(name='a.infd', kind=FileKind.FILE)
    assert info.size is None
    assert info.mtime_ns is None
    stamped = FileInfo(name='a.infd', kind=FileKind.FILE, size=1, mtime_ns=2)
    assert stamped.mtime_ns == 2
