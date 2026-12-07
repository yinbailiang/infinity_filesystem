"""目录能力：读（枚举）与写（变更）正交；字段即 API。

可写不等于可枚举：POSIX 允许 ``0333`` 的 write+search 目录（只能按已知名字
访问），对象存储前缀也常见「按 key 增删可用、LIST 不支持或昂贵」——这类目录
只注册 :class:`WritableDirectoryCapability`，无需实现枚举。完全访问用
``acquire[ReadableDirectoryCapability, WritableDirectoryCapability]`` 组合。

目录被 ``rmdir`` 摘除后，其能力的所有操作返回 :class:`InfFsNotFoundError`
（对齐 POSIX：删除目录后经其 fd 做 ``openat`` 得到 ENOENT）；已打开的文件
内容能力则按 fd→inode 语义继续工作。
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from ..protocol import Capability
from .names import POSIX_NAMES, NameSemantics
from .records import FileKind

__all__ = ['DirectoryEntry', 'ReadableDirectoryCapability', 'WritableDirectoryCapability']


@dataclass(frozen=True)
class DirectoryEntry:
    """目录条目的轻量描述：名字与节点类型。"""

    name: str
    kind: FileKind


@dataclass(frozen=True, kw_only=True)
class ReadableDirectoryCapability(Capability):
    """绑定目录路径的读能力；``entries()`` 返回枚举时快照的迭代器。"""

    kind: str = 'readable-directory'
    names: NameSemantics = POSIX_NAMES
    entries: Callable[[], Iterator[DirectoryEntry]] = field(repr=False)


@dataclass(frozen=True, kw_only=True)
class WritableDirectoryCapability(Capability):
    """绑定目录路径的写能力；与读能力正交，不要求可枚举。

    - ``create(name, data)``：排他创建文件，已存在抛 ``InfFsAlreadyExistsError``；
    - ``replace(name, data)``：原子替换文件内容（不经过「删了再建」的可见窗口）；
    - ``unlink(name)`` / ``mkdir(name)`` / ``rmdir(name)`` / ``rename(old, new)``；
    - ``names`` 给出条目名的等价与合法性语义；``create_exclusive`` 报告
      排他创建是否原子。
    """

    kind: str = 'writable-directory'
    names: NameSemantics = POSIX_NAMES
    create_exclusive: bool = False
    create: Callable[[str, bytes], None] = field(repr=False)
    replace: Callable[[str, bytes], None] = field(repr=False)
    unlink: Callable[[str], None] = field(repr=False)
    mkdir: Callable[[str], None] = field(repr=False)
    rmdir: Callable[[str], None] = field(repr=False)
    rename: Callable[[str, str], None] = field(repr=False)
