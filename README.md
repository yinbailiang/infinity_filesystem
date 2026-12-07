# infinity_filesystem

InfinitySystem 的路径与虚拟文件系统原语库（Python 3.12+，零依赖）。

- `StandardPath`：语言内 POSIX 路径（Windows 盘符写作 `/c/...`）。
  值语义（`str` / `==` / `hash` / `parts` …）永远是语言内形式，跨平台稳定；
  只描述路径，不访问文件系统；IO 通过 `MountTable` / 后端完成。
- `AnyPath`：仅用于 `StandardPath` 构造入口的入参类型别名（`str` / `os.PathLike[str]` / `StandardPath`）。
  VFS 层与宿主路径入口（协议、挂载表、后端、FUSE、SQLite）只接受 `StandardPath`。
- `MemoryFileSystem` + `MountTable`：纯内存后端与虚拟挂载命名空间；读写通过兼容 `io.RawIOBase` 的 `FileHandle` 完成，另提供 `read_bytes` / `write_bytes` 便捷函数。
- `HostDirectory`：真实宿主目录读写后端，所有操作收容在根内；链接由后端内部解析，对外为纯树；**不是安全边界**，只防误操作与路径逃逸。构造函数只接受 `StandardPath`，原生路径需显式 `StandardPath.from_native(...)`。
- `SqliteFileSystem`：把 SQLite 表只读映射成目录与行 JSON，可直接用于插件命名空间或 FUSE 挂载。
- `CapabilityAware` / `CapabilityAwareMixin`：按路径探测大小写、写语义、原子性与 mtime 来源；能力结果是类型化对象，未实现的后端返回 typed `unknown()`。
- `GlobPolicy` + `PolicyFileSystem`：按 glob 规则控制读/写访问的包装层，默认拒绝。
- `OverlayFileSystem`：上层可写、下层只读的两层合并视图，删除用 whiteout，支持 upper/lower 优先策略；whiteout 默认持久化在上层的保留目录 `/.whiteouts/`。
- 可选 `fuse` extra：把只读命名空间挂载成宿主目录，供任意进程访问；核心安装不引入 FUSE 依赖。

## 安装

需要 Python 3.12+，无运行时依赖。

```bash
uv add infinity-filesystem
# 或
pip install infinity-filesystem
```

## 用法

```python
from infinity_filesystem import HostDirectory, MemoryFileSystem, MountTable, OpenMode, StandardPath

vfs = MountTable()
vfs.mount(StandardPath('/build'), MemoryFileSystem())
vfs.mount(StandardPath('/src'), HostDirectory(StandardPath.from_native('/path/to/project')))

with vfs.open(StandardPath('/build/out.bin'), mode=OpenMode.WRITE_TRUNCATE) as handle:
    handle.write(b'...')
with vfs.open(StandardPath('/build/out.bin')) as handle:
    assert handle.read() == b'...'
```

> `HostDirectory` 会真实读写宿主文件；进程内 Python 无法构成安全沙箱。

读写统一走 `open(path, mode=...)` 返回的 `FileHandle`。它是 `io.RawIOBase` 子类，可直接交给标准库组合：

```python
import io

with vfs.open(StandardPath('/src/app.infd')) as handle:
    text = io.TextIOWrapper(io.BufferedReader(handle), encoding='utf-8').read()
```

`OpenMode` 是位标志：`READ`、`WRITE`、`CREATE`、`TRUNCATE`、`APPEND`、`EXCLUSIVE`，并提供 `READ_WRITE`、`WRITE_TRUNCATE`、`APPEND_CREATE` 组合。`APPEND` / `TRUNCATE` / `CREATE` / `EXCLUSIVE` 是修饰符，需要与 `WRITE` 组合（`EXCLUSIVE` 还需要 `CREATE`）。整文件读写用自由函数：

```python
from infinity_filesystem import read_bytes, write_bytes

write_bytes(vfs, StandardPath('/build/out.bin'), b'...')
assert read_bytes(vfs, StandardPath('/build/out.bin')) == b'...'
```

按 glob 规则限制访问：

```python
from infinity_filesystem import Access, GlobPolicy, GlobRule, MemoryFileSystem, PolicyFileSystem, StandardPath

policy = GlobPolicy(
    [
        GlobRule('/secret/**', Access.READ, allow=False),
        GlobRule('/**', Access.READ, allow=True),
        GlobRule('/build/**', Access.WRITE, allow=True),
    ]
)
fs = PolicyFileSystem(MemoryFileSystem(), policy)
```

规则按顺序匹配，首条命中生效，无命中默认拒绝；`*` 不跨路径段，`**` 匹配零个或多个路径段。

两层叠加：

```python
from infinity_filesystem import MemoryFileSystem, OverlayFileSystem, StandardPath, read_bytes, write_bytes

overlay = OverlayFileSystem(
    MemoryFileSystem(),
    MemoryFileSystem({StandardPath('/app.infd'): b'base'}),
)
write_bytes(overlay, StandardPath('/app.infd'), b'generated')
assert read_bytes(overlay, StandardPath('/app.infd')) == b'generated'
```

写入只落到上层；删除下层条目会写入 whiteout，默认存储在上层的保留目录 `/.whiteouts/`，重建实例后仍然生效。该目录在合并视图中不可见，也不可读写。

whiteout 标记以目标路径的 SHA-256 命名，文件内容为原始语言内路径。可通过 `whiteout_dir` 改为 upper 根下的其它单段目录名（也接受等价的绝对语言路径，如 `/.state`）；多段路径、宿主语义路径与不可移植名称会被拒绝。同一 upper 不应被多个 Overlay 实例并发写入，标记写入不保证崩溃一致性。

SQLite 数据库只读视图：

```python
from infinity_filesystem import SqliteFileSystem, StandardPath, read_bytes

fs = SqliteFileSystem(StandardPath.from_native('/path/to/app.db'))
print(read_bytes(fs, StandardPath('/users/1.json')))
```

表映射为目录，行映射为 `<row-key>.json`；有主键用主键，没有主键用 rowid。`/_meta/schema.sql` 与 `/_meta/tables.json` 提供元信息。第一版只读，BLOB 以 `{"$blob": "..."}` 形式出现。

能力探测：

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
assert probe_capability(vfs, root, CaseSensitivityCapability).value in {
    CaseSensitivity.SENSITIVE,
    CaseSensitivity.INSENSITIVE,
    CaseSensitivity.UNKNOWN,
}
atomicity = probe_capability(vfs, root, AtomicityCapability)
assert atomicity.rename is Support.NO
mtime = probe_capability(vfs, StandardPath('/src/app.infd'), MtimeCapability)
assert mtime.clock in {ClockKind.WALL, ClockKind.LOGICAL, ClockKind.UNKNOWN}
```

能力探测是三态的：`UNKNOWN` 不等于不支持。`MemoryFileSystem` 的 mtime 是逻辑时钟，`HostDirectory` 是墙上时间；不要混用。挂载表/策略/Overlay 会按路径路由并组合能力，策略拒绝不改变后端能力本身。自定义后端可以继承 `CapabilityAwareMixin`，用 `@capability` 标注 handler 的返回类型；不需要默认实现的类直接实现 `probe`。

路径值：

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

编程入口会阻塞到卸载为止；挂载视图只读，写入、创建、删除一律返回 `EROFS`：

```python
from infinity_filesystem import MemoryFileSystem, MountTable, StandardPath
from infinity_filesystem.fuse import mount_readonly

vfs = MountTable()
vfs.mount(StandardPath('/docs'), MemoryFileSystem({StandardPath('/hello.txt'): b'hi\n'}), readonly=True)
mount_readonly(vfs, StandardPath.from_native('/tmp/infinity-mnt'))  # 先 mkdir；Ctrl+C 或 fusermount -u 卸载
```

手工验证可以用示例清单：

```bash
uv run --extra fuse python examples/fuse_mount_json.py examples/fuse_namespace.example.json /tmp/infinity-mnt
```

示例会把 JSON 中的 `host` / `memory` 挂载项临时组装成命名空间；`host.root` 为相对路径时相对清单文件所在目录解析。FUSE 适配目前只覆盖 Linux/macOS 等 POSIX 平台，不包含 Windows。

> NixOS：`fuse3` 的库不在默认动态加载路径，且默认 output 是 `-bin`。仓库提供 `flake.nix`，其 devShell 用 `pkgs.lib.makeLibraryPath [ pkgs.fuse3 ]` 构造 `LD_LIBRARY_PATH`；先进入 `nix develop` 再启动 Python。`nixenv.toml` 已配置为自动进入该 devShell。只把 `fuse3` 加进 `home.packages` 或 `programs.nix-ld.libraries` 不会让 ctypes 找到它。

## 代码布局

```text
src/infinity_filesystem/filesystem/
├── protocol.py          # 后端 IO 协议、句柄、打开模式
├── capabilities.py      # 能力探测协议与 @capability 注册
├── helpers.py           # read_bytes / write_bytes
└── backend/             # 具体实现与组合层
    ├── memory.py
    ├── host.py
    ├── sqlite.py
    ├── mount.py
    ├── overlay.py
    └── policy.py
```

## 开发

```bash
uv sync
uv run pytest -q
uv run ruff check .
uv run pyright
uv run --extra fuse pytest tests/fuse -q   # 本机无 libfuse 时 FUSE 用例自动跳过
```
