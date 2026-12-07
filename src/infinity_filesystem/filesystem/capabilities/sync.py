"""刷写能力：把已写入的修改同步到持久层。

``sync()`` 覆盖两类目标：

- 文件：数据与元数据（``fsync``）；
- 目录：目录项变更（创建/删除/重命名），崩溃后不会丢失条目。

句柄在能力获取时绑定（fd 语义）：之后的 rename/unlink 不会让 ``sync()`` 指向别的对象。
内存后端无持久层，其 ``sync()`` 为 no-op。
"""

from collections.abc import Callable
from dataclasses import dataclass, field

from ..protocol import Capability

__all__ = ['SyncCapability']


@dataclass(frozen=True, kw_only=True)
class SyncCapability(Capability):
    """绑定路径的刷写能力；``sync()`` 保证此前的写入对后续读取/宿主持久。"""

    kind: str = 'sync'
    sync: Callable[[], None] = field(repr=False)
