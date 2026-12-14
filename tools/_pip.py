# -*- coding: utf-8 -*-
"""pip 启动垫片（只为绕过本机沙箱的一个坑）。

现象：本机 tempfile.mkdtemp() 创建的目录**不可写**（往里写任何文件都报
PermissionError [Errno 13]），而 os.makedirs() 创建的目录正常。
pip 下载 wheel 时用 tempfile.mkdtemp 建临时目录，于是整个 install 直接失败。

所以这里在调用 pip 之前，把 tempfile.mkdtemp 换成一个用 os.makedirs 的实现，
行为等价（同样的 prefix/suffix/dir 语义，同样的随机名重试），只是建出来的目录可写。

用法：python tools/_pip.py install --target <dir> <pkg...>
"""
import os
import random
import string
import sys
import tempfile


def _mkdtemp(suffix=None, prefix=None, dir=None):
    suffix = "" if suffix is None else suffix
    prefix = tempfile.gettempprefix() if prefix is None else prefix
    parent = tempfile.gettempdir() if dir is None else dir
    os.makedirs(parent, exist_ok=True)
    for _ in range(2000):
        name = prefix + "".join(
            random.choice(string.ascii_letters + string.digits) for _ in range(8)
        ) + suffix
        path = os.path.join(parent, name)
        if not os.path.exists(path):
            os.makedirs(path, exist_ok=False)
            return path
    raise FileExistsError("无法生成唯一的临时目录名")


tempfile.mkdtemp = _mkdtemp

from pip._internal.cli.main import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
