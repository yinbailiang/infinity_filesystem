"""手工玩具：读取 JSON 清单，临时组装命名空间并只读挂载。

用法::

    uv run --extra fuse python examples/fuse_mount_json.py namespace.json /tmp/mnt
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from infinity_filesystem import HostDirectory, MemoryFileSystem, MountTable, StandardPath
from infinity_filesystem.fuse import mount_readonly


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('spec', type=Path, help='命名空间 JSON 清单')
    parser.add_argument('mountpoint', type=Path, help='宿主挂载目录')
    parser.add_argument('--allow-other', action='store_true', help='允许其他用户访问（需 fuse.conf 授权）')
    parser.add_argument('--debug', action='store_true', help='开启 FUSE 调试输出')
    return parser.parse_args()


def _fallback(message: str) -> None:
    raise SystemExit(message)


def _build_namespace(spec_path: Path) -> MountTable:
    data: Any = json.loads(spec_path.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or not isinstance(data.get('mounts'), list):
        _fallback('清单必须是 {"mounts": [...]} 形式')

    table = MountTable()
    for entry in data['mounts']:
        if not isinstance(entry, dict):
            _fallback(f'挂载项必须是对象：{entry!r}')
        point = entry.get('point')
        kind = entry.get('type')
        if not isinstance(point, str) or not isinstance(kind, str):
            _fallback(f'挂载项缺少 point/type：{entry!r}')
        if kind == 'host':
            root = entry.get('root')
            if not isinstance(root, str) or not root:
                _fallback(f'host 挂载缺少 root：{entry!r}')
            host_root = Path(root)
            if not host_root.is_absolute():
                host_root = spec_path.parent / host_root
            table.mount(StandardPath(point), HostDirectory(StandardPath.from_native(host_root)), readonly=True)
        elif kind == 'memory':
            files = entry.get('files', {})
            if not isinstance(files, dict):
                _fallback(f'memory 挂载的 files 必须是对象：{entry!r}')
            seeded = {
                StandardPath(str(path)): (content.encode('utf-8') if isinstance(content, str) else content)
                for path, content in files.items()
                if isinstance(content, str) or isinstance(content, bytes)
            }
            table.mount(StandardPath(point), MemoryFileSystem(seeded), readonly=True)
        else:
            _fallback(f'不支持的挂载类型：{kind!r}')
    return table


def main() -> None:
    args = _parse_args()
    table = _build_namespace(args.spec)
    print(f'挂载 {args.spec} → {args.mountpoint}（Ctrl+C 或 fusermount -u 卸载）')
    mount_readonly(
        table,
        StandardPath.from_native(args.mountpoint),
        foreground=True,
        allow_other=args.allow_other,
        debug=args.debug,
    )


if __name__ == '__main__':
    main()
