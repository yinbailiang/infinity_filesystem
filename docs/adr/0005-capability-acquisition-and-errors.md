# ADR-0005：能力获取、句柄生命周期与异常模型

- 状态：草案（待评审）
- 日期：2026-12-07
- 决策者：项目维护者
- 影响版本：0.2.0（模型级调整，分阶段迁移）

## 背景

当前 `CapabilityAware` 只提供 `probe(path, type[T]) -> T`，返回能力报告；操作仍走 `FileSystem` 的 `open` / `mkdir` / `unlink` 等接口。

能力化模型希望支持：

```python
with fs.acquire(path, WritableFile) as file:
    file.write_bytes(b'...')
```

即：探测与使用合并为一次原子获取，失败用异常表达，句柄用 `with` 管理生命周期。

## 决策摘要

| # | 决策 | 理由 |
| --- | --- | --- |
| 1 | `probe` 保持不抛异常，返回 typed 报告 | 预期内的能力分支不应该用异常做控制流 |
| 2 | 新增 `acquire(path, type[T]) -> T` | 获取失败是异常；成功返回绑定 path 的能力句柄 |
| 3 | 操作能力与报告能力分离 | `WritableFile`/`Directory` 是句柄；`MtimeCapability` 是数据 |
| 4 | 能力句柄实现 `ContextManager`，`close()` 幂等 | 统一生命周期；`with` 退出必定释放 |
| 5 | 获取失败抛 `InfFsCapabilityError` | 携带 `path`、`capability`、`support`、`reason`，可机器判断 |
| 6 | 只读/权限/路径/状态/IO 不被泛化为能力异常 | 保留精确错误语义，避免调用方解析字符串 |
| 7 | 现有 `ReadableFileSystem`/`WritableFileSystem` 暂保留 | 它们描述方法存在性；能力句柄描述运行时语义 |
| 8 | 分阶段迁移：acquire 先作为增量接口 | 不一次性推翻所有调用点与组合层 |

## 能力分层

### 报告能力（probe）

```python
mtime = fs.probe(path, MtimeCapability)
atomicity = fs.probe(path, AtomicityCapability)
```

- 永远返回对象；
- 不支持/未知由 `support` / `value` 表达；
- 用于“先看一眼”的预期分支。

### 操作能力（acquire）

```python
with fs.acquire(path, WritableFile) as file:
    file.write_bytes(data)

with fs.acquire(path, Directory) as directory:
    directory.iterdir()
```

- 返回绑定 `(backend, path)` 的句柄；
- 获取时完成路由、能力判断、权限检查；
- 不支持/未知/只读时抛异常；
- 句柄操作不再重复解析路径（除非能力本身是目录相对操作）。

## 异常分类

### 获取阶段的异常

| 场景 | 异常 | 说明 |
| --- | --- | --- |
| 能力不支持 | `InfFsCapabilityError`, `support=NO` | 后端明确没有该能力 |
| 能力未知 | `InfFsCapabilityError`, `support=UNKNOWN` | 无法确定，不能假装支持 |
| 只读视图获取写能力 | `InfFsCapabilityError`, `reason=READ_ONLY` | 句柄不可获取 |
| 策略拒绝 | `InfFsPermissionError` | 能力存在，但当前访问者无权 |
| 路径不存在 | `InfFsNotFoundError` | 获取需要存在的路径时 |

```python
class CapabilityFailureReason(StrEnum):
    UNSUPPORTED = 'unsupported'
    UNKNOWN = 'unknown'
    READ_ONLY = 'read_only'


class InfFsCapabilityError(InfFsError):
    path: StandardPath
    capability: type[Capability]
    support: Support
    reason: CapabilityFailureReason
```

### 使用阶段的异常

句柄获取成功后，操作失败仍然是原有异常：

- `InfFsNotFoundError`
- `InfFsAlreadyExistsError`
- `InfFsNotADirectoryError`
- `InfFsIsADirectoryError`
- `InfFsDirectoryNotEmptyError`
- `InfFsIOError`
- `InfFsPathEscapeError`
- `InfFsPermissionError`
- `InfFsMountNotFoundError`

`InfFsUnsupportedOperationError` 继续用于“不是能力模型覆盖的操作”，例如根目录删除、未知节点类型；不再作为 acquire 失败的唯一出口。

## 句柄语义

- `acquire` 成功返回对象必须实现 `contextlib.AbstractContextManager`；
- `__enter__` 返回自身；
- `__exit__` 调用 `close()`；
- `close()` 幂等；关闭后继续调用抛 `ValueError`（与 `FileHandle` 一致）；
- 句柄持有已解析的 backend/path；卸载、覆盖、删除路径不改变已获取句柄；
- 新的 acquire 使用最新命名空间状态；
- 目录能力与文件能力分开，避免一个句柄同时承担文件写入和目录变更。

## 迁移计划

1. 增加 `acquire` 与 `InfFsCapabilityError`，不改现有方法；
2. 叶子后端实现 `WritableFile`、`Directory` 能力获取；
3. 组合层（MountTable/Policy/Overlay）在 acquire 时完成路由、只读拒绝、权限检查；
4. 现有 `open` / `write_bytes` / `mkdir` 保留，作为便捷接口；
5. 根据使用情况决定是否把 `FileSystem` 主接口收敛为 `probe + acquire`。

## 非目标

- 不把路径错误、目录状态错误、I/O 错误改写成能力错误；
- 不把权限检查与能力判断合并；
- 不承诺能力句柄在卸载后仍然可写；
- 不在本次改动中移除 `ReadableFileSystem` / `WritableFileSystem` 静态协议。
