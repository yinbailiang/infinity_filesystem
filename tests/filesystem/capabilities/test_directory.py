"""目录能力：字段即 API 的句柄行为。"""

from __future__ import annotations

from infinity_filesystem.filesystem.capabilities import (
    CASEFOLD_NAMES,
    POSIX_NAMES,
    DirectoryEntry,
    FileKind,
    ReadableDirectoryCapability,
    WritableDirectoryCapability,
)


def test_readable_directory_returns_bound_entries() -> None:
    entry = DirectoryEntry(name='a.infd', kind=FileKind.FILE)
    directory = ReadableDirectoryCapability(entries=lambda: iter((entry,)))
    assert directory.kind == 'readable-directory'
    assert directory.names is POSIX_NAMES
    assert tuple(directory.entries()) == (entry,)


def test_writable_directory_is_orthogonal_and_exposes_ops() -> None:
    calls: list[tuple[object, ...]] = []

    def record(*args: object) -> None:
        calls.append(args)

    directory = WritableDirectoryCapability(
        names=CASEFOLD_NAMES,
        create_exclusive=True,
        create=record,
        replace=record,
        unlink=record,
        mkdir=record,
        rmdir=record,
        rename=record,
    )
    assert not isinstance(directory, ReadableDirectoryCapability)
    assert directory.kind == 'writable-directory'
    assert directory.names is CASEFOLD_NAMES
    assert directory.create_exclusive is True
    directory.create('a.infd', b'hello')
    directory.replace('a.infd', b'new')
    directory.unlink('a.infd')
    directory.mkdir('sub')
    directory.rmdir('sub')
    directory.rename('a.infd', 'b.infd')
    assert calls == [
        ('a.infd', b'hello'),
        ('a.infd', b'new'),
        ('a.infd',),
        ('sub',),
        ('sub',),
        ('a.infd', 'b.infd'),
    ]


def test_writable_directory_defaults() -> None:
    noop: list[object] = []

    def record(*args: object) -> None:
        noop.append(args)

    directory = WritableDirectoryCapability(
        create=record,
        replace=record,
        unlink=record,
        mkdir=record,
        rmdir=record,
        rename=record,
    )
    assert directory.names is POSIX_NAMES
    assert directory.create_exclusive is False
