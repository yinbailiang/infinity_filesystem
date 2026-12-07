# infinity_filesystem

InfinitySystem 的路径与虚拟文件系统原语库（Python 3.14+，零运行时依赖）。

当前基线仅保留 `MemoryFileSystem`；Host / MountTable / Overlay / Policy / SQLite 已移除，等待下一版能力模型重构。

- `StandardPath`：语言内 POSIX 路径（Windows 盘符写作 `/c/...`）。值语义（`str` / `==` / `hash` / `parts` …）跨平台稳定；只描述路径，不访问文件系统。
- `MemoryFileSystem`：纯内存后端，通过兼容 `io.RawIOBase` 的 `FileHandle` 读写。
- `read_bytes` / `write_bytes`：基于 `open` 的整文件便捷函数。
- `CapabilityAware` / `CapabilityAwareMixin`：按路径探测大小写、写语义、原子性与 mtime 来源；能力结果是类型化对象。
- 可选 `fuse` extra：把只读命名空间挂载成宿主目录；核心安装不引入 FUSE 依赖。

## 安装

需要 Python 3.14+，无运行时依赖。

```bash
uv add infinity-filesystem
# 或
pip install infinity-filesystem
```

## 用法

```python
from infinity_filesystem import MemoryFileSystem, OpenMode, StandardPath, read_bytes, write_bytes

fs = MemoryFileSystem()

with fs.open(StandardPath('/a.bin'), mode=OpenMode.WRITE_TRUNCATE) as handle:
    handle.write(b'hello')

with fs.open(StandardPath('/a.bin')) as handle:
    assert handle.read() == b'hello'

write_bytes(fs, StandardPath('/b.bin'), b'...')
assert read_bytes(fs, StandardPath('/b.bin')) == b'...'
```

`FileHandle` 是 `io.RawIOBase` 子类，可直接组合标准库：

```python
import io

with fs.open(StandardPath('/a.bin')) as handle:
    text = io.TextIOWrapper(io.BufferedReader(handle), encoding='utf-8').read()
```

`OpenMode` 是位标志：`READ`、`WRITE`、`CREATE`、`TRUNCATE`、`APPEND`、`EXCLUSIVE`，以及 `READ_WRITE`、`WRITE_TRUNCATE`、`APPEND_CREATE`。修饰符需要与 `WRITE` 组合。

## 能力探测

```python
from infinity_filesystem import (
    AtomicityCapability,
    CaseSensitivity,
    CaseSensitivityCapability,
    ClockKind,
    MtimeCapability,
    StandardPath,
    Support,
    probe_capability,
)

root = StandardPath('/')
case = probe_capability(fs, root, CaseSensitivityCapability)
assert case.value in {CaseSensitivity.SENSITIVE, CaseSensitivity.INSENSITIVE, CaseSensitivity.UNKNOWN}

atomicity = probe_capability(fs, root, AtomicityCapability)
assert atomicity.rename is Support.NO

mtime = probe_capability(fs, StandardPath('/a.bin'), MtimeCapability)
assert mtime.clock is ClockKind.LOGICAL
```

能力探测是三态的：`UNKNOWN` 不等于不支持。`MemoryFileSystem` 的 mtime 是逻辑时钟，不能当墙上时间使用。

自定义后端可以继承 `CapabilityAwareMixin`，用 `@capability` 标注 handler 的返回类型；不需要默认实现的类直接实现 `probe`。

## 路径值

```python
from infinity_filesystem import StandardPath

p = StandardPath('/c/project') / 'models' / 'user.infd'
p.suffix  # '.infd'
p.parent  # StandardPath('/c/project/models')
```

## 可选：FUSE 只读挂载

需要系统已安装 libfuse（FUSE 2.8+ 或 FUSE 3）与可选 Python 依赖：

```bash
pip install "infinity-filesystem[fuse]"
# 或
uv add "infinity-filesystem[fuse]"
```

```python
from infinity_filesystem import MemoryFileSystem, StandardPath
from infinity_filesystem.fuse import mount_readonly

fs = MemoryFileSystem({StandardPath('/hello.txt'): b'hi\n'})
mount_readonly(fs, StandardPath.from_native('/tmp/infinity-mnt'))  # 先 mkdir；Ctrl+C 或 fusermount -u 卸载
```

手工验证可以用示例清单：

```bash
uv run --extra fuse python examples/fuse_mount_json.py examples/fuse_namespace.example.json /tmp/infinity-mnt
```

> NixOS：`fuse3` 的库不在默认动态加载路径。仓库提供 `flake.nix`，其 devShell 用 `pkgs.lib.makeLibraryPath [ pkgs.fuse3 ]` 构造 `LD_LIBRARY_PATH`；先进入 `nix develop` 再启动 Python。`nixenv.toml` 已配置为自动进入该 devShell。

## 代码布局

```text
src/infinity_filesystem/filesystem/
├── protocol.py          # 后端 IO 协议、句柄、打开模式
├── capabilities.py      # 能力探测协议与 @capability 注册
├── helpers.py           # read_bytes / write_bytes
└── backend/
    └── memory.py        # 当前保留的唯一后端
```

## 开发

```bash
uv sync
uv run ruff check .
uv run pyright
```
