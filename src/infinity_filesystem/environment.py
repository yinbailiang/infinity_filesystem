"""运行环境探测：宿主平台与宿主文件系统语义的统一来源。

本模块位于导入链最底层：只依赖标准库。``path`` 与各后端统一从这里取平台
判断，不再各自判断 ``sys.platform``。``host_names`` 需要能力预设，采用函数内
延迟导入以避开 ``capabilities → errors → path → environment`` 的导入环。
"""

from __future__ import annotations

import os
import sys
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .filesystem.capabilities import NameSemantics

__all__ = ['host_case_sensitive', 'host_mtime_resolution_ns', 'host_names', 'is_windows']


def is_windows(platform: str | None = None) -> bool:
    """是否按 Windows 语义解释路径（``platform`` 可注入，便于跨平台测试）。"""
    return (platform or sys.platform).lower().startswith('win')


def host_case_sensitive(root: Path | str) -> bool:
    """实测 ``root`` 所在文件系统是否区分大小写。

    用一个临时文件探测：创建随机名后检查其大写变体是否指向同一文件。
    目录不可写时退回平台默认（Windows 不区分，其余区分）。
    """
    try:
        descriptor, raw = tempfile.mkstemp(prefix='.infinity-fs-case-probe-', dir=root)
    except OSError:
        return not is_windows()
    path = Path(raw)
    try:
        os.close(descriptor)
        shadow = path.with_name(path.name.upper())
        try:
            collides = shadow.exists() and os.path.samefile(path, shadow)
        except OSError:
            return True
        return not collides
    finally:
        path.unlink(missing_ok=True)


def host_mtime_resolution_ns(root: Path | str) -> int | None:
    """实测 ``root`` 所在宿主文件系统的 mtime 粒度（纳秒）；无法探测时为 ``None``。

    临时文件设一个整秒对齐的时间戳，再按候选步长递增，第一次使
    ``st_mtime_ns`` 发生变化的最小步长即粒度。
    """
    return _host_mtime_resolution_ns_cached(str(Path(root).resolve()))


_MTIME_PROBE_BASE_NS = 1_700_000_000_000_000_000
_MTIME_PROBE_DELTAS = (
    1,
    10,
    100,
    1_000,
    10_000,
    100_000,
    1_000_000,
    10_000_000,
    100_000_000,
    1_000_000_000,
    2_000_000_000,
)


@lru_cache(maxsize=64)
def _host_mtime_resolution_ns_cached(resolved_root: str) -> int | None:
    try:
        descriptor, raw = tempfile.mkstemp(prefix='.infinity-fs-mtime-probe-', dir=resolved_root)
    except OSError:
        return None
    os.close(descriptor)
    path = Path(raw)
    try:
        try:
            os.utime(path, ns=(_MTIME_PROBE_BASE_NS, _MTIME_PROBE_BASE_NS))
            stored = path.stat().st_mtime_ns
            for delta in _MTIME_PROBE_DELTAS:
                os.utime(path, ns=(_MTIME_PROBE_BASE_NS, _MTIME_PROBE_BASE_NS + delta))
                if path.stat().st_mtime_ns != stored:
                    return delta
        except OSError:
            return None
        return None
    finally:
        path.unlink(missing_ok=True)


def host_names(root: Path | str) -> NameSemantics:
    """按实测语义给出 ``root`` 所在宿主文件系统的名称语义（按根缓存）。

    Windows 返回 ``WINDOWS_NAMES``（默认 NTFS 语义；不探测按目录的大小写敏感标志与卷
    ``$UpCase`` 版本）；非 Windows 按大小写敏感性与平台返回 POSIX / NFD_CASEFOLD / CASEFOLD
    近似（详见 ADR-0006）。
    """
    return _host_names_cached(str(Path(root).resolve()))


@lru_cache(maxsize=64)
def _host_names_cached(resolved_root: str) -> NameSemantics:
    from .filesystem.capabilities import CASEFOLD_NAMES, NFD_CASEFOLD_NAMES, POSIX_NAMES, WINDOWS_NAMES

    if is_windows():
        return WINDOWS_NAMES
    if host_case_sensitive(resolved_root):
        return POSIX_NAMES
    if sys.platform.startswith('darwin'):
        return NFD_CASEFOLD_NAMES
    return CASEFOLD_NAMES
