"""权限策略层：在能力获取点做衰减，而不是再造一种“权限能力”。

边界声明：这是防误用与最小权限，不是安全沙盒——持有被包装后端的引用即可
绕过本层（同 ADR-0001）。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import Flag, auto
from pathlib import PurePosixPath
from typing import TypeForm, cast

from ...errors import InfFsPermissionError
from ...path import StandardPath
from ..capabilities import is_write_capability
from ..protocol import Absent, Capability, File, FileSystem, Resolved, Unknown, Unsupported

__all__ = ['Access', 'PolicyFileSystem', 'PolicyRule']


class Access(Flag):
    """访问位标志；``NONE`` 表示拒绝（默认策略）。"""

    NONE = 0
    READ = auto()
    WRITE = auto()
    READ_WRITE = READ | WRITE


@dataclass(frozen=True)
class PolicyRule:
    """按顺序匹配的首条规则；``pattern`` 为语言内路径 glob（支持 ``**``）。

    ``/src/**`` 只匹配严格子路径，不匹配 ``/src`` 目录本身。
    """

    pattern: str
    access: Access


class _PolicyFile:
    """网关 file：在 ``probe`` 处按读写需求校验访问位。"""

    __slots__ = ('_access', '_inner', '_path', 'f_pos')

    def __init__(self, inner: File, access: Access, path: StandardPath) -> None:
        self._inner = inner
        self._access = access
        self._path = path
        self.f_pos = inner.f_pos

    def probe[CapabilityType: Capability](
        self, capability: TypeForm[CapabilityType]
    ) -> CapabilityType | Unsupported | Unknown:
        cap = cast(type[Capability], capability)
        needed = Access.WRITE if is_write_capability(cap) else Access.READ
        if not (self._access & needed):
            raise InfFsPermissionError('策略拒绝该能力', path=self._path)
        return self._inner.probe(capability)


class PolicyFileSystem:
    """包装任意 ``FileSystem``，在解析与能力获取点按规则授予或拒绝。"""

    __slots__ = ('_backend', '_default', '_rules')

    def __init__(
        self,
        backend: FileSystem,
        rules: Iterable[PolicyRule],
        *,
        default: Access = Access.NONE,
    ) -> None:
        self._backend = backend
        self._rules = tuple(rules)
        self._default = default

    def _access_for(self, path: StandardPath) -> Access:
        pure = PurePosixPath(str(path))
        for rule in self._rules:
            if pure.full_match(rule.pattern):
                return rule.access
        return self._default

    def resolve(self, path: StandardPath) -> Resolved:
        access = self._access_for(path)
        if not access:
            return Absent(InfFsPermissionError('策略拒绝该路径', path=path))
        resolved = self._backend.resolve(path)
        if isinstance(resolved, Absent):
            return resolved
        return _PolicyFile(resolved, access, path)
