"""``walk`` / ``acquire_at`` 组合函数。"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from types import TracebackType
from typing import TypeForm, cast

import pytest

from infinity_filesystem import InfFsNotFoundError, StandardPath
from infinity_filesystem.filesystem import (
    Absent,
    Capability,
    File,
    Resolved,
    Unknown,
    Unsupported,
    acquire,
    acquire_at,
    read_all,
    walk,
)
from infinity_filesystem.filesystem.backend import Access, MemoryFileSystem, PolicyFileSystem, PolicyRule
from infinity_filesystem.filesystem.capabilities import (
    POSIX_NAMES,
    NameSemantics,
    ReadableDirectoryCapability,
    ReadableDirectoryHandler,
    ReadableFileCapability,
    WritableDirectoryCapability,
    WritableDirectoryHandler,
)

ROOT = StandardPath('/')


@contextmanager
def writable_directory(
    fs: MemoryFileSystem, path: StandardPath = ROOT
) -> Generator[WritableDirectoryHandler, None, None]:
    (capability_object,) = acquire[WritableDirectoryCapability](fs, path)
    with capability_object as directory:
        yield directory


def make_fs() -> MemoryFileSystem:
    fs = MemoryFileSystem()
    with writable_directory(fs) as root:
        root.create('a.infd', b'x')
        root.mkdir('m')
        root.mkdir('sub')
        root.create('z.infd', b'')
    with writable_directory(fs, ROOT / 'sub') as sub:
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


class _UnreadableInode:
    def __init__(self, inner: File) -> None:
        self._inner = inner

    @property
    def canonical_path(self) -> StandardPath:
        return self._inner.canonical_path

    @property
    def name_semantics(self) -> NameSemantics:
        return self._inner.name_semantics

    def probe[CapabilityType: Capability](
        self, capability: TypeForm[CapabilityType]
    ) -> CapabilityType | Unsupported | Unknown:
        if cast(type[Capability], capability) is ReadableDirectoryCapability:
            return Unsupported
        return self._inner.probe(capability)


class UnreadableDirectoryFileSystem(MemoryFileSystem):
    def resolve(self, path: StandardPath) -> Resolved:
        resolved = super().resolve(path)
        if isinstance(resolved, Absent):
            return resolved
        return _UnreadableInode(resolved)


def test_walk_reports_unsupported_directories() -> None:
    skipped: list[tuple[str, str]] = []

    def on_skip(path: StandardPath, reason: str) -> None:
        skipped.append((str(path), reason))

    assert list(walk(UnreadableDirectoryFileSystem(), ROOT, on_skip=on_skip)) == []
    assert skipped == [('/', 'unsupported')]


def test_walk_reports_unsupported_for_write_only_policy_directory() -> None:
    policy = PolicyFileSystem(make_fs(), [PolicyRule('/**', Access.WRITE)], default=Access.NONE)
    skipped: list[tuple[str, str]] = []

    def on_skip(path: StandardPath, reason: str) -> None:
        skipped.append((str(path), reason))

    assert list(walk(policy, ROOT, on_skip=on_skip)) == []
    assert skipped == [('/', 'unsupported')]


def test_walk_reports_denied_when_resolution_is_denied() -> None:
    policy = PolicyFileSystem(make_fs(), [], default=Access.NONE)
    skipped: list[tuple[str, str]] = []

    def on_skip(path: StandardPath, reason: str) -> None:
        skipped.append((str(path), reason))

    assert list(walk(policy, ROOT, on_skip=on_skip)) == []
    assert skipped == [('/', 'denied')]


class _MissingDirectoryCapability(ReadableDirectoryCapability):
    @property
    def names(self) -> NameSemantics:
        return POSIX_NAMES

    def __enter__(self) -> ReadableDirectoryHandler:
        raise InfFsNotFoundError('目录已消失', path=ROOT)

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None


class _VanishedDirectoryInode:
    def __init__(self, inner: File) -> None:
        self._inner = inner

    @property
    def canonical_path(self) -> StandardPath:
        return self._inner.canonical_path

    @property
    def name_semantics(self) -> NameSemantics:
        return self._inner.name_semantics

    def probe[CapabilityType: Capability](
        self, capability: TypeForm[CapabilityType]
    ) -> CapabilityType | Unsupported | Unknown:
        if cast(type[Capability], capability) is ReadableDirectoryCapability:
            return cast(CapabilityType, _MissingDirectoryCapability())
        return self._inner.probe(capability)


class VanishedDirectoryFileSystem(MemoryFileSystem):
    def resolve(self, path: StandardPath) -> Resolved:
        resolved = super().resolve(path)
        if isinstance(resolved, Absent):
            return resolved
        return _VanishedDirectoryInode(resolved)


def test_walk_skips_directory_that_disappears_before_enter() -> None:
    skipped: list[tuple[str, str]] = []

    def on_skip(path: StandardPath, reason: str) -> None:
        skipped.append((str(path), reason))

    assert list(walk(VanishedDirectoryFileSystem(), ROOT, on_skip=on_skip)) == []
    assert skipped == [('/', 'absent')]


def test_acquire_at_acquires_single_child() -> None:
    fs = make_fs()
    with acquire_at(fs, ROOT / 'sub', 'b.infd', ReadableFileCapability) as readable:
        assert read_all(readable) == b'y'


def test_acquire_at_rejects_multi_segment_names() -> None:
    fs = make_fs()
    with pytest.raises(ValueError):
        acquire_at(fs, ROOT, 'sub/b.infd', ReadableFileCapability)
