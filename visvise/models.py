"""
VISVISE Weaver SDK - 数据模型（dataclass）

与 API 文档中的数据结构一一对应。
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any, IO, Optional, Union


# 文件输入类型：本地路径字符串 / bytes 二进制内容 / 文件对象（BinaryIO）
FileInput = Union[str, bytes, IO[bytes]]


# ──────────────────────────────────────────────
# 枚举常量
# ──────────────────────────────────────────────

class NodeType:
    """节点类型枚举 (node_type)"""
    RE_TOPOLOGY = 1       # 重拓扑
    LOD = 2               # LOD
    IMG_TO_3D_HIGH = 3    # 图生3D（高模）
    ANIMATION = 4         # Framing AI 动画生成
    RIGGING = 5           # 骨骼架设
    SKINNING = 6          # 蒙皮
    IMG_TO_360 = 7        # 图生360
    TEXTURE = 8           # 贴图纹理
    UV = 9                # UV 展开
    MESH_REFINE = 10      # 布线优化
    IMG_TO_3D_MID = 11    # 图生3D（中模）
    IMG_TO_POSE = 12      # 图生 Pose
    IMG_TO_3D_LOW = 13    # 图生3D（低模）
    SEGMENT_2D = 14       # 2D 拆分
    AUTO_LUV = 15         # 2UV（重生成 regenerate_model）
    PREPROCESS_2D = 16    # 2D 预处理
    RE_TOPOLOGY_CONNECTED = 19  # 重拓扑-连通体（两段式自研重拓扑的第一段）


class PreprocessType:
    """2D 预处理类型枚举 (preprocess_type)。"""
    STYLIZED = 1          # 风格化
    PATTERNED = 2         # 去花纹


class StyleType:
    """原画风格化类型枚举 (style_type)。"""
    GRAYSCALE = 1         # 灰模风
    PIXEL = 2             # 像素风
    REALISTIC = 3         # 写实风
    CARTOON = 4           # 卡通手办风


class ImageCutoutMode:
    """图片抠图模式枚举 (mode)。"""
    DIRECT = 1        # 自动抠图（输出透明背景）
    SOLID_COLOR = 2   # 自动抠图（纯色底）
    # BOX 自定义区域抠图：服务端要求同时传入 boxes 或 polygons（二者互斥）
    BOX = 3
    REPLACE = 3       # 已废弃，等价于 BOX（仅为向后兼容保留）


class ModelStatus:
    """模型资产状态码"""
    INVALID = 0     # 无效
    PENDING = 1     # 等待生成
    RUNNING = 2     # 生成中
    SUCCESS = 3     # 生成成功
    FAILED = 4      # 生成失败


class FaceType:
    """面数类型枚举 (face_type)"""
    TRIANGLE = 1    # 三角面
    QUAD = 2        # 四边面


class DetailLevel:
    """精细程度枚举 (detail_level)，用于重拓扑"""
    LOW = 1         # 低
    MEDIUM = 2      # 中
    HIGH = 3        # 高


class OutputModelFormat:
    """输出模型格式枚举 (output_model_format)"""
    FBX = "fbx"
    OBJ = "obj"
    GLB = "glb"
    BVH = "bvh"


class MeshRefineMode:
    """布线优化模式枚举 (mode)"""
    OPTIMIZE = 1    # 布线优化
    DENSIFY = 2     # 布线加密


class SegmentSplitType:
    """2D 拆分方式枚举 (split_type)"""
    FRONT_VIEW = 1  # 生成正视图拆分（默认）
    FOUR_VIEW = 2   # 生成四视图拆分




class SegmentViewType:
    """2D 拆分重新编辑的视图类型枚举 (view_type)"""
    MAIN = 0        # 主视图（front，默认）
    LEFT = 1        # 左视图
    RIGHT = 2       # 右视图
    BACK = 3        # 背视图


class ImageGen360Style:
    """图生 360 风格枚举 (style)。

    仅 VISVISE 自研模型支持；服务端只接受以下固定值，传其它自定义值会被服务端拒绝。
    不传则不做风格转换。
    """
    GRAY_MODEL = "灰模"
    PHOTOREAL = "超写实"
    Q_TOON = "Q版卡通"
    PIXEL = "像素风格"

    @classmethod
    def values(cls) -> tuple[str, ...]:
        return (cls.GRAY_MODEL, cls.PHOTOREAL, cls.Q_TOON, cls.PIXEL)


# ──────────────────────────────────────────────
# 公共请求结构
# ──────────────────────────────────────────────

@dataclass
class View:
    """多视图结构"""
    main_view: str
    back_view: Optional[str] = None
    left_view: Optional[str] = None
    right_view: Optional[str] = None
    top_view: Optional[str] = None
    bottom_view: Optional[str] = None

    def to_dict(self) -> dict:
        d: dict = {"main_view": self.main_view}
        if self.back_view:
            d["back_view"] = self.back_view
        if self.left_view:
            d["left_view"] = self.left_view
        if self.right_view:
            d["right_view"] = self.right_view
        if self.top_view:
            d["top_view"] = self.top_view
        if self.bottom_view:
            d["bottom_view"] = self.bottom_view
        return d


@dataclass
class StyleParam:
    """风格化结果参数，用于保存 2D 预处理资产。"""
    style_type: int
    result_image: str

    def to_dict(self) -> dict:
        return {
            "style_type": self.style_type,
            "result_image": self.result_image,
        }


@dataclass
class RemovePatternParam:
    """去花纹结果参数，用于保存 2D 预处理资产。"""
    result_image: str

    def to_dict(self) -> dict:
        return {"result_image": self.result_image}


@dataclass
class ImageGen360ExtraReference:
    """图生 360 - 参考图。

    Attributes:
        path: 参考图文件，支持本地路径 / VISVISE 平台 COS URL / bytes / BinaryIO，
            ``gen_360`` 会自动上传到当前账号的 COS 目录。
        prompt: 参考图说明（可选）。
    """
    path: FileInput
    prompt: str = ""


@dataclass
class ImageGen360RevisionViews:
    """图生 360 - 续改参数中的视图（四视图：主 / 背 / 左 / 右）。

    各视图支持本地路径 / VISVISE 平台 COS URL / bytes / BinaryIO，
    ``gen_360`` 会自动上传到当前账号的 COS 目录；为空则该视图不下发。
    """
    main_view: Optional[FileInput] = None
    back_view: Optional[FileInput] = None
    left_view: Optional[FileInput] = None
    right_view: Optional[FileInput] = None


@dataclass
class ImageGen360Revision:
    """图生 360 - 续改参数。

    Attributes:
        caption: 上一次返回的 caption 全文（原样回传）。
        prompt: 本次修改指令。
        views: 本次续改使用的视图（四视图，可选）。
    """
    caption: str = ""
    prompt: str = ""
    views: Optional[ImageGen360RevisionViews] = None


@dataclass
class ReduceFace:
    """LOD 单级减面配置"""
    reduce_level: int
    reduce_percent: int
    face_type: int  # 1:三角面 2:四边面
    face_num: Optional[int] = None          # 保面面数
    face_tab: Optional[int] = None          # 保面Tab切换, 0-按比例, 1-按面数

    def to_dict(self) -> dict:
        d: dict = {
            "reduce_level": self.reduce_level,
            "reduce_percent": self.reduce_percent,
            "face_type": self.face_type,
        }
        if self.face_num is not None:
            d["face_num"] = self.face_num
        if self.face_tab is not None:
            d["face_tab"] = self.face_tab
        return d


@dataclass
class MotionConstraintPoint:
    """文生动画：单段的位移控制点（text-to-motion 1.5）。

    Attributes:
        frame: 帧号，须小于该段的 ``num_frames``；与 ``duration`` 不能同时为空，
            同时提供时以 ``frame`` 为准。
        duration: 时长（秒），须小于该段的 ``duration``。
        x: X 位移。
        z: Z 位移。
    """
    x: float
    z: float
    frame: Optional[int] = None
    duration: Optional[float] = None

    def to_dict(self) -> dict:
        """to_dict 转换为服务端字段格式，忽略未设置的可选字段。"""
        d: dict = {"x": self.x, "z": self.z}
        if self.frame is not None:
            d["frame"] = self.frame
        if self.duration is not None:
            d["duration"] = self.duration
        return d


@dataclass
class MotionConstraintHeading:
    """文生动画：单段的朝向控制点（text-to-motion 1.5）。

    Attributes:
        frame: 帧号，须小于该段的 ``num_frames``；与 ``duration`` 不能同时为空，
            同时提供时以 ``frame`` 为准。
        duration: 时长（秒），须小于该段的 ``duration``。
        yaw: 朝向角（度），0 指向 Z+，转向 X+ 为正，可为负，-180 与 180 等价。
    """
    yaw: float
    frame: Optional[int] = None
    duration: Optional[float] = None

    def to_dict(self) -> dict:
        """to_dict 转换为服务端字段格式，忽略未设置的可选字段。"""
        d: dict = {"yaw": self.yaw}
        if self.frame is not None:
            d["frame"] = self.frame
        if self.duration is not None:
            d["duration"] = self.duration
        return d


@dataclass
class MotionConstraintPose:
    """文生动画：单段的 pose 控制点（text-to-motion 1.5）。

    Attributes:
        pose_idx: 使用的 pose 来自 ``pose_model_url`` 文件中的第 ``pose_idx`` 帧。
        frame: 帧号，须小于该段的 ``num_frames``；与 ``duration`` 不能同时为空，
            同时提供时以 ``frame`` 为准。
        duration: 时长（秒），须小于该段的 ``duration``。
    """
    pose_idx: int
    frame: Optional[int] = None
    duration: Optional[float] = None

    def to_dict(self) -> dict:
        """to_dict 转换为服务端字段格式，忽略未设置的可选字段。"""
        d: dict = {"pose_idx": self.pose_idx}
        if self.frame is not None:
            d["frame"] = self.frame
        if self.duration is not None:
            d["duration"] = self.duration
        return d


@dataclass
class MotionConstraints:
    """文生动画：单段的运动约束（位移 / 朝向 / pose 控制点），仅文生动画 1.5 支持。

    Attributes:
        points: 该段位移控制点列表。
        headings: 该段朝向控制点列表。
        poses: 该段 pose 约束点列表。
    """
    points: list[MotionConstraintPoint] = field(default_factory=list)
    headings: list[MotionConstraintHeading] = field(default_factory=list)
    poses: list[MotionConstraintPose] = field(default_factory=list)

    def to_dict(self) -> dict:
        """to_dict 转换为服务端字段格式，忽略为空的控制点列表。"""
        d: dict = {}
        if self.points:
            d["points"] = [p.to_dict() for p in self.points]
        if self.headings:
            d["headings"] = [h.to_dict() for h in self.headings]
        if self.poses:
            d["poses"] = [p.to_dict() for p in self.poses]
        return d


@dataclass
class MotionSegment:
    """文生动画时间轴动作段（多段提示词 segments 的单个元素）。

    与 API 文档中的 ``MotionSegment`` 结构一一对应：

    * ``text``：该段动作描述（必填）。
    * ``num_frames`` / ``duration``：该段时长，二者必须传一个（二选一，
      同时提供时以 ``num_frames`` 为准）。
    * ``overlap_frames_with_prev`` / ``overlap_duration_with_prev``：
      与上一段之间的过渡（第 1 段无需传）。
    * ``constraints``：该段的运动约束（位移 / 朝向 / pose 控制点），
      仅文生动画 1.5 支持。

    ``index``（段序号）为服务端内部字段，由服务端按数组顺序生成，SDK 不暴露。
    """
    text: str
    num_frames: Optional[int] = None
    duration: Optional[float] = None
    overlap_frames_with_prev: Optional[int] = None
    overlap_duration_with_prev: Optional[float] = None
    constraints: Optional[MotionConstraints] = None

    def to_dict(self) -> dict:
        """to_dict 转换为服务端字段格式，忽略未设置的可选字段。"""
        d: dict = {"text": self.text}
        if self.num_frames is not None:
            d["num_frames"] = self.num_frames
        if self.duration is not None:
            d["duration"] = self.duration
        if self.overlap_frames_with_prev is not None:
            d["overlap_frames_with_prev"] = self.overlap_frames_with_prev
        if self.overlap_duration_with_prev is not None:
            d["overlap_duration_with_prev"] = self.overlap_duration_with_prev
        if self.constraints is not None:
            d["constraints"] = self.constraints.to_dict()
        return d


# ──────────────────────────────────────────────
# 图片抠图（image_cutout）区域配置
# ──────────────────────────────────────────────


@dataclass
class ImageCutoutPoint:
    """抠图顶点坐标（原图像素坐标，原点在图片左上角，支持整数或小数）。"""
    x: float
    y: float

    def to_dict(self) -> dict:
        """to_dict 转换为服务端字段格式。"""
        return {"x": self.x, "y": self.y}


@dataclass
class ImageCutoutBox:
    """抠图矩形框。

    Attributes:
        type: 框类型，``keep`` 保留 / ``remove`` 去除。
        name: 框名称，如 ``main product``。
        category: 框分类，如 ``subject``。
        box: 框坐标 ``[x1, y1, x2, y2]``（左上角与右下角）。
    """
    type: str
    box: list[int]
    name: str = ""
    category: str = ""

    def to_dict(self) -> dict:
        """to_dict 转换为服务端字段格式，忽略未设置的可选字段。"""
        d: dict = {"type": self.type, "box": list(self.box)}
        if self.name:
            d["name"] = self.name
        if self.category:
            d["category"] = self.category
        return d


@dataclass
class ImageCutoutBoxGroup:
    """单张图片的矩形框抠图配置。

    Attributes:
        index: 对应 ``image_list`` 的图片下标，从 0 开始。
        coord_type: 坐标类型，如 ``pixel``。
        material_type: 材质类型，如 ``opaque``。
        boxes: 该图片的抠图框列表。
    """
    index: int
    boxes: list[ImageCutoutBox] = field(default_factory=list)
    coord_type: str = ""
    material_type: str = ""

    def to_dict(self) -> dict:
        """to_dict 转换为服务端字段格式，忽略未设置的可选字段。"""
        d: dict = {"index": self.index, "boxes": [b.to_dict() for b in self.boxes]}
        if self.coord_type:
            d["coord_type"] = self.coord_type
        if self.material_type:
            d["material_type"] = self.material_type
        return d


@dataclass
class ImageCutoutPolygon:
    """抠图多边形。

    Attributes:
        outer: 外轮廓闭合顶点列表，至少 3 个。
        holes: 主体内部镂空洞（二维数组）：外层数组表示多个洞，
            内层数组表示单个洞的顶点列表。
    """
    outer: list[ImageCutoutPoint] = field(default_factory=list)
    holes: list[list[ImageCutoutPoint]] = field(default_factory=list)

    def to_dict(self) -> dict:
        """to_dict 转换为服务端字段格式，忽略为空的镂空洞列表。"""
        d: dict = {"outer": [p.to_dict() for p in self.outer]}
        if self.holes:
            d["holes"] = [[p.to_dict() for p in hole] for hole in self.holes]
        return d


@dataclass
class ImageCutoutPolygonGroup:
    """单张图片的多边形抠图配置。

    Attributes:
        index: 对应 ``image_list`` 的图片下标，从 0 开始。
        material_type: 材质类型，``opaque`` 不透明主体（默认）/
            ``transparent`` 透明半透明发光主体。
        mode: 单图路由模式，``complex`` 模型精细抠图（默认）/ ``low_poly`` 多边形栅格化。
        polygons: 主体前景多边形列表，多个多边形取并集；传空数组时输出全透明图。
        exclude: 全局干扰物剔除区域列表（如支架、水印），每个元素为该区域的顶点数组。
    """
    index: int
    polygons: list[ImageCutoutPolygon] = field(default_factory=list)
    material_type: str = ""
    mode: str = ""
    exclude: list[list[ImageCutoutPoint]] = field(default_factory=list)

    def to_dict(self) -> dict:
        """to_dict 转换为服务端字段格式，忽略未设置的可选字段。"""
        d: dict = {"index": self.index}
        if self.material_type:
            d["material_type"] = self.material_type
        if self.mode:
            d["mode"] = self.mode
        if self.polygons:
            d["polygons"] = [p.to_dict() for p in self.polygons]
        if self.exclude:
            d["exclude"] = [[p.to_dict() for p in area] for area in self.exclude]
        return d


# ──────────────────────────────────────────────
# 响应数据结构
# ──────────────────────────────────────────────


class _DictAccessMixin:
    """让 dataclass 同时支持 ``obj["field"]`` 风格访问，兼容 API 文档示例写法。"""

    def __getitem__(self, key: str) -> Any:
        """按字段名取值，等价于 ``obj.field``；字段不存在时抛 KeyError。"""
        if key in {f.name for f in dataclasses.fields(self)}:
            return getattr(self, key)
        raise KeyError(key)

    def get(self, key: str, default: Any = None) -> Any:
        """按字段名取值，字段不存在时返回 default。"""
        if key in {f.name for f in dataclasses.fields(self)}:
            return getattr(self, key)
        return default


@dataclass
class CosCred:
    """COS 临时凭证"""
    tmp_secret_id: str
    tmp_secret_key: str
    session_token: str


@dataclass
class GetCosCredResult:
    """get_cos_cred 接口响应"""
    cred: CosCred
    start_time: int
    expired_time: int
    bucket: str
    region: str
    path_prefix: str

    @classmethod
    def from_dict(cls, d: dict) -> "GetCosCredResult":
        cred_d = d["cred"]
        return cls(
            cred=CosCred(
                tmp_secret_id=cred_d["tmp_secret_id"],
                tmp_secret_key=cred_d["tmp_secret_key"],
                session_token=cred_d["session_token"],
            ),
            start_time=d["start_time"],
            expired_time=d["expired_time"],
            bucket=d["bucket"],
            region=d["region"],
            path_prefix=d["path_prefix"],
        )


@dataclass
class UserQuota:
    """get_user_quota 接口响应"""
    model_quota: int
    animation_quota: int
    server_ts: int
    image_processing_quota: int = 0

    @classmethod
    def from_dict(cls, d: dict) -> "UserQuota":
        return cls(
            model_quota=d["model_quota"],
            animation_quota=d["animation_quota"],
            server_ts=d["server_ts"],
            image_processing_quota=d.get("image_processing_quota", 0),
        )


@dataclass
class ImageCutoutResult(_DictAccessMixin):
    """image_cutout 接口响应（图片抠图结果）。"""

    image_list: list[str] = field(default_factory=list)
    # 抠图结果图片的 COS URL 列表（带临时签名，24h 有效），按输入图片顺序返回
    # Deprecated: 新协议已废弃 background_color，该字段恒为空字符串
    background_color: str = ""

    @classmethod
    def from_dict(cls, d: dict) -> "ImageCutoutResult":
        """from_dict 从接口响应字典构造 ImageCutoutResult。"""
        return cls(
            image_list=list(d.get("image_list", [])),
            background_color=d.get("background_color", ""),
        )


@dataclass
class SaveRTPConnectedResult(_DictAccessMixin):
    """save_rtp_connected 接口响应（保存重拓扑-连通体产物）。

    * ``model_id``：新建的 rtp-连通体资产 ID（node_type=19，status=3），
      作为第二段「重拓扑」（node_type=1）的 parent_model_id 使用
    """

    model_id: str = ""

    @classmethod
    def from_dict(cls, d: dict) -> "SaveRTPConnectedResult":
        """from_dict 从接口响应字典构造 SaveRTPConnectedResult。"""
        return cls(model_id=d.get("model_id", ""))


@dataclass
class FailedReason:
    """生成失败原因"""
    code: int
    reason: str
    real_reason: str = ""

    @classmethod
    def from_dict(cls, d: dict) -> "FailedReason":
        return cls(
            code=d.get("code", -1),
            reason=d.get("reason", ""),
            real_reason=d.get("real_reason", ""),
        )


@dataclass
class FeedbackItem:
    """单条反馈"""
    result_index: int = 0      # 结果索引，普通节点为 1，文生动画节点为 1~4
    feedback_type: int = 0     # 反馈类型：0=未反馈，1=满意，2=不满意
    tags: list[str] = field(default_factory=list)  # 问题标签列表
    content: str = ""          # 反馈文字描述

    @classmethod
    def from_dict(cls, d: dict) -> "FeedbackItem":
        return cls(
            result_index=d.get("result_index", 0),
            feedback_type=d.get("feedback_type", 0),
            tags=d.get("tags", []),
            content=d.get("content", ""),
        )


@dataclass
class LODFile:
    """单个 LOD 级别输出"""
    reduce_level: int
    download_url: str
    preview_img: str = ""
    # 候选标识 version1/version2/...，按算法返回的原始次序编号；
    # 与 LODOutput.qc_best_version 对应，用于定位质检选中了哪个候选
    version: str = ""

    @classmethod
    def from_dict(cls, d: dict) -> "LODFile":
        return cls(
            reduce_level=d.get("reduce_level", 0),
            download_url=d.get("download_url", ""),
            preview_img=d.get("preview_img", ""),
            version=d.get("version", ""),
        )


@dataclass
class LODOutput:
    """LOD 输出文件集合"""
    lod_files: list[LODFile] = field(default_factory=list)
    zip_file: str = ""
    del_times: int = 0
    del_card_indexs: list[int] = field(default_factory=list)
    # 以下为 LOD 质检择优（enable_qc=true）时的结果字段，未开启质检时均为空
    # 空=未开启质检 / completed=全部候选出分 / partial=部分候选出分 /
    # failed=质检跑了但无候选出分 / call_failed=质检服务没调通
    qc_status: str = ""
    # 质检选中的最优候选 version，可用 LODFile.version 比对定位；兜底时为空
    qc_best_version: str = ""
    # 质检选中的单个候选（算法侧产物，实测为只含该候选的 zip）；兜底时为第一个候选
    qc_file: str = ""

    @classmethod
    def from_dict(cls, d: dict) -> "LODOutput":
        return cls(
            lod_files=[LODFile.from_dict(f) for f in d.get("lod_files", [])],
            zip_file=d.get("zip_file", ""),
            del_times=d.get("del_times", 0),
            del_card_indexs=d.get("del_card_indexs", []),
            qc_status=d.get("qc_status", ""),
            qc_best_version=d.get("qc_best_version", ""),
            qc_file=d.get("qc_file", ""),
        )


@dataclass
class ImageGen360Output:
    """图生360 输出结果"""
    output_view: Optional[View] = None
    horizontal_view_video: str = ""
    vertical_view_video: str = ""
    horizontal_view_video_frames: str = ""

    @classmethod
    def from_dict(cls, d: dict) -> "ImageGen360Output":
        """from_dict 从接口响应字典构造 ImageGen360Output。"""
        ov = d.get("output_view")
        # 显式取 View 已知的 6 个字段，忽略服务端可能多返回的 front_* 等 key
        output_view = View(
            main_view=ov.get("main_view", ""),
            back_view=ov.get("back_view", ""),
            left_view=ov.get("left_view", ""),
            right_view=ov.get("right_view", ""),
            top_view=ov.get("top_view", ""),
            bottom_view=ov.get("bottom_view", ""),
        ) if ov else None
        return cls(
            output_view=output_view,
            horizontal_view_video=d.get("horizontal_view_video", ""),
            vertical_view_video=d.get("vertical_view_video", ""),
            horizontal_view_video_frames=d.get("horizontal_view_video_frames", ""),
        )


@dataclass
class Text2Motion:
    """文生动画单条输出"""
    output_model: str = ""
    preview_img: str = ""

    @classmethod
    def from_dict(cls, d: dict) -> "Text2Motion":
        return cls(
            output_model=d.get("output_model", ""),
            preview_img=d.get("preview_img", ""),
        )


@dataclass
class FramingAIOutput:
    """Framing AI 的输出结果"""
    text2_motion_result: list[Text2Motion] = field(default_factory=list)
    rewrite_prompts: list[str] = field(default_factory=list)
    rewrite_applied: bool = False

    @classmethod
    def from_dict(cls, d: dict) -> "FramingAIOutput":
        return cls(
            text2_motion_result=[
                Text2Motion.from_dict(m) for m in d.get("text2_motion_result", [])
            ],
            rewrite_prompts=d.get("rewrite_prompts", []),
            rewrite_applied=d.get("rewrite_applied", False),
        )


@dataclass
class SegmentComponent:
    """2D 拆分部件"""
    label: int = 0                  # 连通体 label，可用于单部件生成
    color: str = ""                 # 颜色，如 "#b9f75e"
    name: str = ""                  # 部件名

    @classmethod
    def from_dict(cls, d: dict) -> "SegmentComponent":
        return cls(
            label=d.get("label", 0),
            color=d.get("color", ""),
            name=d.get("name", ""),
        )


@dataclass
class SegmentViewData:
    """2D 拆分单视图分割数据"""
    components: list[SegmentComponent] = field(default_factory=list)  # 部件列表
    shape: list[int] = field(default_factory=list)                    # mask 图尺寸 [H, W]
    data_path: str = ""                                               # .npz 文件 COS URL（预签名 24h）
    mask_image_path: str = ""                                         # 灰度 mask PNG COS URL（预签名 24h）

    @classmethod
    def from_dict(cls, d: dict) -> "SegmentViewData":
        return cls(
            components=[SegmentComponent.from_dict(c) for c in d.get("components", [])],
            shape=list(d.get("shape", [])),
            data_path=d.get("data_path", ""),
            mask_image_path=d.get("mask_image_path", ""),
        )


@dataclass
class SegmentColorImgs:
    """2D 拆分各视图彩色预览图（均为 COS 预签名 URL，24h 有效）"""
    main_view: str = ""
    back_view: str = ""
    left_view: str = ""
    right_view: str = ""
    top_view: str = ""
    bottom_view: str = ""


@dataclass
class SegmentOutput:
    """2D 拆分产物，仅 node_type=14 的资产有值。

    各视图按实际参与拆分的情况填充：正视图必有；顶 / 底仅在 skip_360_preprocess=True
    且传入了对应视图时才有值。
    """
    main_view: Optional[SegmentViewData] = None
    left_view: Optional[SegmentViewData] = None
    right_view: Optional[SegmentViewData] = None
    back_view: Optional[SegmentViewData] = None
    top_view: Optional[SegmentViewData] = None
    bottom_view: Optional[SegmentViewData] = None
    origin_view: Optional[View] = None                    # 送算法的原始视图
    color_imgs: Optional[SegmentColorImgs] = None         # 各视图彩色预览图
    zip_path: str = ""                                    # 算法拆分产物 zip（预签名 24h）

    @classmethod
    def from_dict(cls, d: dict) -> "SegmentOutput":
        def _view(key: str) -> Optional[SegmentViewData]:
            v = d.get(key)
            return SegmentViewData.from_dict(v) if v else None

        ov = d.get("origin_view")
        ci = d.get("color_imgs")
        return cls(
            main_view=_view("main_view"),
            left_view=_view("left_view"),
            right_view=_view("right_view"),
            back_view=_view("back_view"),
            top_view=_view("top_view"),
            bottom_view=_view("bottom_view"),
            origin_view=View(
                main_view=ov.get("main_view", ""),
                back_view=ov.get("back_view", ""),
                left_view=ov.get("left_view", ""),
                right_view=ov.get("right_view", ""),
                top_view=ov.get("top_view", ""),
                bottom_view=ov.get("bottom_view", ""),
            ) if ov else None,
            color_imgs=SegmentColorImgs(
                main_view=ci.get("main_view", ""),
                back_view=ci.get("back_view", ""),
                left_view=ci.get("left_view", ""),
                right_view=ci.get("right_view", ""),
                top_view=ci.get("top_view", ""),
                bottom_view=ci.get("bottom_view", ""),
            ) if ci else None,
            zip_path=d.get("zip_path", ""),
        )


@dataclass
class ModelInfo:
    """模型资产信息（拉取模型资产列表响应）"""
    model_id: str
    name: str
    status: int
    node_type: int
    create_ts: int = 0
    create_user: str = ""
    preview_img: str = ""
    output_model: str = ""
    input_model: str = ""
    input_video: str = ""
    time_cost: int = 0
    remaining_time: int = 0
    wait_time: int = 0
    failed_reason: Optional[FailedReason] = None
    lod_output: Optional[LODOutput] = None
    image_gen_360_output: Optional[ImageGen360Output] = None
    framing_ai_output: Optional[FramingAIOutput] = None
    segment_output: Optional[SegmentOutput] = None  # 2D 拆分产物，仅 node_type=14 有值
    params: Optional[dict] = None       # 原始生成参数（TemplateParams）
    input_view: Optional[dict] = None   # 原始输入视图
    algorithm_model: str = ""           # 使用的算法模型名
    parent_model_id: str = ""           # 父模型ID
    works_id: str = ""                  # 作品ID
    preview_model: str = ""             # 预览用的模型
    feedbacks: list[FeedbackItem] = field(default_factory=list)  # 反馈详情列表
    model_type: int = 0                 # 模型类型（Model3DType）
    rewrite_prompts: list[str] = field(default_factory=list)  # Rewrite 改写后的各段文本

    @property
    def is_success(self) -> bool:
        return self.status == ModelStatus.SUCCESS

    @property
    def is_failed(self) -> bool:
        return self.status == ModelStatus.FAILED

    @property
    def is_pending(self) -> bool:
        return self.status in (ModelStatus.PENDING, ModelStatus.RUNNING)

    @classmethod
    def from_dict(cls, d: dict) -> "ModelInfo":
        fr = d.get("failed_reason")
        lod = d.get("lod_output")
        i360 = d.get("image_gen_360_output")
        fai = d.get("framing_ai_output")
        return cls(
            model_id=d.get("model_id", ""),
            name=d.get("name", ""),
            status=d.get("status", 0),
            node_type=d.get("node_type", 0),
            create_ts=d.get("create_ts", 0),
            create_user=d.get("create_user", ""),
            preview_img=d.get("preview_img", ""),
            output_model=d.get("output_model", ""),
            input_model=d.get("input_model", ""),
            input_video=d.get("input_video", ""),
            time_cost=d.get("time_cost", 0),
            remaining_time=d.get("remaining_time", 0),
            wait_time=d.get("wait_time", 0),
            failed_reason=FailedReason.from_dict(fr) if fr else None,
            lod_output=LODOutput.from_dict(lod) if lod else None,
            image_gen_360_output=ImageGen360Output.from_dict(i360) if i360 else None,
            framing_ai_output=FramingAIOutput.from_dict(fai) if fai else None,
            segment_output=SegmentOutput.from_dict(d["segment_output"])
            if d.get("segment_output")
            else None,
            params=d.get("params"),
            input_view=d.get("input_view"),
            algorithm_model=d.get("algorithm_model", ""),
            parent_model_id=d.get("parent_model_id", ""),
            works_id=d.get("works_id", ""),
            preview_model=d.get("preview_model", ""),
            feedbacks=[FeedbackItem.from_dict(f) for f in d.get("feedbacks", [])],
            model_type=d.get("model_type", 0),
            rewrite_prompts=d.get("rewrite_prompts", []),
        )


# ──────────────────────────────────────────────
# 裸模拆分 / 模型自动合并（同步接口，不创建模型资产）
# ──────────────────────────────────────────────


@dataclass
class CondPartAutofitResult(_DictAccessMixin):
    """裸模拆分接口响应（cond_part_autofit）。

    * ``output_obj_path``：拆分合并后 obj 的 COS 路径（带临时签名，24h 有效）
    * ``background_color``：最终使用的底色（英文色名），算法未返回时为空字符串
    """

    output_obj_path: str = ""
    background_color: str = ""

    @classmethod
    def from_dict(cls, d: dict) -> "CondPartAutofitResult":
        """从接口响应的 data 字段构造结果对象。"""
        return cls(
            output_obj_path=d.get("output_obj_path", ""),
            background_color=d.get("background_color", ""),
        )


@dataclass
class ModelAutoMergeResult(_DictAccessMixin):
    """模型自动合并接口响应（model_auto_merge）。

    * ``output_obj_path``：合并后模型的 COS 路径（带临时签名，24h 有效）
    * ``elapsed_time``：算法耗时（秒）
    * ``ref_filled_parts``：参考模型补齐的部件名列表
    * ``part_bbox_iou``：部件名 → 该部件与参考部件的 bbox IoU
    * ``mean_bbox_iou``：所有部件的平均 bbox IoU
    """

    output_obj_path: str = ""
    elapsed_time: float = 0.0
    ref_filled_parts: list[str] = field(default_factory=list)
    part_bbox_iou: dict[str, float] = field(default_factory=dict)
    mean_bbox_iou: float = 0.0

    @classmethod
    def from_dict(cls, d: dict) -> "ModelAutoMergeResult":
        """从接口响应的 data 字段构造结果对象。"""
        return cls(
            output_obj_path=d.get("output_obj_path", ""),
            elapsed_time=d.get("elapsed_time", 0.0),
            ref_filled_parts=list(d.get("ref_filled_parts", [])),
            part_bbox_iou=dict(d.get("part_bbox_iou", {})),
            mean_bbox_iou=d.get("mean_bbox_iou", 0.0),
        )
