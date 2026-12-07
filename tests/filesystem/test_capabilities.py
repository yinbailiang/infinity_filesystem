"""能力探测协议测试。"""

from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path
from typing import Any, cast

import pytest

from infinity_filesystem.filesystem import (
    Access,
    AppendCapability,
    AtomicityCapability,
    CapabilityAware,
    CapabilityAwareMixin,
    CaseSensitivity,
    CaseSensitivityCapability,
    ClockKind,
    GlobPolicy,
    GlobRule,
    HostDirectory,
    MemoryFileSystem,
    MountTable,
    MtimeCapability,
    OverlayFileSystem,
    PolicyFileSystem,
    RandomWriteCapability,
    ReadOnlyPolicyFileSystem,
    SqliteFileSystem,
    Support,
    SymlinkCapability,
    WritableCapability,
    XattrCapability,
    capability,
    probe_capability,
    supports_capability,
)
from infinity_filesystem.path import StandardPath


class _InsensitiveMemory(MemoryFileSystem):
    case_sensitive = False


class _CustomCapabilityAware(CapabilityAwareMixin):
    @capability
    def _mtime(self, path: StandardPath) -> MtimeCapability:
        return MtimeCapability(Support.YES, ClockKind.LOGICAL)

    @capability
    def _writable(self, path: StandardPath) -> WritableCapability:
        return WritableCapability(Support.NO)


def test_memory_capabilities() -> None:
    fs = MemoryFileSystem()
    root = StandardPath('/')
    assert isinstance(fs, CapabilityAware)
    assert probe_capability(fs, root, CaseSensitivityCapability).value is CaseSensitivity.SENSITIVE
    assert supports_capability(fs, root, WritableCapability)
    assert supports_capability(fs, root, RandomWriteCapability)
    assert supports_capability(fs, root, AppendCapability)
    atomicity = probe_capability(fs, root, AtomicityCapability)
    assert atomicity.replace is Support.NO
    assert atomicity.rename is Support.NO
    assert atomicity.create_exclusive is Support.YES
    assert not supports_capability(fs, root, SymlinkCapability)
    assert not supports_capability(fs, root, XattrCapability)


def test_memory_mtime_is_logical() -> None:
    fs = MemoryFileSystem({StandardPath('/a.bin'): b'a'})
    mtime = probe_capability(fs, StandardPath('/a.bin'), MtimeCapability)
    assert mtime.support is Support.YES
    assert mtime.clock is ClockKind.LOGICAL
    assert mtime.resolution_ns is None
    assert mtime.settable is Support.NO


def test_insensitive_backend_is_reported() -> None:
    fs = _InsensitiveMemory()
    result = probe_capability(fs, StandardPath('/'), CaseSensitivityCapability)
    assert result.value is CaseSensitivity.INSENSITIVE


def test_host_capabilities(tmp_path: Path) -> None:
    fs = HostDirectory(StandardPath.from_native(tmp_path))
    root = StandardPath('/')
    value = probe_capability(fs, root, CaseSensitivityCapability).value
    if os.name == 'nt':
        assert value is CaseSensitivity.INSENSITIVE
    elif sys.platform == 'darwin':
        assert value is CaseSensitivity.UNKNOWN
    else:
        assert value is CaseSensitivity.SENSITIVE
    assert supports_capability(fs, root, WritableCapability)
    assert probe_capability(fs, root, AtomicityCapability).create_exclusive is Support.YES
    mtime = probe_capability(fs, root, MtimeCapability)
    assert mtime.support is Support.YES
    assert mtime.clock is ClockKind.WALL


def test_sqlite_capabilities(tmp_path: Path) -> None:
    path = tmp_path / 'data.db'
    connection = sqlite3.connect(path)
    connection.execute('CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)')
    connection.commit()
    connection.close()
    with SqliteFileSystem(StandardPath.from_native(path)) as fs:
        root = StandardPath('/')
        assert probe_capability(fs, root, CaseSensitivityCapability).value is CaseSensitivity.SENSITIVE
        assert probe_capability(fs, root, WritableCapability).support is Support.NO
        mtime = probe_capability(fs, root, MtimeCapability)
        assert mtime.support is Support.YES
        assert mtime.clock is ClockKind.WALL


def test_mount_routes_capabilities_and_readonly() -> None:
    table = MountTable()
    table.mount(StandardPath('/rw'), MemoryFileSystem())
    table.mount(StandardPath('/ro'), MemoryFileSystem(), readonly=True)
    assert probe_capability(table, StandardPath('/rw/x'), WritableCapability).support is Support.YES
    assert probe_capability(table, StandardPath('/ro/x'), WritableCapability).support is Support.NO
    readonly_atomicity = probe_capability(table, StandardPath('/ro/x'), AtomicityCapability)
    assert readonly_atomicity.replace is Support.NO
    assert readonly_atomicity.rename is Support.NO
    assert readonly_atomicity.create_exclusive is Support.NO
    assert probe_capability(table, StandardPath('/missing'), WritableCapability).support is Support.NO
    assert probe_capability(table, StandardPath('/rw/x'), MtimeCapability).clock is ClockKind.LOGICAL
    assert probe_capability(table, StandardPath('/missing'), MtimeCapability).support is Support.NO


def test_mount_case_sensitivity_aggregation() -> None:
    empty = probe_capability(MountTable(), StandardPath('/'), CaseSensitivityCapability)
    assert empty.value is CaseSensitivity.UNKNOWN
    sensitive = MountTable()
    sensitive.mount(StandardPath('/a'), MemoryFileSystem())
    assert probe_capability(sensitive, StandardPath('/'), CaseSensitivityCapability).value is CaseSensitivity.SENSITIVE
    mixed = MountTable()
    mixed.mount(StandardPath('/a'), MemoryFileSystem())
    mixed.mount(StandardPath('/b'), _InsensitiveMemory())
    assert probe_capability(mixed, StandardPath('/'), CaseSensitivityCapability).value is CaseSensitivity.INSENSITIVE


def test_policy_delegates_but_readonly_denies_writes() -> None:
    inner = MemoryFileSystem()
    read_policy = GlobPolicy([GlobRule('/**', Access.READ, allow=True)])
    read_only = ReadOnlyPolicyFileSystem(inner, read_policy)
    root = StandardPath('/')
    assert probe_capability(read_only, root, WritableCapability).support is Support.NO
    assert probe_capability(read_only, root, CaseSensitivityCapability).value is CaseSensitivity.SENSITIVE
    assert probe_capability(read_only, root, MtimeCapability).clock is ClockKind.LOGICAL

    write_policy = GlobPolicy(
        [
            GlobRule('/**', Access.READ, allow=True),
            GlobRule('/**', Access.WRITE, allow=True),
        ]
    )
    writable = PolicyFileSystem(inner, write_policy)
    assert probe_capability(writable, root, WritableCapability).support is Support.YES


def test_overlay_combines_layers() -> None:
    upper = MemoryFileSystem({StandardPath('/upper.bin'): b'u'})
    lower = MemoryFileSystem({StandardPath('/lower.bin'): b'l'})
    overlay = OverlayFileSystem(upper, lower)
    assert probe_capability(overlay, StandardPath('/upper.bin'), WritableCapability).support is Support.YES
    assert probe_capability(overlay, StandardPath('/'), CaseSensitivityCapability).value is CaseSensitivity.SENSITIVE
    assert probe_capability(overlay, StandardPath('/lower.bin'), MtimeCapability).clock is ClockKind.LOGICAL
    assert probe_capability(overlay, StandardPath('/missing'), MtimeCapability).support is Support.NO

    insensitive = OverlayFileSystem(upper, _InsensitiveMemory())
    assert (
        probe_capability(insensitive, StandardPath('/'), CaseSensitivityCapability).value is CaseSensitivity.INSENSITIVE
    )


def test_unknown_backend_returns_unknown() -> None:
    root = StandardPath('/')
    assert probe_capability(object(), root, WritableCapability).support is Support.UNKNOWN
    assert not supports_capability(object(), root, WritableCapability)
    assert probe_capability(object(), root, CaseSensitivityCapability).value is CaseSensitivity.UNKNOWN
    assert probe_capability(object(), root, MtimeCapability).support is Support.UNKNOWN


def test_decorator_infers_capability_from_return_annotation() -> None:
    custom = _CustomCapabilityAware()
    assert probe_capability(custom, StandardPath('/'), MtimeCapability).clock is ClockKind.LOGICAL
    assert probe_capability(custom, StandardPath('/'), WritableCapability).support is Support.NO
    assert probe_capability(custom, StandardPath('/'), AppendCapability).support is Support.UNKNOWN


def test_decorator_rejects_non_capability_return_type() -> None:
    def invalid(self: object) -> int:
        return 1

    with pytest.raises(TypeError):
        capability(cast(Any, invalid))
