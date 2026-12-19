# -*- coding: utf-8 -*-
"""男女声互转 · 网页版（FastAPI 后端 + 原生前端）。

导入本包时把项目自带的 ``pylibs`` 和算法目录 ``src`` 放进 ``sys.path``，
因此既可以用 ``python web.py`` 启动，也可以用
``uvicorn webapp.app:app`` 启动。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

for _p in (os.path.join(ROOT, "pylibs"), os.path.join(ROOT, "src"), ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

__version__ = "1.1.0-web"
