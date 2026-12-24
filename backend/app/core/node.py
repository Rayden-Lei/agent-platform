"""本进程的标识：共享库上可能同时有几台机器、几个进程在跑，"谁在执行"要能认出来（docs/15 OP-10）。

标识是"主机名/进程号"。只记主机名不够：同一台机器上测试进程与后端可能同时连一个库，
后端启动时会把测试正在跑的运行当成自己上次的残留收掉。
"""
import os
import socket
from datetime import datetime, timezone

HOST_NAME = socket.gethostname()[:100]
PROCESS_STARTED_AT = datetime.now(timezone.utc)


def process_tag() -> str:
    """当前进程的标识。每次现取进程号：uvicorn 用 fork 起 worker 时，导入期算好的值会是父进程的。"""
    return f"{HOST_NAME}/{os.getpid()}"


def left_behind(tag: str | None, started_at: datetime | None) -> bool:
    """这个标识对应的进程是不是**本机上已经不在了的**。别的机器、认不出的标识一律 False（不猜）。

    进程号被系统分给了别的程序时会当成"还活着"，那条留给人工处置，不会误收。
    容器重启后主机名与进程号常常都不变：标识与自己相同、但开始得比本进程启动还早，同样是上一个进程留下的。
    """
    host, _, pid_text = (tag or "").rpartition("/")
    if host != HOST_NAME or not pid_text.isdigit():
        return False
    pid = int(pid_text)
    if pid == os.getpid():
        return started_at is not None and started_at < PROCESS_STARTED_AT
    try:
        os.kill(pid, 0)  # 信号 0 只探测进程在不在，不发送任何信号
    except ProcessLookupError:
        return True
    except PermissionError:
        return False  # 进程在，只是属于别的用户
    return False
