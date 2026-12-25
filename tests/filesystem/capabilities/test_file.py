"""文件内容能力：接口声明、处理器协议与元数据语义。"""

from __future__ import annotations

import inspect
import io
from collections.abc import Buffer
from types import TracebackType
from typing import TypeForm

from infinity_filesystem import StandardPath
from infinity_filesystem.filesystem import Unknown, Unsupported
from infinity_filesystem.filesystem.capabilities import (
    POSIX_NAMES,
    NameSemantics,
    ReadableFileCapability,
    ReadableFileHandler,
    SeekableFileCapability,
    SeekableFileHandler,
    TruncateFileCapability,
    TruncateFileHandler,
    WritableFileCapability,
    WritableFileHandler,
)
from infinity_filesystem.filesystem.protocol import Capability


class FakeFile:
    """处理器实现的内部 file 形状：携带可变位置。"""

    f_pos: int = 0

    @property
    def canonical_path(self) -> StandardPath:
        return StandardPath('/fake')

    @property
    def name_semantics(self) -> NameSemantics:
        return POSIX_NAMES

    def probe[CapabilityType: Capability](
        self, capability: TypeForm[CapabilityType]
    ) -> CapabilityType | Unsupported | Unknown:
        return Unknown


class RecordingHandler:
    """同时满足四类文件处理器协议并记录调用。"""

    def __init__(self, root: FakeFile) -> None:
        self.root = root
        self.opened = 0
        self.closed = 0
        self.calls: list[tuple[object, ...]] = []
        self.data = bytearray(b'hello')

    def open(self) -> None:
        self.opened += 1

    def close(self) -> None:
        self.closed += 1

    def readinto(self, buffer: Buffer) -> int:
        view = memoryview(buffer).cast('B')
        start = self.root.f_pos
        count = min(len(view), len(self.data) - start)
        if count <= 0:
            return 0
        view[:count] = self.data[start : start + count]
        self.root.f_pos = start + count
        self.calls.append(('readinto', count))
        return count

    def write(self, data: Buffer) -> int:
        payload = bytes(data)
        start = self.root.f_pos
        end = start + len(payload)
        if end > len(self.data):
            self.data.extend(b'\x00' * (end - len(self.data)))
        self.data[start:end] = payload
        self.root.f_pos = end
        self.calls.append(('write', payload))
        return len(payload)

    def append(self, data: Buffer) -> int:
        payload = bytes(data)
        self.data.extend(payload)
        self.root.f_pos = len(self.data)
        self.calls.append(('append', payload))
        return len(payload)

    def seek(self, offset: int, whence: int) -> int:
        if whence == io.SEEK_SET:
            position = offset
        elif whence == io.SEEK_CUR:
            position = self.root.f_pos + offset
        else:
            position = len(self.data) + offset
        if position < 0:
            raise ValueError('负的定位偏移')
        self.root.f_pos = position
        self.calls.append(('seek', offset, whence))
        return position

    def tell(self) -> int:
        return self.root.f_pos

    def truncate(self, size: int) -> None:
        if size < 0:
            raise ValueError('截断大小不能为负')
        if size < len(self.data):
            del self.data[size:]
        else:
            self.data.extend(b'\x00' * (size - len(self.data)))
        self.calls.append(('truncate', size))


class _ConcreteFileCapability:
    """后端实现共享的 ``pos`` 元数据与生命周期。"""

    def __init__(self, handler: RecordingHandler, root: FakeFile) -> None:
        self._handler = handler
        self._root = root

    @property
    def pos(self) -> int:
        return self._root.f_pos

    def __enter__(self) -> RecordingHandler:
        self._handler.open()
        return self._handler

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._handler.close()


class ConcreteReadableFile(_ConcreteFileCapability, ReadableFileCapability):
    pass


class ConcreteWritableFile(_ConcreteFileCapability, WritableFileCapability):
    pass


class ConcreteSeekableFile(_ConcreteFileCapability, SeekableFileCapability):
    pass


class ConcreteTruncateFile(_ConcreteFileCapability, TruncateFileCapability):
    pass


def test_readable_file_delegates_to_handler() -> None:
    root = FakeFile()
    handler = RecordingHandler(root)
    capability = ConcreteReadableFile(handler, root)
    assert capability.kind == 'readable-file'
    assert not hasattr(capability, 'root')
    assert capability.pos == 0
    with capability as readable:
        assert readable is handler
        buffer = bytearray(2)
        assert readable.readinto(buffer) == 2
        assert bytes(buffer) == b'he'
    assert root.f_pos == 2
    assert capability.pos == 2
    assert handler.opened == 1
    assert handler.closed == 1


def test_writable_file_is_orthogonal_with_write_and_append() -> None:
    root = FakeFile()
    root.f_pos = 2
    handler = RecordingHandler(root)
    capability = ConcreteWritableFile(handler, root)
    assert capability.kind == 'writable-file'
    assert not isinstance(capability, ReadableFileCapability)
    with capability as writable:
        assert writable.write(b'XX') == 2
        assert writable.append(b'!') == 1
    assert bytes(handler.data) == b'heXXo!'
    assert root.f_pos == 6
    assert capability.pos == 6
    assert handler.calls == [('write', b'XX'), ('append', b'!')]


def test_seekable_delegates_via_root_file() -> None:
    root = FakeFile()
    root.f_pos = 5
    handler = RecordingHandler(root)
    capability = ConcreteSeekableFile(handler, root)
    with capability as seekable:
        assert capability.kind == 'seekable-file'
        assert seekable.tell() == 5
        assert seekable.seek(2, io.SEEK_SET) == 2
    assert root.f_pos == 2
    assert capability.pos == 2
    assert handler.calls == [('seek', 2, io.SEEK_SET)]


def test_truncate_passes_size_through() -> None:
    root = FakeFile()
    handler = RecordingHandler(root)
    capability = ConcreteTruncateFile(handler, root)
    with capability as truncate:
        assert capability.kind == 'truncate-file'
        truncate.truncate(0)
        truncate.truncate(3)
    assert handler.calls == [('truncate', 0), ('truncate', 3)]
    assert bytes(handler.data) == b'\x00\x00\x00'


def test_handler_protocols_are_runtime_checkable() -> None:
    handler = RecordingHandler(FakeFile())
    assert isinstance(handler, ReadableFileHandler)
    assert isinstance(handler, WritableFileHandler)
    assert isinstance(handler, SeekableFileHandler)
    assert isinstance(handler, TruncateFileHandler)
    assert not isinstance(object(), ReadableFileHandler)


def test_handler_protocols_do_not_expose_close() -> None:
    protocols = (ReadableFileHandler, WritableFileHandler, SeekableFileHandler, TruncateFileHandler)
    assert all(not hasattr(protocol, 'close') for protocol in protocols)


def test_capability_interfaces_are_abstract_and_orthogonal() -> None:
    interfaces = (
        ReadableFileCapability,
        WritableFileCapability,
        SeekableFileCapability,
        TruncateFileCapability,
    )
    assert all(inspect.isabstract(interface) for interface in interfaces)
    assert not issubclass(WritableFileCapability, ReadableFileCapability)
    assert Capability.get_capability('readable-file') is ReadableFileCapability
    assert Capability.get_capability('writable-file') is WritableFileCapability
    assert Capability.get_capability('seekable-file') is SeekableFileCapability
    assert Capability.get_capability('truncate-file') is TruncateFileCapability
