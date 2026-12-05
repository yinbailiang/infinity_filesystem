# infinity_filesystem

InfinitySystem 的路径与虚拟文件系统原语库（Python 3.12+，零依赖）。

- `StandardPath`：语言内 POSIX 路径（Windows 盘符写作 `/c/...`）。
  值语义（`str` / `==` / `hash` / `parts` …）永远是语言内形式，跨平台稳定；
  只描述路径，不访问文件系统；IO 通过 `MountTable` / 后端完成。
- `AnyPath`：`StandardPath` 构造入口的入参类型别名（`str` / `os.PathLike[str]` / `StandardPath`）。
  VFS 层（协议、挂载表、后端）只接受 `StandardPath`。
- `MemoryFileSystem` + `MountTable`：纯内存后端与虚拟挂载命名空间；v1 只提供 bytes 级读写。
- `HostDirectory`：真实宿主目录读写后端，所有操作收容在根内；链接由后端内部解析，对外为纯树；**不是安全边界**，只防误操作与路径逃逸。
- `GlobPolicy` + `PolicyFileSystem`：按 glob 规则控制读/写访问的包装层，默认拒绝。
- `OverlayFileSystem`：上层可写、下层只读的两层合并视图，删除用 whiteout，支持 upper/lower 优先策略；whiteout 默认持久化在上层的保留目录 `/.whiteouts/`。

## 安装

需要 Python 3.12+，无运行时依赖。

```bash
uv add infinity-filesystem
# 或
pip install infinity-filesystem
```

## 用法

```python
from infinity_filesystem import HostDirectory, MemoryFileSystem, MountTable, StandardPath

vfs = MountTable()
vfs.mount(StandardPath('/build'), MemoryFileSystem())
vfs.mount(StandardPath('/src'), HostDirectory('/path/to/project'))

vfs.write_bytes(StandardPath('/build/out.bin'), b'...')
assert vfs.read_bytes(StandardPath('/build/out.bin')) == b'...'
```

> `HostDirectory` 会真实读写宿主文件；进程内 Python 无法构成安全沙箱。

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
from infinity_filesystem import MemoryFileSystem, OverlayFileSystem, StandardPath

overlay = OverlayFileSystem(
    MemoryFileSystem(),
    MemoryFileSystem({StandardPath('/app.infd'): b'base'}),
)
overlay.write_bytes(StandardPath('/app.infd'), b'generated')
assert overlay.read_bytes(StandardPath('/app.infd')) == b'generated'
```

写入只落到上层；删除下层条目会写入 whiteout，默认存储在上层的保留目录 `/.whiteouts/`，重建实例后仍然生效。该目录在合并视图中不可见，也不可读写。

whiteout 标记以目标路径的 SHA-256 命名，文件内容为原始语言内路径。可通过 `whiteout_dir` 改为 upper 根下的其它单段目录名（也接受等价的绝对语言路径，如 `/.state`）；多段路径、宿主语义路径与不可移植名称会被拒绝。同一 upper 不应被多个 Overlay 实例并发写入，标记写入不保证崩溃一致性。

路径值：

```python
from infinity_filesystem import StandardPath

p = StandardPath('/c/project') / 'models' / 'user.infd'
p.suffix  # '.infd'
p.parent  # StandardPath('/c/project/models')
```

## 开发

```bash
uv sync
uv run pytest -q
uv run ruff check .
uv run pyright
```
