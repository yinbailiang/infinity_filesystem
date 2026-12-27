"""权限策略层：在能力获取点做衰减，而不是再造一种“权限能力”。

``resolve`` 只区分“完全无权”（``Absent(InfFsPermissionError)``）与“至少一侧可用”；
读写权限按能力轴在 ``probe`` 中逐项判定，拒绝返回 ``Unsupported``（不抛异常）。
规则匹配使用后端解析后的 ``File.canonical_path`` 与 ``File.name_semantics``，因此
符号链接别名与大小写/Unicode 等价路径按同一资源授权。

边界声明：这是防误用与最小权限，不是安全沙盒——持有被包装后端的引用即可
绕过本层（同 ADR-0005）。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import Flag, auto
from typing import TypeForm, cast

from ....errors import InfFsPermissionError
from ....path import StandardPath
from ...capabilities import POSIX_NAMES, NameSemantics, is_write_capability
from ...protocol import Absent, Capability, File, FileSystem, Resolved, Unknown, Unsupported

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


def _folded_path(path: StandardPath, names: NameSemantics) -> StandardPath:
    return StandardPath('/', *(names.fold(part) for part in path.parts[1:]))


def _folded_pattern(pattern: str, names: NameSemantics) -> str:
    return '/'.join(names.fold(part) if part else part for part in pattern.split('/'))


class _PolicyFile:
    """网关 file：在 ``probe`` 处按读写需求校验访问位。"""

    __slots__ = ('_access', '_inner', '_path')

    def __init__(self, inner: File, access: Access, path: StandardPath) -> None:
        self._inner = inner
        self._access = access
        self._path = path

    @property
    def canonical_path(self) -> StandardPath:
        return self._inner.canonical_path

    @property
    def name_semantics(self) -> NameSemantics:
        return self._inner.name_semantics

    def probe[CapabilityType: Capability](
        self, capability: TypeForm[CapabilityType]
    ) -> CapabilityType | Unsupported | Unknown:
        cap = cast(type[Capability], capability)
        needed = Access.WRITE if is_write_capability(cap) else Access.READ
        if not (self._access & needed):
            return Unsupported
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

    def _access_for(self, path: StandardPath, names: NameSemantics) -> Access:
        folded_path = _folded_path(path, names)
        for rule in self._rules:
            if folded_path.full_match(_folded_pattern(rule.pattern, names)):
                return rule.access
        return self._default

    def resolve(self, path: StandardPath) -> Resolved:
        resolved = self._backend.resolve(path)
        if isinstance(resolved, Absent):
            if not self._access_for(path, POSIX_NAMES):
                return Absent(InfFsPermissionError('策略拒绝该路径', path=path))
            return resolved
        access = self._access_for(resolved.canonical_path, resolved.name_semantics)
        if not access:
            return Absent(InfFsPermissionError('策略拒绝该路径', path=path))
        return _PolicyFile(resolved, access, path)
