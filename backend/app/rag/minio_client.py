"""MinIO 对象存储客户端：文档文件的上传/下载。

懒加载单例；首次访问自动确保桶存在。secure=False 表示走 HTTP（内网部署场景），
若 MinIO 暴露在公网应改为 HTTPS。
"""
import io

import urllib3
from minio import Minio

from app.config import settings

_client = None


def get_minio() -> Minio:
    """获取全局 MinIO 客户端（懒加载单例）；桶不存在时自动创建。"""
    global _client
    if _client is None:
        # 显式超时与有限重试：默认的 urllib3 重试次数多、退避长，公网链路一抖就会卡住调用方几分钟
        # （2026-09-06 一次上传重试到 436 秒才失败）。连接超时短、读写超时按大文件留足，重试 2 次即放弃。
        http_client = urllib3.PoolManager(
            timeout=urllib3.Timeout(connect=5.0, read=settings.MINIO_TIMEOUT),
            retries=urllib3.Retry(total=2, backoff_factor=0.5, status_forcelist=[500, 502, 503, 504]),
            maxsize=10,
        )
        _client = Minio(
            settings.MINIO_ENDPOINT,
            access_key=settings.MINIO_ACCESS_KEY,
            secret_key=settings.MINIO_SECRET_KEY,
            secure=False,
            http_client=http_client,
        )
        if not _client.bucket_exists(settings.MINIO_BUCKET):
            _client.make_bucket(settings.MINIO_BUCKET)
    return _client


def upload_file(object_name: str, data: bytes, content_type: str) -> None:
    """把内存字节流上传为对象。length 必须与 data 实际长度一致（此处直接用 len(data)）。

    大文件请用 `upload_path`：把整个文件读进内存后，同一次上传里会同时存在
    "请求体 + bytearray + bytes 拷贝 + put_object 的流"这几份副本，
    KB_UPLOAD_MAX_MB 是 200MB 时几个并发上传就能把进程撑爆。
    """
    client = get_minio()
    client.put_object(
        settings.MINIO_BUCKET,
        object_name,
        io.BytesIO(data),
        length=len(data),
        content_type=content_type,
    )


def upload_path(object_name: str, path: str, size: int, content_type: str) -> None:
    """从本地文件流式上传：内存占用与文件大小无关（minio 按块读）。

    调用方负责把上传流落到这个临时文件并删掉它。
    """
    client = get_minio()
    client.fput_object(settings.MINIO_BUCKET, object_name, path, content_type=content_type)


def download_file(object_name: str, local_path: str) -> None:
    """下载对象到本地文件（文档处理流水线先下载到临时目录再解析）。"""
    client = get_minio()
    client.fget_object(settings.MINIO_BUCKET, object_name, local_path)


def read_bytes(object_name: str, limit: int | None = None) -> bytes:
    """把对象整个读进内存。limit 给了就在超过时抛 ValueError —— 技能脚本与资源要按大小上限取用，
    调用方不能先整块读进内存再判断（一个 200MB 的对象足以把后端拖死）。"""
    client = get_minio()
    response = None
    try:
        response = client.get_object(settings.MINIO_BUCKET, object_name)
        buf = bytearray()
        for chunk in response.stream(64 * 1024):
            buf.extend(chunk)
            if limit is not None and len(buf) > limit:
                raise ValueError(f"对象 {object_name} 超过上限 {limit} 字节")
        return bytes(buf)
    finally:
        if response is not None:
            response.close()
            response.release_conn()


def iter_object(object_name: str, chunk_size: int = 64 * 1024):
    """流式读取对象：逐块产出 bytes，读完（或调用方提前关闭生成器）时关闭并归还连接。

    文档原文件下载用：上限 200MB，整块读进内存会随并发数把进程撑爆（与 read_bytes 的取舍相反）。
    调用方应先用 stat_object 判存在，再把本生成器交给 StreamingResponse —— 生成器开始产出时
    响应头已经发出，此时抛"对象不存在"只会表现为断流。
    """
    client = get_minio()
    response = client.get_object(settings.MINIO_BUCKET, object_name)
    try:
        yield from response.stream(chunk_size)
    finally:
        response.close()
        response.release_conn()


def remove_object(object_name: str) -> None:
    """删对象。对象不存在时 MinIO 不报错（幂等），删技能时不必先查存在性。"""
    get_minio().remove_object(settings.MINIO_BUCKET, object_name)


def list_objects(prefix: str) -> dict[str, int]:
    """按前缀列对象，返回 {对象名: 字节数}。

    技能资源清单用它一次取全：逐个 stat_object 在循环里发 IO，20 个资源就是 20 次往返（docs/09 禁 N+1）。
    """
    client = get_minio()
    # Object.object_name / size 在 SDK 里是 Optional（目录条目、没带 Size 的响应会是 None）。
    # 返回类型承诺 {对象名: 字节数}，就不把 None 塞进去：这类条目对调用方没有意义
    # （清单里按对象名查大小，None 键查不到、None 值又会和"对象不存在"的 None 混在一起）。
    objects: dict[str, int] = {}
    for obj in client.list_objects(settings.MINIO_BUCKET, prefix=prefix, recursive=True):
        name, size = obj.object_name, obj.size
        if name is None or size is None:
            continue
        objects[name] = size
    return objects


def stat_object(object_name: str) -> dict | None:
    """对象元信息；不存在返回 None。列表页显示资源大小用，不必把内容读出来。"""
    from minio.error import S3Error

    try:
        st = get_minio().stat_object(settings.MINIO_BUCKET, object_name)
    except S3Error as e:
        if e.code in ("NoSuchKey", "NoSuchObject"):
            return None
        raise
    return {"size": st.size, "content_type": st.content_type}
