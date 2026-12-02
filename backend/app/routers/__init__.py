"""业务路由汇总：撤场交接专用路由先于通用资源路由注册，避免多段路径被动态模块路由截获。"""
from __future__ import annotations

from app.routers import resource, withdrawal

ROUTERS = [withdrawal, resource]
