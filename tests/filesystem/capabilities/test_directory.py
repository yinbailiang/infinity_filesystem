"""目录能力：接口声明、处理器协议与元数据语义。"""

from __future__ import annotations

import inspect
from collections.abc import Iterator
from types import TracebackType

from infinity_filesystem.filesystem.capabilities import (
    CASEFOLD_NAMES,
    POSIX_NAMES,
    DirectoryEntry,
    FileKind,
    NameSemantics,
    ReadableDirectoryCapability,
    ReadableDirectoryHandler,
    WritableDirectoryCapability,
    WritableDirectoryHandler,
)
from infinity_filesystem.filesystem.protocol import Capability


class RecordingDirectoryHandler:
    """同时满足目录读写处理器协议并记录调用。"""

    def __init__(self) -> None:
        self.opened = 0
        self.closed = 0
        self.calls: list[tuple[object, ...]] = []
        self.entries_snapshot = (DirectoryEntry(name='a.infd', kind=FileKind.FILE),)

    def open(self) -> None:
        self.opened += 1

    def close(self) -> None:
        self.closed += 1

    def entries(self) -> Iterator[DirectoryEntry]:
        return iter(self.entries_snapshot)

    def create(self, name: str, data: bytes) -> None:
        self.calls.append(('create', name, data))

    def replace(self, name: str, data: bytes) -> None:
        self.calls.append(('replace', name, data))

    def unlink(self, name: str) -> None:
        self.calls.append(('unlink', name))

    def mkdir(self, name: str) -> None:
        self.calls.append(('mkdir', name))

    def rmdir(self, name: str) -> None:
        self.calls.append(('rmdir', name))

    def rename(self, old: str, new: str) -> None:
        self.calls.append(('rename', old, new))


class ConcreteReadableDirectory(ReadableDirectoryCapability):
    """后端实现的最小读目录能力。"""

    def __init__(self, handler: RecordingDirectoryHandler, *, names: NameSemantics = POSIX_NAMES) -> None:
        self._handler = handler
        self._names = names

    @property
    def names(self) -> NameSemantics:
        return self._names

    def __enter__(self) -> ReadableDirectoryHandler:
        self._handler.open()
        return self._handler

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._handler.close()


class ConcreteWritableDirectory(WritableDirectoryCapability):
    """后端实现的最小写目录能力。"""

    def __init__(
        self,
        handler: RecordingDirectoryHandler,
        *,
        names: NameSemantics = POSIX_NAMES,
        create_exclusive: bool = False,
    ) -> None:
        self._handler = handler
        self._names = names
        self._create_exclusive = create_exclusive

    @property
    def names(self) -> NameSemantics:
        return self._names

    @property
    def create_exclusive(self) -> bool:
        return self._create_exclusive

    def __enter__(self) -> WritableDirectoryHandler:
        self._handler.open()
        return self._handler

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._handler.close()


def test_readable_directory_returns_bound_entries() -> None:
    handler = RecordingDirectoryHandler()
    directory = ConcreteReadableDirectory(handler)
    assert directory.kind == 'readable-directory'
    assert directory.names is POSIX_NAMES
    with directory as readable:
        assert readable is handler
        assert tuple(readable.entries()) == handler.entries_snapshot
    assert handler.opened == 1
    assert handler.closed == 1


def test_writable_directory_is_orthogonal_and_exposes_ops() -> None:
    handler = RecordingDirectoryHandler()
    directory = ConcreteWritableDirectory(handler, names=CASEFOLD_NAMES, create_exclusive=True)
    assert not isinstance(directory, ReadableDirectoryCapability)
    assert directory.kind == 'writable-directory'
    assert directory.names is CASEFOLD_NAMES
    assert directory.create_exclusive is True
    with directory as writable:
        assert writable is handler
        writable.create('a.infd', b'hello')
        writable.replace('a.infd', b'new')
        writable.unlink('a.infd')
        writable.mkdir('sub')
        writable.rmdir('sub')
        writable.rename('a.infd', 'b.infd')
    assert handler.calls == [
        ('create', 'a.infd', b'hello'),
        ('replace', 'a.infd', b'new'),
        ('unlink', 'a.infd'),
        ('mkdir', 'sub'),
        ('rmdir', 'sub'),
        ('rename', 'a.infd', 'b.infd'),
    ]


def test_writable_directory_defaults() -> None:
    handler = RecordingDirectoryHandler()
    directory = ConcreteWritableDirectory(handler)
    assert directory.names is POSIX_NAMES
    assert directory.create_exclusive is False


def test_handler_protocols_are_runtime_checkable() -> None:
    handler = RecordingDirectoryHandler()
    assert isinstance(handler, ReadableDirectoryHandler)
    assert isinstance(handler, WritableDirectoryHandler)
    assert not isinstance(object(), ReadableDirectoryHandler)


def test_capability_interfaces_are_abstract_and_orthogonal() -> None:
    assert inspect.isabstract(ReadableDirectoryCapability)
    assert inspect.isabstract(WritableDirectoryCapability)
    assert not issubclass(WritableDirectoryCapability, ReadableDirectoryCapability)
    assert Capability.get_capability('readable-directory') is ReadableDirectoryCapability
    assert Capability.get_capability('writable-directory') is WritableDirectoryCapability
