"""业务路由汇总：业务引擎先于资源路由注册，避免动态路径冲突。"""
from __future__ import annotations

from app.routers import business, resource, retest

ROUTERS = [business, retest, resource]
