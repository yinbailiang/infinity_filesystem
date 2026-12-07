"""``stat`` 能力：per-path 语义随能力携带，per-call 值由调用返回。"""

from collections.abc import Callable
from dataclasses import dataclass, field

from ..protocol import Capability
from .records import FileInfo, MtimeInfo

__all__ = ['StatCapability']


@dataclass(frozen=True, kw_only=True)
class StatCapability(Capability):
    """绑定路径的 ``stat`` 能力；``stat()`` 返回元数据快照。

    per-path 语义（mtime 时钟/分辨率/可设置性）随能力携带；per-call 值
    （大小、当前 mtime）由调用返回。
    """

    kind: str = 'stat'
    mtime: MtimeInfo | None = None
    stat: Callable[[], FileInfo] = field(repr=False)
