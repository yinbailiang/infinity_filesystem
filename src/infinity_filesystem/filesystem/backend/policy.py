"""权限策略层：在能力获取点做衰减（attenuation），而不是再造一种"权限能力"。

权限的本质是"谁能拿到能力"：本层包装任意 ``FileSystem``，在
``acquire_capability`` / ``probe_capability`` 处按规则授予或拒绝。

边界声明：这是防误用与最小权限，不是安全沙盒——持有被包装后端的引用即可
绕过本层（同 ADR-0001：不做 OS 级隔离）。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import Flag, auto
from pathlib import PurePosixPath

from ...errors import InfFsPermissionError
from ...path import StandardPath
from ..capabilities import is_write_capability
from ..protocol import Capability, FileSystem, ProbeResult, Unsupported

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

    注意 ``/src/**`` 只匹配严格子路径，不匹配 ``/src`` 目录本身（同 pathlib / shell
    语义）——需要对目录本身授权时另加一条 ``/src`` 规则。
    """

    pattern: str
    access: Access


class PolicyFileSystem:
    """包装任意 ``FileSystem``，在能力获取点按规则授予/拒绝。"""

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

    def _allowed(self, path: StandardPath, capability: type[Capability]) -> bool:
        access = self._access_for(path)
        needed = Access.WRITE if is_write_capability(capability) else Access.READ
        return bool(access & needed)

    def acquire_capability[TCapability: Capability](
        self, path: StandardPath, capability: type[TCapability]
    ) -> TCapability:
        if not self._allowed(path, capability):
            raise InfFsPermissionError('策略拒绝该能力', path=path)
        return self._backend.acquire_capability(path, capability)

    def probe_capability[TCapability: Capability](
        self, path: StandardPath, capability: type[TCapability]
    ) -> ProbeResult[TCapability]:
        if not self._allowed(path, capability):
            return Unsupported()
        return self._backend.probe_capability(path, capability)
