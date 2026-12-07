"""可选的只读 FUSE 挂载适配层。"""

from __future__ import annotations

from ..filesystem.protocol import ReadableFileSystem
from ..path import StandardPath

__all__ = ['mount_readonly']


def mount_readonly(
    fs: ReadableFileSystem,
    mountpoint: StandardPath,
    *,
    foreground: bool = True,
    allow_other: bool = False,
    debug: bool = False,
    single_threaded: bool = True,
) -> None:
    """把只读虚拟命名空间挂载到宿主目录，阻塞到卸载为止。

    ``mountpoint`` 只接受 :class:`StandardPath`，原生路径需先
    :meth:`StandardPath.from_native`。需要安装 ``infinity-filesystem[fuse]``
    及系统 libfuse；``foreground`` 为 ``False`` 时交给 FUSE 守护进程后台运行。
    """
    root = mountpoint.to_native()
    if not root.exists():
        raise FileNotFoundError(f'挂载点不存在：{root}')
    if not root.is_dir():
        raise NotADirectoryError(f'挂载点不是目录：{root}')
    try:
        from ._operations import mount_readonly_impl
    except (ImportError, OSError) as exc:
        raise RuntimeError(
            'FUSE 适配不可用：请安装 infinity-filesystem[fuse] 并确保系统 libfuse 可用'
            '（NixOS 需在启动 Python 前把 fuse3 的 lib 目录加入 LD_LIBRARY_PATH）'
        ) from exc
    mount_readonly_impl(
        fs,
        str(root),
        foreground=foreground,
        allow_other=allow_other,
        debug=debug,
        single_threaded=single_threaded,
    )
