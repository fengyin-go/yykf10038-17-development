"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import cross, joint_review, resource

# 固定前缀路由必须在 resource 之前注册，否则 /api/cross/*、/api/joint-review/*
# 会被 resource 的动态路由 /{module} 抢先匹配
ROUTERS = [cross, joint_review, resource]
