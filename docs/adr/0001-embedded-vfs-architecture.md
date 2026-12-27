# ADR-0001：嵌入式通用 VFS 的架构基线

- 状态：已弃用（被 ADR-0005 取代，原文保留作历史）
- 日期：2026-12-05
- 决策者：项目维护者
- 影响版本：0.2.0（破坏性）

## 背景

`infinity_filesystem` 当前只提供两样东西：

1. `StandardPath`：语言内 POSIX 路径值（Windows 盘符写作 `/c/...`），跨平台稳定；
2. 挂在 `StandardPath` 上的文件系统方法（`read_text` / `exists` / `iterdir` …），直接转发宿主 `pathlib`。

目标是把本库定位为**可嵌入其他库的通用 VFS 基础库**：

- 用挂载表把多个后端拼进同一个虚拟命名空间；
- 提供纯内存后端，使下游无需真实文件系统权限；
- 支持只读/读写宿主目录挂载；
- 不做全局 patch、不做隐式宿主回落、不做单例，保证可注入、可测试。

当前设计的根本问题是：路径值不知道自己的文件系统，`p.read_text()` 只能落到宿主，这在沙盒语义下既是歧义也是逃逸通道。

## 决策摘要

| # | 决策 | 理由 |
| --- | --- | --- |
| 1 | 路径与 IO 分离：`StandardPath` 只做值，IO 走 `FileSystem` 对象 | 消除歧义；能力显式；适合依赖注入 |
| 2 | 使用挂载表路由，最长前缀匹配，未挂载即报错 | 默认拒绝，无宿主回落 |
| 3 | 后端只接收挂载点内的相对路径 | 后端自包含，可组合、可嵌套 |
| 4 | v1 只提供整段 `bytes` 读写，暂不提供文本 API | 接口最小；文本编解码留到需求明确后再引入 |
| 5 | 异常使用完全自定义层次，统一 `InfFs` 前缀 | 隔离宿主异常语义，避免与内建同名 |
| 6 | 挂载级 `readonly` 能力，由挂载表统一拦截 | 只读与后端实现解耦 |
| 7 | 实现两层 Overlay：上层可写、下层只读，目录合并，删除用 whiteout | 支持生成文件影子覆盖源码；联合挂载仍不做 |
| 8 | `File` 源码单元移出本库 | 属于编译流水线，不属于通用 VFS 基础库 |
| 9 | v1 宿主后端支持读写，但必须做根内收容 | 满足真实落盘需求，同时防误操作逃逸 |
| 10 | 挂载点与祖先目录由挂载表合成虚拟目录 | 未挂载区域的父子关系与 `iterdir` 必须成立 |
| 11 | 链接是宿主后端内部实现，对外纯树；解析结果必须仍在 root 内 | 避免跨层解析器；悬空/越界链接不进入视图 |
| 12 | `MountTable` 自身实现文件系统协议 | 挂载表可被再次挂载，组合性完整 |
| 13 | VFS 公共 API 只接受 `StandardPath`；`StandardPath` 入口接受 `AnyPath` | 边界明确：入口可宽松，VFS 层类型唯一 |
| 14 | 引入可组合的访问策略包装；`GlobPolicy` 按 glob 规则控制 read/write | 不修改后端即可授予最小权限；默认拒绝 |

## 1. 定位与边界

**是**：嵌入式 VFS 原语库；路径值语义；后端协议；挂载路由；内存与宿主后端。

**不是**：

- 不是操作系统级安全沙盒。`StandardPath` 无法阻止第三方代码直接调用 `builtins.open()`；
- 不是 POSIX 完整模拟（v1 无硬链接、权限位、xattr、mmap、文件锁）；
- 不是 `os` / `open` 的全局替换层（明确拒绝 monkey-patch 方案）；
- 不负责编译单元抽象（`File` 已移出）；
- 不暴露符号链接；需要链接语义的调用方自行追踪或通过挂载模拟。

## 2. 路径与 IO 分离

`StandardPath` 保留纯路径操作：

```python
p = StandardPath('/c/project') / 'models' / 'user.infd'
p.parent
p.relative_to('/c/project')
p.with_suffix('.infd')
```

`StandardPath` 移除以下成员（全部迁移到 `FileSystem` 或 `host` 模块）：

```text
open, read_text, write_text, read_bytes, write_bytes,
stat, lstat, exists, is_file, is_dir, is_symlink, is_socket, is_fifo,
is_block_device, is_char_device, is_mount, samefile,
iterdir, glob, rglob, resolve, absolute, expanduser, readlink,
owner, group, mkdir, rmdir, unlink, rename, replace,
symlink_to, hardlink_to, touch, chmod, lchmod,
cwd, home
```

保留纯转换：`from_native` / `to_native`（仅做路径形式映射，不访问文件系统）。

`AnyPath` 保留为路径入口类型：

- `StandardPath` 的构造与拼接接受 `AnyPath`（`str` / `os.PathLike` / `StandardPath`）；原生 `PathLike` 按原生路径解释并转换为语言形式；
- `FileSystem` 协议、`MountTable`、后端方法一律只接收 `StandardPath`，不提供 `AnyPath` 重载；
- 因此边界清晰：入口（构造/拼接）宽松，VFS 层严格；
- `from_native` / `to_native` 是显式的原生路径转换边界。

IO 一律显式：

```python
data = vfs.read_bytes(StandardPath('/src/app.infd'))
vfs.write_bytes(StandardPath('/build/out.infd'), b'...')
```

v1 只提供 bytes 接口，文本编解码留给调用方（见决策 4）。

## 3. 协议

```python
class FileKind(StrEnum):
    FILE = 'file'
    DIRECTORY = 'directory'
    OTHER = 'other'


@dataclass(frozen=True, slots=True)
class FileInfo:
    name: str
    kind: FileKind
    size: int | None
    mtime_ns: int | None = None


class ReadableFileSystem(Protocol):
    def stat(self, path: StandardPath) -> FileInfo: ...
    def iterdir(self, path: StandardPath) -> Iterator[FileInfo]: ...
    def read_bytes(self, path: StandardPath) -> bytes: ...


class WritableFileSystem(ReadableFileSystem, Protocol):
    def write_bytes(self, path: StandardPath, data: bytes) -> None: ...
    def mkdir(self, path: StandardPath, *, parents: bool = False, exist_ok: bool = False) -> None: ...
    def unlink(self, path: StandardPath, *, missing_ok: bool = False) -> None: ...
    def rmdir(self, path: StandardPath) -> None: ...
```

约定：

- 协议中的 `path` 永远是**该后端根内的绝对语言路径**；
- `path` 的类型固定为 `StandardPath`，不接受 `str` / `os.PathLike`；
- `FileInfo.name` 是条目名，不含路径；需要子路径时用 `parent / info.name` 组合；
- `FileInfo.mtime_ns` 用于缓存失效与变更检测；不支持的后端可留空（`None`）；
- 后端可声明 `case_sensitive`（默认 `True`）；`GlobPolicy` 包装不区分大小写的后端时自动切换为折叠匹配；
- v1 不包含 `rename` / `replace` / `touch` / symlink 操作，按需在后续版本扩展；
- v1 不提供 `read_text` / `write_text`；文本编解码留给调用方，待需求明确后再引入；
- `MountTable` 同样只暴露 bytes 级接口。

### 访问策略包装

`GlobPolicy` 可包装任意 `ReadableFileSystem` / `WritableFileSystem`，按后端本地路径匹配规则：

- `Access.READ` 覆盖 `stat` / `iterdir` / `read_bytes`；`Access.WRITE` 覆盖写操作；
- 规则按顺序匹配，**首条命中生效**，无命中取 `default`（默认拒绝）；
- `*` 不跨路径段，`?` 匹配单字符，`**` 匹配零个或多个路径段；
- `iterdir` 先检查目录的 READ 权限，再过滤掉子条目中无 READ 权限的项；
- 拒绝时抛 `InfFsPermissionError`；
- `ReadOnlyPolicyFileSystem` 只暴露读协议；`PolicyFileSystem` 要求可写后端。

### Overlay 文件系统

`OverlayFileSystem(upper, lower, strategy=...)` 合并两层视图：

- `upper` 必须可写，`lower` 只需可读；读取按策略选择 `UPPER_WINS` / `LOWER_WINS`；
- 目录始终合并；文件与目录类型冲突时由策略决定可见层；
- 写入只落到上层，必要时把下层父目录 copy-up 到上层；
- 删除下层条目时记录 whiteout，标记持久化在上层的保留目录（默认 `/.whiteouts/`），重建实例后仍生效；
- whiteout 标记以目标路径 SHA-256 命名、内容为原路径，加载时校验；保留目录在合并视图中隐藏且不可访问；
- whiteout 键按 `lower` 的大小写语义归一化（下层不区分大小写时折叠）；
- 重复写入/重建上层条目后，whiteout 不会遮挡上层内容。

## 4. 挂载表

```python
class MountTable:
    def mount(self, point: StandardPath, fs: ReadableFileSystem, *, readonly: bool = False) -> None: ...
    def unmount(self, point: StandardPath) -> None: ...
    def mounts(self) -> tuple[Mount, ...]: ...

    def stat(self, path: StandardPath) -> FileInfo: ...
    def iterdir(self, path: StandardPath) -> Iterator[FileInfo]: ...
    def read_bytes(self, path: StandardPath) -> bytes: ...
    def write_bytes(self, path: StandardPath, data: bytes) -> None: ...
    def mkdir(self, path: StandardPath, *, parents: bool = False, exist_ok: bool = False) -> None: ...
    def unlink(self, path: StandardPath, *, missing_ok: bool = False) -> None: ...
    def rmdir(self, path: StandardPath) -> None: ...
```

### 路径规范化

- 公开方法只接受 `StandardPath` 且必须是绝对路径；不提供字符串重载，相对路径抛 `InfFsInvalidPathError`；
- 路由前按词法折叠 `.` 与 `..`，并在根处截断（`/../x` → `/x`），与 POSIX 一致；
- 后端协议只接收**已折叠**的路径：不得包含 `..`（`split_backend_path` 会拒绝），保证后端自包含；
- 因此虚拟层不存在 `..` 穿出挂载点的问题；`InfFsPathEscapeError` 只用于宿主路径解析越界。

### 路由规则

1. 按**路径分量**做最长前缀匹配（`/src` 匹配 `/src/x`，不匹配 `/srcx`）；
2. 命中后剥离挂载点，后端收到 `/x` 形式的后端本地路径；
3. 没有挂载覆盖 → `InfFsMountNotFoundError`，**绝不回落宿主**；
4. 允许嵌套挂载（`/src` 与 `/src/vendor` 并存），路由按最长前缀；
5. 同一挂载点重复挂载 → `InfFsMountConflictError`，需先 `unmount`；
6. `MountTable` 实现 `ReadableFileSystem` / `WritableFileSystem`，可被再次挂载；挂载自身或间接成环 → `InfFsMountConflictError`。

### 命名空间骨架

根 `/`、所有挂载点及其祖先目录由挂载表合成，即使没有任何后端覆盖：

```python
vfs.mount(StandardPath('/build'), MemoryFileSystem())
vfs.mount(StandardPath('/src/vendor'), HostDirectory('/repo/vendor'))

# 骨架目录：/、/src、/src/vendor、/build
vfs.stat(StandardPath('/src'))  # FileInfo(name='src', kind=DIRECTORY, size=None)
vfs.iterdir(StandardPath('/'))  # build, src
vfs.iterdir(StandardPath('/src'))  # vendor
```

规则：

- `stat` / `iterdir` 读骨架；`iterdir` 把覆盖该目录的后端条目与直接子目录（挂载点及其祖先）合并，按名称排序去重，**子目录优先于后端同名条目**；
- 骨架是元数据目录：未挂载区域上的 `read_bytes` / `write_*` / `mkdir` / `unlink` 抛 `InfFsMountNotFoundError`；
- 挂载点只能通过 `unmount` 移除；对挂载点执行 `rmdir` / `unlink` 抛 `InfFsMountConflictError`；
- 父路径本身未挂载但存在子挂载点时，仅骨架目录可见，不隐含可写目录。

### 只读语义

- `mount(..., readonly=True)` 在挂载表层拦截全部写方法，抛 `InfFsReadOnlyError`；
- 后端本身只实现 `ReadableFileSystem` 时，写操作抛 `InfFsUnsupportedCapabilityError`；
- 两者优先级：先判定挂载只读，再判定后端能力。

## 5. 异常模型

```python
class InfFsError(Exception): ...


class InfFsInvalidPathError(InfFsError): ...  # 非绝对路径、NUL、非法形式


class InfFsMountNotFoundError(InfFsError): ...  # 无挂载覆盖


class InfFsMountConflictError(InfFsError): ...  # 挂载点冲突 / 成环


class InfFsPathEscapeError(InfFsError): ...  # symlink 或宿主路径解析越界


class InfFsReadOnlyError(InfFsError): ...  # 只读挂载拒绝写


class InfFsPermissionError(InfFsError): ...  # 宿主/后端权限拒绝


class InfFsIOError(InfFsError): ...  # 未归类的后端 I/O 失败


class InfFsNotFoundError(InfFsError): ...  # 目标不存在


class InfFsAlreadyExistsError(InfFsError): ...  # 目标已存在


class InfFsDirectoryNotEmptyError(InfFsError): ...  # 目录非空


class InfFsNotADirectoryError(InfFsError): ...  # 路径分量不是目录


class InfFsIsADirectoryError(InfFsError): ...  # 目标是目录


class InfFsUnsupportedCapabilityError(InfFsError): ...  # 后端不支持
```

约定：

- 全部以 `InfFs` 前缀命名，避免与内建异常（`NotADirectoryError` 等）以及宿主库异常混淆；
- 不继承内建 `OSError` 系，完全由本库定义；
- 异常携带 `path` 属性，由挂载表报告**全局命名空间路径**；后端内部异常可携带后端本地路径，挂载表负责重写并保留原因链；
- 后端不得泄漏宿主 `OSError`，按语义映射：
  - `FileNotFoundError` → `InfFsNotFoundError`
  - `FileExistsError` → `InfFsAlreadyExistsError`
  - `NotADirectoryError` → `InfFsNotADirectoryError`
  - `IsADirectoryError` → `InfFsIsADirectoryError`
  - `PermissionError` → `InfFsPermissionError`
  - 其它 `OSError` → `InfFsIOError`

## 6. 内存后端

`MemoryFileSystem`：

- 纯内存树，零宿主依赖，适合无权限环境与测试替身；
- 支持可选的初始文件映射，便于预置虚拟项目；
- `iterdir` 按名称码点排序，保证确定性；
- v1 不做修改时间、权限位、符号链接；
- v1 不保证线程安全。

```python
fs = MemoryFileSystem(files={StandardPath('/app.infd'): b'main = 1\n'})
vfs = MountTable()
vfs.mount(StandardPath('/build'), fs)
```

## 7. 宿主后端

`HostDirectory(root: StrPath)`：

- `root` 是宿主边界参数，接受原生 `str` / `os.PathLike`；后端内部一律使用 `StandardPath`；
- 构造时校验 `root` 存在且为目录，否则抛 `InfFsNotFoundError` / `InfFsNotADirectoryError`；
- 读写宿主目录，所有操作必须收容在 `root` 内；
- 链接由宿主内部解析，对外表现为普通文件/目录；`resolve()` 后必须仍在 root 内，越界抛 `InfFsPathEscapeError`；
- `iterdir` 报告解析后的类型与大小；悬空或越界的链接从视图中省略；
- `unlink` 删除链接条目本身；`rmdir` 对目录链接仍按非目录处理（链接不是目录）；
- 只暴露 `native_path()` 作为显式宿主出口，其余 API 不返回宿主路径；
- 宿主 `OSError` 按上一节映射为 `InfFs*` 异常；
- README 与文档必须声明：进程内 Python 不是安全边界，本后端只防误操作与路径逃逸；symlink 校验不承诺抵御 TOCTOU。

## 8. 确定性约定

- `iterdir` 一律按名称排序（Unicode 码点）；骨架与后端条目合并后先去重再排序；
- v1 不做文本编解码，避免编码默认值成为隐藏契约；
- `MemoryFileSystem` 不暴露时间戳，避免非确定性元数据；
- `FileInfo.size`：文件为字节数；目录为 `None`；其它类型由后端决定。

## 9. 对现有代码的影响

| 区域 | 变更 |
| --- | --- |
| `src/infinity_filesystem/path.py` | 删除全部 IO 方法；保留 `AnyPath` 作为构造/拼接入口类型 |
| `src/infinity_filesystem/__init__.py` | 增加协议、后端、挂载表、异常导出；保留 `AnyPath` 导出 |
| `tests/test_path.py` | 重写为纯值测试 |
| `tests/test_init.py` | 同步新的 `__all__` |
| 新增 `tests/filesystem/test_protocol.py`、`test_memory.py`、`test_host.py`、`test_mount.py`、`test_policy.py`、`test_overlay.py`、`tests/test_errors.py` | 镜像模块结构；`test_protocol.py` 对后端做一致性契约测试 |
| `README.md` | 重写为 VFS 用法与安全声明 |
| `pyproject.toml` | 版本升至 0.2.0 |

## 10. 里程碑

| 里程碑 | 内容 |
| --- | --- |
| M1 | `errors` + `protocol` + `memory` + 骨架挂载表；`StandardPath` 去 IO；契约测试与 README |
| M2 | `host` 读写后端、symlink 根内收容；`tmp_path` 集成测试 |
| M3 | 文本 helper、泛型 `glob`、流式 `open()`、线程安全评估 |

## 11. 未决问题

1. **`FileInfo` 元数据**：是否需要 `mtime`（会引入非确定性）？
2. **重复挂载**：是报错（当前草案），还是提供 `replace=True`？
3. **线程安全**：`MemoryFileSystem` 是否需要内部锁，还是明确标注非线程安全？
4. **骨架目录的写操作**：统一抛 `InfFsMountNotFoundError`，还是按 POSIX 抛 `InfFsIsADirectoryError`？
5. **`InfFsIOError`**：是否需要保留底层 `errno` / 原始异常引用？
6. **文本 API**：`read_text` / `write_text` 何时引入，是否需要按后端定制编码？

## 12. 替代方案与否决理由

| 方案 | 否决理由 |
| --- | --- |
| 路径绑定 FS（`fs.path('/x').read_text()`） | 相等/哈希需忽略后端；跨挂载点语义复杂；多一种类型 |
| 双模式（未绑定回落宿主） | 隐式宿主回落是逃逸通道，同一方法两种行为 |
| VFS API 接受 `AnyPath`（`str` / `os.PathLike` / `StandardPath`） | 类型别名会扩散到所有签名，字符串与原生路径混用产生歧义；入口处保留 `AnyPath` 即可 |
| 联合/搜索路径（多层同路径优先级可配） | 当前只做两层 Overlay；多层合并与优先级策略留待需求明确 |
| 将 symlink 提升为协议一等公民 | 需要跨挂载逐段解析、策略感知与循环检测；当前选择宿主内部解析、对外纯树 |
| 要求后端物理存在挂载点目录（不做骨架） | 未挂载区域的 `iterdir` 无法列出挂载点，虚拟命名空间不成立 |
| Monkey-patch `open` / `os` | 不可嵌入、不可控、与「显式能力」定位冲突 |
| 复用内建异常 | 已决策使用自定义层次，避免宿主语义泄漏 |
