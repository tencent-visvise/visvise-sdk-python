"""
VISVISE Weaver Python SDK

Usage::

    from visvise import VisviseClient

    client = VisviseClient(app_id="...", secret_key="...")
    model_id = client.gen_360("character.png", algorithm_model="hunyuan3D-MultiView-v3.0")
    model = client.wait_model(model_id)
    print(model.output_model)
"""

from .client import VisviseClient
from .http import Environment
from .exceptions import (
    ModelGenerationError,
    NetworkError,
    PermissionDeniedError,
    PollingTimeoutError,
    QuotaExceededError,
    RateLimitError,
    SignatureError,
    SignatureExpiredError,
    WeaverError,
)
from .models import (
    CondPartAutofitResult,
    DetailLevel,
    FaceType,
    FileInput,
    FramingAIOutput,
    GetCosCredResult,
    ImageCutoutBox,
    ImageCutoutBoxGroup,
    ImageCutoutMode,
    ImageCutoutPoint,
    ImageCutoutPolygon,
    ImageCutoutPolygonGroup,
    ImageCutoutResult,
    ImageGen360ExtraReference,
    ImageGen360Output,
    ImageGen360Revision,
    ImageGen360RevisionViews,
    ImageGen360Style,
    MeshRefineMode,
    ModelAutoMergeResult,
    ModelInfo,
    ModelStatus,
    MotionConstraintHeading,
    MotionConstraintPoint,
    MotionConstraintPose,
    MotionConstraints,
    MotionSegment,
    NodeType,
    OutputModelFormat,
    SaveRTPConnectedResult,
    SegmentOutput,
    SegmentViewData,
    SegmentComponent,
    SegmentColorImgs,
    ReduceFace,
    SegmentSplitType,
    SegmentViewType,
    StyleParam,
    StyleType,
    PreprocessType,
    RemovePatternParam,
    Text2Motion,
    UserQuota,
    View,
)

__version__ = "1.2.6"
__all__ = [
    "VisviseClient",
    "FileInput",
    "Environment",
    # exceptions
    "WeaverError",
    "NetworkError",
    "SignatureError",
    "SignatureExpiredError",
    "PermissionDeniedError",
    "QuotaExceededError",
    "RateLimitError",
    "ModelGenerationError",
    "PollingTimeoutError",
    # models & enums
    "ModelInfo",
    "ModelStatus",
    "NodeType",
    "FaceType",
    "DetailLevel",
    "OutputModelFormat",
    "MeshRefineMode",
    "SegmentSplitType",
    "SegmentViewType",
    "ImageGen360Style",
    "PreprocessType",
    "StyleType",
    "StyleParam",
    "RemovePatternParam",
    "View",
    "ReduceFace",
    "MotionSegment",
    "MotionConstraints",
    "MotionConstraintPoint",
    "MotionConstraintHeading",
    "MotionConstraintPose",
    "UserQuota",
    "GetCosCredResult",
    "ImageGen360Output",
    "FramingAIOutput",
    "Text2Motion",
    # 2D 拆分产物
    "SegmentOutput",
    "SegmentViewData",
    "SegmentComponent",
    "SegmentColorImgs",
    # 图片抠图
    "ImageCutoutMode",
    "ImageCutoutResult",
    "ImageCutoutPoint",
    "ImageCutoutBox",
    "ImageCutoutBoxGroup",
    "ImageCutoutPolygon",
    "ImageCutoutPolygonGroup",
    # 裸模拆分 / 模型自动合并
    "CondPartAutofitResult",
    "ModelAutoMergeResult",
    # 图生360 可选参数
    "ImageGen360ExtraReference",
    "ImageGen360Revision",
    "ImageGen360RevisionViews",
    # 重拓扑-连通体
    "SaveRTPConnectedResult",
]
