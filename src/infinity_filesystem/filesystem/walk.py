"""按路径组合能力的便捷函数：``acquire_at`` 与 ``walk``。

目录能力不隐式批量发放子项能力（避免一次授权得到整棵树）；
需要按名获取子项能力时用 ``acquire_at``，需要遍历时用 ``walk``。

``walk`` 不做符号链接 / 环检测（``DirectoryEntry.kind`` 目前不含 LINK）；
未来引入链接节点时，调用者需自行限制深度或跳过。
"""

from __future__ import annotations

from collections.abc import Callable, Iterator

from ..path import StandardPath
from .capabilities import DirectoryEntry, FileKind, ReadableDirectoryCapability
from .protocol import Absent, Capability, FileSystem, Known, Unknown, Unsupported

__all__ = ['acquire_at', 'walk']


def acquire_at[TCapability: Capability](
    file_system: FileSystem,
    directory: StandardPath,
    name: str,
    capability: type[TCapability],
) -> TCapability:
    """获取 ``directory`` 下直接子项 ``name`` 上的能力。

    ``name`` 必须是单个路径分量；多段/空名字抛 ``ValueError``
    （与 ``WritableDirectoryCapability.create`` 的条目名约定保持一致）。
    """
    if not name or '/' in name:
        raise ValueError(f'name 必须是单个路径分量：{name!r}')
    return file_system.acquire_capability(directory / name, capability)


def _skip_reason(probed: Unknown | Unsupported | Absent) -> str:
    if isinstance(probed, Absent):
        return 'absent'
    if isinstance(probed, Unsupported):
        return 'unsupported'
    return 'unknown'


def walk(
    file_system: FileSystem,
    root: StandardPath,
    *,
    on_skip: Callable[[StandardPath, str], None] | None = None,
) -> Iterator[tuple[StandardPath, DirectoryEntry]]:
    """深度优先（前序）遍历，产出 ``(父目录路径, 条目)``。

    - 同一层内子目录按 ``entries()`` 的产出顺序访问；
    - 无法枚举的位置（``Unknown`` / ``Unsupported`` / ``Absent``）跳过；
      提供 ``on_skip(path, reason)`` 可收到跳过原因
      （``'unknown'`` / ``'unsupported'`` / ``'absent'``）；
    - 不做符号链接 / 环检测；遍历过程中被删除的目录按 ``Absent`` 跳过。
    """
    stack = [root]
    while stack:
        current = stack.pop()
        probed = file_system.probe_capability(current, ReadableDirectoryCapability)
        if not isinstance(probed, Known):
            if on_skip is not None:
                on_skip(current, _skip_reason(probed))
            continue
        children: list[StandardPath] = []
        for entry in probed.capability.entries():
            yield current, entry
            if entry.kind is FileKind.DIRECTORY:
                children.append(current / entry.name)
        stack.extend(reversed(children))
