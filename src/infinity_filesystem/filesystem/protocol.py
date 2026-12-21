"""文件系统能力协议：探测结果信封、能力注册与获取契约。"""

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from inspect import Traceback
from typing import (
    Any,
    ClassVar,
    Final,
    Iterable,
    Protocol,
    TypeForm,
    cast,
    overload,
    runtime_checkable,
)

from ..errors import (
    InfFsAccessError,
    InfFsPathError,
    InfFsUnknownCapabilityError,
    InfFsUnsupportedCapabilityError,
)
from ..path import StandardPath
from .generic import GenericFunctional

Unsupported: Final = sentinel('Unsupported')
"""不支持该能力"""
Unknown: Final = sentinel('Unknown')
"""不知道该能力是否存在"""


@runtime_checkable
class CapabilityHandler(Protocol): ...


class Capability(ABC):
    """能力"""

    _capabilities: Final[dict[str, type[Capability]]] = {}

    kind: ClassVar[str]

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        if 'kind' not in cls.__dict__:
            if any('kind' in base.__dict__ for base in cls.__mro__[1:]):
                return
            raise TypeError(f'{cls.__qualname__} 必须定义非空字符串类属性 kind')
        kind = cls.__dict__['kind']
        if not isinstance(kind, str) or not kind.strip():
            raise TypeError(f'{cls.__qualname__} 必须定义非空字符串类属性 kind')
        existing = cls._capabilities.get(kind)
        if existing is not None:
            raise ValueError(f'能力 kind 重复：{kind!r} 已被 {existing.__qualname__} 注册')
        cls._capabilities[kind] = cls

    @classmethod
    def list_capabilities(cls) -> Iterable[tuple[str, type[Capability]]]:
        return cls._capabilities.items()

    @classmethod
    def get_capability(cls, name: str) -> type[Capability] | None:
        return cls._capabilities.get(name)

    @overload
    @classmethod
    def require_capabilities(cls, name1: str, /) -> tuple[type[Capability]]: ...
    @overload
    @classmethod
    def require_capabilities(cls, name1: str, name2: str, /) -> tuple[type[Capability], type[Capability]]: ...
    @overload
    @classmethod
    def require_capabilities(
        cls, name1: str, name2: str, name3: str, /
    ) -> tuple[type[Capability], type[Capability], type[Capability]]: ...
    @overload
    @classmethod
    def require_capabilities(
        cls, name1: str, name2: str, name3: str, name4: str, /
    ) -> tuple[type[Capability], type[Capability], type[Capability], type[Capability]]: ...
    @overload
    @classmethod
    def require_capabilities(
        cls, name1: str, name2: str, name3: str, name4: str, name5: str, /
    ) -> tuple[type[Capability], type[Capability], type[Capability], type[Capability], type[Capability]]: ...
    @classmethod
    def require_capabilities(cls, *names: str) -> tuple[type[Capability], ...]:
        exist_capabilities: list[type[Capability]] = []
        for name in names:
            if (capability := cls.get_capability(name)) is None:
                raise RuntimeError(f'未注册的能力：{name!r}')
            exist_capabilities.append(capability)
        return tuple(exist_capabilities)

    @abstractmethod
    def __enter__(self) -> CapabilityHandler: ...

    @abstractmethod
    def __exit__(self, exc_type: type[BaseException], exc: BaseException, tb: Traceback) -> None: ...


type ProbeResult[CapabilityType: Capability] = CapabilityType | Unsupported | Unknown


@runtime_checkable
class File(Protocol):
    """文件对象；``f_pos`` 是同一次解析共享的文件位置。"""

    f_pos: int

    def probe[CapabilityType: Capability](
        self, capability: TypeForm[CapabilityType]
    ) -> CapabilityType | Unknown | Unsupported: ...


@dataclass(frozen=True)
class Absent:
    """路径不可用"""

    error: InfFsPathError | InfFsAccessError

    def __post_init__(self) -> None:
        value = cast(object, self.error)
        if not isinstance(value, InfFsPathError | InfFsAccessError):
            raise TypeError('Absent.error 必须是 InfFsPathError 或 InfFsAccessError')


type Resolved = File | Absent


@runtime_checkable
class FileSystem(Protocol):
    """文件系统"""

    def resolve(self, path: StandardPath) -> Resolved: ...


@overload
def resolve(file_system: FileSystem, path: StandardPath, /) -> tuple[Resolved]: ...
@overload
def resolve(file_system: FileSystem, path1: StandardPath, path2: StandardPath, /) -> tuple[Resolved, Resolved]: ...
@overload
def resolve(
    file_system: FileSystem, path1: StandardPath, path2: StandardPath, path3: StandardPath, /
) -> tuple[Resolved, Resolved, Resolved]: ...
@overload
def resolve(
    file_system: FileSystem,
    path1: StandardPath,
    path2: StandardPath,
    path3: StandardPath,
    path4: StandardPath,
    /,
) -> tuple[Resolved, Resolved, Resolved, Resolved]: ...
@overload
def resolve(
    file_system: FileSystem,
    path1: StandardPath,
    path2: StandardPath,
    path3: StandardPath,
    path4: StandardPath,
    path5: StandardPath,
    /,
) -> tuple[Resolved, Resolved, Resolved, Resolved, Resolved]: ...
@overload
def resolve(file_system: FileSystem, *paths: StandardPath) -> tuple[Resolved, ...]: ...
def resolve(file_system: FileSystem, *paths: StandardPath) -> tuple[Resolved, ...]:
    """按顺序解析多个路径，逐项返回 ``File`` 或 ``Absent``。"""
    return tuple(file_system.resolve(path) for path in paths)


class acquire[*Capabilities](GenericFunctional[[FileSystem, StandardPath], tuple[*Capabilities]]):
    """``acquire[Cap1, Cap2](fs, path)``：解析路径并获取能力元组。"""

    @classmethod
    def __class_getitem__(
        cls,
        item: Any,
    ) -> Callable[[FileSystem, StandardPath], tuple[*Capabilities]]:
        raw_capabilities = cast(tuple[object, ...], item if isinstance(item, tuple) else (item,))
        if not raw_capabilities:
            raise TypeError('acquire[...] 至少需要一个能力类型')
        for raw_capability in raw_capabilities:
            if not (isinstance(raw_capability, type) and issubclass(raw_capability, Capability)):
                raise TypeError(f'acquire[...] 只接受 Capability 子类：{raw_capability!r}')
        capability_types = cast(tuple[type[Capability], ...], raw_capabilities)

        def _acquire(file_system: FileSystem, path: StandardPath) -> tuple[*Capabilities]:
            resolved = file_system.resolve(path)
            if isinstance(resolved, Absent):
                raise resolved.error
            found: list[Capability] = []
            for capability_type in capability_types:
                probed = resolved.probe(capability_type)
                capability_name = (
                    capability_type.kind if hasattr(capability_type, 'kind') else capability_type.__qualname__
                )
                if probed is Unknown:
                    raise InfFsUnknownCapabilityError(f'后端不知道能力：{capability_name!r}', path=path)
                if probed is Unsupported:
                    raise InfFsUnsupportedCapabilityError(f'后端不支持能力：{capability_name!r}', path=path)
                found.append(probed)
            return cast(tuple[*Capabilities], tuple(found))

        return _acquire
