"""``walk`` / ``acquire_at`` 组合函数。"""

from __future__ import annotations

import pytest

from infinity_filesystem import InfFsUnsupportedOperationError, StandardPath
from infinity_filesystem.filesystem import acquire_at, capability, read_all, walk
from infinity_filesystem.filesystem.backend import MemoryFileSystem
from infinity_filesystem.filesystem.capabilities import (
    Cursor,
    ReadableDirectoryCapability,
    ReadableFileCapability,
    WritableDirectoryCapability,
)

ROOT = StandardPath('/')


def make_fs() -> MemoryFileSystem:
    fs = MemoryFileSystem()
    root = fs.acquire_capability(ROOT, WritableDirectoryCapability)
    root.create('a.infd', b'x')
    root.mkdir('m')
    root.mkdir('sub')
    root.create('z.infd', b'')
    sub = fs.acquire_capability(ROOT / 'sub', WritableDirectoryCapability)
    sub.create('b.infd', b'y')
    return fs


def test_walk_visits_nested_entries() -> None:
    seen = {(str(path), entry.name) for path, entry in walk(make_fs(), ROOT)}
    assert seen == {('/', 'a.infd'), ('/', 'm'), ('/', 'sub'), ('/', 'z.infd'), ('/sub', 'b.infd')}


def test_walk_preserves_same_level_directory_order() -> None:
    directories = [entry.name for _, entry in walk(make_fs(), ROOT) if entry.kind.name == 'DIRECTORY']
    assert directories == ['m', 'sub']


def test_walk_skips_absent_root_and_reports_reason() -> None:
    skipped: list[tuple[str, str]] = []

    def on_skip(path: StandardPath, reason: str) -> None:
        skipped.append((str(path), reason))

    assert list(walk(make_fs(), StandardPath('/missing'), on_skip=on_skip)) == []
    assert skipped == [('/missing', 'absent')]


class UnreadableDirectoryFileSystem(MemoryFileSystem):
    @capability
    def _readable_directory(self, path: StandardPath) -> ReadableDirectoryCapability:
        raise InfFsUnsupportedOperationError('backend rejects listing', path=path)


def test_walk_reports_unsupported_directories() -> None:
    skipped: list[tuple[str, str]] = []

    def on_skip(path: StandardPath, reason: str) -> None:
        skipped.append((str(path), reason))

    assert list(walk(UnreadableDirectoryFileSystem(), ROOT, on_skip=on_skip)) == []
    assert skipped == [('/', 'unsupported')]


def test_acquire_at_acquires_single_child() -> None:
    fs = make_fs()
    readable = acquire_at(fs, ROOT / 'sub', 'b.infd', ReadableFileCapability)
    assert read_all(readable, Cursor()) == b'y'


def test_acquire_at_rejects_multi_segment_names() -> None:
    fs = make_fs()
    with pytest.raises(ValueError):
        acquire_at(fs, ROOT, 'sub/b.infd', ReadableFileCapability)
