"""挂载层能力错误路径重写：把后端本地路径映射为命名空间路径。"""

from __future__ import annotations

from collections.abc import Callable
from types import TracebackType
from typing import Any, cast

from ....errors import InfFsError
from ....path import StandardPath
from ...protocol import Capability, CapabilityHandler, Unknown, Unsupported

_ROOT = StandardPath('/')

type _CapabilityProxyFactory = Callable[[Capability, StandardPath], Capability]

_capability_proxy_factories: dict[type[Capability], _CapabilityProxyFactory] = {}


def _relocate_error(exc: InfFsError, mount_path: StandardPath) -> InfFsError:
    path = exc.path
    if path is None or not path.is_absolute():
        return exc
    relocated = mount_path if path == _ROOT else mount_path / path.relative_to(_ROOT)
    return exc.with_path(relocated)


class _RemappingHandler:
    """处理器代理：把后端本地路径错误改写为命名空间路径。"""

    __slots__ = ('_handler', '_mount_path')

    def __init__(self, handler: CapabilityHandler, mount_path: StandardPath) -> None:
        self._handler = handler
        self._mount_path = mount_path

    def __getattr__(self, name: str) -> Any:
        attribute: Any = getattr(self._handler, name)
        if not callable(attribute):
            return attribute

        def invoke(*args: Any, **kwargs: Any) -> Any:
            try:
                return attribute(*args, **kwargs)
            except InfFsError as exc:
                raise _relocate_error(exc, self._mount_path) from exc

        return invoke


def _proxy_init(self: Any, capability: Capability, mount_path: StandardPath) -> None:
    self._capability_proxy_target = capability
    self._capability_proxy_path = mount_path


def _proxy_enter(self: Any) -> _RemappingHandler:
    target = cast(Capability, self._capability_proxy_target)
    mount_path = cast(StandardPath, self._capability_proxy_path)
    try:
        handler = target.__enter__()
    except InfFsError as exc:
        raise _relocate_error(exc, mount_path) from exc
    return _RemappingHandler(handler, mount_path)


def _proxy_exit(
    self: Any,
    exc_type: type[BaseException] | None,
    exc: BaseException | None,
    tb: TracebackType | None,
) -> None:
    self._capability_proxy_target.__exit__(exc_type, exc, tb)


def _delegated_property(name: str) -> property:
    def getter(self: Any) -> Any:
        return getattr(self._capability_proxy_target, name)

    return property(getter)


def _proxy_factory(base: type[Capability]) -> _CapabilityProxyFactory:
    factory = _capability_proxy_factories.get(base)
    if factory is not None:
        return factory
    namespace: dict[str, Any] = {
        '__init__': _proxy_init,
        '__enter__': _proxy_enter,
        '__exit__': _proxy_exit,
    }
    for klass in base.__mro__:
        for name, member in vars(klass).items():
            if isinstance(member, property) and name not in namespace:
                namespace[name] = _delegated_property(name)
    factory = cast(_CapabilityProxyFactory, type(f'_{base.__name__}Remapped', (base,), namespace))
    _capability_proxy_factories[base] = factory
    return factory


def remap_capability[CapabilityType: Capability](
    capability: CapabilityType, mount_path: StandardPath
) -> CapabilityType:
    factory = _proxy_factory(type(capability))
    return cast(CapabilityType, factory(capability, mount_path))


def remap_probe[CapabilityType: Capability](
    probed: CapabilityType | Unsupported | Unknown, mount_path: StandardPath
) -> CapabilityType | Unsupported | Unknown:
    if probed is Unsupported or probed is Unknown:
        return probed
    return remap_capability(cast(CapabilityType, probed), mount_path)
