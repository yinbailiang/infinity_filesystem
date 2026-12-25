"""环境探测：平台判断与宿主文件系统名称语义。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from infinity_filesystem import host_case_sensitive, host_mtime_resolution_ns, host_names, is_windows
from infinity_filesystem.filesystem.capabilities import (
    CASEFOLD_NAMES,
    NFD_CASEFOLD_NAMES,
    POSIX_NAMES,
    WINDOWS_NAMES,
)


def test_is_windows_respects_injected_platform() -> None:
    assert is_windows('win32')
    assert is_windows('Windows')
    assert not is_windows('linux')
    assert not is_windows('darwin')
    assert is_windows() == sys.platform.lower().startswith('win')


def test_host_case_sensitive_returns_bool(tmp_path: Path) -> None:
    assert isinstance(host_case_sensitive(tmp_path), bool)


def test_host_case_sensitive_falls_back_when_unwritable(tmp_path: Path) -> None:
    missing = tmp_path / 'missing'
    assert host_case_sensitive(missing) == (not is_windows())


def test_host_names_matches_platform(tmp_path: Path) -> None:
    names = host_names(tmp_path)
    if is_windows():
        assert names is WINDOWS_NAMES
    else:
        assert names in {POSIX_NAMES, CASEFOLD_NAMES, NFD_CASEFOLD_NAMES}


def test_host_names_is_cached_per_root(tmp_path: Path) -> None:
    assert host_names(tmp_path) is host_names(tmp_path)


@pytest.mark.skipif(is_windows(), reason='POSIX 大小写语义')
def test_host_names_posix_case_sensitive(tmp_path: Path) -> None:
    if host_case_sensitive(tmp_path):
        assert host_names(tmp_path) is POSIX_NAMES


def test_host_mtime_resolution_ns_returns_positive_on_writable_root(tmp_path: Path) -> None:
    resolution = host_mtime_resolution_ns(tmp_path)
    assert resolution is not None
    assert resolution > 0


def test_host_mtime_resolution_ns_falls_back_when_missing(tmp_path: Path) -> None:
    assert host_mtime_resolution_ns(tmp_path / 'missing') is None


def test_host_mtime_resolution_ns_is_cached_per_root(tmp_path: Path) -> None:
    assert host_mtime_resolution_ns(tmp_path) == host_mtime_resolution_ns(tmp_path)
