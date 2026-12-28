"""
Example: image_cutout —— 图片抠图（去背景）。

同步接口：只返回处理结果图片，不创建模型资产。
抠图为同步处理，服务端算法最长可能耗时数分钟，请把客户端 timeout 调大（这里用 300 秒）。
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from visvise import (
    Environment,
    ImageCutoutBox,
    ImageCutoutBoxGroup,
    ImageCutoutMode,
    ImageCutoutPoint,
    ImageCutoutPolygon,
    ImageCutoutPolygonGroup,
    VisviseClient,
)

APP_ID     = os.environ["VISVISE_APP_ID"]
SECRET_KEY = os.environ["VISVISE_SECRET_KEY"]
RTX        = os.environ["VISVISE_RTX"]
ENV        = os.environ.get("VISVISE_ENV", "prod")
ENV_MAP    = {"prod": Environment.PROD, "test": Environment.TEST, "dev": Environment.DEV}

ASSETS = Path(__file__).parent / "assets"

# 抠图为同步接口，算法最长可能耗时数分钟，超时需放大
CUTOUT_TIMEOUT = 300


def main():
    client = VisviseClient(APP_ID, SECRET_KEY, env=ENV_MAP[ENV], timeout=CUTOUT_TIMEOUT)

    # ① 默认模式（mode 省略 = 1，自动抠图，输出透明背景）
    print("[image_cutout] 开始自动抠图...")
    result = client.image_cutout(
        [str(ASSETS / "main_view.png")],
        rtx=RTX,
    )
    print("[image_cutout] 自动抠图完成")
    for url in result.image_list:
        print(f"  {url}")

    # ② 纯色底抠图（mode=2），可一次传多张图片
    print("[image_cutout] 开始纯色底抠图...")
    solid = client.image_cutout(
        [
            str(ASSETS / "main_view.png"),
            str(ASSETS / "back_view.png"),
        ],
        mode=ImageCutoutMode.SOLID_COLOR,
        rtx=RTX,
    )
    print("[image_cutout] 纯色底抠图完成")
    for url in solid.image_list:
        print(f"  {url}")

    # ③ 自定义区域抠图（mode=3）：按多边形指定主体前景
    print("[image_cutout] 开始多边形抠图...")
    polygons = [
        ImageCutoutPolygonGroup(
            index=0,                                  # 对应 image_list 的图片下标
            material_type="opaque",                   # 不透明主体
            mode="low_poly",                          # 多边形栅格化
            polygons=[
                ImageCutoutPolygon(
                    outer=[
                        ImageCutoutPoint(x=10, y=10),
                        ImageCutoutPoint(x=200, y=10),
                        ImageCutoutPoint(x=200, y=300),
                        ImageCutoutPoint(x=10, y=300),
                    ],
                ),
            ],
        ),
    ]
    boxed = client.image_cutout(
        [str(ASSETS / "main_view.png")],
        mode=ImageCutoutMode.BOX,
        polygons=polygons,
        rtx=RTX,
    )
    print("[image_cutout] 多边形抠图完成")
    for url in boxed.image_list:
        print(f"  {url}")

    # ④ 自定义区域抠图（mode=3）：按矩形框指定保留 / 去除区域
    #    注意：boxes 与 polygons 互斥，一次请求只能传其中一种
    print("[image_cutout] 开始矩形框抠图...")
    boxes = [
        ImageCutoutBoxGroup(
            index=0,
            coord_type="pixel",
            material_type="opaque",
            boxes=[
                ImageCutoutBox(
                    type="keep",                       # keep 保留 / remove 去除
                    name="main product",
                    category="subject",
                    box=[10, 10, 200, 300],           # [x1, y1, x2, y2]
                ),
            ],
        ),
    ]
    boxed2 = client.image_cutout(
        [str(ASSETS / "main_view.png")],
        mode=ImageCutoutMode.BOX,
        boxes=boxes,
        rtx=RTX,
    )
    print("[image_cutout] 矩形框抠图完成")
    for url in boxed2.image_list:
        print(f"  {url}")


if __name__ == "__main__":
    main()
