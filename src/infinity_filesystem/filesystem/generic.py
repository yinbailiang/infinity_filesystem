import inspect
from collections.abc import Callable
from typing import (
    TYPE_CHECKING,
    Any,
    TypeForm,
    cast,
    get_origin,
    get_type_hints,
)


class GenericFunctional[**ArgsType, ReturnType]:
    """类型层面的“函数外形”：``C[...](...)`` 返回 ``ReturnType``。

    子类必须定义运行期 ``__class_getitem__``（订阅返回实际获取函数），且不得
    覆写 ``__new__``——返回值语义统一由本基类承载。``__init_subclass__`` 会在
    类创建时校验这些结构契约；泛型实参的具体类型仍由类型检查器保证。
    """

    __slots__ = ()

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        subscribe = cast(object, cls.__dict__.get('__class_getitem__'))
        if subscribe is None:
            raise TypeError(f'{cls.__qualname__} 必须定义 __class_getitem__')
        function = cast(Callable[..., object], getattr(subscribe, '__func__', subscribe))
        if not callable(function):
            raise TypeError(f'{cls.__qualname__}.__class_getitem__ 必须是可调用对象')
        try:
            parameters = inspect.signature(function).parameters.values()
        except (TypeError, ValueError) as exc:
            raise TypeError(f'{cls.__qualname__}.__class_getitem__ 签名无法解析') from exc
        positional = [
            parameter
            for parameter in parameters
            if parameter.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        if len(positional) != 2:
            raise TypeError(f'{cls.__qualname__}.__class_getitem__ 必须接收 (cls, item)')
        try:
            annotation = get_type_hints(function).get('return')
        except NameError as exc:
            raise TypeError(f'{cls.__qualname__}.__class_getitem__ 返回类型无法解析') from exc
        if get_origin(annotation) is not Callable:
            raise TypeError(f'{cls.__qualname__}.__class_getitem__ 必须标注返回 Callable')
        if '__new__' in cls.__dict__:
            raise TypeError(f'{cls.__qualname__} 不得覆写 __new__（返回类型由 GenericFunctional 承载）')

    def __new__(cls, *args: ArgsType.args, **kwargs: ArgsType.kwargs) -> ReturnType:
        raise NotImplementedError(f'{cls.__qualname__}(...) 只能在类型上下文中使用')

    if TYPE_CHECKING:

        def __class_getitem__(cls, item: Any) -> Callable[ArgsType, ReturnType]:
            raise NotImplementedError(f'{cls.__qualname__}[...] 只能在类型上下文中使用')


def declval[T](type: TypeForm[T]) -> T:
    raise NotImplementedError(f'declval({T.__repr__()}) 只能在TypeChecking上下文中使用')
