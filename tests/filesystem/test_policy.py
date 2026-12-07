"""访问策略包装测试。"""

from __future__ import annotations

import pytest

from infinity_filesystem.errors import (
    InfFsInvalidPathError,
    InfFsPermissionError,
    InfFsUnsupportedOperationError,
)
from infinity_filesystem.filesystem import (
    Access,
    GlobPolicy,
    GlobRule,
    MemoryFileSystem,
    MountTable,
    OpenMode,
    PolicyFileSystem,
    ReadableFileSystem,
    ReadOnlyPolicyFileSystem,
    WritableFileSystem,
    read_bytes,
    write_bytes,
)
from infinity_filesystem.path import StandardPath


def test_glob_rules_match_read_paths() -> None:
    policy = GlobPolicy(
        [
            GlobRule('/secret/**', Access.READ, allow=False),
            GlobRule('/**', Access.READ, allow=True),
        ]
    )
    assert policy.allows(StandardPath('/public/a.bin'), Access.READ)
    assert policy.allows(StandardPath('/'), Access.READ)
    assert not policy.allows(StandardPath('/secret/a.bin'), Access.READ)


def test_star_does_not_cross_segments() -> None:
    policy = GlobPolicy([GlobRule('/a/*', Access.READ, allow=True)])
    assert policy.allows(StandardPath('/a/b'), Access.READ)
    assert not policy.allows(StandardPath('/a/b/c'), Access.READ)
    assert not policy.allows(StandardPath('/a'), Access.READ)


def test_question_mark_and_character_class() -> None:
    policy = GlobPolicy(
        [
            GlobRule('/a/?.bin', Access.READ, allow=True),
            GlobRule('/b/[ab].bin', Access.READ, allow=True),
        ]
    )
    assert policy.allows(StandardPath('/a/x.bin'), Access.READ)
    assert not policy.allows(StandardPath('/a/xy.bin'), Access.READ)
    assert policy.allows(StandardPath('/b/a.bin'), Access.READ)
    assert not policy.allows(StandardPath('/b/c.bin'), Access.READ)


def test_double_star_matches_zero_or_more_segments() -> None:
    policy = GlobPolicy([GlobRule('/src/**', Access.READ, allow=True)])
    assert policy.allows(StandardPath('/src'), Access.READ)
    assert policy.allows(StandardPath('/src/a/b'), Access.READ)
    assert not policy.allows(StandardPath('/other'), Access.READ)


def test_first_match_wins() -> None:
    policy = GlobPolicy(
        [
            GlobRule('/a/**', Access.READ, allow=False),
            GlobRule('/**', Access.READ, allow=True),
        ]
    )
    assert not policy.allows(StandardPath('/a/x'), Access.READ)
    assert policy.allows(StandardPath('/b'), Access.READ)


def test_default_is_deny() -> None:
    policy = GlobPolicy([])
    assert not policy.allows(StandardPath('/a'), Access.READ)
    assert not policy.allows(StandardPath('/a'), Access.WRITE)


def test_access_kinds_are_separate() -> None:
    policy = GlobPolicy([GlobRule('/build/**', Access.WRITE, allow=True)])
    assert policy.allows(StandardPath('/build/x'), Access.WRITE)
    assert not policy.allows(StandardPath('/build/x'), Access.READ)


def test_relative_pattern_is_rejected() -> None:
    with pytest.raises(ValueError):
        GlobPolicy([GlobRule('relative/**', Access.READ)])


def test_invalid_path_is_rejected() -> None:
    policy = GlobPolicy([GlobRule('/**', Access.READ, allow=True)])
    with pytest.raises(InfFsInvalidPathError):
        policy.allows(StandardPath('relative'), Access.READ)
    with pytest.raises(InfFsInvalidPathError):
        policy.allows(StandardPath('/a/../b'), Access.READ)


def test_readonly_wrapper_filters_iterdir_and_denies_reads() -> None:
    inner = MemoryFileSystem(
        {
            StandardPath('/public/a.bin'): b'a',
            StandardPath('/secret/b.bin'): b'b',
        }
    )
    policy = GlobPolicy(
        [
            GlobRule('/', Access.READ, allow=True),
            GlobRule('/public/**', Access.READ, allow=True),
            GlobRule('/**', Access.READ, allow=False),
        ]
    )
    fs = ReadOnlyPolicyFileSystem(inner, policy)
    assert isinstance(fs, ReadableFileSystem)
    assert not isinstance(fs, WritableFileSystem)
    assert not hasattr(fs, 'write_bytes')
    assert [info.name for info in fs.iterdir(StandardPath('/'))] == ['public']
    assert [info.name for info in fs.iterdir(StandardPath('/public'))] == ['a.bin']
    assert read_bytes(fs, StandardPath('/public/a.bin')) == b'a'
    with pytest.raises(InfFsPermissionError):
        read_bytes(fs, StandardPath('/secret/b.bin'))
    with pytest.raises(InfFsPermissionError):
        fs.stat(StandardPath('/secret'))


def test_writable_wrapper_checks_write_access() -> None:
    inner = MemoryFileSystem()
    policy = GlobPolicy(
        [
            GlobRule('/build/**', Access.WRITE, allow=True),
            GlobRule('/**', Access.READ, allow=True),
        ]
    )
    fs = PolicyFileSystem(inner, policy)
    assert isinstance(fs, WritableFileSystem)
    fs.mkdir(StandardPath('/build'), parents=True)
    write_bytes(fs, StandardPath('/build/x.bin'), b'1')
    assert read_bytes(inner, StandardPath('/build/x.bin')) == b'1'
    with pytest.raises(InfFsPermissionError):
        write_bytes(fs, StandardPath('/private/x.bin'), b'1')
    with pytest.raises(InfFsPermissionError):
        fs.mkdir(StandardPath('/private'))
    with pytest.raises(InfFsPermissionError):
        fs.unlink(StandardPath('/private/x.bin'))
    with pytest.raises(InfFsPermissionError):
        fs.rmdir(StandardPath('/private'))


def test_mount_integration_rebases_permission_error() -> None:
    inner = MemoryFileSystem(
        {
            StandardPath('/secret/x.bin'): b'x',
            StandardPath('/build/y.bin'): b'y',
        }
    )
    policy = GlobPolicy(
        [
            GlobRule('/secret/**', Access.READ, allow=False),
            GlobRule('/**', Access.READ, allow=True),
            GlobRule('/build/**', Access.WRITE, allow=True),
        ]
    )
    vfs = MountTable()
    vfs.mount(StandardPath('/sandbox'), PolicyFileSystem(inner, policy))
    assert read_bytes(vfs, StandardPath('/sandbox/build/y.bin')) == b'y'
    write_bytes(vfs, StandardPath('/sandbox/build/z.bin'), b'z')
    assert read_bytes(inner, StandardPath('/build/z.bin')) == b'z'
    with pytest.raises(InfFsPermissionError) as excinfo:
        read_bytes(vfs, StandardPath('/sandbox/secret/x.bin'))
    assert excinfo.value.path == StandardPath('/sandbox/secret/x.bin')
    with pytest.raises(InfFsPermissionError):
        write_bytes(vfs, StandardPath('/sandbox/secret/new.bin'), b'x')


class _CaseInsensitiveMemory(MemoryFileSystem):
    """策略适配测试用：声明不区分大小写（存储仍为精确键）。"""

    case_sensitive = False


def test_glob_policy_supports_casefold_matching() -> None:
    policy = GlobPolicy(
        [
            GlobRule('/secret/**', Access.READ, allow=False),
            GlobRule('/**', Access.READ, allow=True),
        ],
        case_sensitive=False,
    )
    assert not policy.allows(StandardPath('/Secret/x'), Access.READ)
    assert policy.allows(StandardPath('/Public/x'), Access.READ)


def test_policy_wrapper_adapts_to_case_insensitive_backend() -> None:
    inner = _CaseInsensitiveMemory({StandardPath('/secret/x'): b'x'})
    policy = GlobPolicy(
        [
            GlobRule('/secret/**', Access.READ, allow=False),
            GlobRule('/**', Access.READ, allow=True),
        ]
    )
    fs = ReadOnlyPolicyFileSystem(inner, policy)
    with pytest.raises(InfFsPermissionError):
        read_bytes(fs, StandardPath('/Secret/x'))


def test_policy_wrapper_keeps_case_sensitivity_for_sensitive_backend() -> None:
    inner = MemoryFileSystem({StandardPath('/Secret/x'): b'x'})
    policy = GlobPolicy(
        [
            GlobRule('/secret/**', Access.READ, allow=False),
            GlobRule('/**', Access.READ, allow=True),
        ]
    )
    fs = ReadOnlyPolicyFileSystem(inner, policy)
    assert read_bytes(fs, StandardPath('/Secret/x')) == b'x'


def test_readonly_wrapper_rejects_write_mode() -> None:
    inner = MemoryFileSystem({StandardPath('/a.bin'): b'a'})
    fs = ReadOnlyPolicyFileSystem(inner, GlobPolicy([GlobRule('/**', Access.READ, allow=True)]))
    with pytest.raises(InfFsUnsupportedOperationError):
        fs.open(StandardPath('/a.bin'), mode=OpenMode.WRITE_TRUNCATE)


def test_policy_open_checks_both_requested_capabilities() -> None:
    inner = MemoryFileSystem(
        {
            StandardPath('/build/a.bin'): b'a',
            StandardPath('/secret/b.bin'): b'b',
            StandardPath('/other/c.bin'): b'c',
        }
    )
    policy = GlobPolicy(
        [
            GlobRule('/secret/**', Access.READ, allow=False),
            GlobRule('/**', Access.READ, allow=True),
            GlobRule('/build/**', Access.WRITE, allow=True),
        ]
    )
    fs = PolicyFileSystem(inner, policy)
    with fs.open(StandardPath('/build/a.bin'), mode=OpenMode.READ) as handle:
        assert handle.read() == b'a'
    with pytest.raises(InfFsPermissionError):
        fs.open(StandardPath('/secret/b.bin'))
    with pytest.raises(InfFsPermissionError):
        fs.open(StandardPath('/other/c.bin'), mode=OpenMode.WRITE)
    with pytest.raises(InfFsPermissionError):
        fs.open(StandardPath('/secret/b.bin'), mode=OpenMode.READ_WRITE)
