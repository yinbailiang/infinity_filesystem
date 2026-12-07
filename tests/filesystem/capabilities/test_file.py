"""文件内容能力：共享 Cursor 与 owner 校验的字段行为。"""

from __future__ import annotations

import io
from collections.abc import Buffer

from infinity_filesystem.filesystem.capabilities import (
    Cursor,
    ReadableFileCapability,
    SeekableFileCapability,
    TruncateFileCapability,
    WritableFileCapability,
)


def test_readable_file_fills_buffer_and_advances_cursor() -> None:
    owner = object()

    def readinto(cursor: Cursor, buffer: Buffer) -> int:
        view = memoryview(buffer).cast('B')
        count = min(len(view), 5 - cursor.position)
        if count <= 0:
            return 0
        view[:count] = b'hello'[cursor.position : cursor.position + count]
        cursor.position += count
        return count

    capability = ReadableFileCapability(owner=owner, readinto=readinto)
    cursor = Cursor(owner=owner)
    buffer = bytearray(2)
    assert capability.kind == 'readable-file'
    assert capability.owner is owner
    assert capability.readinto(cursor, buffer) == 2
    assert bytes(buffer) == b'he'
    assert cursor.position == 2


def test_writable_file_is_orthogonal_with_write_and_append() -> None:
    owner = object()
    written: list[tuple[int, bytes]] = []
    appended: list[bytes] = []

    def write(cursor: Cursor, data: Buffer) -> int:
        payload = bytes(data)
        written.append((cursor.position, payload))
        cursor.position += len(payload)
        return len(payload)

    def append(cursor: Cursor, data: Buffer) -> int:
        payload = bytes(data)
        appended.append(payload)
        cursor.position = 100
        return len(payload)

    capability = WritableFileCapability(owner=owner, write=write, append=append)
    cursor = Cursor(owner=owner, position=2)
    assert capability.kind == 'writable-file'
    assert not isinstance(capability, ReadableFileCapability)
    assert capability.write(cursor, b'xx') == 2
    assert cursor.position == 4
    assert capability.append(cursor, b'!') == 1
    assert cursor.position == 100
    assert written == [(2, b'xx')]
    assert appended == [b'!']


def test_seekable_delegates_with_cursor() -> None:
    owner = object()
    calls: list[tuple[int, int]] = []

    def seek(cursor: Cursor, offset: int, whence: int) -> int:
        calls.append((offset, whence))
        cursor.position = 7
        return 7

    capability = SeekableFileCapability(owner=owner, seek=seek, tell=lambda cursor: cursor.position)
    cursor = Cursor(owner=owner, position=5)
    assert capability.kind == 'seekable-file'
    assert capability.tell(cursor) == 5
    assert capability.seek(cursor, 2, io.SEEK_SET) == 7
    assert capability.tell(cursor) == 7
    assert calls == [(2, io.SEEK_SET)]


def test_truncate_passes_size_through() -> None:
    sizes: list[int] = []

    capability = TruncateFileCapability(truncate=sizes.append)
    assert capability.kind == 'truncate-file'
    capability.truncate(0)
    capability.truncate(3)
    assert sizes == [0, 3]
