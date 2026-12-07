# ADR-0004：类型化能力探测

- 状态：草案（待评审）
- 日期：2026-12-07
- 决策者：项目维护者
- 影响版本：0.2.0（新增可选协议，不破坏现有后端 IO 协议）

## 背景

`case_sensitive` 曾是类属性，mtime 也曾需要单独的 `mtime_capability()` 协议；能力越多，越容易出现“每种能力一个洞”的旁路。能力探测需要统一入口，并允许富结果。

## 决策摘要

| # | 决策 | 理由 |
| --- | --- | --- |
| 1 | 能力是**结果类**，不是枚举 key | `probe(path, type[T]) -> T` 可以返回富结果并保持类型推断 |
| 2 | `Capability` 是 ABC，要求 `unknown()` / `unsupported()` | 未实现与不支持都能返回 typed fallback |
| 3 | `CapabilityAware` 保持 runtime-checkable Protocol | 契约与实现分离，第三方后端可自己实现 `probe` |
| 4 | `CapabilityAwareMixin` 提供可选 IoC 实现 | 叶子后端通过 `@capability` 注册 handler，不写分发 |
| 5 | `@capability` 从返回注解推断能力类型 | 类型只写一次；注册错误在 import 时暴露 |
| 6 | 组合层（MountTable/Policy/Overlay）自行实现 `probe` | 路径路由、只读拒绝、上下层合并属于组合逻辑 |
| 7 | `Support` 三态：`YES` / `NO` / `UNKNOWN` | `UNKNOWN` 不等于不支持 |
| 8 | mtime 使用 `MtimeCapability` 富结果 | 区分 `support`、`clock`、`resolution_ns`、`settable` |
| 9 | `ClockKind` 区分 `WALL` / `LOGICAL` / `UNKNOWN` | MemoryFileSystem 的 mtime 是逻辑计数器 |
| 10 | 原子性按操作拆分（replace/rename/create_exclusive） | 单个布尔值无法表达真实语义 |

## handler 注册

```python
class MemoryFileSystem(CapabilityAwareMixin):
    @capability
    def _mtime(self, path: StandardPath) -> MtimeCapability:
        return MtimeCapability(Support.YES, ClockKind.LOGICAL, settable=Support.NO)
```

- `@capability` 执行时用 `get_type_hints` 从返回注解推断能力类；
- `CapabilityAwareMixin.__init_subclass__` 收集带标记的方法到 `_handlers`；
- `probe(path, capability)` 查表；未注册时返回 `capability.unknown()`；
- 需要自定义分发的类可以不继承 Mixin，直接实现 `probe`。

## 组合语义

- `MountTable`：按路径路由；只读挂载对写能力返回 `unsupported()`；合成目录 mtime `NO`；
- `PolicyFileSystem`：委托内层；
- `ReadOnlyPolicyFileSystem`：所有写能力 `unsupported()`；
- `Overlay`：写能力看 upper，读能力看可见层，大小写两层合并；
- `probe_capability(fs, ...)` 对未实现 `CapabilityAware` 的后端调用 `capability.unknown()`。

## 已知限制

- `case_sensitive` 旧属性仍保留给内部/兼容调用，后续迁移到 `probe(..., CaseSensitivityCapability)`；
- `@capability` 只支持实例方法，不支持 `staticmethod` / `classmethod`；
- 未知的第三方能力类若后端不处理，会得到 `unknown()`，不会抛异常；
- MIME 不在核心能力集内，remote_fs 需要时单独定义。
