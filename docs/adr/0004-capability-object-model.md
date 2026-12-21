# ADR-0004：能力对象模型与命名空间布局

- 状态：已采纳（0.3.0）
- 日期：2026-12-08
- 决策者：项目维护者
- 影响版本：0.3.0（破坏性）

## 背景

ADR-0001 确立了"路径与 IO 分离、挂载表路由、后端自包含"的基线；ADR-0002 用
`struct file` 式句柄承载读写位置；ADR-0003 将 FUSE 作为可选适配器。随着实现推进，
旧的能力表达方式暴露出结构性问题：

1. 能力通过类型技巧（`acquire[*Meta]` 配合元信息类型）表达，运行时与类型层两套语义
   容易漂移，贡献者难以判断"能力到底是什么"；
2. 单一能力聚合了过多操作（如目录能力同时承担读枚举与写变更），无法按最小权限拆分；
3. 能力的资源生命周期没有契约：句柄打开后只能等 GC，无法显式释放；
4. 持久化语义缺席：写入只到进程/内核缓冲，没有 `fsync` 归属；
5. FUSE、SQLite、Overlay 三套实验实现把库拖向"全家桶"，与"嵌入式 VFS 原语库"
   的定位冲突；
6. 包的导出面在"根扁平"与"全空间化"之间反复摇摆，缺少稳定规则。

本 ADR 记录 v0.3 的架构决定：**能力是绑定路径的不可变对象，包就是命名空间**。

## 决策摘要

| # | 决策 | 理由 |
| --- | --- | --- |
| 1 | 能力 = 绑定路径的不透明句柄，`kind: str` 为分类标识；`with` 进入取得处理器，处理器方法即 API | 资源生命周期显式；类型与运行时一致 |
| 2 | 能力按操作正交拆分：读 / 写 / 截断 / 定位 / 同步 / 权限各自独立，互不继承 | 最小权限可授予；后端可只实现子集 |
| 3 | `@capability` 从返回注解推断目标类型，`FileSystemMixin` 按子类收集 `_handlers` | 注册无需集中清单；新增能力只改一个文件 |
| 4 | 探测结果为四态 `Known` / `Unknown` / `Unsupported` / `Absent`；“未注册 handler” = `Unknown`，handler 明确拒绝 = `Unsupported`，获取时分别抛 `InfFsUnknownCapabilityError` / `InfFsUnsupportedCapabilityError` | 区分“没实现”与“刻意不支持”；探测不抛路径异常 |
| 5 | `acquire` DSL 由 `GenericFunctional` 承载“调用后返回能力元组”的类型外形；运行期 `__class_getitem__` 构造获取函数，类型层的 `__class_getitem__` 仅存在于 `TYPE_CHECKING` | 保持 `acquire[A, B](fs, path)` 的类型推导；获取逻辑只存在一处 |
| 6 | `acquire` 只探测并返回能力元组，不激活资源；生命周期由 `with capability as handler` 管理 | 获取与激活分离；失败时无需回滚未激活的能力 |
| 7 | 处理器契约统一为 `open()` / `close()`；能力 `__enter__` 返回处理器，`__exit__` 关闭处理器（幂等） | 句柄不再依赖 GC；无资源能力为 no-op |
| 8 | 宿主文件能力持有 fd（fd→inode 语义）；目录能力按路径操作 | rename/unlink 后旧句柄仍可读写；目录删除自然得到 `Absent`/`NotFound` |
| 9 | 持久化契约显式化：写入 flush 到内核；`SyncCapability` 获取时绑定 fd | 文件 `fsync` 数据+元数据，目录 `fsync` 目录项；改名不影响 sync 目标 |
| 10 | `replace` = 临时文件 `fsync` → `rename` → 父目录 `fsync` | 原子且持久，崩溃后不丢条目 |
| 11 | POSIX 权限拆成 `PosixModeReadCapability` / `PosixModeWriteCapability`；ACL 读写另成一对面 | 权限描述符异构（`int mode` 与 DACL/SDDL），不可硬统一 |
| 12 | 宿主在能力获取点按真实权限校验（`os.access`、`open` 失败映射） | 对齐 `open(2)` 的 `EACCES` 语义；Windows 明确返回 `Unsupported` |
| 13 | 名称语义集中为 `NameSemantics` 预设，宿主用临时探针实测大小写敏感 | Windows/macOS 语义显式化，路径校验与后端行为一致 |
| 14 | 挂载即能力：`MountTable` 不提供公开 `mount()`，只通过 `WritableMountCapability` 变更；挂载时用 visited 集合拒绝直接/间接挂载环 | 持有能力才持有权限；只读挂载在获取写类能力时拒绝 |
| 15 | 策略层（`PolicyFileSystem`）在获取点做衰减，不是安全沙盒；拒绝在 `probe` 中以 `Unsupported` 表达 | 防误用与最小权限；不泄露“路径不存在”与“策略拒绝”的区别；持有被包装后端引用即可绕过，同 ADR-0001 |
| 16 | 包布局：一个文件夹就是一个命名空间，包内直接模块的名字扁平导出；子包只作为命名空间暴露 | 导出规则唯一；`__all__` 维护量最小 |
| 17 | 删除 `fuse/`、`sqlite.py`、`overlay.py` 及其测试 | FUSE 属外部适配器；SQLite/Overlay 不再作为本库后端承诺 |

## 1. 能力模型

能力是"绑定到某个路径的操作许可"，不是文件系统的成员方法：

```python
class ReadableFileCapability(Capability):
    kind: ClassVar[str] = 'readable-file'
    owner: object  # 节点标识，用于 Cursor 归属校验

    def __enter__(self) -> ReadableFileHandler: ...
    def __exit__(self, *exc: object) -> None: ...


class ReadableFileHandler:
    def open(self) -> None: ...
    def readinto(self, cursor: Cursor, buffer: Buffer) -> int: ...
    def close(self) -> None: ...
```

- 处理器方法即 API：调用方 `with capability as handler` 后直接调 `handler.readinto`，
  没有 `read()` 包装层；
- `kind` 是稳定的分类字符串，策略层与挂载层据此判定读写类别；
- 能力之间不继承：写能力不隐含读能力，截断不隐含写，权限变更与写正交；
- 目录能力同样拆分：`ReadableDirectoryCapability`（枚举）与
  `WritableDirectoryCapability`（创建/替换/删除/改名）。

### 探测状态与异常族

异常树按三条语义轴分组：

```
InfFsError
├── InfFsPathError      # 路径 / 命名空间：InvalidPath / NotFound / NotADirectory /
│                       # IsADirectory / AlreadyExists / DirectoryNotEmpty /
│                       # PathEscape / MountNotFound / MountConflict
├── InfFsAccessError    # 访问控制：Permission / ReadOnly
├── InfFsIOError        # 未归类 I/O
└── InfFsCapabilityError# 能力语义：UnknownCapability / UnsupportedOperation
```

- `Absent` 表示**路径轴否定**，`error` 必填且限定为路径族或访问族异常；
- `Unsupported` 表示**能力轴否定**，可携带 handler 的原始异常（如只读、策略拒绝）；
- `Unknown` 表示**能力轴无信息**（未注册 handler），零字段，不带原因。

## 2. 探测与获取

```python
probe = fs.probe_capability(path, ReadableFileCapability)
match probe:
    case Known(capability):
        ...
    case Unsupported():
        ...  # 后端明确不支持
    case Absent():
        ...  # 路径不存在 / 不是目录 / 非法路径
    case Unknown():
        ...  # 没有信息，不等同于不支持
```

- `probe` 捕获 `InfFsUnsupportedCapabilityError` → `Unsupported`；路径类异常 → `Absent`；
- `acquire` 失败直接抛异常，不做四态封装；返回 `tuple[*Capabilities]`，不进入能力；
  `with capability as handler` 才激活资源；
- handler 由 `@capability` 标注返回类型后自动注册，子类继承父类 handler。

## 3. 生命周期与持久化

- 处理器在 `open()` 中激活资源，`close()` 释放且幂等；`with capability as handler`
  退出时关闭；
- `acquire` 只返回能力元组；激活发生在 `with` 进入时。跨作用域持有时用标准库
  `ExitStack.enter_context(capability)`；`acquire_at` 返回单个能力；
- 打开文件的位置统一由显式 `Cursor(owner, position)` 承载，处理器只维护位置；
- 写入路径在每次调用后把 Python 缓冲 flush 到内核；
- `SyncCapability` 的处理器在进入时打开并持有 fd：文件 `fsync`（数据+元数据），
  目录 `fsync`（目录项变更）；`os.access` 只读不成立时回退 `O_WRONLY`，只写文件也可同步；
- Windows 不支持目录 `fsync`，对应获取返回 `Unsupported`；
- 内存后端没有持久层，`sync()` 为 no-op（写入即时一致）。

## 4. 权限

- 读：进入 `PosixModeReadCapability` 得到的处理器 `read_mode() -> int`（`0o7777` 范围）；
- 写：`PosixModeWriteCapability` 的处理器 `chmod(mode)`；
- Windows：`AclReadCapability.read_sddl()` / `AclWriteCapability.write_sddl(sddl)`，
  能力面已定义，实现待 `pywin32` 依赖决策；当前显式 `Unsupported`；
- 权限位不属于 `stat` 数据（`FileInfo` 不再携带 `mode`）；
- 写类集合 `WRITE_CAPABILITIES` 包含两个平台写侧能力，只读策略一视同仁拒绝。

## 5. 组合层

- `openfs`：`io.RawIOBase` 适配器，`OpenMode` 覆盖读/写/创建/截断/追加/排他；
  `flush()`/`close()` 会调用 `sync()` 并关闭全部能力；
- `walk` / `acquire_at`：基于能力探测的递归遍历，跳过不可读目录并可回调；
- `chunks`：`read_chunks` / `read_all` / `write_all`，流式原语之上提供"读到底"；
- `MountTable`：最长前缀路由、合成虚拟目录、只读挂载拦截；
- `PolicyFileSystem`：按顺序匹配 glob 规则，默认拒绝。

## 6. 包布局

```
infinity_filesystem                     扁平导出 environment/errors/path + filesystem 命名空间
infinity_filesystem.filesystem          扁平导出 protocol/openfs/walk/chunks + backend/capabilities
infinity_filesystem.filesystem.backend  全平：HostDirectory/MemoryFileSystem/MountTable/PolicyFileSystem…
infinity_filesystem.filesystem.capabilities 全平：Cursor/FileInfo/各能力 dataclass/名称语义
```

规则：**包内直接模块的名字扁平导出；子包只作为命名空间暴露，不向父层递归展开**。
每个名字只在它所属的命名空间出现一次。

## 7. 移除项与迁移

| 移除 | 替代 |
| --- | --- |
| `fuse/` 与示例 | 移出本库；需要时以独立适配器项目消费能力协议 |
| `backend/sqlite.py` | 不再提供；如需持久化后端按能力协议自行实现 |
| `backend/overlay.py` | 不再提供；可用挂载表 + 只读策略组合模拟 |
| 旧 `capabilities.py` / `helpers.py` | `capabilities/` 包与 `openfs`/`walk`/`chunks` |
| 根包扁平导出 | 命名空间导入（见第 6 节） |
| `FileInfo.mode` | `PosixModeReadCapability` / `AclReadCapability` |

## 8. 边界（不做）

- 不是安全沙盒：策略层与挂载只防误用，不阻止直接调用宿主 API；
- 不做 POSIX 完整模拟：无硬链接、xattr、mmap、文件锁、umask；
- 不承诺跨平台统一的权限语义：POSIX 与 ACL 是两套能力；
- 不做全局 `open`/`os` 替换，不做隐式宿主回落；
- 不内建事务、快照、事件监听与并发控制（当前定位单线程工具/测试替身）。

## 9. 后果

**正面**

- 能力对象让"能做什么"成为可传递、可组合、可关闭的值；
- 正交拆分 + 四态探测让后端可只实现子集，调用方可精确判断；
- fd 语义与显式持久化契约让宿主后端的行为可预测；
- 命名空间规则消除了导出面反复摇摆，`__all__` 与文档一致；
- 包边界收敛到 VFS 原语，库的定位重新清晰。

**负面**

- 破坏性变更：导入路径、探测返回、权限读取方式全部改变；
- 每个能力一个 dataclass + handler，样板代码增多；
- `acquire` 返回 `tuple[*Capabilities]` 依赖 `functional` 类型外形与少量 `cast`；
- 目录 `fsync` 与权限测试依赖 POSIX，需要在 Windows/root 下跳过；
- 删除 SQLite/Overlay/FUSE 会丢失既有实验能力，需外部项目承接。

## 10. 与既有 ADR 的关系

- ADR-0001：定位与边界继续有效；本 ADR 细化"能力"的表达方式；
- ADR-0002：句柄协议的职责被能力对象与 `Cursor` 吸收，文件句柄仍对齐 `f_pos`；
- ADR-0003：FUSE 适配器移出本库，该 ADR 转为历史记录。
