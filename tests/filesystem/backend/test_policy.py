"""权限策略层：能力获取点的读写授权（衰减而非沙盒）。"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any, cast

import pytest

from infinity_filesystem import InfFsPermissionError, StandardPath
from infinity_filesystem.filesystem import Absent, OpenMode, acquire, openfs, read_all
from infinity_filesystem.filesystem.backend import (
    Access,
    MemoryFileSystem,
    MountTable,
    PolicyFileSystem,
    PolicyRule,
)
from infinity_filesystem.filesystem.capabilities import (
    AclWriteCapability,
    PosixModeWriteCapability,
    ReadableFileCapability,
    ReadableFileHandler,
    StatCapability,
    SyncCapability,
    TruncateFileCapability,
    WritableDirectoryCapability,
    WritableDirectoryHandler,
    WritableFileCapability,
    WritableMountCapability,
    is_write_capability,
)

ROOT = StandardPath('/')


@contextmanager
def readable_file(file_system: PolicyFileSystem, path: StandardPath) -> Generator[ReadableFileHandler, None, None]:
    (capability_object,) = acquire[ReadableFileCapability](file_system, path)
    with capability_object as handler:
        yield handler


@contextmanager
def writable_directory(
    file_system: PolicyFileSystem, path: StandardPath
) -> Generator[WritableDirectoryHandler, None, None]:
    (capability_object,) = acquire[WritableDirectoryCapability](file_system, path)
    with capability_object as handler:
        yield handler


def make_backend() -> MemoryFileSystem:
    backend = MemoryFileSystem()
    (capability_object,) = acquire[WritableDirectoryCapability](backend, ROOT)
    with capability_object as root:
        root.create('secret.txt', b's')
        root.mkdir('src')
    (capability_object,) = acquire[WritableDirectoryCapability](backend, StandardPath('/src'))
    with capability_object as src:
        src.create('app.infd', b'a')
        src.mkdir('private')
    (capability_object,) = acquire[WritableDirectoryCapability](backend, StandardPath('/src/private'))
    with capability_object as private:
        private.create('x.infd', b'x')
    return backend


def make_policy() -> PolicyFileSystem:
    backend = make_backend()
    return PolicyFileSystem(
        backend,
        [
            PolicyRule('/src/private', Access.NONE),
            PolicyRule('/src/private/**', Access.NONE),
            PolicyRule('/src', Access.READ_WRITE),
            PolicyRule('/src/**', Access.READ_WRITE),
        ],
        default=Access.NONE,
    )


def test_read_allowed_under_rule() -> None:
    policy = make_policy()
    with readable_file(policy, StandardPath('/src/app.infd')) as readable:
        assert read_all(readable) == b'a'


def test_denied_paths_raise_and_resolve_absent() -> None:
    policy = make_policy()
    with pytest.raises(InfFsPermissionError):
        acquire[ReadableFileCapability](policy, StandardPath('/secret.txt'))
    denied = policy.resolve(StandardPath('/secret.txt'))
    assert isinstance(denied, Absent)
    assert isinstance(denied.error, InfFsPermissionError)


def test_first_match_wins_for_denied_subtree() -> None:
    policy = make_policy()
    allowed = policy.resolve(StandardPath('/src/app.infd'))
    assert not isinstance(allowed, Absent)
    assert isinstance(allowed.probe(ReadableFileCapability), ReadableFileCapability)
    denied = policy.resolve(StandardPath('/src/private/x.infd'))
    assert isinstance(denied, Absent)
    assert isinstance(denied.error, InfFsPermissionError)
    with pytest.raises(InfFsPermissionError):
        acquire[ReadableFileCapability](policy, StandardPath('/src/private/x.infd'))


def test_write_allowed_under_read_write_rule() -> None:
    policy = make_policy()
    with writable_directory(policy, StandardPath('/src')) as directory:
        directory.create('new.infd', b'n')


def test_glob_star_does_not_cross_segments() -> None:
    backend = make_backend()
    policy = PolicyFileSystem(
        backend,
        [PolicyRule('/src', Access.READ_WRITE), PolicyRule('/src/*', Access.READ_WRITE)],
        default=Access.NONE,
    )
    allowed = policy.resolve(StandardPath('/src/app.infd'))
    assert not isinstance(allowed, Absent)
    assert isinstance(allowed.probe(ReadableFileCapability), ReadableFileCapability)
    denied = policy.resolve(StandardPath('/src/private/x.infd'))
    assert isinstance(denied, Absent)
    assert isinstance(denied.error, InfFsPermissionError)


def test_double_star_covers_strict_descendants_only() -> None:
    policy = PolicyFileSystem(make_backend(), [PolicyRule('/src/**', Access.READ_WRITE)], default=Access.NONE)
    allowed = policy.resolve(StandardPath('/src/app.infd'))
    assert not isinstance(allowed, Absent)
    assert isinstance(allowed.probe(ReadableFileCapability), ReadableFileCapability)
    # 目录本身不被 /** 覆盖
    denied = policy.resolve(StandardPath('/src'))
    assert isinstance(denied, Absent)
    assert isinstance(denied.error, InfFsPermissionError)


def test_read_only_policy_blocks_write_side() -> None:
    policy = PolicyFileSystem(make_backend(), [PolicyRule('/**', Access.READ)], default=Access.NONE)
    resolved = policy.resolve(ROOT)
    assert not isinstance(resolved, Absent)
    assert isinstance(resolved.probe(StatCapability), StatCapability)
    for capability in (
        WritableFileCapability,
        TruncateFileCapability,
        SyncCapability,
        WritableMountCapability,
        PosixModeWriteCapability,
        AclWriteCapability,
    ):
        with pytest.raises(InfFsPermissionError):
            resolved.probe(capability)
        with pytest.raises(InfFsPermissionError):
            cast(Any, acquire)[capability](policy, ROOT)


def test_openfs_through_policy() -> None:
    policy = make_policy()
    with openfs(policy, StandardPath('/src/y.infd'), OpenMode.WRITE_TRUNCATE) as handle:
        handle.write(b'hi')
    with openfs(policy, StandardPath('/src/y.infd'), OpenMode.READ) as handle:
        assert handle.read() == b'hi'
    with pytest.raises(InfFsPermissionError):
        openfs(policy, StandardPath('/secret.txt'), OpenMode.READ)


def test_policy_over_mount_table() -> None:
    table = MountTable()
    (capability_object,) = acquire[WritableMountCapability](table, ROOT)
    with capability_object as mounter:
        mounter.mount('data', make_backend(), False)
    policy = PolicyFileSystem(table, [PolicyRule('/data/**', Access.READ)], default=Access.NONE)
    with readable_file(policy, StandardPath('/data/src/app.infd')) as readable:
        assert read_all(readable) == b'a'
    resolved = policy.resolve(StandardPath('/data/src/app.infd'))
    assert not isinstance(resolved, Absent)
    with pytest.raises(InfFsPermissionError):
        resolved.probe(WritableFileCapability)


def test_write_classification() -> None:
    assert is_write_capability(WritableFileCapability)
    assert is_write_capability(TruncateFileCapability)
    assert is_write_capability(WritableDirectoryCapability)
    assert is_write_capability(WritableMountCapability)
    assert is_write_capability(SyncCapability)
    assert is_write_capability(PosixModeWriteCapability)
    assert is_write_capability(AclWriteCapability)
    assert not is_write_capability(ReadableFileCapability)
