"""文件系统能力探测：类型化能力报告、装饰器注册与 fallback。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar, Protocol, Self, TypeVar, cast, get_type_hints, runtime_checkable

from ..path import StandardPath

__all__ = [
    'AppendCapability',
    'AtomicityCapability',
    'Capability',
    'CapabilityAware',
    'CapabilityAwareMixin',
    'CaseSensitivity',
    'CaseSensitivityCapability',
    'ClockKind',
    'MtimeCapability',
    'RandomWriteCapability',
    'Support',
    'SupportCapability',
    'SymlinkCapability',
    'WRITE_CAPABILITIES',
    'WritableCapability',
    'XattrCapability',
    'capability',
    'is_write_capability',
    'probe_capability',
    'supports_capability',
]


class Support(StrEnum):
    """能力支持程度；``UNKNOWN`` 不等于不支持。"""

    YES = 'yes'
    NO = 'no'
    UNKNOWN = 'unknown'


class ClockKind(StrEnum):
    """mtime 的来源；逻辑时钟不能当作墙上时间使用。"""

    WALL = 'wall'
    LOGICAL = 'logical'
    UNKNOWN = 'unknown'


class CaseSensitivity(StrEnum):
    """文件名大小写语义。"""

    SENSITIVE = 'sensitive'
    INSENSITIVE = 'insensitive'
    UNKNOWN = 'unknown'


class Capability(ABC):
    """能力报告基类；每个子类必须提供 typed fallback。"""

    @classmethod
    @abstractmethod
    def unknown(cls) -> Self:
        """后端未实现该能力时返回的中性结果。"""

    @classmethod
    @abstractmethod
    def unsupported(cls) -> Self:
        """已知后端不支持该能力时返回的结果。"""


@dataclass(frozen=True, slots=True)
class SupportCapability(Capability):
    """简单布尔能力的结果。"""

    support: Support

    @classmethod
    def unknown(cls) -> Self:
        return cls(Support.UNKNOWN)

    @classmethod
    def unsupported(cls) -> Self:
        return cls(Support.NO)


class WritableCapability(SupportCapability):
    """是否支持写操作。"""


class RandomWriteCapability(SupportCapability):
    """是否支持随机写。"""


class AppendCapability(SupportCapability):
    """是否支持追加写。"""


class SymlinkCapability(SupportCapability):
    """是否支持符号链接操作。"""


class XattrCapability(SupportCapability):
    """是否支持扩展属性。"""


@dataclass(frozen=True, slots=True)
class MtimeCapability(Capability):
    """mtime 结构化报告。"""

    support: Support
    clock: ClockKind = ClockKind.UNKNOWN
    resolution_ns: int | None = None
    settable: Support = Support.UNKNOWN

    @classmethod
    def unknown(cls) -> Self:
        return cls(Support.UNKNOWN)

    @classmethod
    def unsupported(cls) -> Self:
        return cls(Support.NO)


@dataclass(frozen=True, slots=True)
class CaseSensitivityCapability(Capability):
    """大小写语义报告。"""

    value: CaseSensitivity

    @classmethod
    def unknown(cls) -> Self:
        return cls(CaseSensitivity.UNKNOWN)

    @classmethod
    def unsupported(cls) -> Self:
        return cls(CaseSensitivity.UNKNOWN)


@dataclass(frozen=True, slots=True)
class AtomicityCapability(Capability):
    """按操作拆分的原子性报告。"""

    replace: Support = Support.UNKNOWN
    rename: Support = Support.UNKNOWN
    create_exclusive: Support = Support.UNKNOWN

    @classmethod
    def unknown(cls) -> Self:
        return cls()

    @classmethod
    def unsupported(cls) -> Self:
        return cls(Support.NO, Support.NO, Support.NO)


WRITE_CAPABILITIES: frozenset[type[Capability]] = frozenset(
    {
        WritableCapability,
        AtomicityCapability,
        RandomWriteCapability,
        AppendCapability,
        SymlinkCapability,
        XattrCapability,
    }
)


def is_write_capability(capability: type[Capability]) -> bool:
    """该能力是否只在可写视图中才有意义。"""
    return capability in WRITE_CAPABILITIES


@runtime_checkable
class CapabilityAware(Protocol):
    """能力探测契约；可由 Mixin 或自定义后端实现。"""

    def probe[TCap: Capability](self, path: StandardPath, capability: type[TCap]) -> TCap: ...


F = TypeVar('F', bound=Callable[..., Capability])
Handler = Callable[..., Capability]


def capability(func: F) -> F:
    """从返回注解推断能力类型，并标记为 probe handler。"""
    try:
        hints = get_type_hints(func)
    except NameError as exc:
        raise TypeError(f'{func.__qualname__} 的能力返回类型无法解析') from exc
    result = hints.get('return')
    if not isinstance(result, type) or not issubclass(result, Capability):
        raise TypeError(f'{func.__qualname__} 必须标注返回某个 Capability 子类')
    setattr(func, '__capability__', result)
    return func


class CapabilityAwareMixin:
    """可选默认实现：收集 ``@capability`` 方法并按类型分发。"""

    __slots__ = ()

    _handlers: ClassVar[dict[type[Capability], Handler]] = {}

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        handlers = dict(cls._handlers)
        for member in cls.__dict__.values():
            target = getattr(member, '__capability__', None)
            if isinstance(target, type) and issubclass(target, Capability):
                if not callable(member):
                    raise TypeError(f'{cls.__name__} 的能力 handler 必须是方法')
                handlers[target] = cast(Handler, member)
        cls._handlers = handlers

    def probe[TCap: Capability](self, path: StandardPath, capability: type[TCap]) -> TCap:
        handler = self._handlers.get(capability)
        if handler is None:
            return capability.unknown()
        return cast(TCap, handler(self, path))


def probe_capability[TCap: Capability](fs: object, path: StandardPath, capability: type[TCap]) -> TCap:
    """探测能力；未实现协议的后端返回该能力的 ``unknown()``。"""
    if isinstance(fs, CapabilityAware):
        return fs.probe(path, capability)
    return capability.unknown()


def supports_capability[TCap: SupportCapability](fs: object, path: StandardPath, capability: type[TCap]) -> bool:
    """简单布尔能力的便捷判断；``UNKNOWN`` 视为不支持。"""
    return probe_capability(fs, path, capability).support is Support.YES
