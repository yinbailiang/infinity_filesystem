"""``stat`` 能力：接口声明、per-path 语义与 per-call 结果。"""

from __future__ import annotations

import inspect
from types import TracebackType

from infinity_filesystem.filesystem.capabilities import (
    ClockKind,
    FileInfo,
    FileKind,
    MtimeInfo,
    StatCapability,
    StatHandler,
)


class RecordingStatHandler:
    def __init__(self, info: FileInfo) -> None:
        self.info = info
        self.opened = 0
        self.closed = 0

    def open(self) -> None:
        self.opened += 1

    def stat(self) -> FileInfo:
        return self.info

    def close(self) -> None:
        self.closed += 1


class ConcreteStat(StatCapability):
    """后端实现的最小 ``stat`` 能力。"""

    def __init__(self, handler: RecordingStatHandler, *, mtime: MtimeInfo | None = None) -> None:
        self._handler = handler
        self._mtime = mtime

    @property
    def mtime(self) -> MtimeInfo | None:
        return self._mtime

    def __enter__(self) -> StatHandler:
        self._handler.open()
        return self._handler

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._handler.close()


def test_stat_returns_snapshot() -> None:
    info = FileInfo(name='a.infd', kind=FileKind.FILE, size=1)
    handler = RecordingStatHandler(info)
    capability = ConcreteStat(handler)
    assert capability.mtime is None
    with capability as stat:
        assert stat is handler
        assert stat.stat() == info
    assert handler.opened == 1
    assert handler.closed == 1


def test_stat_capability_carries_per_path_semantics() -> None:
    info = FileInfo(name='a.infd', kind=FileKind.FILE)
    handler = RecordingStatHandler(info)
    capability = ConcreteStat(handler, mtime=MtimeInfo(clock=ClockKind.WALL))
    assert capability.mtime is not None
    assert capability.mtime.clock is ClockKind.WALL
    with capability as stat:
        assert stat.stat() == info


def test_handler_protocol_is_runtime_checkable_and_interface_is_abstract() -> None:
    handler = RecordingStatHandler(FileInfo(name='a.infd', kind=FileKind.FILE))
    assert isinstance(handler, StatHandler)
    assert not isinstance(object(), StatHandler)
    assert inspect.isabstract(StatCapability)
