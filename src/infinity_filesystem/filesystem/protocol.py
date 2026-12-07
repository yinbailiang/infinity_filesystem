"""文件系统能力协议：探测结果信封、能力注册与获取契约。"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import (
    Any,
    ClassVar,
    Protocol,
    Self,
    TypeAliasType,
    cast,
    get_type_hints,
    runtime_checkable,
)

from ..errors import (
    InfFsInvalidPathError,
    InfFsNotADirectoryError,
    InfFsNotFoundError,
    InfFsUnsupportedOperationError,
)
from ..path import StandardPath


@dataclass(frozen=True)
class Capability:
    """能力基类。

    资源型能力（持有 fd/句柄）通过 ``_closer`` 挂清理函数，``close()`` 幂等；
    ``with capability:`` 退出时自动关闭。无资源的能力（内存后端、纯函数能力）
    ``close()`` 为 no-op。
    """

    kind: str
    _closer: Callable[[], None] | None = field(default=None, repr=False, compare=False, kw_only=True)

    def close(self) -> None:
        closer = self._closer
        if closer is not None:
            closer()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


@dataclass(frozen=True)
class Known[TCapability: Capability]:
    """已取得具体能力实例。"""

    capability: TCapability


@dataclass(frozen=True)
class Unknown:
    """后端没有提供该能力的信息；不等同于不支持。"""


@dataclass(frozen=True)
class Unsupported:
    """后端明确不支持该能力。"""


@dataclass(frozen=True)
class Absent:
    """目标路径不存在或无法解析；不等于能力不支持。"""


type ProbeResult[TCapability: Capability] = Known[TCapability] | Unknown | Unsupported | Absent


@runtime_checkable
class FileSystem(Protocol):
    """文件系统"""

    def probe_capability[TCapability: Capability](
        self, path: StandardPath, capability: type[TCapability]
    ) -> ProbeResult[TCapability]:
        """探测绑定 ``path`` 的能力；不支持的能力返回 ``Unsupported``，未知的能力返回 ``Unknown``。"""
        ...

    def acquire_capability[TCapability: Capability](
        self, path: StandardPath, capability: type[TCapability]
    ) -> TCapability:
        """获取绑定 ``path`` 的能力, 失败抛异常。"""
        ...


type Handler[TFileSystem: FileSystem, TCapability: Capability] = Callable[[TFileSystem, StandardPath], TCapability]


def _capability_type(annotation: object) -> type[Capability] | None:
    """解析 handler 的返回注解，确认它是 ``Capability`` 的 dataclass 子类。"""
    if isinstance(annotation, TypeAliasType):
        annotation = annotation.__value__
    if isinstance(annotation, type) and issubclass(annotation, Capability):
        return annotation
    return None


def capability[TFileSystem: FileSystem, TCapability: Capability](
    func: Handler[TFileSystem, TCapability],
) -> Handler[TFileSystem, TCapability]:
    """从返回注解推断能力 dataclass，并标记为能力 handler。"""
    try:
        hints = get_type_hints(func)
    except NameError as exc:
        raise TypeError(f'{func.__qualname__} 的能力返回类型无法解析') from exc
    result = _capability_type(hints.get('return'))
    if result is None:
        raise TypeError(f'{func.__qualname__} 必须标注返回 Capability 的 dataclass 子类')
    setattr(func, '__capability__', result)
    return func


class FileSystemMixin(FileSystem):
    """可选默认实现：收集 ``@capability`` 方法，并把能力实例包进 ``Known``。"""

    __slots__ = ()

    _handlers: ClassVar[dict[type[Capability], Handler[FileSystemMixin, Capability]]] = {}

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        handlers = dict(cls._handlers)
        for member in cls.__dict__.values():
            target = getattr(member, '__capability__', None)
            if isinstance(target, type) and issubclass(target, Capability):
                if not callable(member):
                    raise TypeError(f'{cls.__name__} 的能力 handler 必须是方法')
                handlers[target] = cast(Handler[FileSystemMixin, Capability], member)
        cls._handlers = handlers

    def probe_capability[TCapability: Capability](
        self, path: StandardPath, capability: type[TCapability]
    ) -> ProbeResult[TCapability]:
        handler = self._handlers.get(capability)
        if handler is None:
            return Unknown()
        try:
            return Known(capability=cast(TCapability, handler(self, path)))
        except InfFsUnsupportedOperationError:
            return Unsupported()
        except InfFsNotFoundError, InfFsNotADirectoryError, InfFsInvalidPathError:
            return Absent()

    def acquire_capability[TCapability: Capability](
        self, path: StandardPath, capability: type[TCapability]
    ) -> TCapability:
        """获取绑定 ``path`` 的能力实例；缺失 handler 时抛异常。"""
        handler = self._handlers.get(capability)
        if handler is None:
            raise InfFsUnsupportedOperationError('后端不支持该能力', path=path)
        return cast(TCapability, handler(self, path))


class Acquired[*TCapabilities](tuple[*TCapabilities]):
    """``acquire[...]`` 的结果：能力元组 + 上下文管理器。

    作为元组可直接解包/索引；作为上下文管理器时，退出即逆序关闭全部能力
    （``Capability.close`` 幂等，无资源能力为 no-op）。
    """

    __slots__ = ()

    def __new__(cls, values: tuple[*TCapabilities]) -> Self:
        return super().__new__(cls, values)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        for capability in reversed(self):
            cast(Capability, capability).close()


class functional[**TFirst, **TSecond, TResult]:
    """类型层面的“函数外形”。

    让 ``C[...](...)(...)`` 在类型检查器眼里成立：构造接收 ``TFirst``，
    实例调用返回 ``TResult``。运行时永不实例化——真实行为由子类的
    ``__class_getitem__`` 提供，两条路径必须保持语义一致。

    注意：基类本身不能定义 ``__class_getitem__``，否则 ``functional[...]``
    作为基类表达式时会在运行时直接调用它而失败。
    """

    __slots__ = ()

    def __init__(self, *args: TFirst.args, **kwargs: TFirst.kwargs) -> None:
        raise NotImplementedError(f'{type(self).__qualname__}(...) 只能在类型上下文中使用')

    def __call__(self, *args: TSecond.args, **kwargs: TSecond.kwargs) -> TResult:
        raise NotImplementedError(f'{type(self).__qualname__}[...](...) 只能在类型上下文中使用')


class acquire[*Meta](functional[[FileSystem], [StandardPath], Acquired[*Meta]]):
    """``acquire[Cap1, Cap2](fs)(path)`` 的柯里化 DSL；结果为可解包的 ``Acquired``。"""

    __slots__ = ()

    def __class_getitem__(cls, item: Any) -> Callable[[FileSystem], Callable[[StandardPath], Acquired[*Meta]]]:
        metas = cast(tuple[type[Capability], ...], item if isinstance(item, tuple) else (item,))
        if not metas:
            raise TypeError('acquire[...] 至少需要一个能力类型，例如 acquire[Capability1, Capability2]')

        def _acquire(fs: FileSystem) -> Callable[[StandardPath], Acquired[*Meta]]:
            def __acquire(path: StandardPath) -> Acquired[*Meta]:
                values = cast(tuple[*Meta], tuple(fs.acquire_capability(path, meta) for meta in metas))
                return Acquired(values)

            return __acquire

        return _acquire
