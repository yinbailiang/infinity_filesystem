"""挂载能力：命名空间变更与枚举作为一种能力。

挂载不是全局特权：持有绑定目录的 ``WritableMountCapability`` 才能在其下
挂载/卸载；``ReadableMountCapability`` 可枚举该子树内的挂载点。
``MountEntry`` 只描述挂载点元数据，不暴露被挂载的文件系统对象本身。
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from ...path import StandardPath
from ..protocol import Capability, FileSystem

__all__ = ['MountEntry', 'ReadableMountCapability', 'WritableMountCapability']


@dataclass(frozen=True)
class MountEntry:
    """挂载点元数据：命名空间路径与是否只读。"""

    path: StandardPath
    readonly: bool


@dataclass(frozen=True, kw_only=True)
class ReadableMountCapability(Capability):
    """绑定目录的挂载枚举能力；``mounts()`` 返回该子树内的挂载点（迭代器）。"""

    kind: str = 'readable-mount'
    mounts: Callable[[], Iterator[MountEntry]] = field(repr=False)


@dataclass(frozen=True, kw_only=True)
class WritableMountCapability(Capability):
    """绑定目录的挂载变更能力。

    ``mount(name, filesystem, readonly)`` 在该目录下挂载；``unmount(name)`` 卸载。
    """

    kind: str = 'writable-mount'
    mount: Callable[[str, FileSystem, bool], None] = field(repr=False)
    unmount: Callable[[str], None] = field(repr=False)
