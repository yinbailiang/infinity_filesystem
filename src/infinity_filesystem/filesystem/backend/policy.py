"""文件系统访问策略：按 glob 规则过滤读/写操作。"""

from __future__ import annotations

import fnmatch
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from ...errors import InfFsPermissionError, InfFsUnsupportedOperationError
from ...path import StandardPath
from ..capabilities import Capability, CapabilityAwareMixin, is_write_capability, probe_capability
from ..protocol import (
    FileHandle,
    FileInfo,
    OpenMode,
    ReadableFileSystem,
    WritableFileSystem,
    is_case_sensitive,
    split_backend_path,
    validate_open_mode,
)

__all__ = [
    'Access',
    'AccessPolicy',
    'GlobPolicy',
    'GlobRule',
    'PolicyFileSystem',
    'ReadOnlyPolicyFileSystem',
]


class Access(StrEnum):
    """策略控制的访问类型。"""

    READ = 'read'
    WRITE = 'write'


class AccessPolicy(Protocol):
    """访问策略协议：返回是否允许某路径上的访问。"""

    def allows(self, path: StandardPath, access: Access) -> bool: ...


@dataclass(frozen=True, slots=True)
class GlobRule:
    """一条 glob 规则；``allow=False`` 表示拒绝。"""

    pattern: str
    access: Access
    allow: bool = True


def _pattern_segments(pattern: str) -> tuple[str, ...]:
    if not pattern.startswith('/'):
        raise ValueError(f'策略模式必须是绝对路径：{pattern!r}')
    if '\x00' in pattern:
        raise ValueError(f'策略模式不得包含 NUL：{pattern!r}')
    if pattern == '/':
        return ()
    return tuple(part for part in pattern.split('/') if part)


def _match_segments(pattern: tuple[str, ...], parts: tuple[str, ...]) -> bool:
    """段级 DP：``**`` 匹配零或多段，其余段用 fnmatch 逐段匹配（模式已按大小写折叠）。"""
    m, n = len(pattern), len(parts)
    dp = [[False] * (n + 1) for _ in range(m + 1)]
    dp[m][n] = True
    for i in range(m - 1, -1, -1):
        head = pattern[i]
        if head == '**':
            for j in range(n, -1, -1):
                dp[i][j] = dp[i + 1][j] or (j < n and dp[i][j + 1])
        else:
            for j in range(n - 1, -1, -1):
                if dp[i + 1][j + 1] and fnmatch.fnmatchcase(parts[j], head):
                    dp[i][j] = True
    return dp[0][0]


class GlobPolicy:
    """按顺序匹配 glob 规则：首条命中规则生效，无命中时取 ``default``。

    ``case_sensitive=False`` 时模式与目标路径都按 ``casefold`` 匹配，
    供不区分大小写的后端（如 Windows 宿主目录）使用。
    """

    __slots__ = ('_compiled', '_default', '_rules', '_case_sensitive')

    def __init__(self, rules: Iterable[GlobRule], *, default: bool = False, case_sensitive: bool = True) -> None:
        self._rules = tuple(rules)
        self._case_sensitive = case_sensitive
        self._compiled = tuple((self._fold(_pattern_segments(rule.pattern)), rule) for rule in self._rules)
        self._default = default

    def _fold(self, segments: tuple[str, ...]) -> tuple[str, ...]:
        return segments if self._case_sensitive else tuple(part.casefold() for part in segments)

    @property
    def default(self) -> bool:
        """无规则命中时的默认结果。"""
        return self._default

    @property
    def case_sensitive(self) -> bool:
        """当前匹配是否区分大小写。"""
        return self._case_sensitive

    def with_case_sensitivity(self, case_sensitive: bool) -> GlobPolicy:
        """返回使用指定大小写语义的新策略（规则与默认值不变）。"""
        return GlobPolicy(self._rules, default=self._default, case_sensitive=case_sensitive)

    def allows(self, path: StandardPath, access: Access) -> bool:
        parts = split_backend_path(path)
        if not self._case_sensitive:
            parts = tuple(part.casefold() for part in parts)
        for segments, rule in self._compiled:
            if rule.access is not access:
                continue
            if _match_segments(segments, parts):
                return rule.allow
        return self._default


def _check(policy: AccessPolicy, path: StandardPath, access: Access) -> None:
    split_backend_path(path)
    if not policy.allows(path, access):
        raise InfFsPermissionError(f'{access.value} 访问被策略拒绝', path=path)


def _adapt_policy(policy: AccessPolicy, inner: ReadableFileSystem) -> AccessPolicy:
    """后端不区分大小写时，把默认的 :class:`GlobPolicy` 切换为折叠匹配。

    内层后端的大小写能力在包装时采样；自定义策略需自行处理大小写。
    """
    if isinstance(policy, GlobPolicy) and policy.case_sensitive and not is_case_sensitive(inner):
        return policy.with_case_sensitivity(False)
    return policy


def _iter_allowed(policy: AccessPolicy, path: StandardPath, entries: Iterable[FileInfo]) -> Iterator[FileInfo]:
    for info in entries:
        if policy.allows(path / info.name, Access.READ):
            yield info


class ReadOnlyPolicyFileSystem(CapabilityAwareMixin):
    """只读策略包装：只暴露 ``ReadableFileSystem`` 能力。"""

    __slots__ = ('_inner', '_policy')

    _inner: ReadableFileSystem
    _policy: AccessPolicy

    def __init__(self, inner: ReadableFileSystem, policy: AccessPolicy) -> None:
        self._inner = inner
        self._policy = _adapt_policy(policy, inner)

    def stat(self, path: StandardPath) -> FileInfo:
        _check(self._policy, path, Access.READ)
        return self._inner.stat(path)

    def iterdir(self, path: StandardPath) -> Iterator[FileInfo]:
        _check(self._policy, path, Access.READ)
        yield from _iter_allowed(self._policy, path, self._inner.iterdir(path))

    def open(self, path: StandardPath, *, mode: OpenMode = OpenMode.READ) -> FileHandle:
        validate_open_mode(mode)
        if mode & OpenMode.WRITE:
            raise InfFsUnsupportedOperationError('只读策略包装拒绝写模式', path=path)
        _check(self._policy, path, Access.READ)
        return self._inner.open(path, mode=mode)

    def probe[TCap: Capability](self, path: StandardPath, capability: type[TCap]) -> TCap:
        if is_write_capability(capability):
            return capability.unsupported()
        return probe_capability(self._inner, path, capability)


class PolicyFileSystem(CapabilityAwareMixin):
    """读写策略包装：只接受可写后端。"""

    __slots__ = ('_inner', '_policy')

    _inner: WritableFileSystem
    _policy: AccessPolicy

    def __init__(self, inner: WritableFileSystem, policy: AccessPolicy) -> None:
        self._inner = inner
        self._policy = _adapt_policy(policy, inner)

    def stat(self, path: StandardPath) -> FileInfo:
        _check(self._policy, path, Access.READ)
        return self._inner.stat(path)

    def iterdir(self, path: StandardPath) -> Iterator[FileInfo]:
        _check(self._policy, path, Access.READ)
        yield from _iter_allowed(self._policy, path, self._inner.iterdir(path))

    def open(self, path: StandardPath, *, mode: OpenMode = OpenMode.READ) -> FileHandle:
        validate_open_mode(mode)
        if mode & OpenMode.READ:
            _check(self._policy, path, Access.READ)
        if mode & OpenMode.WRITE:
            _check(self._policy, path, Access.WRITE)
        return self._inner.open(path, mode=mode)

    def probe[TCap: Capability](self, path: StandardPath, capability: type[TCap]) -> TCap:
        return probe_capability(self._inner, path, capability)

    def mkdir(self, path: StandardPath, *, parents: bool = False, exist_ok: bool = False) -> None:
        _check(self._policy, path, Access.WRITE)
        self._inner.mkdir(path, parents=parents, exist_ok=exist_ok)

    def unlink(self, path: StandardPath, *, missing_ok: bool = False) -> None:
        _check(self._policy, path, Access.WRITE)
        self._inner.unlink(path, missing_ok=missing_ok)

    def rmdir(self, path: StandardPath) -> None:
        _check(self._policy, path, Access.WRITE)
        self._inner.rmdir(path)
