"""权限策略层：能力获取点的读写授权（衰减而非沙盒）。"""

from __future__ import annotations

import os
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, TypeForm, cast

import pytest

from infinity_filesystem import InfFsPermissionError, InfFsUnsupportedCapabilityError, StandardPath
from infinity_filesystem.filesystem import (
    Absent,
    Capability,
    File,
    FileSystem,
    OpenMode,
    Resolved,
    Unknown,
    Unsupported,
    acquire,
    openfs,
    read_all,
)
from infinity_filesystem.filesystem.backend import (
    Access,
    HostDirectory,
    MemoryFileSystem,
    MountTable,
    PolicyFileSystem,
    PolicyRule,
)
from infinity_filesystem.filesystem.capabilities import (
    CASEFOLD_NAMES,
    AclWriteCapability,
    NameSemantics,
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
        assert resolved.probe(capability) is Unsupported
        with pytest.raises(InfFsUnsupportedCapabilityError):
            cast(Any, acquire)[capability](policy, ROOT)


def test_read_capability_does_not_expose_backend_file_gateway() -> None:
    backend = make_backend()
    policy = PolicyFileSystem(backend, [PolicyRule('/src/app.infd', Access.READ)], default=Access.NONE)
    resolved = policy.resolve(StandardPath('/src/app.infd'))
    assert not isinstance(resolved, Absent)
    read_capability = resolved.probe(ReadableFileCapability)
    assert not hasattr(read_capability, 'root')
    assert resolved.probe(WritableFileCapability) is Unsupported


def test_write_only_policy_resolves_for_write_without_read_probe() -> None:
    policy = PolicyFileSystem(make_backend(), [PolicyRule('/src/app.infd', Access.WRITE)], default=Access.NONE)
    resolved = policy.resolve(StandardPath('/src/app.infd'))
    assert not isinstance(resolved, Absent)
    assert resolved.probe(ReadableFileCapability) is Unsupported
    assert isinstance(resolved.probe(WritableFileCapability), WritableFileCapability)
    with pytest.raises(InfFsUnsupportedCapabilityError):
        acquire[ReadableFileCapability](policy, StandardPath('/src/app.infd'))
    (writable_capability,) = acquire[WritableFileCapability](policy, StandardPath('/src/app.infd'))
    with writable_capability as writable:
        assert writable.write(b'z') == 1


@pytest.mark.skipif(os.name == 'nt', reason='POSIX 符号链接语义')
def test_policy_matches_host_symlink_canonical_target(tmp_path: Path) -> None:
    (tmp_path / 'secret.txt').write_bytes(b'SECRET')
    (tmp_path / 'public').mkdir()
    (tmp_path / 'public' / 'link').symlink_to(tmp_path / 'secret.txt')
    host = HostDirectory(tmp_path)
    denied = PolicyFileSystem(
        host,
        [PolicyRule('/secret.txt', Access.NONE), PolicyRule('/public/**', Access.READ)],
        default=Access.NONE,
    )
    resolved = denied.resolve(StandardPath('/public/link'))
    assert isinstance(resolved, Absent)
    assert isinstance(resolved.error, InfFsPermissionError)
    allowed = PolicyFileSystem(host, [PolicyRule('/secret.txt', Access.READ)], default=Access.NONE)
    with readable_file(allowed, StandardPath('/public/link')) as readable:
        assert read_all(readable) == b'SECRET'


class _CaseFoldFile:
    def __init__(self, inner: File) -> None:
        self._inner = inner

    @property
    def canonical_path(self) -> StandardPath:
        return StandardPath('/SECRET.TXT')

    @property
    def name_semantics(self) -> NameSemantics:
        return CASEFOLD_NAMES

    def probe[CapabilityType: Capability](
        self, capability: TypeForm[CapabilityType]
    ) -> CapabilityType | Unsupported | Unknown:
        return self._inner.probe(capability)


class _CaseFoldFileSystem:
    def __init__(self, inner: FileSystem) -> None:
        self._inner = inner

    def resolve(self, path: StandardPath) -> Resolved:
        resolved = self._inner.resolve(StandardPath('/secret.txt'))
        if isinstance(resolved, Absent):
            return resolved
        return _CaseFoldFile(resolved)


def test_policy_matches_case_insensitive_canonical_path() -> None:
    policy = PolicyFileSystem(
        _CaseFoldFileSystem(make_backend()),
        [PolicyRule('/secret.txt', Access.NONE), PolicyRule('/**', Access.READ)],
        default=Access.READ,
    )
    resolved = policy.resolve(StandardPath('/SECRET.TXT'))
    assert isinstance(resolved, Absent)
    assert isinstance(resolved.error, InfFsPermissionError)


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
    assert resolved.probe(WritableFileCapability) is Unsupported


def test_write_classification() -> None:
    assert is_write_capability(WritableFileCapability)
    assert is_write_capability(TruncateFileCapability)
    assert is_write_capability(WritableDirectoryCapability)
    assert is_write_capability(WritableMountCapability)
    assert is_write_capability(SyncCapability)
    assert is_write_capability(PosixModeWriteCapability)
    assert is_write_capability(AclWriteCapability)
    assert not is_write_capability(ReadableFileCapability)


def test_write_classification_accepts_concrete_capability_classes() -> None:
    resolved = make_backend().resolve(StandardPath('/src/app.infd'))
    assert not isinstance(resolved, Absent)
    concrete = resolved.probe(WritableFileCapability)
    assert isinstance(concrete, WritableFileCapability)
    assert is_write_capability(type(concrete))
