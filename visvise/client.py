"""
VISVISE Weaver SDK - 主客户端

提供：
- 原子 API 方法（通过 .api 属性）
- 各节点类型的高阶 gen_xxx() 方法（封装上传 + 创建任务）
- wait_model() 轮询方法
"""

from __future__ import annotations


import io
import logging
import os
import time
import uuid
import zipfile
from typing import Callable, Optional

from .api import VisviseAPI
from .exceptions import ModelGenerationError, PollingTimeoutError, WeaverError
from .http import Environment, WeaverHTTPClient
from .models import (
    FileInput,
    CondPartAutofitResult,
    GetCosCredResult,
    ImageCutoutBoxGroup,
    ImageCutoutMode,
    ImageCutoutPolygonGroup,
    ImageCutoutResult,
    ImageGen360ExtraReference,
    ImageGen360Revision,
    ImageGen360Style,
    ModelAutoMergeResult,
    MotionSegment,
    PreprocessType,
    RemovePatternParam,
    StyleParam,
    StyleType,
    ModelInfo,
    ModelStatus,
    NodeType,
    ReduceFace,
    SegmentViewType,
    UserQuota,
    View,
)

logger = logging.getLogger("visvise.client")

# 直接支持的模型格式（非 zip，需要自动打包）
_MODEL_EXTENSIONS = {".fbx", ".obj", ".glb", ".gltf"}


def _is_zip_bytes(data: bytes) -> bool:
    """通过 magic bytes 判断内容是否为 zip 格式。"""
    return data[:4] == b"PK\x03\x04"


def _sniff_extension(data: bytes, default: str = ".bin") -> str:
    """通过文件头 magic bytes 嗅探常见格式，返回带点号的扩展名。

    支持识别的格式（覆盖 SDK 三大输入类型：图片 / 3D 模型 / 视频）：

    * **图片**：PNG / JPEG / GIF / BMP / WebP / TIFF
    * **3D 模型**：FBX（二进制 / ASCII）/ GLB / OBJ / GLTF（JSON）
    * **视频**：MP4 / MOV（``ftyp`` box）/ WebM / AVI
    * **压缩包**：ZIP

    无法识别时返回 ``default`` 后缀。

    Args:
        data: 二进制内容，至少 12 字节才能稳定识别。
        default: 无法识别时的回退后缀，调用方按业务语义提供
                 （如模型类输入回退 ``.fbx``，视图类输入回退 ``.bin``）。

    Returns:
        ``"."`` 开头的扩展名字符串，如 ``.png`` / ``.fbx`` / ``.mp4``。
    """
    if not data:
        return default if default.startswith(".") else "." + default

    # ── 图片 ──
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return ".gif"
    if data.startswith(b"BM"):
        return ".bmp"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return ".tiff"

    # ── 3D 模型 ──
    if data.startswith(b"Kaydara FBX Binary"):
        return ".fbx"
    if data.startswith(b"glTF"):
        return ".glb"
    # ASCII FBX：以 ";" 注释或 "FBXHeaderExtension" 起首
    if data[:1] == b";" and b"FBX" in data[:200]:
        return ".fbx"
    if data.startswith(b"FBXHeaderExtension"):
        return ".fbx"
    # OBJ：文本格式，以 "v "、"vn "、"vt "、"f "、"# " 之一开头
    head = data[:64].lstrip()
    if (
        head.startswith(b"v ")
        or head.startswith(b"vn ")
        or head.startswith(b"vt ")
        or head.startswith(b"f ")
        or head.startswith(b"o ")
        or head.startswith(b"g ")
        or head.startswith(b"mtllib ")
    ):
        return ".obj"

    # ── 视频 ──
    # MP4 / MOV：偏移 4 字节为 "ftyp"
    if data[4:8] == b"ftyp":
        brand = data[8:12]
        if brand in (b"qt  ", b"moov"):
            return ".mov"
        return ".mp4"
    # WebM / Matroska：EBML magic
    if data.startswith(b"\x1a\x45\xdf\xa3"):
        return ".webm"
    # AVI：RIFF....AVI_
    if data[:4] == b"RIFF" and data[8:12] == b"AVI ":
        return ".avi"

    # ── 压缩包 ──
    if _is_zip_bytes(data):
        return ".zip"

    # ── glTF（JSON 文本）/ OBJ（注释行）兜底 ──
    stripped = data[:128].lstrip()
    if stripped.startswith(b"{") and b'"asset"' in data[:256] and b'"version"' in data[:512]:
        return ".gltf"
    if stripped.startswith(b"#") and (b"\nv " in data[:512] or b"\no " in data[:512]):
        return ".obj"

    # 无法识别 → 回退
    return default if default.startswith(".") else "." + default


def _wrap_in_zip(data: bytes, inner_filename: str) -> bytes:
    """将单个文件打包为内存 zip，返回 zip bytes。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(inner_filename, data)
    return buf.getvalue()


def _gen_random_filename(suffix: str = ".bin") -> str:
    """为 bytes/BinaryIO 输入自动生成唯一文件名。

    Args:
        suffix: 文件扩展名，可带或不带前导点号。
    """
    if not suffix.startswith("."):
        suffix = "." + suffix
    return f"{uuid.uuid4().hex}{suffix}"


def _append_upload_uuid(filename: str) -> str:
    """在上传文件名的扩展名前追加 24 字符 UUID，避免同名对象覆盖。"""
    stem, ext = os.path.splitext(filename)
    return f"{stem}_{uuid.uuid4().hex[:24]}{ext}"


def _gen_random_filename_for(data: bytes, default_ext: str = ".bin") -> str:
    """根据二进制内容自动嗅探扩展名后生成唯一文件名。

    Args:
        data: 待识别的二进制内容。
        default_ext: 无法识别时使用的回退扩展名。
    """
    return _gen_random_filename(_sniff_extension(data, default=default_ext))


class VisviseClient:
    """VISVISE Weaver Python SDK 主入口。

    使用方式::

        from visvise import VisviseClient, Environment

        # 线上生产环境（默认）
        client = VisviseClient(app_id="your_app_id", secret_key="your_key")

        # 测试环境
        client = VisviseClient("app_id", "key", env=Environment.TEST)

        # 开发环境
        client = VisviseClient("app_id", "key", env=Environment.DEV)

        # 自定义域名（如代理）
        client = VisviseClient("app_id", "key", env="https://my-proxy.example.com")

        # 调用任意接口都需要传 rtx（实际使用人的 RTX 公司账号）
        model_id = client.gen_360(
            main_view="/path/to/character.png",
            rtx="caller_rtx",
            algorithm_model="hunyuan3D-MultiView-v3.0",
        )

        # 等待完成
        model = client.wait_model(model_id, rtx="caller_rtx")
        print(model.output_model)

    .. note::

       签名 header 中的 ``rtx`` 表示**实际使用人**的 RTX（公司账号）。
       按公司要求，**内部用户必须传实际使用人的 rtx**，不可用项目账号或共享账号代填；
       外部用户可传业务标识。``rtx`` 为请求级字段，每次方法调用单独传入，**不在
       client 初始化时绑定**。

    Args:
        app_id: 由平台分配的客户端标识。
        secret_key: 由平台分配的签名密钥。
        env: 环境配置，支持 :class:`~visvise.http.Environment` 枚举或自定义 URL 字符串。
             默认 :attr:`~visvise.http.Environment.PROD`（线上生产环境）。
        timeout: 单次 HTTP 请求超时（秒），默认 30。
    """

    def __init__(
        self,
        app_id: str,
        secret_key: str,
        env: str | Environment = Environment.PROD,
        timeout: int = 30,
    ):
        self._http = WeaverHTTPClient(
            app_id=app_id,
            secret_key=secret_key,
            base_url=env,
            timeout=timeout,
        )
        self.api = VisviseAPI(self._http)

    # ══════════════════════════════════════════════════════════════════════
    # COS 文件上传工具（内部使用）
    # ══════════════════════════════════════════════════════════════════════

    def _resolve_file(
        self,
        source: FileInput,
        *,
        rtx: str,
        filename: Optional[str] = None,
        is_temp: bool = False,
        randomize_name: bool = True,
    ) -> str:
        """将文件输入统一解析并上传到 COS，返回 VISVISE 平台 COS URL。

        支持三种输入形式：

        * **本地路径**（``str``）：文件路径，检测到为已有文件则上传；
          若为 ``https://`` 等 URL 字符串，直接原样返回，不上传。
          ⚠️  传入 URL 时，必须是通过本 SDK 或 VISVISE 平台上传所得的 VISVISE 平台 COS URL，
          不能使用其他业务或第三方的 COS 地址，否则服务端无法访问该文件。
        * **bytes**：原始二进制内容，直接上传，文件名自动用 uuid 生成。
        * **文件对象**（``IO[bytes]``，如 ``open(..., "rb")``、``BytesIO``）：
          读取内容后上传，文件名自动用 uuid 生成。

        Args:
            source: 文件输入，支持本地路径 / bytes / BinaryIO。
            rtx: 实际使用人的 RTX，用于调用 get_cos_cred 接口。
            filename: 内部使用的文件名（含扩展名），上传时会在扩展名前追加 uuid。
                bytes/BinaryIO 输入时若不传则嗅探格式后自动用 uuid 生成。
            is_temp: 是否临时文件（7天后自动删除）。
            randomize_name: 为兼容旧调用保留；所有实际上传均使用 UUID 命名，
                传入 False 也不再沿用固定文件名。

        Returns:
            上传后的 VISVISE 平台 COS URL，或原始 URL 字符串（如果 source 本身已是 URL）。

        Raises:
            ImportError: 未安装 cos-python-sdk-v5。
            WeaverError: 获取凭证失败。
        """
        # ── 已是 VISVISE 平台 COS URL，直接返回，不再上传 ──
        if isinstance(source, str) and not os.path.isfile(source):
            if source.startswith("https://") and ".myqcloud.com" in source and ".cos." in source:
                return source
            raise FileNotFoundError(
                f"本地文件不存在: {source!r}。"
                f"如果要传入已上传的 COS URL，请确保是 VISVISE 平台 COS 地址"
                f"（格式：https://{{bucket}}.cos.{{region}}.myqcloud.com/...）。"
            )

        try:
            from qcloud_cos import CosConfig, CosS3Client  # type: ignore
        except ImportError as e:
            raise ImportError(
                "文件上传需要安装 cos-python-sdk-v5：pip install cos-python-sdk-v5"
            ) from e

        cred: GetCosCredResult = self.api.get_cos_cred(rtx=rtx, is_temp=is_temp)
        config = CosConfig(
            Region=cred.region,
            SecretId=cred.cred.tmp_secret_id,
            SecretKey=cred.cred.tmp_secret_key,
            Token=cred.cred.session_token,
        )
        cos_client = CosS3Client(config)

        # ── 确定上传内容和文件名 ──
        path_prefix = cred.path_prefix.rstrip("/") + "/"
        if isinstance(source, str):
            # 本地路径
            _filename = _append_upload_uuid(filename or os.path.basename(source))
            cos_key = f"{path_prefix}{_filename}"
            logger.info("上传文件 %s → cos://%s/%s", source, cred.bucket, cos_key)
            with open(source, "rb") as f:
                cos_client.put_object(Bucket=cred.bucket, Body=f, Key=cos_key)

        elif isinstance(source, (bytes, bytearray)):
            # 二进制内容：未指定 filename 则嗅探格式后用 uuid 生成
            data_bytes = bytes(source)
            _filename = _append_upload_uuid(filename) if filename else f"{uuid.uuid4().hex[:24]}{_sniff_extension(data_bytes)}"
            cos_key = f"{path_prefix}{_filename}"
            logger.info("上传 bytes (%d bytes) → cos://%s/%s", len(data_bytes), cred.bucket, cos_key)
            cos_client.put_object(Bucket=cred.bucket, Body=data_bytes, Key=cos_key)

        else:
            # 文件对象 (BinaryIO / BytesIO)：未指定 filename 则嗅探格式后用 uuid 生成
            data = source.read()
            _filename = _append_upload_uuid(filename) if filename else f"{uuid.uuid4().hex[:24]}{_sniff_extension(data)}"
            cos_key = f"{path_prefix}{_filename}"
            logger.info("上传文件对象 (%d bytes) → cos://%s/%s", len(data), cred.bucket, cos_key)
            cos_client.put_object(Bucket=cred.bucket, Body=data, Key=cos_key)

        cos_url = f"https://{cred.bucket}.cos.{cred.region}.myqcloud.com/{cos_key}"
        logger.info("上传完成：%s", cos_url)
        return cos_url

    # 向后兼容别名
    def _upload_file(self, source: FileInput, *, rtx: str, filename: Optional[str] = None, is_temp: bool = False) -> str:
        return self._resolve_file(source, rtx=rtx, filename=filename, is_temp=is_temp)

    # ══════════════════════════════════════════════════════════════════════
    # 模型 zip 构建工具（骨骼架设 / 蒙皮共用）
    # ══════════════════════════════════════════════════════════════════════

    def _build_model_zip(
        self,
        source: FileInput,
        json_data: dict,
    ) -> tuple[bytes, str]:
        """从模型文件输入构建包含 JSON 参数文件的 zip 包。

        处理逻辑：

        1. 读取 source 的原始字节内容。
        2. **若原始内容本身是 zip**：
           - 解压，找到第一个非 ``.json`` 的文件作为模型文件。
           - 用传入的 ``json_data`` 替换（或新增）同名 ``.json`` 文件。
           - 重新打包成新的 zip。
        3. **若原始内容不是 zip**（裸模型文件，如 .fbx / .obj / .glb）：
           - 本地路径自动取原始文件名；bytes/BinaryIO 自动用 uuid 生成 ``.fbx`` 文件名，
             生成同名 ``.json``，一起打包成 zip。

        Args:
            source: 模型文件输入，支持本地路径（str）、bytes 或 BinaryIO。
                    ⚠️ 不接受 COS URL。
            json_data: 要写入 json 参数文件的 Python dict。

        Returns:
            ``(zip_bytes, zip_filename)``：打包后的 zip 内容和文件名。

        Raises:
            ValueError: source 为 COS URL 字符串时抛出。
        """
        import json as _json

        # ── 读取原始字节 & 确定来源文件名 ──
        if isinstance(source, str):
            if not os.path.isfile(source):
                raise ValueError(
                    f"model_path 只接受本地文件路径或二进制内容，不接受 COS URL：{source!r}"
                )
            src_filename = os.path.basename(source)
            with open(source, "rb") as f:
                raw = f.read()
        elif isinstance(source, (bytes, bytearray)):
            raw = bytes(source)
            # 模型类输入：嗅探 .fbx/.obj/.glb 等扩展名，无法识别时回退 .fbx
            src_filename = _gen_random_filename_for(raw, default_ext=".fbx")
        else:
            raw = source.read()
            src_filename = _gen_random_filename_for(raw, default_ext=".fbx")

        json_bytes = _json.dumps(json_data, ensure_ascii=False, indent=2).encode("utf-8")

        # ── 若原始内容是 zip，解压后重新打包 ──
        if _is_zip_bytes(raw):
            logger.debug("_build_model_zip: 输入已是 zip，解压后重新打包")
            existing: dict[str, bytes] = {}
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                for name in zf.namelist():
                    existing[name] = zf.read(name)

            # 找到模型文件（第一个非 .json 的条目）
            model_entry = next(
                (n for n in existing if not n.lower().endswith(".json")), None
            )
            if model_entry is None:
                raise ValueError("输入的 zip 包中未找到模型文件（非 .json 条目）")

            stem = os.path.splitext(model_entry)[0]
            json_entry = f"{stem}.json"
            zip_filename = f"{stem}.zip"

            # 替换 / 新增 json，保留其他文件
            new_files: dict[str, bytes] = {
                k: v for k, v in existing.items() if k != json_entry
            }
            new_files[json_entry] = json_bytes

            logger.info(
                "_build_model_zip: 重打包 zip，model=%s json=%s → %s",
                model_entry, json_entry, zip_filename,
            )

        else:
            # ── 裸模型文件，直接打包 ──
            stem = os.path.splitext(src_filename)[0]
            json_entry = f"{stem}.json"
            zip_filename = f"{stem}.zip"
            new_files = {
                src_filename: raw,
                json_entry: json_bytes,
            }
            logger.info(
                "_build_model_zip: 打包 %s + %s → %s",
                src_filename, json_entry, zip_filename,
            )

        # ── 组装 zip ──
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for entry_name, entry_data in new_files.items():
                zf.writestr(entry_name, entry_data)

        return buf.getvalue(), zip_filename

    # ══════════════════════════════════════════════════════════════════════
    # 模型文件专用上传（自动 zip 打包）
    # ══════════════════════════════════════════════════════════════════════

    def _resolve_model_file(
        self,
        source: FileInput,
        *,
        rtx: str,
        is_temp: bool = False,
    ) -> str:
        """上传模型文件到 COS，自动处理 zip 打包逻辑。

        规则：
        - 已是 **VISVISE 平台 COS URL**（``https://`` 字符串）：直接返回，不做任何处理。
          ⚠️  必须是通过本 SDK 或 VISVISE 平台上传所得的 VISVISE 平台 COS URL，不能使用其他业务的地址。
        - 已是 **zip 文件**（本地 .zip 路径 / zip 格式的 bytes/BinaryIO）：直接上传。
        - 是 **模型文件**（.fbx / .obj / .glb 等本地路径 / 对应 bytes/BinaryIO）：
          自动打包为 zip 后上传。bytes/BinaryIO 输入的文件名用 uuid 自动生成。

        Args:
            source: 文件输入，支持三种形式：
                - 本地路径（str）
                - VISVISE 平台 COS URL（str，必须是本平台上传所得地址）
                - bytes 或 BinaryIO（二进制内容）
            rtx: 实际使用人的 RTX。
            is_temp: 是否临时文件。

        Returns:
            上传后的 VISVISE 平台 COS URL，或原始 URL 字符串。
        """
        # ── 已是 VISVISE 平台 COS URL，直接返回 ──
        if isinstance(source, str) and not os.path.isfile(source):
            if source.startswith("https://") and ".myqcloud.com" in source and ".cos." in source:
                return source
            raise FileNotFoundError(
                f"本地文件不存在: {source!r}。"
                f"如果要传入已上传的 COS URL，请确保是 VISVISE 平台 COS 地址"
                f"（格式：https://{{bucket}}.cos.{{region}}.myqcloud.com/...）。"
            )

        # ── 本地路径处理 ──
        if isinstance(source, str):
            ext = os.path.splitext(source)[1].lower()
            if ext in _MODEL_EXTENSIONS:
                # 非 zip 模型文件：读取 → 打包 → 上传
                with open(source, "rb") as f:
                    raw = f.read()
                base = os.path.basename(source)
                stem = os.path.splitext(base)[0]
                zip_bytes = _wrap_in_zip(raw, base)
                zip_name = f"{stem}.zip"
                logger.info("自动打包 %s → %s 后上传", base, zip_name)
                return self._resolve_file(zip_bytes, rtx=rtx, filename=zip_name, is_temp=is_temp)
            else:
                # .zip 或其他格式，直接上传
                return self._resolve_file(source, rtx=rtx, is_temp=is_temp)

        # ── bytes / BinaryIO：读取内容 ──
        if isinstance(source, (bytes, bytearray)):
            raw = bytes(source)
        else:
            raw = source.read()

        # 判断是否已经是 zip
        if _is_zip_bytes(raw):
            _fname = _gen_random_filename(".zip")
            logger.debug("内容已是 zip 格式，直接上传：%s", _fname)
            return self._resolve_file(raw, rtx=rtx, filename=_fname, is_temp=is_temp)

        # 非 zip：嗅探扩展名（fbx/obj/glb 等），无法识别时回退 .fbx 后打包
        inner_name = _gen_random_filename_for(raw, default_ext=".fbx")
        stem = os.path.splitext(inner_name)[0]
        zip_name = f"{stem}.zip"

        zip_bytes = _wrap_in_zip(raw, inner_name)
        logger.info("自动打包二进制内容（%d bytes）→ %s 后上传", len(raw), zip_name)
        return self._resolve_file(zip_bytes, rtx=rtx, filename=zip_name, is_temp=is_temp)

    # ══════════════════════════════════════════════════════════════════════
    # wait_model —— 轮询等待模型完成
    # ══════════════════════════════════════════════════════════════════════

    def wait_model(
        self,
        model_id: str,
        *,
        rtx: str,
        interval: float = 2.0,
        timeout: int = 600,
    ) -> ModelInfo:
        """轮询等待模型生成完成。

        Args:
            model_id: 要等待的模型 ID。
            rtx: 实际使用人的 RTX。**必填**。
            interval: 轮询间隔（秒），默认 2s。
            timeout: 超时时长（秒），默认 600s（10分钟）。

        Returns:
            完成后的 :class:`~visvise.models.ModelInfo`。

        Raises:
            PollingTimeoutError: 超过 timeout 仍未完成。
            ModelGenerationError: 模型生成失败（status=4）。
            InvalidParamsError: 轮询接口返回参数错误时立即抛出（不重试）。
            注意：其他业务/网络错误不抛出异常，会打印日志并继续重试。
        """
        from .exceptions import InvalidParamsError  # 避免循环导入
        start = time.time()

        while True:
            elapsed = time.time() - start
            if elapsed >= timeout:
                raise PollingTimeoutError(model_id, timeout)

            try:
                models, _ = self.api.get_model_list(rtx=rtx, model_id_list=[model_id], limit=10)
            except InvalidParamsError:
                # 参数错误无法靠重试恢复，直接抛出
                raise
            except WeaverError as e:
                # 其他接口错误：打印警告，继续等待
                logger.warning("轮询时接口错误（将继续重试）: %s", e)
                time.sleep(interval)
                continue

            if not models:
                logger.warning("未找到模型 %s，继续等待...", model_id)
                time.sleep(interval)
                continue

            model = models[0]

            if model.status == ModelStatus.SUCCESS:
                logger.info(
                    "模型 %s 生成成功（耗时 %ds）output_model=%s",
                    model_id,
                    model.time_cost,
                    model.output_model,
                )
                return model

            if model.status == ModelStatus.FAILED:
                fr = model.failed_reason
                code = fr.code if fr else -1
                reason = fr.reason if fr else "未知原因"
                raise ModelGenerationError(
                    f"模型生成失败: {reason}",
                    code=code,
                    model_id=model_id,
                )

            # PENDING / RUNNING
            remaining = model.remaining_time
            status_name = "等待中" if model.status == ModelStatus.PENDING else "生成中"
            logger.debug(
                "模型 %s %s，预计剩余 %ds（已等待 %.0fs）",
                model_id,
                status_name,
                remaining,
                elapsed,
            )
            time.sleep(interval)

    # ══════════════════════════════════════════════════════════════════════
    # 图生360 辅助解析（参考图 / 续改参数）
    # ══════════════════════════════════════════════════════════════════════

    def _resolve_extra_references(
        self,
        refs: list[ImageGen360ExtraReference],
        *,
        rtx: str,
    ) -> list[dict]:
        """上传图生360的参考图，返回可直接下发给服务端的参数列表。

        Args:
            refs: 参考图列表，参考 :class:`~visvise.models.ImageGen360ExtraReference`。
            rtx: 实际使用人的 RTX。

        Returns:
            ``[{"path": url, "prompt": str}, ...]``，``prompt`` 为空时不下发。

        Raises:
            ValueError: 某个参考图的 ``path`` 为空。
            WeaverError / 子类: 上传失败。
        """
        result: list[dict] = []
        for ref in refs:
            if not ref.path:
                raise ValueError("extra_references 中的 path 不能为空")
            item: dict = {"path": self._resolve_file(ref.path, rtx=rtx)}
            if ref.prompt:
                item["prompt"] = ref.prompt
            result.append(item)
        return result

    def _resolve_revision(
        self,
        revision: ImageGen360Revision,
        *,
        rtx: str,
    ) -> dict:
        """上传图生360续改参数中的视图，返回可直接下发给服务端的参数字典。

        Args:
            revision: 续改参数，参考 :class:`~visvise.models.ImageGen360Revision`。
            rtx: 实际使用人的 RTX。

        Returns:
            ``{"caption": str, "prompt": str, "views": {...}}``，空字段不下发。
        """
        result: dict = {}
        if revision.caption:
            result["caption"] = revision.caption
        if revision.prompt:
            result["prompt"] = revision.prompt

        views = revision.views
        if views is None:
            return result

        fields = (
            ("main_view", views.main_view),
            ("back_view", views.back_view),
            ("left_view", views.left_view),
            ("right_view", views.right_view),
        )
        resolved_views: dict = {}
        for key, value in fields:
            # 同时过滤 None 和空字符串
            if not value:
                continue
            resolved_views[key] = self._resolve_file(value, rtx=rtx)
        if resolved_views:
            result["views"] = resolved_views
        return result

    # ══════════════════════════════════════════════════════════════════════
    # 算法模型自动解析
    # ══════════════════════════════════════════════════════════════════════

    def _resolve_algorithm_model(
        self,
        algorithm_model: Optional[str],
        node_type: int,
        sub_type: Optional[int] = None,
        *,
        rtx: str,
    ) -> str:
        """解析算法模型名称：若已传则直接返回，否则自动获取用户可用的第一个模型。

        Args:
            algorithm_model: 用户指定的算法模型名称，可为 None。
            node_type: 节点类型（用于查询可用模型列表）。
            sub_type: 子类型（仅 node_type=4 时使用）。
            rtx: 实际使用人的 RTX。

        Returns:
            算法模型名称。

        Raises:
            WeaverError: 查询可用模型列表失败。
            ValueError: 当前账号无可用的算法模型。
        """
        if algorithm_model:
            return algorithm_model

        models = self.api.list_algorithm_model(node_type=node_type, sub_type=sub_type, rtx=rtx)
        if not models or len(models) == 0:
            raise ValueError(
                f"当前账号在 node_type={node_type} 下无可用的算法模型，"
                f"请通过平台申请开通或手动指定 algorithm_model 参数"
            )
        selected = models[0]
        logger.info("algorithm_model 未指定，自动选择首个可用模型: %s", selected)
        return selected

    # ══════════════════════════════════════════════════════════════════════
    # 高阶方法：gen_xxx
    # 每个方法对应一种节点类型，封装「上传文件 + 创建任务」，返回 model_id
    # ══════════════════════════════════════════════════════════════════════

    # ── 3.1 2D 预处理 ──────────────────────────────────────────────────

    def gen_style_transfer(
        self,
        input_view: FileInput,
        *,
        style_type: int = StyleType.GRAYSCALE,
        rtx: str,
        algorithm_model: Optional[str] = None,
        name: str = "gen_style_transfer",
    ) -> str:
        """对原画进行风格化处理并同步保存为 2D 预处理资产。

        Args:
            input_view: 本地路径、VISVISE 平台 COS URL、bytes 或 BinaryIO；本地和二进制输入会自动上传。
            style_type: 风格类型，使用 :class:`~visvise.models.StyleType` 常量，默认灰模风。
            rtx: 实际使用人的 RTX。**必填**。
            algorithm_model: 可选算法模型名称；未传时自动选择当前账号可用的首个 2D 预处理模型。
            name: 保存的资产名称。

        Returns:
            同步创建的 2D 预处理资产 ID。

        Raises:
            WeaverError / 子类: 上传、算法调用或保存资产失败。
            ValueError: 风格类型无效。

        ``result_image`` 是风格化处理返回的临时签名 URL，SDK 会原样传入保存接口，不会移除或修改 query 参数。
        同步处理最长可能需要 120 秒，请将客户端 ``timeout`` 设为至少 120 秒。
        """
        input_url = self._resolve_file(input_view, rtx=rtx)
        resolved_model = self._resolve_algorithm_model(
            algorithm_model, NodeType.PREPROCESS_2D, rtx=rtx
        )

        result_image = self.api.style_transfer(input_url, style_type, rtx=rtx)
        if not result_image:
            raise ValueError("style_transfer returned an empty result_image.")
        return self.api.gen_preprocess(
            name,
            input_url,
            PreprocessType.STYLIZED,
            algorithm_model=resolved_model,
            style_param=StyleParam(style_type, result_image),
            rtx=rtx,
        )

    def gen_patter_auto_remove(
        self,
        input_view: FileInput,
        *,
        rtx: str,
        algorithm_model: Optional[str] = None,
        name: str = "gen_patter_auto_remove",
    ) -> str:
        """自动去除原画表面花纹并同步保存为 2D 预处理资产。

        Args:
            input_view: 本地路径、VISVISE 平台 COS URL、bytes 或 BinaryIO；本地和二进制输入会自动上传。
            rtx: 实际使用人的 RTX。**必填**。
            algorithm_model: 可选算法模型名称；未传时自动选择当前账号可用的首个 2D 预处理模型。
            name: 保存的资产名称。

        Returns:
            同步创建的 2D 预处理资产 ID。

        Raises:
            WeaverError / 子类: 上传、算法调用或保存资产失败。

        ``result_image`` 是去花纹处理返回的临时签名 URL，SDK 会原样传入保存接口，不会移除或修改 query 参数。
        同步处理最长可能需要 120 秒，请将客户端 ``timeout`` 设为至少 120 秒。
        """
        input_url = self._resolve_file(input_view, rtx=rtx)
        resolved_model = self._resolve_algorithm_model(
            algorithm_model, NodeType.PREPROCESS_2D, rtx=rtx
        )

        result_image = self.api.patter_auto_remove(input_url, rtx=rtx)
        if not result_image:
            raise ValueError("patter_auto_remove returned an empty result_image.")
        return self.api.gen_preprocess(
            name,
            input_url,
            PreprocessType.PATTERNED,
            algorithm_model=resolved_model,
            remove_pattern_param=RemovePatternParam(result_image),
            rtx=rtx,
        )

    # ── 3.2 图生360 ─────────────────────────────────────────────────────

    def gen_360(
        self,
        main_view: FileInput,
        algorithm_model: Optional[str] = None,
        name: str = "gen_360",
        *,
        rtx: str,
        enable_a_pose: Optional[bool] = None,
        prompt: Optional[str] = None,
        style: Optional[str] = None,
        enable_head_refinement: Optional[bool] = None,
        aspect_ratio: Optional[str] = None,
        enable_background_removal: Optional[bool] = None,
        seed: Optional[int] = None,
        enable_15deg: Optional[bool] = None,
        enable_box_guided_matte: Optional[bool] = None,
        extra_references: Optional[list[ImageGen360ExtraReference]] = None,
        revision: Optional[ImageGen360Revision] = None,
        back_view: Optional[FileInput] = None,
        left_view: Optional[FileInput] = None,
        right_view: Optional[FileInput] = None,
    ) -> str:
        """图生360：从图片生成多视图。

        可选参数与后端 ``ImageGen360Params`` 一一对应，SDK 不做参数校验，
        取值合法性由服务端校验。

        Args:
            main_view: 主视图，支持本地路径、VISVISE 平台 COS URL 或 bytes/BinaryIO。
                bytes/BinaryIO 时 SDK 自动用 uuid 生成文件名。
            algorithm_model: 算法模型名称（如 ``hunyuan3D-MultiView-v3.0``）。
                可选，若不传则自动获取当前账号可用的第一个模型。
            name: 任务名称。
            rtx: 实际使用人的 RTX。**必填**。
            enable_a_pose: 是否开启 A-Pose。
            prompt: 文本提示词。
            style: 风格类型（仅 VISVISE 自研模型支持）。**只接受固定枚举值**，
                参考 :class:`~visvise.models.ImageGen360Style`：

                - ``ImageGen360Style.GRAY_MODEL``  ("灰模")
                - ``ImageGen360Style.PHOTOREAL``   ("超写实")
                - ``ImageGen360Style.Q_TOON``      ("Q版卡通")
                - ``ImageGen360Style.PIXEL``       ("像素风格")

                传其它自定义值会被服务端拒绝；不传则不做风格转换。
            enable_head_refinement: 是否开启脸部增强。
            aspect_ratio: 画面比例，如 ``"1:1"``。
            enable_background_removal: 是否开启去背景。
            seed: 随机种子（不传则由算法随机生成）。
            enable_15deg: 是否矫正透视。
            enable_box_guided_matte: 是否开启 box 引导 matte，可选。
            extra_references: 参考图列表，参考
                :class:`~visvise.models.ImageGen360ExtraReference`；
                图片由 SDK 自动上传到当前账号的 COS 目录。
            revision: 续改参数，参考 :class:`~visvise.models.ImageGen360Revision`；
                ``caption`` 为上一次返回的 caption 全文（原样回传），
                ``prompt`` 为本次修改指令，``views`` 为本次使用的四视图。
            back_view / left_view / right_view: 可选的额外视图，同样支持三种输入形式。

        Returns:
            新生成的模型 ID。

        Raises:
            ValueError: ``style`` 不在允许列表内，或 ``extra_references`` 中 ``path`` 为空。
            WeaverError / 子类
        """
        if style is not None and style not in ImageGen360Style.values():
            raise ValueError(
                f"style 仅支持 {ImageGen360Style.values()}，传入了 {style!r}。"
                f"请使用 ImageGen360Style 枚举常量。"
            )
        view = View(
            main_view=self._resolve_file(main_view, rtx=rtx),
            back_view=self._resolve_file(back_view, rtx=rtx) if back_view is not None else None,
            left_view=self._resolve_file(left_view, rtx=rtx) if left_view is not None else None,
            right_view=self._resolve_file(right_view, rtx=rtx) if right_view is not None else None,
        )
        resolved_model = self._resolve_algorithm_model(algorithm_model, NodeType.IMG_TO_360, rtx=rtx)
        img360: dict = {"algorithm_model": resolved_model}
        if enable_a_pose is not None:
            img360["enable_a_pose"] = enable_a_pose
        if prompt:
            img360["prompt"] = prompt
        if style:
            img360["style"] = style
        if enable_head_refinement is not None:
            img360["enable_head_refinement"] = enable_head_refinement
        if aspect_ratio:
            img360["aspect_ratio"] = aspect_ratio
        if enable_background_removal is not None:
            img360["enable_background_removal"] = enable_background_removal
        if seed is not None:
            img360["seed"] = seed
        if enable_15deg is not None:
            img360["enable_15deg"] = enable_15deg
        if enable_box_guided_matte is not None:
            img360["enable_box_guided_matte"] = enable_box_guided_matte
        if extra_references:
            img360["extra_references"] = self._resolve_extra_references(extra_references, rtx=rtx)
        if revision is not None:
            img360["revision"] = self._resolve_revision(revision, rtx=rtx)

        return self.api.gen_multi_views(
            name=name,
            input_view=view,
            params={"image_gen_360_params": img360},
        rtx=rtx,
        )

    # ── 3.2 图生高模 ─────────────────────────────────────────────────────

    def gen_high_model(
        self,
        main_view: FileInput,
        algorithm_model: Optional[str] = None,
        output_model_format: str = "fbx",
        face_type: int = 1,
        name: str = "gen_high_model",
        *,
        rtx: str,
        face_num: Optional[int] = None,
        back_view: Optional[FileInput] = None,
        left_view: Optional[FileInput] = None,
        right_view: Optional[FileInput] = None,
        enable_pbr: Optional[bool] = None,
        strict_mode: Optional[bool] = None,
        segment_model_id: Optional[str] = None,
        component_label: Optional[int] = None,
        input_pkg: Optional[str] = None,
        seed: Optional[int] = None,
        verbose: Optional[bool] = None,
        input_model: Optional[str] = None,
        resolution: Optional[str] = None,
        preparation: Optional[str] = None,
        postprocess_mode: Optional[str] = None,
        sculpt_method: Optional[str] = None,
    ) -> str:
        """图生高模（node_type=3）。

        Args:
            main_view: 主视图，支持本地路径、VISVISE 平台 COS URL 或 bytes/BinaryIO。
                bytes/BinaryIO 时 SDK 自动用 uuid 生成文件名。
            algorithm_model: 算法模型名称（可通过 list_algorithm_model(node_type=3) 获取）。
                可选，若不传则自动获取当前账号可用的第一个模型。
            output_model_format: 输出格式 fbx/obj/glb，默认 fbx。
            face_type: 面数类型 1:三角面 2:四边面，默认 1。
            name: 任务名称。
            face_num: 面数，取值范围 1000~1500000，不传自动配置。
            back_view / left_view / right_view: 额外视图，同样支持三种输入形式。
            enable_pbr: 是否启用 PBR，可选。
            strict_mode: 是否按照目标面数强制生成，否则按几何误差调整面数，可选。
            segment_model_id: 2D 分割资产 ID，传入后将基于分割结果生成高模。
            component_label: 2D 分割资产的单部件 label，配合 segment_model_id 使用。
            input_pkg: 图生高模 - VV 模型的输入 pkg，可选。
            seed: 图生高模 - VV 模型的随机种子，可选。
            verbose: 图生高模 - VV 模型是否输出详细日志，可选。
            input_model: 图生高模 - VV 模型的输入模型，可选。
            resolution: 图生高模 - VV 模型的输出分辨率，可选。
            preparation: 图生高模 - VV 模型的前期准备参数，可选。
            postprocess_mode: 图生高模 - VV 模型的后处理模式，可选。
            sculpt_method: 图生高模 - VV 模型的雕刻方法，可选。

        Returns:
            新生成的模型 ID。
        """
        view = View(
            main_view=self._resolve_file(main_view, rtx=rtx),
            back_view=self._resolve_file(back_view, rtx=rtx) if back_view is not None else None,
            left_view=self._resolve_file(left_view, rtx=rtx) if left_view is not None else None,
            right_view=self._resolve_file(right_view, rtx=rtx) if right_view is not None else None,
        )
        resolved_model = self._resolve_algorithm_model(algorithm_model, NodeType.IMG_TO_3D_HIGH, rtx=rtx)
        img_params: dict = {
            "algorithm_model": resolved_model,
            "output_model_format": output_model_format,
            "face_type": face_type,
        }
        if face_num is not None:
            img_params["face_num"] = face_num
        if enable_pbr is not None:
            img_params["enable_pbr"] = enable_pbr
        if strict_mode is not None:
            img_params["strict_mode"] = strict_mode
        if segment_model_id is not None:
            img_params["segment_model_id"] = segment_model_id
        if component_label is not None:
            img_params["component_label"] = component_label
        # ── 图生高模 - VV 模型参数 ──
        if input_pkg is not None:
            img_params["input_pkg"] = input_pkg
        if seed is not None:
            img_params["seed"] = seed
        if verbose is not None:
            img_params["verbose"] = verbose
        if input_model is not None:
            img_params["input_model"] = input_model
        if resolution is not None:
            img_params["resolution"] = resolution
        if preparation is not None:
            img_params["preparation"] = preparation
        if postprocess_mode is not None:
            img_params["postprocess_mode"] = postprocess_mode
        if sculpt_method is not None:
            img_params["sculpt_method"] = sculpt_method

        return self.api.gen_3d_model(
            name=name,
            node_type=NodeType.IMG_TO_3D_HIGH,
            params={"image_gen_model_params": img_params},
            input_view=view,
        rtx=rtx,
        )[0]

    # ── 3.3 图生中模 ─────────────────────────────────────────────────────

    def gen_mid_model(
        self,
        main_view: FileInput,
        back_view: Optional[FileInput] = None,
        left_view: Optional[FileInput] = None,
        right_view: Optional[FileInput] = None,
        algorithm_model: Optional[str] = None,
        output_model_format: str = "fbx",
        face_type: int = 1,
        name: str = "gen_mid_model",
        *,
        rtx: str,
        face_num: Optional[int] = None,
        model_size: Optional[float] = None,
        skip_360_preprocess: Optional[bool] = None,
        skip_remove_background: Optional[bool] = None,
        segment_model_id: Optional[str] = None,
        model_id_360: Optional[str] = None,
        component_label: Optional[int] = None,
        group_ids: Optional[FileInput] = None,
        part_mesh_path: Optional[FileInput] = None,
        label_to_id: Optional[FileInput] = None,
        server_type: Optional[int] = None,
    ) -> str:
        """图生中模（node_type=11）。

        注意：当 segment_model_id 和 model_id_360 均未传入时，四视图为必传；
        当 segment_model_id 或 model_id_360 有值时，视图参数可选传入。

        Args:
            main_view: 主视图，支持本地路径、VISVISE 平台 COS URL 或 bytes/BinaryIO。
                上传时文件名自动重命名为「原文件名 + uuid + 扩展名」。
            back_view / left_view / right_view: 可选额外视图，支持本地路径、VISVISE 平台 COS URL 或 bytes/BinaryIO。
                上传时文件名自动重命名为「原文件名 + uuid + 扩展名」。
            algorithm_model: 算法模型（可通过 list_algorithm_model(node_type=11) 获取）。
                可选，若不传则自动获取当前账号可用的第一个模型。
            output_model_format: 输出格式，默认 fbx。
            face_type: 面数类型，默认 1。
            name: 任务名称。
            face_num: 目标面数，范围 0~30000（0=使用默认值），不传自动配置。
            model_size: 期望生成的模型尺寸，单位 cm，可选。仅图生中模（node_type=11）生效，
                不传则由算法默认 100.0，取值必须大于 0。
            skip_360_preprocess: 是否跳过图生360前置处理，默认 False（不跳过）。
                注意：与自定义 Mask 参数（group_ids 等）互斥，同时使用会被服务端拒绝。
            segment_model_id: 2D 分割资产 ID，传入后将基于分割结果生成模型。
            model_id_360: 360 模型资产 ID，传入后将基于 360 模型生成中模。
            component_label: 2D 分割资产的单部件 label，配合 segment_model_id 使用。
            group_ids: 自定义部件分组 NPZ 文件，支持本地路径、VISVISE 平台 COS URL 或 bytes/BinaryIO。
            part_mesh_path: 包含所有部件的 OBJ 文件，支持本地路径、VISVISE 平台 COS URL 或 bytes/BinaryIO。
            label_to_id: 部件名称到 ID 映射 JSON 文件，支持本地路径、VISVISE 平台 COS URL 或 bytes/BinaryIO。

        Returns:
            新生成的模型 ID。
        """
        view = View(main_view="")
        if model_id_360 is None and segment_model_id is None:
            # Resolve main view (required)
            view.main_view = self._resolve_file(main_view, rtx=rtx)
            # Resolve back view
            if back_view is not None:
                view.back_view = self._resolve_file(back_view, rtx=rtx)
            # Resolve left view
            if left_view is not None:
                view.left_view = self._resolve_file(left_view, rtx=rtx, randomize_name=True)
            # Resolve right view
            if right_view is not None:
                view.right_view = self._resolve_file(right_view, rtx=rtx)
        resolved_model = self._resolve_algorithm_model(algorithm_model, NodeType.IMG_TO_3D_MID, rtx=rtx)
        img_params: dict = {
            "algorithm_model": resolved_model,
            "output_model_format": output_model_format,
            "face_type": face_type,
        }
        if face_num is not None:
            img_params["face_num"] = face_num
        if model_size is not None:
            img_params["model_size"] = model_size
        if skip_360_preprocess is not None:
            img_params["skip_360_preprocess"] = skip_360_preprocess
        if skip_remove_background is not None:
            img_params["skip_remove_background"] = skip_remove_background
        if segment_model_id is not None:
            img_params["segment_model_id"] = segment_model_id
        if model_id_360 is not None:
            img_params["model_id_360"] = model_id_360
        if component_label is not None:
            img_params["component_label"] = component_label
        if group_ids is not None:
            img_params["group_ids"] = self._resolve_file(
                group_ids,
                rtx=rtx,
                filename="group_ids.npz",
            )
        if part_mesh_path is not None:
            img_params["part_mesh_path"] = self._resolve_file(
                part_mesh_path,
                rtx=rtx,
                filename="part_mesh.obj",
            )
        if label_to_id is not None:
            img_params["label_to_id"] = self._resolve_file(
                label_to_id,
                rtx=rtx,
                filename="label_to_id.json",
            )
        if server_type is not None:
            img_params["server_type"] = server_type
        return self.api.gen_3d_model(
            name=name,
            node_type=NodeType.IMG_TO_3D_MID,
            params={"image_gen_model_params": img_params},
            input_view=view,
        rtx=rtx,
        )[0]

    # ── 3.4 图生低模 ─────────────────────────────────────────────────────

    def gen_low_model(
        self,
        main_view: FileInput,
        algorithm_model: Optional[str] = None,
        output_model_format: str = "fbx",
        face_type: int = 1,
        name: str = "gen_low_model",
        *,
        rtx: str,
        face_num: Optional[int] = None,
        back_view: Optional[FileInput] = None,
        left_view: Optional[FileInput] = None,
        right_view: Optional[FileInput] = None,
    ) -> str:
        """图生低模（node_type=13）。

        Args:
            main_view: 主视图（必传），支持本地路径、VISVISE 平台 COS URL 或 bytes/BinaryIO。
                bytes/BinaryIO 时 SDK 自动用 uuid 生成文件名。
            algorithm_model: 算法模型（如 ``Tripo-v1.0-快速生成``）。
                可选，若不传则自动获取当前账号可用的第一个模型。
            face_num: 可选，生成面数，取值范围 100~60000；不传则不下发该字段，
                由服务端 / 算法自动配置。
            back_view / left_view / right_view: 可选额外视图。
        """
        view = View(
            main_view=self._resolve_file(main_view, rtx=rtx),
            back_view=self._resolve_file(back_view, rtx=rtx) if back_view is not None else None,
            left_view=self._resolve_file(left_view, rtx=rtx) if left_view is not None else None,
            right_view=self._resolve_file(right_view, rtx=rtx) if right_view is not None else None,
        )
        resolved_model = self._resolve_algorithm_model(algorithm_model, NodeType.IMG_TO_3D_LOW, rtx=rtx)
        img_params: dict = {
            "algorithm_model": resolved_model,
            "output_model_format": output_model_format,
            "face_type": face_type,
        }
        if face_num is not None:
            img_params["face_num"] = face_num
        return self.api.gen_3d_model(
            name=name,
            node_type=NodeType.IMG_TO_3D_LOW,
            params={"image_gen_model_params": img_params},
            input_view=view,
        rtx=rtx,
        )[0]

    # ── 3.5 重布线 ───────────────────────────────────────────────────────

    def gen_mesh_refine(
        self,
        model_path: FileInput,
        algorithm_model: Optional[str] = None,
        input_model_format: str = "fbx",
        name: str = "gen_mesh_refine",
        *,
        rtx: str,
        mode: Optional[int] = None,
        face_num: Optional[int] = None,
        color_model: Optional[FileInput] = None,
        basecolor_image: Optional[FileInput] = None,
    ) -> str:
        """重布线/布线优化（node_type=10）。

        Args:
            model_path: 输入模型，支持本地路径（.fbx/.obj/.glb/.zip）、VISVISE 平台 COS URL 或 bytes/BinaryIO。
                bytes/BinaryIO 时 SDK 自动用 uuid 生成文件名并打包。
            algorithm_model: 算法模型（如 ``VISVISE-MeshRefine-V1.0.0``）。
                可选，若不传则自动获取当前账号可用的第一个模型。
            input_model_format: 输入模型格式，默认 fbx。
            name: 任务名称。
            mode: 模式：1 布线优化（默认），2 布线加密。
            face_num: 目标面数（仅在布线优化 mode=1 时生效），取值范围 (0,50000]，
                0 表示自动面数，不传自动配置。
            color_model: 带颜色的模型，支持本地路径、VISVISE 平台 COS URL 或 bytes/BinaryIO。
                传入后将为输出模型附加颜色信息。
            basecolor_image: 基础颜色图片，支持本地路径、VISVISE 平台 COS URL 或 bytes/BinaryIO。
                传入后将为输出模型附加基础颜色贴图信息。
        """
        cos_url = self._resolve_model_file(model_path, rtx=rtx)
        resolved_model = self._resolve_algorithm_model(algorithm_model, NodeType.MESH_REFINE, rtx=rtx)
        params: dict = {
            "algorithm_model": resolved_model,
            "input_model_format": input_model_format,
        }
        if mode is not None:
            params["mode"] = mode
        if face_num is not None:
            params["face_num"] = face_num
        if color_model is not None:
            params["color_model"] = self._resolve_model_file(color_model, rtx=rtx)
        if basecolor_image is not None:
            params["basecolor_image"] = self._resolve_file(basecolor_image, rtx=rtx)

        return self.api.gen_3d_model(
            name=name,
            node_type=NodeType.MESH_REFINE,
            params={"mesh_refine_params": params},
            input_model=cos_url,
        rtx=rtx,
        )[0]

    # ── 3.6 重拓扑 ───────────────────────────────────────────────────────

    def gen_retopology(
        self,
        model_path: FileInput,
        algorithm_model: Optional[str] = None,
        output_model_format: str = "fbx",
        face_type: int = 2,
        name: str = "gen_retopology",
        *,
        rtx: str,
        detail_level: Optional[int] = None,
        face_num: Optional[int] = None,
        smooth_strength: Optional[float] = None,
        parent_model_id: Optional[str] = None,
        disable_normalization: Optional[bool] = None,
    ) -> str:
        """重拓扑（node_type=1）。

        Args:
            model_path: 输入模型，支持本地路径、VISVISE 平台 COS URL 或 bytes/BinaryIO。
                bytes/BinaryIO 时 SDK 自动用 uuid 生成文件名并打包。
            algorithm_model: 算法模型（如 ``hunyuan3D-RTP-v1.5``）。
                可选，若不传则自动获取当前账号可用的第一个模型。
            output_model_format: 输出格式，默认 fbx。
            face_type: 面数类型 1:三角面 2:四边面，默认 2。
            name: 任务名称。
            rtx: 实际使用人的 RTX。**必填**。
            detail_level: 精细程度 1/2/3（混元模型必传）。
            face_num: 指定面数（VISVISE 自研模型必传）。
            smooth_strength: 平滑强度，当前只支持 ``0.0``（不平滑）/ ``1.0``（完全平滑），
                不传默认 ``1.0``。
            parent_model_id: 父模型资产 ID（可选）。两段式自研（VV）重拓扑时**必传**，
                指向第一段「重拓扑-连通体」资产（``node_type=19``）的 model_id，
                由 :meth:`save_rtp_connected` 返回。
            disable_normalization: 输出模型是否禁用归一化，默认 False，可选。

        Note:
            ``detail_level`` 和 ``face_num`` 根据算法模型二选一。
        """
        cos_url = self._resolve_model_file(model_path, rtx=rtx)
        resolved_model = self._resolve_algorithm_model(algorithm_model, NodeType.RE_TOPOLOGY, rtx=rtx)
        params: dict = {
            "algorithm_model": resolved_model,
            "output_model_format": output_model_format,
            "face_type": face_type,
        }
        if detail_level is not None:
            params["detail_level"] = detail_level
        if face_num is not None:
            params["face_num"] = face_num
        if smooth_strength is not None:
            params["smooth_strength"] = smooth_strength
        if disable_normalization is not None:
            params["disable_normalization"] = disable_normalization

        return self.api.gen_3d_model(
            name=name,
            node_type=NodeType.RE_TOPOLOGY,
            params={"re_topology_params": params},
            input_model=cos_url,
            parent_model_id=parent_model_id,
        rtx=rtx,
        )[0]

    # ── 3.6.1 重拓扑-连通体 / 保存重拓扑-连通体 ────────────────────────────

    def gen_rtp_connected(
        self,
        model_path: FileInput,
        algorithm_model: Optional[str] = None,
        name: str = "gen_rtp_connected",
        *,
        rtx: str,
    ) -> str:
        """重拓扑-连通体（node_type=19）。

        VISVISE 自研（VV）两段式重拓扑的**第一段**：对高面数模型做连通体分组，
        产出连通体网格与分组数据（产物在资产的 ``output_model`` zip 中）。

        完整链路：

        1. :meth:`gen_rtp_connected` 创建连通体分组任务（异步）；
        2. :meth:`wait_model` 等待完成，下载 ``output_model``（连通体分组产物 zip）
           并在前端编辑连通体分组；
        3. 将编辑结果重新打包成 zip 上传到当前账号的 COS 目录；
        4. :meth:`save_rtp_connected` 保存该产物，得到新的连通体资产 ID；
        5. 以该 ID 作为 :meth:`gen_retopology` 的 ``parent_model_id`` 发起第二段重拓扑。

        Args:
            model_path: 输入模型，支持本地路径（.fbx/.obj/.glb/.zip）、VISVISE 平台
                COS URL 或 bytes/BinaryIO。裸模型 SDK 自动打包成 zip。
            algorithm_model: 算法模型名称；不传时自动选择当前账号可用的首个模型。
            name: 任务名称。
            rtx: 实际使用人的 RTX。**必填**。

        Returns:
            新生成的连通体资产 ID（node_type=19）。
        """
        cos_url = self._resolve_model_file(model_path, rtx=rtx)
        resolved_model = self._resolve_algorithm_model(
            algorithm_model, NodeType.RE_TOPOLOGY_CONNECTED, rtx=rtx
        )
        params: dict = {
            "algorithm_model": resolved_model,
        }
        return self.api.gen_3d_model(
            name=name,
            node_type=NodeType.RE_TOPOLOGY_CONNECTED,
            params={"re_topology_params": params},
            input_model=cos_url,
            rtx=rtx,
        )[0]

    def save_rtp_connected(
        self,
        model_id: str,
        output_model: FileInput,
        name: str,
        *,
        rtx: str,
    ) -> str:
        """保存重拓扑-连通体产物（``save_rtp_connected``）。

        把前端编辑后的连通体产物保存为**新的** rtp-连通体资产（``node_type=19``）。
        同步接口：调用成功后即创建一个生成成功（``status=3``）的模型资产并返回新的
        model_id，**无需轮询**。

        Args:
            model_id: 第一段（连通体分组）资产 ID。
            output_model: 连通体产物 zip 包，支持本地路径、VISVISE 平台 COS URL 或
                bytes/BinaryIO；本地与二进制输入由 SDK 自动上传到当前账号的 COS 目录
                （服务端要求该文件位于调用账号自己的 COS 目录下）。
            name: 新资产名称。
            rtx: 实际使用人的 RTX。**必填**。

        Returns:
            新建的连通体资产 ID，作为第二段重拓扑的 ``parent_model_id``。

        Raises:
            WeaverError / 子类: 上传或接口调用失败。
        """
        output_url = self._resolve_file(output_model, rtx=rtx)
        result = self.api.save_rtp_connected(model_id, output_url, name, rtx=rtx)
        return result.model_id

    # ── 3.7 LOD ──────────────────────────────────────────────────────────

    def gen_lod(
        self,
        model_path: FileInput,
        reduce_faces: list[ReduceFace],
        algorithm_model: Optional[str] = None,
        output_model_format: str = "fbx",
        name: str = "gen_lod",
        *,
        rtx: str,
        gen_times: int = 3,
        enable_qc: bool = False,
    ) -> list[str]:
        """LOD 减面（node_type=2）。

        Args:
            model_path: 输入模型，支持本地路径、VISVISE 平台 COS URL 或 bytes/BinaryIO。
                bytes/BinaryIO 时 SDK 自动用 uuid 生成文件名并打包。
            algorithm_model: 算法模型（如 ``VISVISE-LOD-V1.0.0``）。
                可选，若不传则自动获取当前账号可用的第一个模型。
            reduce_faces: 减面配置列表，参考 :class:`~visvise.models.ReduceFace`。
            output_model_format: 输出格式，默认 fbx。
            name: 任务名称。
            gen_times: 生成次数（用于抽卡），不需要抽卡传 1，建议传 3。
            enable_qc: 是否开启质检择优。开启后服务端会在同一档位的多个候选里打分选出最优，
                结果见 :class:`~visvise.models.LODOutput` 的 ``qc_status`` /
                ``qc_best_version`` / ``qc_file``（需自行调用 :meth:`wait_model` 取回）。

        Returns:
            模型 ID 列表（按减面档位数返回，每个档位一个模型 ID）。
        """
        cos_url = self._resolve_model_file(model_path, rtx=rtx)
        resolved_model = self._resolve_algorithm_model(algorithm_model, NodeType.LOD, rtx=rtx)
        return self.api.gen_3d_model(
            name=name,
            node_type=NodeType.LOD,
            params={"lod_params": {
                "algorithm_model": resolved_model,
                "output_model_format": output_model_format,
                "reduce_faces": [rf.to_dict() for rf in reduce_faces],
                "gen_times": gen_times,
                "enable_qc": enable_qc,
            }},
            input_model=cos_url,
        rtx=rtx,
        )

    # ── 3.8 UV 展开 ───────────────────────────────────────────────────────

    def gen_uv(
        self,
        model_path: FileInput,
        algorithm_model: Optional[str] = None,
        name: str = "gen_uv",
        *,
        rtx: str,
        enable_auto_smoothing: Optional[bool] = None,
        output_model_format: Optional[str] = None,
        lightmap_resolution: Optional[int] = None,
        uv_island_padding: Optional[int] = None,
        pack_into_same_uv_space: Optional[bool] = None,
        uv_overlap: Optional[bool] = None,
    ) -> str:
        """UV 展开（node_type=9）。

        Args:
            model_path: 输入模型，支持本地路径、VISVISE 平台 COS URL 或 bytes/BinaryIO。
                bytes/BinaryIO 时 SDK 自动用 uuid 生成文件名并打包。
            algorithm_model: UV 展开算法模型名称。
            name: 任务名称。
            enable_auto_smoothing: 可选，是否启用自动平滑。
            output_model_format: 可选，输出格式 fbx/obj/glb/bvh。
            lightmap_resolution: 可选，lightmap 分辨率（默认 1024）。
            uv_island_padding: 可选，UV island 间距（默认 16）。
            pack_into_same_uv_space: 可选，是否将所有 UV island 打包到同一 UV 空间。
            uv_overlap: 可选，是否允许 UV 重叠。

        Returns:
            新生成的模型 ID。
        """
        cos_url = self._resolve_model_file(model_path, rtx=rtx)
        resolved_model = self._resolve_algorithm_model(algorithm_model, NodeType.UV, rtx=rtx)
        uv_params: dict = {"algorithm_model": resolved_model}
        if enable_auto_smoothing is not None:
            uv_params["enable_auto_smoothing"] = enable_auto_smoothing
        if output_model_format is not None:
            uv_params["output_model_format"] = output_model_format
        if lightmap_resolution is not None:
            uv_params["lightmap_resolution"] = lightmap_resolution
        if uv_island_padding is not None:
            uv_params["uv_island_padding"] = uv_island_padding
        if pack_into_same_uv_space is not None:
            uv_params["pack_into_same_uv_space"] = pack_into_same_uv_space
        if uv_overlap is not None:
            uv_params["uv_overlap"] = uv_overlap

        return self.api.gen_3d_model(
            name=name,
            node_type=NodeType.UV,
            params={"uv_params": uv_params},
            input_model=cos_url,
        rtx=rtx,
        )[0]

    # ── 3.9 贴图纹理 ─────────────────────────────────────────────────────

    def gen_texture(
        self,
        model_path: FileInput,
        algorithm_model: Optional[str] = None,
        name: str = "gen_texture",
        *,
        rtx: str,
        input_view: Optional[View] = None,
        resolution: Optional[int] = None,
        unwarp_uv: Optional[bool] = None,
        prompt: Optional[str] = None,
    ) -> str:
        """贴图纹理生成（node_type=8）。

        Args:
            model_path: 输入模型，支持本地路径、VISVISE 平台 COS URL 或 bytes/BinaryIO。
                bytes/BinaryIO 时 SDK 自动用 uuid 生成文件名并打包。
            algorithm_model: 贴图算法模型名称。
            name: 任务名称。
            input_view: 原画视图（:class:`~visvise.models.View`），支持传入四视图。
                        ``main_view`` 与 ``prompt`` 必须传其中一个，可同时传入。
            resolution: 可选，贴图分辨率（如 ``1024``、``2048``）。
            unwarp_uv: 可选，是否同时展开 UV。
            prompt: 贴图文本提示词，与 ``input_view.main_view`` 必须传其中一个，可同时传入。

        Raises:
            ValueError: ``input_view.main_view`` 和 ``prompt`` 均未传时抛出。

        Returns:
            新生成的模型 ID。
        """
        main_view_url = input_view.main_view if input_view else None
        if not main_view_url and not prompt:
            raise ValueError(
                "gen_texture 需要至少提供 input_view.main_view 或 prompt 其中一个"
            )

        cos_url = self._resolve_model_file(model_path, rtx=rtx)
        resolved_model = self._resolve_algorithm_model(algorithm_model, NodeType.TEXTURE, rtx=rtx)
        tex_params: dict = {"algorithm_model": resolved_model}
        if resolution is not None:
            tex_params["resolution"] = resolution
        if unwarp_uv is not None:
            tex_params["unwarp_uv"] = unwarp_uv
        if prompt is not None:
            tex_params["prompt"] = prompt

        # 上传 input_view 中的本地路径（服务端不接受本地路径，必须是 COS URL）
        resolved_view: Optional[View] = None
        if input_view is not None:
            resolved_view = View(
                main_view=self._resolve_file(input_view.main_view, rtx=rtx) if input_view.main_view else input_view.main_view,
                back_view=self._resolve_file(input_view.back_view, rtx=rtx) if input_view.back_view else None,
                left_view=self._resolve_file(input_view.left_view, rtx=rtx) if input_view.left_view else None,
                right_view=self._resolve_file(input_view.right_view, rtx=rtx) if input_view.right_view else None,
            )

        return self.api.gen_3d_model(
            name=name,
            node_type=NodeType.TEXTURE,
            params={"tex_params": tex_params},
            input_model=cos_url,
            input_view=resolved_view,
        rtx=rtx,
        )[0]

    # ── 4.2 骨骼架设 ─────────────────────────────────────────────────────

    def gen_rigging(
        self,
        model_path: FileInput,
        algorithm_model: Optional[str] = None,
        mesh_category: str = "humanoid",
        name: str = "gen_rigging",
        *,
        rtx: str,
        template_skeleton: Optional[FileInput] = None,
        mesh_names: Optional[list[str]] = None,
        generate_root: bool = False,
        algo_scenario: Optional[int] = None,
        temperature: float = -1,
        num_beams: int = -1,
        enable_auto_skinning: Optional[bool] = None,
    ) -> str:
        """骨骼架设（node_type=5）。

        SDK 内部自动将模型文件与参数 JSON 打包成 zip 后上传，无需手动准备 zip 包。

        Args:
            model_path: 模型文件（.fbx / .obj / .glb）的本地路径、bytes 或 BinaryIO。
                ⚠️ 此参数只接受本地文件和二进制内容，不接受 COS URL。
                bytes/BinaryIO 时 SDK 自动用 uuid 生成文件名。
            algorithm_model: 骨骼架设算法模型名称，可通过
                :meth:`~visvise.api.VisviseAPI.list_algorithm_model`
                （node_type=5）获取。例如 ``"VISVISE-GoRigging-V1.0.0"``。
            mesh_category: 模型类别，``"humanoid"``（人形，默认）或 ``"tetrapod"``（四足动物）。
            name: 任务名称。
            template_skeleton: 模板骨骼，支持本地路径、VISVISE 平台 COS URL 或 bytes/BinaryIO。
                可选，传入后将基于该模板骨骼进行架设。
            mesh_names:  需要骨骼架设的网格名称列表
            generate_root: 是否生成root骨骼
            temperature:  高级采用-自由度 取值范围(0~1)            
            num_beams:   高级采用-搜索广度  取值范围(5~15)
            algo_scenario: 生成方式 , mesh_category=humanoid 时设置 1=默认一键自动生成；2=人形角色+上传模版；3=主体骨骼人形角色生成附加骨骼。只有2需要传模板           
            enable_auto_skinning: 是否开启一键骨骼+蒙皮（algo_scenario=4），可选。
        Returns:
            新生成的模型 ID。
        """
        # 1. 构建 JSON 参数
        resolved_model = self._resolve_algorithm_model(algorithm_model, NodeType.RIGGING, rtx=rtx)
        json_data = {
            "config": {
                "mesh_category": mesh_category,
                "algo_name": resolved_model,
                "generate_root": generate_root,
                "temperature": temperature,
                "num_beams": num_beams,
                "algo_scenario": algo_scenario,
            },
            "selection": {
                "mesh_names": mesh_names,
            },
        }

        # 2. 组装 zip（兼容裸模型文件和已是 zip 的输入）
        zip_bytes, zip_filename = self._build_model_zip(model_path, json_data=json_data)

        logger.info("gen_rigging: 上传 %s (%d bytes)", zip_filename, len(zip_bytes))

        # 3. 上传并创建任务
        cos_url = self._resolve_file(zip_bytes, filename=zip_filename, rtx=rtx)
        go_rigging_params: dict = {"algorithm_model": resolved_model}
        if template_skeleton is not None:
            go_rigging_params["template_skeleton"] = self._resolve_model_file(template_skeleton, rtx=rtx)
        if enable_auto_skinning is not None:
            go_rigging_params["enable_auto_skinning"] = enable_auto_skinning

        return self.api.gen_3d_model(
            name=name,
            node_type=NodeType.RIGGING,
            params={"go_rigging_params": go_rigging_params},
            input_model=cos_url,
        rtx=rtx,
        )[0]

    # ── 4.3 蒙皮生成 ─────────────────────────────────────────────────────

    def gen_skinning(
        self,
        model_path: FileInput,
        mesh_names: list[str],
        joint_names: list[str],
        algorithm_model: Optional[str] = None,
        name: str = "gen_skinning",
        *,
        rtx: str,
    ) -> str:
        """蒙皮生成（node_type=6）。

        SDK 内部自动将模型文件与参数 JSON 打包成 zip 后上传，无需手动准备 zip 包。

        Args:
            model_path: 带骨骼的模型文件（.fbx / .obj / .glb）的本地路径、bytes 或 BinaryIO。
                ⚠️ 此参数只接受本地文件和二进制内容，不接受 COS URL。
                bytes/BinaryIO 时 SDK 自动用 uuid 生成文件名。
            algorithm_model: 蒙皮算法模型名称，可通过
                :meth:`~visvise.api.VisviseAPI.list_algorithm_model`
                （node_type=6）获取。例如 ``"VISVISE-GoSkinning-V1.0.0"``。
            mesh_names: 需要蒙皮的网格名称列表，如 ``["Body_Mesh", "Hair_Mesh"]``。
            joint_names: 需要蒙皮的骨骼名称列表，如 ``["Bip001", "Bip001 Pelvis", ...]``。
            name: 任务名称。

        Returns:
            新生成的模型 ID。
        """
        # 1. 构建 JSON 参数
        resolved_model = self._resolve_algorithm_model(algorithm_model, NodeType.SKINNING, rtx=rtx)
        json_data = {
            "config": {
                "algo_name": resolved_model,
            },
            "selection": {
                "mesh_names": mesh_names,
                "joint_names": joint_names,
            },
        }

        # 2. 组装 zip（兼容裸模型文件和已是 zip 的输入）
        zip_bytes, zip_filename = self._build_model_zip(model_path, json_data=json_data)

        logger.info("gen_skinning: 上传 %s (%d bytes)", zip_filename, len(zip_bytes))

        # 3. 上传并创建任务
        cos_url = self._resolve_file(zip_bytes, filename=zip_filename, rtx=rtx)
        return self.api.gen_3d_model(
            name=name,
            node_type=NodeType.SKINNING,
            params={},
            input_model=cos_url,
        rtx=rtx,
        )[0]

    # ── 4.4.1 视频生动画 ─────────────────────────────────────────────────

    def gen_video_motion(
        self,
        model_path: FileInput,
        video_path: FileInput,
        algorithm_model: Optional[str] = None,
        output_model_format: str = "fbx",
        name: str = "gen_video_motion",
        *,
        rtx: str,
        with_hand: Optional[bool] = None,
        multiple_track: Optional[bool] = None,
        rotate_axis_angle: Optional[list[float]] = None,
    ) -> str:
        """视频生动画（node_type=4）。

        Args:
            model_path: 模型 zip 包，支持本地路径、VISVISE 平台 COS URL 或 bytes/BinaryIO。
                bytes/BinaryIO 时 SDK 自动用 uuid 生成文件名并打包。
            video_path: 驱动视频（非 zip），支持本地路径、VISVISE 平台 COS URL 或 bytes/BinaryIO。
                bytes/BinaryIO 时 SDK 自动用 uuid 生成文件名。
            algorithm_model: 算法模型（如 ``VISVISE-FramingAI-Base-V1.5.0``）。
            output_model_format: 输出格式，默认 fbx。
            name: 任务名称。
            with_hand: 是否开启手部捕捉。
            multiple_track: 是否开启多人捕捉。
            rotate_axis_angle: 旋转轴角 [x, y, z]（弧度）。

        Returns:
            新生成的模型 ID。
        """
        model_url = self._resolve_model_file(model_path, rtx=rtx)
        video_url = self._resolve_file(video_path, rtx=rtx)

        resolved_model = self._resolve_algorithm_model(algorithm_model, NodeType.ANIMATION, sub_type=1, rtx=rtx)
        framing: dict = {
            "algorithm_model": resolved_model,
            "output_model_format": output_model_format,
        }
        if with_hand is not None:
            framing["with_hand"] = with_hand
        if multiple_track is not None:
            framing["multiple_track"] = multiple_track
        if rotate_axis_angle is not None:
            framing["rotate_axis_angle"] = rotate_axis_angle

        return self.api.gen_3d_model(
            name=name,
            node_type=NodeType.ANIMATION,
            params={"framing_ai_params": framing},
            input_model=model_url,
            input_video=video_url,
        rtx=rtx,
        )[0]

    # ── 4.4.2 文本生动画 ─────────────────────────────────────────────────

    def gen_text_motion(
        self,
        model_path: FileInput,
        prompt: Optional[str] = None,
        algorithm_model: Optional[str] = None,
        output_model_format: str = "fbx",
        name: str = "gen_text_motion",
        *,
        rtx: str,
        segments: Optional[list[MotionSegment]] = None,
        enable_rewrite: Optional[bool] = None,
        duration: Optional[int] = None,
        enable_loop: Optional[bool] = None,
        loop_frames: Optional[int] = None,
        root_position_hard_constraint: Optional[bool] = None,
        root_heading_hard_constraint: Optional[bool] = None,
        keyframe_hard_constraint: Optional[bool] = None,
        pose_model: Optional[FileInput] = None,
    ) -> list[str]:
        """文本生动画（node_type=4）。

        支持单段提示词（``prompt``）与多段提示词（``segments``）两种模式：
        ``segments`` 非空时**以多段为准**（``prompt`` 被忽略），否则回退使用
        ``prompt``（单段）。

        Args:
            model_path: 模型 zip 包，支持本地路径、VISVISE 平台 COS URL 或 bytes/BinaryIO。
                bytes/BinaryIO 时 SDK 自动用 uuid 生成文件名并打包。
            prompt: 单段动画提示词（如 ``"一个人在跳街舞"``）。
                当 ``segments`` 非空时被忽略，以多段为准。
            algorithm_model: 文生动画模型（如 ``MotusAI-T2M-V1.5``）。
                可选，若不传则自动获取当前账号可用的第一个文生动画模型。
            output_model_format: 输出格式，默认 fbx（支持 fbx/bvh）。
            name: 任务名称。
            segments: 多段提示词列表（1~15 段），参考 :class:`~visvise.models.MotionSegment`。
                非空时优先于 ``prompt``，以多段为准。
            enable_rewrite: 是否开启 rewrite 选项，默认 ``True``（服务端默认）。
                传 ``False`` 可显式关闭。
            duration: 文生动画生成时长（单位 s）。仅单段 ``prompt`` 模式下生效；
                ``segments`` 模式由各段自行指定时长。
            enable_loop: 是否开启循环播放。
            loop_frames: 循环帧数，输入范围 1~20（仅在 ``enable_loop=True`` 时有意义）。
            root_position_hard_constraint: 可选，位置控制点是否开启硬约束。
            root_heading_hard_constraint: 可选，朝向控制点是否开启硬约束。
            keyframe_hard_constraint: 可选，姿态（关键帧）控制点是否开启硬约束。
            pose_model: 可选，pose 控制轨道中所有帧的 pose 按顺序排列在时间轴上的 fbx 文件，
                支持本地路径、VISVISE 平台 COS URL 或 bytes/BinaryIO；本地与二进制输入
                由 SDK 自动上传到当前账号的 COS 目录。

        Returns:
            新生成的模型 ID 列表（通常 1 个 model_id，单个 model 内部含多个抽卡候选，
            见 ``framing_ai_output.text2_motion_result``）。

        Raises:
            ValueError: ``prompt`` 与 ``segments`` 都未传；或 ``segments``
                数量超出 1~15、某段 ``text`` 为空、某段 ``num_frames`` 与
                ``duration`` 均未提供时抛出。
        """
        # ── segments 优先 ──
        has_prompt = bool(prompt)
        has_segments = bool(segments)
        if not has_prompt and not has_segments:
            raise ValueError(
                "gen_text_motion 需要提供 prompt（单段）或 segments（多段）至少一个"
            )
        if has_segments:
            if len(segments) > 15:
                raise ValueError(f"segments 最多支持 15 段，传入了 {len(segments)} 段")
            for i, seg in enumerate(segments):
                if not seg.text or not seg.text.strip():
                    raise ValueError(f"段 {i + 1} 的动作描述不能为空")
                if (seg.num_frames is None or seg.num_frames <= 0) and (
                    seg.duration is None or seg.duration <= 0
                ):
                    raise ValueError(
                        f"段 {i + 1} 的 num_frames 与 duration 必须有一个大于 0"
                    )

        model_url = self._resolve_model_file(model_path, rtx=rtx)
        resolved_model = self._resolve_algorithm_model(algorithm_model, NodeType.ANIMATION, sub_type=2, rtx=rtx)

        framing: dict = {
            "algorithm_model": resolved_model,
            "output_model_format": output_model_format,
        }
        if has_segments:
            # segments 优先：以多段为准，忽略 prompt
            framing["segments"] = [seg.to_dict() for seg in segments]
        else:
            framing["prompt"] = prompt
            # duration 仅在单段 prompt 模式下生效；segments 模式由各段自行指定时长
            if duration is not None:
                framing["duration"] = duration
        if enable_rewrite is not None:
            framing["enable_rewrite"] = enable_rewrite
        if enable_loop is not None:
            framing["enable_loop"] = enable_loop
        if loop_frames is not None:
            framing["loop_frames"] = loop_frames
        if root_position_hard_constraint is not None:
            framing["root_position_hard_constraint"] = root_position_hard_constraint
        if root_heading_hard_constraint is not None:
            framing["root_heading_hard_constraint"] = root_heading_hard_constraint
        if keyframe_hard_constraint is not None:
            framing["keyframe_hard_constraint"] = keyframe_hard_constraint
        if pose_model is not None:
            framing["pose_model_url"] = self._resolve_file(pose_model, rtx=rtx)

        return self.api.gen_3d_model(
            name=name,
            node_type=NodeType.ANIMATION,
            params={"framing_ai_params": framing},
            input_model=model_url,
        rtx=rtx,
        )

    # ── 4.5 图生 Pose ─────────────────────────────────────────────────────

    def gen_pose(
        self,
        model_path: FileInput,
        input_images: list[FileInput],
        algorithm_model: Optional[str] = None,
        output_model_format: str = "fbx",
        name: str = "gen_pose",
        *,
        rtx: str,
    ) -> list[str]:
        """批量图生 Pose（最多 10 张图片）。

        Args:
            model_path: FBX 模型 zip 包，支持本地路径、VISVISE 平台 COS URL 或 bytes/BinaryIO。
                bytes/BinaryIO 时 SDK 自动用 uuid 生成文件名并打包。
            input_images: 参考图片列表（1~10 个），每个元素支持本地路径、VISVISE 平台 COS URL 或 bytes/BinaryIO。
                bytes/BinaryIO 时 SDK 自动用 uuid 生成文件名。
            algorithm_model: 算法模型（如 ``VISVISE-PosingAI-V1.0.0``）。
            output_model_format: 输出格式，默认 fbx。
            name: 任务名称。

        Returns:
            新生成的模型 ID 列表。
        """
        model_url = self._resolve_model_file(model_path, rtx=rtx)
        uploaded_images = [self._resolve_file(img, rtx=rtx) for img in input_images]
        resolved_model = self._resolve_algorithm_model(algorithm_model, NodeType.IMG_TO_POSE, rtx=rtx)
        return self.api.batch_gen_pose(
            name=name,
            input_model=model_url,
            input_images=uploaded_images,
            params={
                "algorithm_model": resolved_model,
                "output_model_format": output_model_format,
            },
        rtx=rtx,
        )

    # ── 4.1 2D 拆分 ─────────────────────────────────────────────────────

    def gen_segment_2d(
        self,
        model_id_360: Optional[str] = None,
        algorithm_model: Optional[str] = None,
        name: str = "gen_segment_2d",
        *,
        rtx: str,
        input_view: Optional[View] = None,
        split_type: Optional[int] = None,
        skip_360_preprocess: Optional[bool] = None,
        skip_remove_background: Optional[bool] = None,
        decomposition_plan: Optional[FileInput] = None,
        on_thinking: Optional[Callable[[str], None]] = None,
    ) -> str:
        """2D 拆分（node_type=14，SSE 流式接口）。

        对图生 360 的多视图进行组件分割，返回的分割资产 ``model_id`` 可作为图生中模 /
        图生低模的 ``segment_model_id`` 输入。

        Args:
            model_id_360: 图生 360 的 model_id（与 ``input_view`` 二选一）。
            algorithm_model: 算法模型，可选。不传则自动选首个可用模型。
            name: 资产名称。
            input_view: 输入视图（与 ``model_id_360`` 二选一）。
            split_type: 拆分方式：1 正视图（默认）/ 2 多视图（按实际传入的视图，支持 1~6 个）。
            skip_360_preprocess: 是否跳过图生360前置处理，默认 False（不跳过）。
            skip_remove_background: 是否跳过去背景预处理，默认 False（跳过 360 时默认去背景）。
                仅在 ``skip_360_preprocess=True`` 时生效，为 True 时原始输入图直接送拆分算法。
            decomposition_plan: 拆解 plan（json 文件），可选。支持本地文件路径（自动上传 COS）、
                bytes / 文件对象，或已上传的 VISVISE 平台 COS URL；为空时不下发给算法。
            on_thinking: 可选回调，``thinking`` 事件触发时调用，参数为思考内容字符串。

        Returns:
            分割资产的 model_id（从 ``pre_create`` 事件中提取），生成完成后可用于
            后续图生模任务的 ``segment_model_id``。

            注意：返回只保证拿到了 model_id，**不保证拆分已完成**。若 SSE 流被中断
            （网关空闲读超时 / 服务端重启等），本方法会在收到 ``reply`` 前提前返回，
            此时任务仍在服务端执行，需自行调用 :meth:`wait_model` 确认状态后再使用。

        Raises:
            ValueError: ``model_id_360`` 与 ``input_view`` 都未传时抛出。
            ModelGenerationError: SSE 流返回 error 事件时抛出。
        """
        if not model_id_360 and not input_view:
            raise ValueError("gen_segment_2d 需要传入 model_id_360 或 input_view 其中一个")

        # 如果传了 input_view，先解析其中的本地路径
        resolved_view: Optional[View] = None
        if input_view is not None:
            resolved_view = View(
                main_view=self._resolve_file(input_view.main_view, rtx=rtx) if input_view.main_view else input_view.main_view,
                back_view=self._resolve_file(input_view.back_view, rtx=rtx) if input_view.back_view else None,
                left_view=self._resolve_file(input_view.left_view, rtx=rtx) if input_view.left_view else None,
                right_view=self._resolve_file(input_view.right_view, rtx=rtx) if input_view.right_view else None,
                top_view=self._resolve_file(input_view.top_view, rtx=rtx) if input_view.top_view else None,
                bottom_view=self._resolve_file(input_view.bottom_view, rtx=rtx) if input_view.bottom_view else None,
            )

        resolved_model = self._resolve_algorithm_model(algorithm_model, NodeType.SEGMENT_2D, rtx=rtx)

        # 拆解 plan 为 json 文件：本地路径沿用原文件名，bytes / 文件对象嗅探不到扩展名兜底 .json
        resolved_plan: Optional[str] = None
        if decomposition_plan:
            if isinstance(decomposition_plan, str):
                resolved_plan = self._resolve_file(decomposition_plan, rtx=rtx)
            else:
                resolved_plan = self._resolve_file(
                    decomposition_plan, rtx=rtx, filename="decomposition_plan.json"
                )

        new_model_id: Optional[str] = None
        for frame in self.api.init_segment(
            name=name,
            algorithm_model=resolved_model,
            model_id=model_id_360,
            input_view=resolved_view,
            split_type=split_type,
            skip_360_preprocess=skip_360_preprocess,
            skip_remove_background=skip_remove_background,
            decomposition_plan=resolved_plan,
            rtx=rtx,
        ):
            event = frame.get("event")
            data = frame.get("data")
            if event == "pre_create":
                if isinstance(data, dict):
                    new_model_id = data.get("model_id")
                logger.info("gen_segment_2d: pre_create model_id=%s", new_model_id)
            elif event == "thinking":
                if on_thinking and isinstance(data, str):
                    on_thinking(data)
                else:
                    logger.debug("gen_segment_2d thinking: %s", data)
            elif event == "reply":
                logger.info("gen_segment_2d: reply 接收完成")
                break
            elif event == "error":
                msg = data.get("msg") if isinstance(data, dict) else str(data)
                raise ModelGenerationError(
                    f"2D 分割失败: {msg}",
                    code=(data.get("code") if isinstance(data, dict) else -1),
                    model_id=new_model_id or "",
                )

        if not new_model_id:
            raise ModelGenerationError(
                "2D 分割未返回 model_id",
                code=-1,
                model_id="",
            )
        return new_model_id

    # ── 4.2 2D 拆分重新编辑 ──────────────────────────────────────────────

    def begin_segment(
        self,
        client_id: str,
        component_label: int,
        *,
        rtx: str,
        view_type: int = SegmentViewType.MAIN,
    ) -> dict:
        """开始拆分：进入分割状态，指定要拆分的部件。

        Args:
            client_id: 分割会话 ID（由 :meth:`open_segment` 返回，或由底层
                ``api.init_segment`` 的 ``reply`` 帧数据中获取）。
            component_label: 要拆分的部件 label。
            rtx: 实际使用人的 RTX。**必填**。
            view_type: 视图类型，使用 :class:`~visvise.models.SegmentViewType` 常量，默认主视图。

        Returns:
            单视图操作结果（``OperatorResult`` 字典）。
        """
        return self.api.begin_segment(
            client_id, component_label, rtx=rtx, view_type=view_type
        )

    def segment_component(
        self,
        client_id: str,
        *,
        rtx: str,
        view_type: int = SegmentViewType.MAIN,
        add_pixels: Optional[list] = None,
        remove_pixels: Optional[list] = None,
        rects: Optional[list] = None,
    ) -> dict:
        """拆分：在分割状态下圈定要拆出的区域（可反复执行）。

        ``add_pixels`` 为正点（前景像素点）、``remove_pixels`` 为负点（背景像素点）、
        ``rects`` 为矩形框，三者共同圈定拆分区域。

        Args:
            client_id: 分割会话 ID。
            rtx: 实际使用人的 RTX。**必填**。
            view_type: 视图类型，使用 :class:`~visvise.models.SegmentViewType` 常量，默认主视图。
            add_pixels: 正点列表，元素为 ``{"x": int, "y": int}``。
            remove_pixels: 负点列表，元素为 ``{"x": int, "y": int}``。
            rects: 矩形框列表，元素为
                ``{"left_top_pixel": {"x": int, "y": int}, "right_bottom_pixel": {"x": int, "y": int}}``。

        Returns:
            单视图操作结果（``OperatorResult`` 字典）。
        """
        return self.api.segment_component(
            client_id,
            rtx=rtx,
            view_type=view_type,
            add_pixels=add_pixels,
            remove_pixels=remove_pixels,
            rects=rects,
        )

    def confirm_segment(
        self,
        client_id: str,
        *,
        rtx: str,
        view_type: int = SegmentViewType.MAIN,
    ) -> dict:
        """确认拆分：固化当前分割结果。

        Args:
            client_id: 分割会话 ID。
            rtx: 实际使用人的 RTX。**必填**。
            view_type: 视图类型，使用 :class:`~visvise.models.SegmentViewType` 常量，默认主视图。

        Returns:
            单视图操作结果（``OperatorResult`` 字典）。
        """
        return self.api.confirm_segment(client_id, rtx=rtx, view_type=view_type)

    def cancel_segment(
        self,
        client_id: str,
        *,
        rtx: str,
        view_type: int = SegmentViewType.MAIN,
    ) -> dict:
        """取消拆分：回退到分割开始前的状态。

        Args:
            client_id: 分割会话 ID。
            rtx: 实际使用人的 RTX。**必填**。
            view_type: 视图类型，使用 :class:`~visvise.models.SegmentViewType` 常量，默认主视图。

        Returns:
            单视图操作结果（``OperatorResult`` 字典）。
        """
        return self.api.cancel_segment(client_id, rtx=rtx, view_type=view_type)

    def merge_component(
        self,
        client_id: str,
        component_labels: list,
        *,
        rtx: str,
        view_type: int = SegmentViewType.MAIN,
    ) -> dict:
        """合并：将多个部件合并为一个连通体。

        Args:
            client_id: 分割会话 ID。
            component_labels: 要合并的部件 label 列表。
            rtx: 实际使用人的 RTX。**必填**。
            view_type: 视图类型，使用 :class:`~visvise.models.SegmentViewType` 常量，默认主视图。

        Returns:
            多视图结果（``MultiViewSegmentResult`` 字典）。
        """
        return self.api.merge_component(
            client_id, component_labels, rtx=rtx, view_type=view_type
        )

    def auto_merge_component(self, client_id: str, *, rtx: str) -> dict:
        """自动合并：自动合并所有相邻的连通体，无需指定 label。

        Args:
            client_id: 分割会话 ID。
            rtx: 实际使用人的 RTX。**必填**。

        Returns:
            多视图结果（``MultiViewSegmentResult`` 字典）。
        """
        return self.api.auto_merge_component(client_id, rtx=rtx)

    def boundary_adjust(
        self,
        client_id: str,
        component_label: int,
        paint_mask: str,
        *,
        rtx: str,
        view_type: int = SegmentViewType.MAIN,
    ) -> dict:
        """修边：通过涂抹区域调整部件边界。

        Args:
            client_id: 分割会话 ID。
            component_label: 要调整边界的部件 label。
            paint_mask: 涂抹区域掩膜的 base64 编码。注意：这是与掩膜尺寸一致的
                **原始单字节数组**（每像素 1 字节，取值 0~255，非 0 表示涂抹）的 base64，
                而非 PNG 图片的 base64。
            rtx: 实际使用人的 RTX。**必填**。
            view_type: 视图类型，使用 :class:`~visvise.models.SegmentViewType` 常量，默认主视图。

        Returns:
            单视图操作结果（``OperatorResult`` 字典）。
        """
        return self.api.boundary_adjust(
            client_id,
            component_label,
            paint_mask,
            rtx=rtx,
            view_type=view_type,
        )

    def rename_component(
        self,
        client_id: str,
        component_label: int,
        new_name: str,
        *,
        rtx: str,
        view_type: int = SegmentViewType.MAIN,
    ) -> dict:
        """部件重命名：重命名指定部件，四视图下同步修改所有视图。

        Args:
            client_id: 分割会话 ID。
            component_label: 要重命名的部件 label。
            new_name: 新名称，最长 20 个字符（60 字节）。
            rtx: 实际使用人的 RTX。**必填**。
            view_type: 视图类型，使用 :class:`~visvise.models.SegmentViewType` 常量，默认主视图。

        Returns:
            多视图结果（``MultiViewSegmentResult`` 字典）。
        """
        return self.api.rename_component(
            client_id, component_label, new_name, rtx=rtx, view_type=view_type
        )

    def save_segment(
        self,
        client_id: str,
        name: str,
        *,
        rtx: str,
        algorithm_model: Optional[str] = None,
        opened_model_id: Optional[str] = None,
    ) -> dict:
        """保存拆分：将当前分割结果持久化为独立的 2D 分割资产（``node_type=14``）。

        Args:
            client_id: 分割会话 ID。
            name: 资产名称，1~100 个字符。
            rtx: 实际使用人的 RTX。**必填**。
            algorithm_model: 可选算法模型名称；未传时自动选择当前账号可用的首个 2D 拆分模型。
            opened_model_id: 二次编辑时打开的原分割资产 ID，用于继承前端传参。

        Returns:
            模型资产信息（``ModelInfo`` 字典），``node_type=14``，可作为图生模任务的
            ``segment_model_id``。

        Raises:
            WeaverError / 子类: 接口错误
        """
        resolved_model = self._resolve_algorithm_model(
            algorithm_model, NodeType.SEGMENT_2D, rtx=rtx
        )
        return self.api.save_segment(
            client_id,
            name,
            resolved_model,
            rtx=rtx,
            opened_model_id=opened_model_id,
        )

    def open_segment(self, model_id: str, *, rtx: str) -> dict:
        """打开已有拆分：打开已保存的分割资产进行二次编辑，返回新的 ``client_id``。

        Args:
            model_id: 分割资产的 model_id（``node_type=14``）。
            rtx: 实际使用人的 RTX。**必填**。

        Returns:
            多视图结果（``MultiViewSegmentResult`` 字典），其中 ``client_id`` 为新的分割会话 ID。
        """
        return self.api.open_segment(model_id, rtx=rtx)

    def regenerate_model(
        self,
        model_id: str,
        *,
        rtx: str,
        params: Optional[dict] = None,
    ) -> None:
        """原地重生成模型资产（仅支持 2UV，``node_type=15`` AUTO_LUV）。

        Args:
            model_id: 待重生成的模型 ID。
            rtx: 实际使用人的 RTX。**必填**。
            params: 可选，重新生成的参数（``TemplateParams`` 字典）。不传则复用该资产
                上次生成的参数。

        Returns:
            None。重生成不返回新的 model_id，原地覆盖，``redo_count`` 递增。
        """
        self.api.regenerate_model(model_id, rtx=rtx, params=params)

    # ── 2.25 图片抠图 ────────────────────────────────────────────────────

    def image_cutout(
        self,
        images: list[FileInput],
        mode: int = ImageCutoutMode.DIRECT,
        *,
        rtx: str,
        boxes: Optional[list[ImageCutoutBoxGroup]] = None,
        polygons: Optional[list[ImageCutoutPolygonGroup]] = None,
        background_color: Optional[str] = None,
    ) -> ImageCutoutResult:
        """图片抠图：上传本地图片并执行抠图（去背景）处理。

        同步接口，只返回处理结果图片，不创建模型资产。

        Args:
            images: 待抠图图片列表，每个元素支持本地路径、VISVISE 平台 COS URL
                或 bytes/BinaryIO；本地与二进制输入由 SDK 自动上传到当前账号的
                COS 目录（服务端只允许访问调用账号自己的文件）。
            mode: 抠图模式，参考 :class:`~visvise.models.ImageCutoutMode`，
                默认 ``DIRECT``（=1，自动抠图，输出透明背景）。
            rtx: 实际使用人的 RTX。**必填**。
            boxes: 按框抠图配置列表（每个元素对应一张图片），仅 ``mode=3``
                （``ImageCutoutMode.BOX``）时需要，与 ``polygons`` 互斥。
            polygons: 按多边形抠图配置列表（每个元素对应一张图片），仅 ``mode=3``
                （``ImageCutoutMode.BOX``）时需要，与 ``boxes`` 互斥。
            background_color: **已废弃**，新协议不再支持指定底色，该参数仅保留
                兼容旧调用，传入非空值会被忽略。

        Returns:
            :class:`~visvise.models.ImageCutoutResult`

        Raises:
            ValueError: ``mode`` 不在 1~3；或 ``mode=3`` 时 ``boxes`` 与 ``polygons``
                未恰好传入其中一个。
            WeaverError / 子类: 上传或接口调用失败。

        .. note::
           抠图为**同步接口**，服务端算法最长可能耗时数分钟，
           请将客户端 ``timeout`` 设为至少 300 秒（默认 30 秒会超时）。
        """
        if background_color:
            logger.warning(
                "image_cutout: background_color 已被新协议废弃，传入值 %r 将被忽略",
                background_color,
            )
        uploaded = [self._resolve_file(img, rtx=rtx) for img in images]
        return self.api.image_cutout(
            uploaded,
            mode,
            rtx=rtx,
            boxes=boxes,
            polygons=polygons,
        )

    # ── 2.26 裸模拆分 ────────────────────────────────────────────────────

    def cond_part_autofit(
        self,
        original_part_mesh_path: FileInput,
        ref_mesh_path: FileInput,
        *,
        rtx: str,
        replace_part_names: Optional[dict[str, str]] = None,
    ) -> CondPartAutofitResult:
        """裸模拆分：将原始模型中的指定部件替换为对应的裸模，输出合并后的模型。

        同步接口，不创建模型资产。输入支持本地路径 / VISVISE 平台 COS URL / bytes，
        本地与二进制输入由 SDK 自动上传到调用账号自己的 COS 目录。

        Args:
            original_part_mesh_path: 原始模型（.obj 等 mesh 文件），必填。
            ref_mesh_path: 参考模型（.obj），必填。
            rtx: 实际使用人的 RTX。**必填**。
            replace_part_names: 可选，部件名 → 裸模文件名映射，
                如 ``{"无头身体裸模": "female_headless.obj"}``；不传则不替换任何部件。

        Returns:
            :class:`~visvise.models.CondPartAutofitResult`

        Raises:
            WeaverError / 子类: 上传或接口错误。

        Note:
            同步处理最长可能需要 5 分钟，请将客户端 ``timeout`` 设为至少 330 秒。
        """
        original_url = self._resolve_file(original_part_mesh_path, rtx=rtx)
        ref_url = self._resolve_file(ref_mesh_path, rtx=rtx)
        return self.api.cond_part_autofit(
            original_part_mesh_path=original_url,
            ref_mesh_path=ref_url,
            replace_part_names=replace_part_names,
            rtx=rtx,
        )

    # ── 2.27 模型自动合并 ────────────────────────────────────────────────

    def model_auto_merge(
        self,
        original_part_mesh_path: FileInput,
        *,
        rtx: str,
        ref_mesh_path: Optional[FileInput] = None,
        support_rotate: bool = False,
    ) -> ModelAutoMergeResult:
        """模型自动合并：将多个部件 mesh 合并为一个完整模型（中模 / 高模）。

        同步接口，不创建模型资产。传入参考模型后，算法会用参考模型补齐原始部件包中
        缺失的部件。

        Args:
            original_part_mesh_path: 部件 mesh 压缩包，必填。支持本地路径、
                VISVISE 平台 COS URL 或 bytes/BinaryIO，本地与二进制输入由 SDK
                自动上传到调用账号自己的 COS 目录。
                注：服务端要求该路径必须以 ``.zip`` 结尾，否则返回 ``120008``；
                SDK 不做此限制。
            rtx: 实际使用人的 RTX。**必填**。
            ref_mesh_path: 可选，参考模型的 obj（本地路径 / COS URL / bytes）；
                传入后算法会用参考模型补齐缺失部件，不传则只做部件合并。
            support_rotate: 可选，是否支持旋转，默认 ``False``。

        Returns:
            :class:`~visvise.models.ModelAutoMergeResult`

        Raises:
            WeaverError / 子类: 上传或接口错误。

        Note:
            同步处理最长可能需要 5 分钟，请将客户端 ``timeout`` 设为至少 330 秒。
        """
        parts_url = self._resolve_file(original_part_mesh_path, rtx=rtx)
        ref_url = (
            self._resolve_file(ref_mesh_path, rtx=rtx) if ref_mesh_path is not None else None
        )
        return self.api.model_auto_merge(
            original_part_mesh_path=parts_url,
            ref_mesh_path=ref_url,
            support_rotate=support_rotate,
            rtx=rtx,
        )
