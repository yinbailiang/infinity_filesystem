"""权限策略层：能力获取点的读写授权（衰减而非沙盒）。"""

from __future__ import annotations

import pytest

from infinity_filesystem import InfFsPermissionError, StandardPath
from infinity_filesystem.filesystem import Known, OpenMode, Unsupported, openfs, read_all
from infinity_filesystem.filesystem.backend import (
    Access,
    MemoryFileSystem,
    MountTable,
    PolicyFileSystem,
    PolicyRule,
)
from infinity_filesystem.filesystem.capabilities import (
    AclWriteCapability,
    Cursor,
    PosixModeWriteCapability,
    ReadableFileCapability,
    StatCapability,
    SyncCapability,
    TruncateFileCapability,
    WritableDirectoryCapability,
    WritableFileCapability,
    WritableMountCapability,
    is_write_capability,
)

ROOT = StandardPath('/')


def make_backend() -> MemoryFileSystem:
    backend = MemoryFileSystem()
    root = backend.acquire_capability(ROOT, WritableDirectoryCapability)
    root.create('secret.txt', b's')
    root.mkdir('src')
    src = backend.acquire_capability(StandardPath('/src'), WritableDirectoryCapability)
    src.create('app.infd', b'a')
    src.mkdir('private')
    private = backend.acquire_capability(StandardPath('/src/private'), WritableDirectoryCapability)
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
    readable = policy.acquire_capability(StandardPath('/src/app.infd'), ReadableFileCapability)
    assert read_all(readable, Cursor()) == b'a'


def test_denied_paths_raise_and_probe_unsupported() -> None:
    policy = make_policy()
    with pytest.raises(InfFsPermissionError):
        policy.acquire_capability(StandardPath('/secret.txt'), ReadableFileCapability)
    assert isinstance(policy.probe_capability(StandardPath('/secret.txt'), ReadableFileCapability), Unsupported)


def test_first_match_wins_for_denied_subtree() -> None:
    policy = make_policy()
    assert isinstance(policy.probe_capability(StandardPath('/src/app.infd'), ReadableFileCapability), Known)
    assert isinstance(policy.probe_capability(StandardPath('/src/private/x.infd'), ReadableFileCapability), Unsupported)
    with pytest.raises(InfFsPermissionError):
        policy.acquire_capability(StandardPath('/src/private/x.infd'), ReadableFileCapability)


def test_write_allowed_under_read_write_rule() -> None:
    policy = make_policy()
    directory = policy.acquire_capability(StandardPath('/src'), WritableDirectoryCapability)
    directory.create('new.infd', b'n')


def test_glob_star_does_not_cross_segments() -> None:
    backend = make_backend()
    policy = PolicyFileSystem(
        backend,
        [PolicyRule('/src', Access.READ_WRITE), PolicyRule('/src/*', Access.READ_WRITE)],
        default=Access.NONE,
    )
    assert isinstance(policy.probe_capability(StandardPath('/src/app.infd'), ReadableFileCapability), Known)
    assert isinstance(policy.probe_capability(StandardPath('/src/private/x.infd'), ReadableFileCapability), Unsupported)


def test_double_star_covers_strict_descendants_only() -> None:
    policy = PolicyFileSystem(make_backend(), [PolicyRule('/src/**', Access.READ_WRITE)], default=Access.NONE)
    assert isinstance(policy.probe_capability(StandardPath('/src/app.infd'), ReadableFileCapability), Known)
    # 目录本身不被 /** 覆盖
    assert isinstance(policy.probe_capability(StandardPath('/src'), WritableDirectoryCapability), Unsupported)


def test_read_only_policy_blocks_write_side() -> None:
    policy = PolicyFileSystem(make_backend(), [PolicyRule('/**', Access.READ)], default=Access.NONE)
    assert isinstance(policy.probe_capability(ROOT, StatCapability), Known)
    for capability in (
        WritableFileCapability,
        TruncateFileCapability,
        SyncCapability,
        WritableMountCapability,
        PosixModeWriteCapability,
        AclWriteCapability,
    ):
        assert isinstance(policy.probe_capability(ROOT, capability), Unsupported)
        with pytest.raises(InfFsPermissionError):
            policy.acquire_capability(ROOT, capability)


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
    table.acquire_capability(ROOT, WritableMountCapability).mount('data', make_backend(), False)
    policy = PolicyFileSystem(table, [PolicyRule('/data/**', Access.READ)], default=Access.NONE)
    readable = policy.acquire_capability(StandardPath('/data/src/app.infd'), ReadableFileCapability)
    assert read_all(readable, Cursor()) == b'a'
    assert isinstance(policy.probe_capability(StandardPath('/data/src/app.infd'), WritableFileCapability), Unsupported)


def test_write_classification() -> None:
    assert is_write_capability(WritableFileCapability)
    assert is_write_capability(TruncateFileCapability)
    assert is_write_capability(WritableDirectoryCapability)
    assert is_write_capability(WritableMountCapability)
    assert is_write_capability(SyncCapability)
    assert is_write_capability(PosixModeWriteCapability)
    assert is_write_capability(AclWriteCapability)
    assert not is_write_capability(ReadableFileCapability)
