"""宿主目录后端：公共入口为 ``HostDirectory``，平台组件拆分为私有模块。"""

from __future__ import annotations

from ._filesystem import HostDirectory

__all__ = ['HostDirectory']
