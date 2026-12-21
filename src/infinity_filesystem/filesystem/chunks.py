"""流式助手：基于 buffer 原语读写到底。"""

from __future__ import annotations

from collections.abc import Buffer, Iterable, Iterator

from .capabilities import ReadableFileHandler, WritableFileHandler

__all__ = ['read_all', 'read_chunks', 'write_all']

DEFAULT_CHUNK_SIZE = 64 * 1024


def read_all(handler: ReadableFileHandler) -> bytes:
    """从当前 ``pos`` 读到 EOF。"""
    buffer = bytearray(DEFAULT_CHUNK_SIZE)
    chunks: list[bytes] = []
    while True:
        count = handler.readinto(buffer)
        if count == 0:
            break
        chunks.append(bytes(memoryview(buffer)[:count]))
    return b''.join(chunks)


def read_chunks(handler: ReadableFileHandler, size: int = DEFAULT_CHUNK_SIZE) -> Iterator[bytes]:
    """按 ``size`` 字节分块读取，直到 EOF；``size`` 必须为正数。"""
    if size <= 0:
        raise ValueError('chunk size 必须为正数')
    buffer = bytearray(size)
    while True:
        count = handler.readinto(buffer)
        if count == 0:
            return
        yield bytes(memoryview(buffer)[:count])


def write_all(handler: WritableFileHandler, chunks: Iterable[Buffer]) -> int:
    """顺序写入全部 chunk，返回写入总字节数。"""
    total = 0
    for chunk in chunks:
        total += handler.write(chunk)
    return total
