# infinity_filesystem

嵌入式虚拟文件系统原语库（Python 3.15+，零运行时依赖）。

- `StandardPath`：语言内 POSIX 路径值（Windows 盘符写作 `/c/...`）。只描述路径，
  不访问文件系统；`str` / `==` / `hash` / `parts` / `parent` 等语义跨平台稳定。
- **能力对象**：能力是绑定路径的不透明句柄；`with capability as handler` 进入时
  取得处理器，处理器方法即 API。读、写、截断、定位、同步、权限各自独立，后端只
  实现自己支持的子集。
- **解析与探测分离**：`FileSystem.resolve` 返回 `File`（携带本次 `f_pos`）或
  `Absent`；`File.probe` 返回能力对象 / `Unsupported` / `Unknown`；`acquire[...]`
  基于同一次解析获取能力元组。
- 后端：`MemoryFileSystem`（逻辑时钟）、`HostDirectory`（fd 语义、真实权限、fsync）。
- 组合：`MountTable`（挂载即能力、只读挂载）、`PolicyFileSystem`（按路径衰减）。
- 适配：`openfs` 返回 `io.RawIOBase`；`walk` / `read_chunks` / `write_all` 提供遍历与流式。
- 不提供：FUSE、SQLite、Overlay、安全沙盒、并发控制（见 `docs/adr/0004`）。

## 安装

```bash
uv add infinity-filesystem
# 或
pip install infinity-filesystem
```

## 快速开始

```python
from infinity_filesystem import StandardPath
from infinity_filesystem.filesystem import OpenMode, openfs
from infinity_filesystem.filesystem.backend import MemoryFileSystem

fs = MemoryFileSystem()
with openfs(fs, StandardPath('/a.bin'), OpenMode.WRITE_TRUNCATE) as handle:
    handle.write(b'hello')
with openfs(fs, StandardPath('/a.bin')) as handle:
    assert handle.read() == b'hello'
```

`FileHandle` 是 `io.RawIOBase`，可直接交给 `io.BufferedReader` / `io.TextIOWrapper`：

```python
import io

with openfs(fs, StandardPath('/a.bin')) as handle:
    text = io.TextIOWrapper(io.BufferedReader(handle), encoding='utf-8').read()
```

`OpenMode` 是位标志：`READ`、`WRITE`、`CREATE`、`TRUNCATE`、`APPEND`、`EXCLUSIVE`，
以及 `READ_WRITE`、`WRITE_TRUNCATE`、`APPEND_CREATE`。

## 能力模型

```python
from infinity_filesystem import StandardPath
from infinity_filesystem.filesystem import Absent, Unknown, Unsupported, acquire
from infinity_filesystem.filesystem.backend import MemoryFileSystem
from infinity_filesystem.filesystem.capabilities import (
    ReadableFileCapability,
    WritableDirectoryCapability,
    WritableFileCapability,
)

fs = MemoryFileSystem()
(root_capability,) = acquire[WritableDirectoryCapability](fs, StandardPath('/'))
with root_capability as root:
    root.create('notes.txt', b'hello')

resolved = fs.resolve(StandardPath('/notes.txt'))
if isinstance(resolved, Absent):
    ...  # 路径不存在 / 非法 / 越界 / 无权限（error 携带原因）
else:
    probe = resolved.probe(ReadableFileCapability)
    if probe is Unsupported:
        ...  # 后端明确不支持
    elif probe is Unknown:
        ...  # 没有信息，不等同于不支持
    else:
        ...  # probe 是能力对象（自身只报告元数据）

readable_capability, writable_capability = acquire[ReadableFileCapability, WritableFileCapability](
    fs, StandardPath('/notes.txt')
)
with readable_capability as readable, writable_capability as writable:
    ...
# acquire 返回能力元组，不激活资源；能力自身只是报告，
# 操作需通过 with capability as handler 取得处理器；
# 生命周期由 with 进入/退出管理（处理器 close 幂等）；
# 跨作用域持有用 contextlib.ExitStack.enter_context(capability)
```

处理器方法即操作：`readinto(buffer)` / `write(data)` / `append(data)` /
`seek(offset, whence)` / `entries()` / `stat()` / `create(name, data)` 等；位置由
root file 的 `f_pos` 承载（能力 `pos` 只读转发，能力 `root` 指向本次解析的 file）。
能力元数据（`root`、`pos`、`names`、`mtime`、`create_exclusive`）留在能力对象上。

## 后端与组合

```python
from infinity_filesystem import StandardPath
from infinity_filesystem.filesystem import acquire
from infinity_filesystem.filesystem.backend import HostDirectory, MemoryFileSystem, MountTable
from infinity_filesystem.filesystem.capabilities import WritableMountCapability

root = StandardPath('/')
table = MountTable()
(mounter_capability,) = acquire[WritableMountCapability](table, root)
with mounter_capability as mounter:
    mounter.mount('data', HostDirectory('/tmp/data'), False)
    mounter.mount('cache', MemoryFileSystem(), False)
```

- 挂载/卸载只能通过 `WritableMountCapability`；`mount()` 会拒绝直接与间接的挂载环。
- 只读挂载（`readonly=True`）在获取写类能力时抛 `InfFsReadOnlyError`。
- `PolicyFileSystem(backend, rules, default=...)` 在解析与获取点按顺序匹配 glob，默认拒绝；
  路径整体无权时 `resolve` 返回 `Absent(InfFsPermissionError)`；单侧能力拒绝在 `probe`
  抛 `InfFsPermissionError`。

## 遍历与流式

```python
from infinity_filesystem import StandardPath
from infinity_filesystem.filesystem import read_all, walk
from infinity_filesystem.filesystem.backend import MemoryFileSystem

fs = MemoryFileSystem()
for parent, entry in walk(fs, StandardPath('/')):
    print(parent, entry.name, entry.kind)
```

`read_chunks` / `read_all` / `write_all` 基于 buffer 原语，适合跨后端拷贝。

## 权限与持久化

- POSIX：进入 `PosixModeReadCapability` 得到的处理器 `read_mode()` 读取 `0o7777`
  内 mode；`PosixModeWriteCapability` 的处理器 `chmod(mode)` 修改；Windows 上这两者
  probe 为 `Unsupported`。
- Windows ACL：`AclReadCapability` / `AclWriteCapability` 能力面已定义，实现待
  `pywin32` 依赖决策，当前显式 `Unsupported`。
- 权限位不在 `stat` 数据里（`FileInfo` 无 `mode`）。
- 写入每次调用后 flush 到内核；`SyncCapability` 的处理器在进入时绑定 fd：文件
  `fsync` 数据与元数据，目录 `fsync` 目录项；`replace` 为“临时文件 fsync → rename
  → 目录 fsync”。

## 代码布局

```text
src/infinity_filesystem/
├── environment.py            # 平台与名称语义探测
├── errors.py                 # InfFs* 异常层次
├── path.py                   # StandardPath 与原生路径转换
└── filesystem/
    ├── protocol.py           # FileSystem/File 协议、Capability、resolve/acquire
    ├── openfs.py             # io.RawIOBase 适配
    ├── walk.py / chunks.py   # 遍历与流式助手
    ├── capabilities/         # 能力 dataclass（每个语义一个模块）
    └── backend/              # memory / host / mount / policy
```

命名空间约定：一个文件夹就是一个命名空间，包内直接模块的名字扁平导出；子包只作为
命名空间暴露（`from infinity_filesystem.filesystem.backend import HostDirectory`）。

## 开发

```bash
uv sync
uv run ruff format src tests
uv run ruff check .
uv run pyright
uv run pytest -q
```

