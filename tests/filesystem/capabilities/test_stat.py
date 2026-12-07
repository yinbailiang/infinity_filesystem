"""``stat`` 能力：per-path 语义与 per-call 结果。"""

from __future__ import annotations

from infinity_filesystem.filesystem.capabilities import ClockKind, FileInfo, FileKind, MtimeInfo, StatCapability


def test_stat_returns_snapshot() -> None:
    info = FileInfo(name='a.infd', kind=FileKind.FILE, size=1)
    assert StatCapability(stat=lambda: info).stat() == info


def test_stat_capability_carries_per_path_semantics() -> None:
    info = FileInfo(name='a.infd', kind=FileKind.FILE)
    capability = StatCapability(mtime=MtimeInfo(clock=ClockKind.LOGICAL), stat=lambda: info)
    assert capability.mtime is not None
    assert capability.mtime.clock is ClockKind.LOGICAL
    assert capability.stat() == info
    assert StatCapability(stat=lambda: info).mtime is None
