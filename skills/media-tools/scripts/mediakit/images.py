"""图片处理：裁切、切分、拼板、并排、对比、区域替换、按像素合成、尺寸整理。

所有操作都是确定性的：同样的输入得到同样的输出。
替换和合成会在落盘后重新读取输出文件，逐像素核验改动范围之外与底图一致。
"""

from __future__ import annotations

import fnmatch
import math
import re
import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from .errors import EnvError, StateError, UsageError
from .outputs import IMAGE_EXT, LOSSLESS_IMAGE, TempOutput, commit_all, require_distinct, require_input, require_new_output

ALPHA_IMAGE = {".png", ".webp", ".tif", ".tiff"}
_PREFIX_BAD = re.compile(r"[\\/:*?\"<>|\s]")
_SEQ_NAME = re.compile(r"^(.*?)(\d+)(\.[^.]+)$")

DEFAULT_BG = "#808080"  # 中性灰，与资产规范的灰底一致
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


# ---------- 参数解析 ----------


@dataclass(frozen=True)
class Box:
    x: int
    y: int
    w: int
    h: int

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h

    def as_tuple(self) -> tuple[int, int, int, int]:
        return (self.x, self.y, self.right, self.bottom)

    def text(self) -> str:
        return f"{self.x},{self.y},{self.w},{self.h}"


def parse_ints(text: str, count: int, label: str, minimum: int = 0) -> list[int]:
    parts = [p.strip() for p in text.split(",")]
    if len(parts) != count or not all(re.fullmatch(r"-?\d+", p) for p in parts):
        raise UsageError(f"{label}「{text}」不合规：应为 {count} 个用逗号分隔的整数")
    values = [int(p) for p in parts]
    if any(v < minimum for v in values):
        raise UsageError(f"{label}「{text}」不合规：每个值都不能小于 {minimum}")
    return values


def parse_box(text: str, label: str = "--box") -> Box:
    x, y, w, h = parse_ints(text, 4, label)
    if w < 1 or h < 1:
        raise UsageError(f"{label}「{text}」不合规：宽和高必须大于 0")
    return Box(x, y, w, h)


def parse_size(text: str, label: str = "--size") -> tuple[int, int]:
    match = re.fullmatch(r"(\d+)x(\d+)", text.strip().lower())
    if not match or int(match.group(1)) < 1 or int(match.group(2)) < 1:
        raise UsageError(f"{label}「{text}」不合规：应为「宽x高」，例如 1344x768")
    return int(match.group(1)), int(match.group(2))


def parse_ratio(text: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d+):(\d+)", text.strip())
    if not match or int(match.group(1)) < 1 or int(match.group(2)) < 1:
        raise UsageError(f"--ratio「{text}」不合规：应为「宽:高」，例如 3:4")
    return int(match.group(1)), int(match.group(2))


def parse_color(text: str) -> tuple[int, int, int]:
    if not _HEX.match(text):
        raise UsageError(f"颜色「{text}」不合规：应为 #RRGGBB，例如 #808080")
    return tuple(int(text[i : i + 2], 16) for i in (1, 3, 5))  # type: ignore[return-value]


def check_inside(box: Box, width: int, height: int, label: str) -> None:
    # 左上角和右下角都要落在图片内，超出时拒绝，不自动截断或补边
    if box.x < 0 or box.y < 0 or box.right > width or box.bottom > height:
        raise StateError(
            f"{label} {box.text()} 超出图片范围 {width}x{height}，左上角是 ({box.x},{box.y})，右下角是 ({box.right},{box.bottom})"
        )


def check_spacing(gap: int, margin: int = 0) -> None:
    """格间隔和外边距不能为负，否则格子会越出图片或互相重叠。"""
    if gap < 0 or margin < 0:
        raise UsageError("--gap 和 --margin 不能小于 0")


# 替换和合成时直接沿用底图颜色模式的范围；调色板等其他模式按 RGBA 处理，避免换色
_DIRECT_MODES = {"RGB", "RGBA", "L", "LA"}


# ---------- 读写 ----------


def load(path: str | Path, label: str = "输入图片") -> Image.Image:
    path = require_input(path, label)
    try:
        image = Image.open(path)
        image.load()
    except OSError as error:
        raise StateError(f"无法读取{label}：{path}，{error}") from error
    return image


def _save(image: Image.Image, path: Path, source: Image.Image | None = None) -> None:
    params = {}
    icc = (source or image).info.get("icc_profile")
    if icc:
        params["icc_profile"] = icc
    suffix = path.suffix.lower()
    if suffix in {".jpg", ".jpeg"}:
        if image.mode not in ("RGB", "L"):
            image = image.convert("RGB")
        params["quality"] = 95
    if suffix == ".webp":
        params["lossless"] = True
    try:
        image.save(path, **params)
    except (OSError, ValueError, KeyError) as error:
        # 例如颜色模式不能存成目标格式；Pillow 会自行清理它这次没写完的文件
        raise StateError(f"无法保存为 {path.name}（颜色模式 {image.mode}）：{error}。换一种输出格式，例如 .png") from error


def _write(image: Image.Image, out: Path, source: Image.Image | None = None) -> None:
    """先存到系统临时目录里本次新建的文件，成功后再移到目标位置，失败时不留下半成品。"""
    temp = TempOutput(out)
    try:
        _save(image, temp.path, source)
        temp.commit()
    finally:
        temp.discard()


def _describe(image: Image.Image) -> str:
    return f"{image.width}x{image.height}，{image.mode}"


# ---------- 裁切与切分 ----------


def grid_boxes(width: int, height: int, rows: int, cols: int, gap: int, margin: int) -> list[list[Box]]:
    """按行列、格间隔和外边距算出每一格的范围。格宽不是整数时按四舍五入分配边界。"""
    check_spacing(gap, margin)
    inner_w = width - 2 * margin - (cols - 1) * gap
    inner_h = height - 2 * margin - (rows - 1) * gap
    if inner_w < cols or inner_h < rows:
        raise StateError(f"图片 {width}x{height} 放不下 {rows} 行 {cols} 列，间隔 {gap}、边距 {margin}")
    cell_w = inner_w / cols
    cell_h = inner_h / rows
    boxes = []
    for r in range(rows):
        row = []
        for c in range(cols):
            x0 = margin + round(c * (cell_w + gap))
            x1 = margin + round(c * (cell_w + gap) + cell_w)
            y0 = margin + round(r * (cell_h + gap))
            y1 = margin + round(r * (cell_h + gap) + cell_h)
            row.append(Box(x0, y0, x1 - x0, y1 - y0))
        boxes.append(row)
    return boxes


def crop(
    input_path: str, output: str, box: str | None, grid: str | None, cell: str | None,
    gap: int, margin: int, ratio: str | None, dry_run: bool,
) -> tuple[dict, list[str]]:
    modes = [name for name, value in (("--box", box), ("--grid/--cell", grid or cell), ("--ratio", ratio)) if value]
    if len(modes) != 1:
        raise UsageError("裁切范围只能用一种方式给出：--box、--grid 加 --cell、--ratio 三选一")
    if (grid is None) != (cell is None):
        raise UsageError("--grid 和 --cell 必须一起给出")
    if (gap or margin) and grid is None:
        raise UsageError("--gap 和 --margin 只在按格板裁切时使用")
    out = require_new_output(output, IMAGE_EXT)
    image = load(input_path)

    if box:
        region = parse_box(box)
        method = "按坐标"
    elif grid:
        rows, cols = parse_ints(grid, 2, "--grid", minimum=1)
        r, c = parse_ints(cell, 2, "--cell", minimum=1)
        if r > rows or c > cols:
            raise UsageError(f"--cell {cell} 超出 {rows} 行 {cols} 列的范围，行列从 1 起")
        region = grid_boxes(image.width, image.height, rows, cols, gap, margin)[r - 1][c - 1]
        method = f"按格板第 {r} 行第 {c} 列"
    else:
        rw, rh = parse_ratio(ratio)
        scale = min(image.width / rw, image.height / rh)
        w, h = max(1, math.floor(rw * scale)), max(1, math.floor(rh * scale))
        region = Box((image.width - w) // 2, (image.height - h) // 2, w, h)
        method = f"按 {rw}:{rh} 居中"
    check_inside(region, image.width, image.height, "裁切范围")

    data = {"输入": _describe(image), "裁切方式": method, "裁切范围": region.text(), "输出": out}
    lines = [f"{method}，裁切范围 x,y,宽,高 = {region.text()}，输出 {region.w}x{region.h}"]
    if not dry_run:
        _write(image.crop(region.as_tuple()), out, image)
    return data, lines


def split(
    input_path: str, out_dir: str, prefix: str, grid: str, gap: int, margin: int, dry_run: bool
) -> tuple[dict, list[str]]:
    rows, cols = parse_ints(grid, 2, "--grid", minimum=1)
    if not prefix or re.search(r"[\\/:*?\"<>|\s]", prefix):
        raise UsageError("--prefix 不能为空，也不能含空格或路径符号")
    directory = Path(out_dir)
    if not directory.is_dir():
        raise StateError(f"输出目录不存在：{directory}")
    image = load(input_path)
    boxes = grid_boxes(image.width, image.height, rows, cols, gap, margin)
    targets = []
    for r in range(rows):
        for c in range(cols):
            targets.append((boxes[r][c], require_new_output(directory / f"{prefix}-r{r + 1}c{c + 1}.png")))
    if not dry_run:
        # 全部格子先存进临时文件，都成功后才统一移到输出目录，中途失败时一张都不留
        temps = []
        try:
            for region, target in targets:
                temp = TempOutput(target)
                temps.append(temp)
                _save(image.crop(region.as_tuple()), temp.path, image)
            for temp in temps:
                temp.commit()
        finally:
            for temp in temps:
                temp.discard()
    data = {"输入": _describe(image), "格数": rows * cols, "输出": [{"文件": t, "范围": b.text()} for b, t in targets]}
    lines = [f"切成 {rows} 行 {cols} 列，共 {rows * cols} 张"]
    lines += [f"  {t.name}：{b.text()}" for b, t in targets]
    return data, lines


# ---------- 拼板与并排 ----------


def _fit_into(image: Image.Image, w: int, h: int) -> Image.Image:
    """等比缩放到不超过 w x h，不放大以外的变形。"""
    scale = min(w / image.width, h / image.height)
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    return image.resize(size, Image.Resampling.LANCZOS) if size != image.size else image


def grid(
    inputs: list[str], output: str, cols: int, cell: str | None, gap: int, bg: str, dry_run: bool
) -> tuple[dict, list[str]]:
    if len(inputs) < 2:
        raise UsageError("拼板至少需要 2 张图，用 --input 按从左到右、从上到下的顺序重复给出")
    if cols < 1:
        raise UsageError("--cols 必须不小于 1")
    check_spacing(gap)
    color = parse_color(bg)
    out = require_new_output(output, IMAGE_EXT)
    images = [load(p, f"第 {i + 1} 张输入图片") for i, p in enumerate(inputs)]
    cell_w, cell_h = parse_size(cell, "--cell") if cell else (images[0].width, images[0].height)
    rows = math.ceil(len(images) / cols)
    width = cols * cell_w + (cols - 1) * gap
    height = rows * cell_h + (rows - 1) * gap

    # 尺寸与格子不同的图等比缩放后居中放入，记下是哪几张，便于核对
    resized = []
    for index, image in enumerate(images):
        fitted = _fit_into(image.convert("RGBA"), cell_w, cell_h)
        if fitted.size != image.size:
            resized.append(index + 1)
        images[index] = fitted
    if not dry_run:
        board = Image.new("RGB", (width, height), color)
        for index, image in enumerate(images):
            r, c = divmod(index, cols)
            x = c * (cell_w + gap) + (cell_w - image.width) // 2
            y = r * (cell_h + gap) + (cell_h - image.height) // 2
            board.paste(image, (x, y), image)
        _write(board, out)
    data = {"格子": f"{cell_w}x{cell_h}", "行列": f"{rows}x{cols}", "画布": f"{width}x{height}", "缩放过的图": resized, "输出": out}
    lines = [f"{len(inputs)} 张图拼成 {rows} 行 {cols} 列，格子 {cell_w}x{cell_h}，间隔 {gap}，画布 {width}x{height}"]
    if resized:
        lines.append("以下图片尺寸与格子不同，已等比缩放后居中放入：第 " + "、".join(map(str, resized)) + " 张")
    return data, lines


def _find_font(font: str | None, size: int, need_cjk: bool):
    if font:
        try:
            return ImageFont.truetype(font, size)
        except OSError as error:
            raise EnvError(f"无法加载字体：{font}，{error}") from error
    candidates = [
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    ]
    for candidate in candidates:
        if Path(candidate).is_file():
            try:
                return ImageFont.truetype(candidate, size)
            except OSError:
                continue
    if need_cjk:
        raise EnvError("找不到能显示中文的字体，请用 --font 指定一个字体文件")
    return ImageFont.load_default(size=size)


def side(
    inputs: list[str], output: str, height: int, gap: int, bg: str,
    labels: list[str], font: str | None, dry_run: bool,
) -> tuple[dict, list[str]]:
    if len(inputs) < 2:
        raise UsageError("并排至少需要 2 张图")
    if height < 16:
        raise UsageError("--height 不能小于 16")
    check_spacing(gap)
    if labels and len(labels) != len(inputs):
        raise UsageError(f"--label 给了 {len(labels)} 个，图片有 {len(inputs)} 张，数量必须一致")
    color = parse_color(bg)
    out = require_new_output(output, IMAGE_EXT)
    images = [load(p, f"第 {i + 1} 张输入图片") for i, p in enumerate(inputs)]
    scaled = []
    for image in images:
        w = max(1, round(image.width * height / image.height))
        scaled.append(image.convert("RGB").resize((w, height), Image.Resampling.LANCZOS))
    label_h = 0
    pen = None
    if labels:
        need_cjk = any(ord(ch) > 127 for text in labels for ch in text)
        pen = _find_font(font, max(14, height // 20), need_cjk)
        label_h = max(14, height // 20) + gap
    width = sum(img.width for img in scaled) + gap * (len(scaled) + 1)
    total_h = height + label_h + gap * 2
    # 标签颜色随底色明暗自动取黑或白，保证看得清
    luminance = 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]
    ink = (0, 0, 0) if luminance > 160 else (255, 255, 255)
    if not dry_run:
        sheet = Image.new("RGB", (width, total_h), color)
        draw = ImageDraw.Draw(sheet)
        x = gap
        for index, img in enumerate(scaled):
            sheet.paste(img, (x, gap + label_h))
            if labels:
                draw.text((x, gap // 2), labels[index], fill=ink, font=pen)
            x += img.width + gap
        _write(sheet, out)
    data = {"统一高度": height, "画布": f"{width}x{total_h}", "各图缩放后宽度": [img.width for img in scaled], "输出": out}
    lines = [f"{len(inputs)} 张图统一缩放到高 {height} 后并排，画布 {width}x{total_h}"]
    return data, lines


# ---------- 对比 ----------


def _array(image: Image.Image) -> np.ndarray:
    return np.asarray(image.convert("RGBA"), dtype=np.int16)


def _metrics(diff: np.ndarray, tolerance: int) -> dict:
    if diff.size == 0:
        return {"像素数": 0}
    per_pixel = diff.max(axis=-1)
    mse = float((diff.astype(np.float64) ** 2).mean())
    changed = int((per_pixel > tolerance).sum())
    return {
        "像素数": int(per_pixel.size),
        "平均误差": round(float(diff.mean()), 4),
        "最大误差": int(diff.max()),
        "PSNR": "无穷大（完全相同）" if mse == 0 else round(10 * math.log10(255**2 / mse), 2),
        "超出容差的像素数": changed,
        "超出容差的比例": round(changed / per_pixel.size, 6),
    }


def compare_arrays(a: np.ndarray, b: np.ndarray, region: Box | None, tolerance: int) -> dict:
    diff = np.abs(a - b)
    result = {"全图": _metrics(diff, tolerance)}
    if region is not None:
        mask = np.zeros(diff.shape[:2], dtype=bool)
        mask[region.y : region.bottom, region.x : region.right] = True
        result["区域内"] = _metrics(diff[mask], tolerance)
        result["区域外"] = _metrics(diff[~mask], tolerance)
        result["区域外一致"] = result["区域外"].get("超出容差的像素数", 0) == 0
    return result


def diff(
    a_path: str, b_path: str, region: str | None, tolerance: int, heatmap: str | None, dry_run: bool
) -> tuple[dict, list[str]]:
    if not 0 <= tolerance <= 255:
        raise UsageError("--tolerance 必须在 0 到 255 之间")
    heat_out = require_new_output(heatmap, LOSSLESS_IMAGE) if heatmap else None
    a, b = load(a_path, "图片 A"), load(b_path, "图片 B")
    if a.size != b.size:
        raise StateError(f"两张图尺寸不同：A 是 {a.width}x{a.height}，B 是 {b.width}x{b.height}，无法逐像素对比")
    box = parse_box(region, "--region") if region else None
    if box:
        check_inside(box, a.width, a.height, "--region")
    arr_a, arr_b = _array(a), _array(b)
    result = compare_arrays(arr_a, arr_b, box, tolerance)
    result["容差"] = tolerance
    if a.mode != b.mode:
        result["说明"] = f"两张图的颜色模式不同（{a.mode}、{b.mode}），都按 RGBA 比较"
    if heat_out and not dry_run:
        per_pixel = np.abs(arr_a - arr_b).max(axis=-1)
        peak = int(per_pixel.max())
        scaled = (per_pixel * (255 / peak)).astype(np.uint8) if peak else per_pixel.astype(np.uint8)
        _write(Image.fromarray(scaled, "L"), heat_out)
        result["差异热图"] = heat_out
    whole = result["全图"]
    lines = [
        f"全图：平均误差 {whole['平均误差']}，最大误差 {whole['最大误差']}，PSNR {whole['PSNR']}，"
        f"超出容差 {tolerance} 的像素 {whole['超出容差的像素数']} 个（{whole['超出容差的比例']:.4%}）"
    ]
    if box:
        outside = result["区域外"]
        lines.append(f"区域外：最大误差 {outside.get('最大误差', 0)}，" + ("一致" if result["区域外一致"] else f"不一致，{outside['超出容差的像素数']} 个像素超出容差"))
    if "说明" in result:
        lines.append(result["说明"])
    return result, lines


# ---------- 替换与合成 ----------


def _verify_and_commit(result: Image.Image, base: Image.Image, out: Path, region: Box) -> dict:
    """结果写进临时文件后重新读取，核验改动范围之外与底图逐像素一致，通过才移到目标位置。"""
    temp = TempOutput(out)
    try:
        _save(result, temp.path, base)
        written = Image.open(temp.path)
        written.load()
        check = compare_arrays(_array(base), _array(written), region, 0)
        if not check["区域外一致"]:
            raise StateError(
                f"核验不通过：改动范围之外有 {check['区域外']['超出容差的像素数']} 个像素与底图不同，没有写出结果"
            )
        temp.commit()
        return check
    finally:
        temp.discard()


def replace(
    base_path: str, source_path: str, output: str, box: str, origin: str | None, dry_run: bool
) -> tuple[dict, list[str]]:
    out = require_new_output(output, LOSSLESS_IMAGE)
    base = load(base_path, "底图")
    source = load(source_path, "来源图")
    region = parse_box(box)
    check_inside(region, base.width, base.height, "--box")
    sx, sy = parse_ints(origin, 2, "--from") if origin else (region.x, region.y)
    src_region = Box(sx, sy, region.w, region.h)
    check_inside(src_region, source.width, source.height, "来源区域")
    data = {"替换范围": region.text(), "来源区域": src_region.text(), "输出": out}
    lines = [f"把来源图 {src_region.text()} 换进底图 {region.text()}"]
    if dry_run:
        return data, lines
    # 调色板等模式直接粘贴会套用底图的调色板而换色，统一按 RGBA 处理
    mode = base.mode if base.mode in _DIRECT_MODES else "RGBA"
    if mode != base.mode:
        data["说明"] = f"底图颜色模式是 {base.mode}，输出改为 RGBA，像素颜色不变"
        lines.append(data["说明"])
    patch = source.convert(mode).crop(src_region.as_tuple())
    result = base.convert(mode)
    result.paste(patch, (region.x, region.y))
    check = _verify_and_commit(result, base, out, region)
    data["核验"] = check
    lines.append("核验通过：替换范围之外与底图逐像素一致")
    return data, lines


def composite(
    base_path: str, overlay_path: str, output: str, at: str, mask_path: str | None,
    opacity: float, dry_run: bool,
) -> tuple[dict, list[str]]:
    """按像素合成，用标准的「叠加图盖在底图上」算法。

    α = 叠加图透明度 × 遮罩 × 不透明度。底图不透明时，结果 = 底图 × (1 − α) + 叠加图 × α；
    底图本身半透明时，颜色按两者的透明度加权，结果透明度 = α + 底图透明度 × (1 − α)。
    """
    if not 0 < opacity <= 1:
        raise UsageError("--opacity 必须大于 0、不超过 1")
    out = require_new_output(output, LOSSLESS_IMAGE)
    base = load(base_path, "底图")
    overlay = load(overlay_path, "叠加图")
    x, y = parse_ints(at, 2, "--at")
    region = Box(x, y, overlay.width, overlay.height)
    check_inside(region, base.width, base.height, "叠加图放上去后的范围")
    mask = None
    if mask_path:
        mask = load(mask_path, "遮罩")
        if mask.size != overlay.size:
            raise StateError(f"遮罩尺寸 {mask.width}x{mask.height} 与叠加图 {overlay.width}x{overlay.height} 不同")
    has_alpha = "A" in overlay.getbands() or overlay.info.get("transparency") is not None
    data = {
        "叠加范围": region.text(),
        "透明来源": "、".join(n for n, v in (("叠加图透明通道", has_alpha), ("遮罩", mask is not None), (f"不透明度 {opacity}", opacity < 1)) if v) or "无，整块覆盖",
        "输出": out,
    }
    lines = [f"把叠加图放到底图 ({x},{y})，范围 {region.text()}，透明来源：{data['透明来源']}"]
    if dry_run:
        return data, lines

    alpha = np.asarray(overlay.convert("RGBA"), dtype=np.float64)[..., 3] / 255.0
    if mask is not None:
        alpha = alpha * (np.asarray(mask.convert("L"), dtype=np.float64) / 255.0)
    alpha = alpha * opacity
    base_rgba = np.asarray(base.convert("RGBA"), dtype=np.float64)
    patch = base_rgba[y : region.bottom, x : region.right]
    top = np.asarray(overlay.convert("RGBA"), dtype=np.float64)
    base_alpha = patch[..., 3] / 255.0
    out_alpha = alpha + base_alpha * (1 - alpha)
    # 两边都完全透明的像素没有颜色可言，保留底图原值
    weight = np.divide(alpha, out_alpha, out=np.zeros_like(alpha), where=out_alpha > 0)
    blended = patch.copy()
    blended[..., :3] = patch[..., :3] * (1 - weight[..., None]) + top[..., :3] * weight[..., None]
    blended[..., 3] = out_alpha * 255
    merged = base_rgba.copy()
    merged[y : region.bottom, x : region.right] = blended
    result = Image.fromarray(np.clip(np.rint(merged), 0, 255).astype(np.uint8), "RGBA")
    if base.mode in ("RGB", "L"):
        result = result.convert(base.mode)
    elif base.mode not in _DIRECT_MODES:
        data["说明"] = f"底图颜色模式是 {base.mode}，输出改为 RGBA，像素颜色不变"
        lines.append(data["说明"])
    check = _verify_and_commit(result, base, out, region)
    data["核验"] = check
    lines.append("核验通过：叠加范围之外与底图逐像素一致")
    return data, lines


# ---------- 尺寸整理 ----------


def fit(
    input_path: str, output: str, size: str, mode: str, bg: str, dry_run: bool
) -> tuple[dict, list[str]]:
    if mode not in ("contain", "cover", "stretch"):
        raise UsageError("--mode 只能是 contain、cover、stretch")
    color = parse_color(bg)
    w, h = parse_size(size)
    out = require_new_output(output, IMAGE_EXT)
    image = load(input_path)
    notes = []
    if w % 32 or h % 32:
        notes.append(f"目标尺寸 {w}x{h} 不是 32 的倍数，H3 的宽高要求是 32 的倍数")
    source_ratio, target_ratio = image.width / image.height, w / h
    if mode == "stretch" and abs(source_ratio - target_ratio) > 0.001:
        notes.append("原图比例与目标不同，stretch 会拉伸变形")
    data = {"输入": _describe(image), "目标": f"{w}x{h}", "方式": mode, "说明": notes, "输出": out}
    lines = [f"{image.width}x{image.height} → {w}x{h}，方式 {mode}"] + notes
    if dry_run:
        return data, lines
    if mode == "stretch":
        result = image.resize((w, h), Image.Resampling.LANCZOS)
    elif mode == "cover":
        result = ImageOps.fit(image, (w, h), Image.Resampling.LANCZOS, centering=(0.5, 0.5))
    else:
        fitted = _fit_into(image.convert("RGBA"), w, h)
        canvas = Image.new("RGB", (w, h), color)
        canvas.paste(fitted, ((w - fitted.width) // 2, (h - fitted.height) // 2), fitted)
        result = canvas
    _write(result, out, image)
    return data, lines


# ---------- 只读体检 inspect ----------


def inspect(input_path: str, bg_tolerance: int, top_colors: int) -> tuple[dict, list[str]]:
    """只读体检图片：尺寸、32倍数状态、透明通道占比、非空主体精确 bbox、四周留白与主色 HEX。"""
    if not 0 <= bg_tolerance <= 60:
        raise UsageError("--bg-tolerance 必须在 0 到 60 之间")
    if not 1 <= top_colors <= 10:
        raise UsageError("--top-colors 必须在 1 到 10 之间")

    path = require_input(input_path, "图片")
    image = load(path)
    w, h = image.width, image.height
    rgba = np.asarray(image.convert("RGBA"), dtype=np.uint8)
    alpha = rgba[..., 3]
    total_px = w * h

    has_alpha_band = "A" in image.getbands() or image.info.get("transparency") is not None
    semi_or_trans = int((alpha < 255).sum())
    fully_trans = int((alpha == 0).sum())
    has_effective_alpha = semi_or_trans > 0

    # 判定有效主体框：有透明像素按 alpha>0；否则看四角颜色是否一致，一致则按纯底色容差裁边
    basis = "全幅无明显留白"
    subject_box = Box(0, 0, w, h)
    if has_effective_alpha:
        mask = alpha > 0
        if mask.any():
            ys, xs = np.where(mask)
            subject_box = Box(int(xs.min()), int(ys.min()), int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1))
            basis = "透明通道"
        else:
            basis = "整图全透明"
    else:
        rgb = rgba[..., :3].astype(np.int16)
        corners = np.array([rgb[0, 0], rgb[0, w - 1], rgb[h - 1, 0], rgb[h - 1, w - 1]])
        if int(np.abs(corners - corners[0]).max()) <= bg_tolerance:
            bg_ref = np.rint(corners.mean(axis=0)).astype(np.int16)
            diff = np.abs(rgb - bg_ref).max(axis=-1)
            mask = diff > bg_tolerance
            if mask.any():
                ys, xs = np.where(mask)
                candidate = Box(int(xs.min()), int(ys.min()), int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1))
                if candidate != subject_box:
                    subject_box = candidate
                    basis = f"四角一致底色 #{int(bg_ref[0]):02X}{int(bg_ref[1]):02X}{int(bg_ref[2]):02X}"

    margins = {
        "上": subject_box.y,
        "右": w - subject_box.right,
        "下": h - subject_box.bottom,
        "左": subject_box.x,
    }

    # 提取不透明区域 Top-K 主色（每通道按 16 级量化聚合，返回各桶实际均值 HEX）
    opaque_rgb = rgba[alpha > 16, :3]
    colors: list[dict] = []
    if len(opaque_rgb) > 0:
        # 大图等步长抽样到约 12 万像素内，兼顾精度与速度
        stride = max(1, len(opaque_rgb) // 120000)
        sample = opaque_rgb[::stride]
        quant = (sample // 16).astype(np.int32)
        keys = quant[:, 0] * 256 + quant[:, 1] * 16 + quant[:, 2]
        uniq, counts = np.unique(keys, return_counts=True)
        order = np.argsort(-counts)[:top_colors]
        sample_n = float(len(sample))
        for idx in order:
            k = uniq[idx]
            members = sample[keys == k]
            mean_rgb = np.rint(members.mean(axis=0)).astype(int)
            colors.append({
                "hex": f"#{mean_rgb[0]:02X}{mean_rgb[1]:02X}{mean_rgb[2]:02X}",
                "占比": round(float(counts[idx]) / sample_n, 4),
            })

    g = math.gcd(w, h)
    data = {
        "宽": w,
        "高": h,
        "宽高比": f"{w // g}:{h // g}",
        "是否32倍数": (w % 32 == 0 and h % 32 == 0),
        "格式": image.format or path.suffix.lstrip(".").upper(),
        "颜色模式": image.mode,
        "文件字节": path.stat().st_size,
        "含透明通道": has_alpha_band,
        "有效透明像素占比": round(semi_or_trans / total_px, 4),
        "完全透明像素占比": round(fully_trans / total_px, 4),
        "主体范围": subject_box.text(),
        "四周留白": margins,
        "留白依据": basis,
        "主色": colors,
    }
    lines = [
        f"{path.name}：{w}x{h}（{data['宽高比']}），{image.mode}，{data['格式']}，"
        + ("满足 32 倍数" if data["是否32倍数"] else "非 32 倍数"),
        f"透明状态：{'有透明通道' if has_alpha_band else '无透明通道'}，透明像素占比 {data['有效透明像素占比']:.2%}",
        f"主体范围（--box 可直接复用）：{subject_box.text()}（依据：{basis}；留白 上{margins['上']} 右{margins['右']} 下{margins['下']} 左{margins['左']}）",
        "主色：" + ("、".join(f"{c['hex']}({c['占比']:.1%})" for c in colors) if colors else "无不透明像素"),
    ]
    return data, lines


# ---------- 纯 NumPy 游程连通域与形态学膨胀（零 scipy 依赖） ----------


def _connected_components(mask: np.ndarray) -> tuple[np.ndarray, list[dict]]:
    """基于行游程与并查集的 4 连通域标注，纯 NumPy 实现，返回 (labels[H,W] int32, 组件列表)。"""
    h, w = mask.shape
    labels = np.zeros((h, w), dtype=np.int32)
    if h == 0 or w == 0 or not mask.any():
        return labels, []

    # 一次性向量化提取全图每一行的前景水平游程 [x0, x1)
    padded = np.pad(mask.astype(np.int8), ((0, 0), (1, 1)), constant_values=0)
    diff = np.diff(padded, axis=1)
    sy, sx = np.nonzero(diff == 1)
    _, ex = np.nonzero(diff == -1)
    n_runs = len(sy)
    if n_runs == 0:
        return labels, []

    rows = sy.tolist()
    starts = sx.tolist()
    ends = ex.tolist()

    row_counts = np.bincount(sy, minlength=h).tolist()
    row_offsets = [0] * (h + 1)
    acc = 0
    for y in range(h):
        row_offsets[y] = acc
        acc += row_counts[y]
    row_offsets[h] = acc

    parent = list(range(n_runs))

    def find(u: int) -> int:
        while parent[u] != u:
            parent[u] = parent[parent[u]]
            u = parent[u]
        return u

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    # 双指针扫描相邻两行的游程重叠（4 连通：a0 < b1 且 b0 < a1）
    for y in range(1, h):
        p0, p1 = row_offsets[y - 1], row_offsets[y]
        c0, c1 = row_offsets[y], row_offsets[y + 1]
        if p0 == p1 or c0 == c1:
            continue
        i, j = p0, c0
        while i < p1 and j < c1:
            if starts[i] < ends[j] and starts[j] < ends[i]:
                union(i, j)
            if ends[i] < ends[j]:
                i += 1
            else:
                j += 1

    # 压缩编号并汇总各连通域包围盒与面积
    root_to_id: dict[int, int] = {}
    comps: list[dict] = []
    for k in range(n_runs):
        r = find(k)
        cid = root_to_id.get(r)
        ry, x0, x1 = rows[k], starts[k], ends[k]
        if cid is None:
            cid = len(comps) + 1
            root_to_id[r] = cid
            comps.append({"id": cid, "x0": x0, "y0": ry, "x1": x1, "y1": ry + 1, "area": x1 - x0})
        else:
            c = comps[cid - 1]
            if x0 < c["x0"]:
                c["x0"] = x0
            if x1 > c["x1"]:
                c["x1"] = x1
            if ry + 1 > c["y1"]:
                c["y1"] = ry + 1
            c["area"] += x1 - x0
        labels[ry, x0:x1] = cid
    return labels, comps


def _dilate_mask(mask: np.ndarray, radius: int) -> np.ndarray:
    """利用 Pillow C 级 MaxFilter 执行二维布尔掩码膨胀，零 scipy 依赖。"""
    if radius <= 0 or not mask.any():
        return mask.copy()
    pil_mask = Image.fromarray((mask.astype(np.uint8) * 255), "L")
    dilated = pil_mask.filter(ImageFilter.MaxFilter(size=2 * radius + 1))
    return np.asarray(dilated, dtype=np.uint8) > 0


# ---------- 序列帧完整性校验 check-seq ----------


def _check_frame_integrity(path: Path, min_bytes: int) -> tuple[tuple[int, int] | None, str | None]:
    """快速校验单帧文件的字节数、文件头与文件尾完整性，返回 ((宽, 高), 错误原因)。"""
    try:
        fsize = path.stat().st_size
    except OSError as err:
        return None, f"无法读取状态：{err}"
    if fsize < min_bytes:
        return None, f"文件过小（{fsize} 字节 < {min_bytes}）"

    ext = path.suffix.lower()
    if ext == ".png":
        try:
            with path.open("rb") as fh:
                head = fh.read(24)
                if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
                    return None, "PNG 文件头或 IHDR 损坏"
                w, h = struct.unpack(">II", head[16:24])
                if w < 1 or h < 1:
                    return None, f"PNG 尺寸无效（{w}x{h}）"
                fh.seek(max(0, fsize - 12))
                tail = fh.read(12)
                if not tail.endswith(b"IEND\xaeB`\x82"):
                    return None, "PNG 缺少 IEND 结束块（疑似中断残留）"
            return (w, h), None
        except OSError as err:
            return None, f"读取 PNG 失败：{err}"

    if ext in {".jpg", ".jpeg"}:
        try:
            with path.open("rb") as fh:
                head = fh.read(2)
                if head != b"\xff\xd8":
                    return None, "JPEG 文件头 SOI 损坏"
                fh.seek(max(0, fsize - 16))
                tail = fh.read(16)
                if not tail.rstrip(b"\x00\r\n ").endswith(b"\xff\xd9"):
                    return None, "JPEG 缺少 EOI 结束标记（疑似中断残留）"
            with Image.open(path) as img:
                return img.size, None
        except OSError as err:
            return None, f"读取 JPEG 失败：{err}"

    try:
        with Image.open(path) as img:
            img.verify()
        with Image.open(path) as img:
            return img.size, None
    except OSError as err:
        return None, f"图片文件损坏：{err}"


def _format_missing_ranges(nums: list[int]) -> list[str]:
    """将缺失帧编号列表压缩为连续区间文本，例如 ['12', '20-25']。"""
    if not nums:
        return []
    out: list[str] = []
    s = prev = nums[0]
    for n in nums[1:]:
        if n == prev + 1:
            prev = n
        else:
            out.append(str(s) if s == prev else f"{s}-{prev}")
            s = prev = n
    out.append(str(s) if s == prev else f"{s}-{prev}")
    return out


def check_seq(
    in_dir: str,
    pattern: str | None,
    expected_count: int | None,
    start_index: int | None,
    size: str | None,
    min_bytes: int,
    check_black: bool,
    black_luma: float,
) -> tuple[dict, list[str]]:
    """只读校验序列帧目录的编号连续性、0 字节/截断完整性、分辨率一致性与可选黑帧告警。"""
    if expected_count is not None and expected_count < 1:
        raise UsageError("--expected-count 必须大于等于 1")
    if start_index is not None and start_index < 0:
        raise UsageError("--start-index 不能小于 0")
    if min_bytes < 1:
        raise UsageError("--min-bytes 必须大于等于 1")
    if not 0.0 <= black_luma <= 64.0:
        raise UsageError("--black-luma 必须在 0 到 64 之间")
    expected_size = parse_size(size, "--size") if size else None

    directory = Path(in_dir)
    if not directory.is_dir():
        raise StateError(f"序列帧目录不存在：{directory}")

    # 支持通配符（frame_*.png）、printf 模板（frame_%05d.png）或前缀（frame_）过滤
    all_imgs = sorted(p for p in directory.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXT)
    if pattern:
        if "%" in pattern:
            def _fmt_to_rx(m: re.Match) -> str:
                width_s = m.group(1)
                return rf"(\d{{{int(width_s)},}})" if width_s else r"(\d+)"
            esc = re.escape(pattern).replace(r"\%", "%")
            rx = re.compile("^" + re.sub(r"%0?(\d*)d", _fmt_to_rx, esc) + "$", re.I)
            candidates = [p for p in all_imgs if rx.match(p.name)]
        elif any(ch in pattern for ch in "*?[]"):
            candidates = [p for p in all_imgs if fnmatch.fnmatch(p.name, pattern)]
        else:
            candidates = [p for p in all_imgs if p.name.startswith(pattern)]
    else:
        candidates = all_imgs

    parsed: list[tuple[str, str, int, int, Path]] = []
    for p in candidates:
        m = _SEQ_NAME.match(p.name)
        if m:
            prefix, digits, ext = m.group(1), m.group(2), m.group(3)
            # 保留扩展名原始大小写，避免大小写敏感文件系统上生成的 ffmpeg 模板打不开文件
            parsed.append((prefix, ext, int(digits), len(digits), p))

    if not parsed:
        raise StateError(f"目录 {directory} 中没有匹配的数字编号序列帧" + (f"（pattern={pattern}）" if pattern else ""))

    groups: dict[tuple[str, str], list[tuple[int, int, Path]]] = {}
    for prefix, ext, idx, dlen, p in parsed:
        groups.setdefault((prefix, ext), []).append((idx, dlen, p))
    if len(groups) > 1:
        desc = "、".join(f"{k[0]}*{k[1]}({len(v)}张)" for k, v in sorted(groups.items()))
        raise StateError(f"目录中存在多组序列帧（{desc}），请用 --pattern 指定其中一组")

    (seq_prefix, seq_ext), entries = next(iter(groups.items()))
    entries.sort(key=lambda item: (item[0], item[2].name))

    # 检查重复帧编号（例如同时存在 f01.png 和 f001.png）
    seen_idx: dict[int, list[str]] = {}
    for idx, _, p in entries:
        seen_idx.setdefault(idx, []).append(p.name)
    duplicates = [{"编号": idx, "文件": names} for idx, names in sorted(seen_idx.items()) if len(names) > 1]

    min_idx = entries[0][0]
    max_idx = entries[-1][0]
    first_idx = start_index if start_index is not None else min_idx
    last_idx = (first_idx + expected_count - 1) if expected_count is not None else max_idx
    present_sorted = sorted(seen_idx.keys())
    # 直接基于已排序编号计算缺失区间与计数（O(N) 内存），防止异常大跨度编号（如日期命名）撑爆内存
    missing_count = 0
    missing_ranges: list[str] = []
    cursor = first_idx
    extra_nums: list[int] = []
    for idx_val in present_sorted:
        if idx_val < first_idx or idx_val > last_idx:
            extra_nums.append(idx_val)
            continue
        if idx_val > cursor:
            missing_count += idx_val - cursor
            if len(missing_ranges) < 64:
                missing_ranges.append(str(cursor) if cursor == idx_val - 1 else f"{cursor}-{idx_val - 1}")
        cursor = idx_val + 1
    if cursor <= last_idx:
        missing_count += last_idx - cursor + 1
        if len(missing_ranges) < 64:
            missing_ranges.append(str(cursor) if cursor == last_idx else f"{cursor}-{last_idx}")

    # 识别统一的 ffmpeg printf 模板（转义字面 % 供 video deliver --seq-dir 复用）
    esc_prefix = seq_prefix.replace("%", "%%")
    dlens = {dlen for _, dlen, _ in entries}
    min_dlen = min(dlens)
    if len(dlens) == 1:
        ffmpeg_template = f"{esc_prefix}%0{min_dlen}d{seq_ext}"
    elif all(dlen == len(str(idx)) for idx, dlen, _ in entries):
        ffmpeg_template = f"{esc_prefix}%d{seq_ext}"
    else:
        ffmpeg_template = None

    ref_size = expected_size
    corrupted: list[dict] = []
    size_mismatch: list[dict] = []
    black_frames: list[dict] = []

    for idx, _, p in entries:
        dim, err = _check_frame_integrity(p, min_bytes)
        if err is not None:
            corrupted.append({"编号": idx, "文件": p.name, "原因": err})
            continue
        if ref_size is None:
            ref_size = dim
        elif dim != ref_size:
            size_mismatch.append({"编号": idx, "文件": p.name, "尺寸": f"{dim[0]}x{dim[1]}", "期望": f"{ref_size[0]}x{ref_size[1]}"})
        if check_black:
            try:
                with Image.open(p) as img:
                    thumb = img.convert("L").resize((96, 54), Image.Resampling.BILINEAR)
                    mean_y = float(np.asarray(thumb, dtype=np.float32).mean())
                if mean_y < black_luma:
                    black_frames.append({"编号": idx, "文件": p.name, "平均亮度": round(mean_y, 2)})
            except OSError as err_b:
                corrupted.append({"编号": idx, "文件": p.name, "原因": f"像素解码失败：{err_b}"})

    count_ok = expected_count is None or len(entries) == expected_count
    passed = (
        missing_count == 0
        and len(extra_nums) == 0
        and len(duplicates) == 0
        and len(corrupted) == 0
        and len(size_mismatch) == 0
        and count_ok
    )

    warnings: list[str] = []
    if black_frames:
        warnings.append(f"检测到 {len(black_frames)} 帧疑似全黑画面（首帧 {black_frames[0]['文件']}，亮度 {black_frames[0]['平均亮度']}），请确认是否为正常黑场淡入淡出")

    data = {
        "目录": directory,
        "完整通过": passed,
        "序列模板": ffmpeg_template,
        "总文件数": len(entries),
        "起始编号": first_idx,
        "结束编号": last_idx,
        "实际最小编号": min_idx,
        "实际最大编号": max_idx,
        "分辨率": f"{ref_size[0]}x{ref_size[1]}" if ref_size else None,
        "缺失帧数": missing_count,
        "缺失区间": missing_ranges,
        "超出范围编号": _format_missing_ranges(extra_nums),
        "重复编号": duplicates,
        "损坏帧数": len(corrupted),
        "损坏帧": corrupted[:30],
        "尺寸不一致帧数": len(size_mismatch),
        "尺寸不一致帧": size_mismatch[:30],
        "疑似黑帧数": len(black_frames) if check_black else None,
        "疑似黑帧": black_frames[:30] if check_black else None,
        "警告": warnings,
    }
    lines = [
        f"序列帧目录 {directory.name}：共 {len(entries)} 帧（编号 {min_idx}..{max_idx}），"
        f"模板 {ffmpeg_template or '非统一补零'}，分辨率 {data['分辨率'] or '未知'}，"
        + ("校验通过" if passed else "校验不通过"),
    ]
    if missing_count:
        lines.append(f"  缺失 {missing_count} 帧：{', '.join(missing_ranges[:12])}")
    if extra_nums:
        lines.append(f"  超出指定范围 {len(extra_nums)} 帧：{', '.join(data['超出范围编号'][:12])}")
    if duplicates:
        lines.append(f"  重复编号 {len(duplicates)} 处（首处 #{duplicates[0]['编号']}：{', '.join(duplicates[0]['文件'])}）")
    if corrupted:
        lines.append(f"  损坏或截断 {len(corrupted)} 帧（首帧 {corrupted[0]['文件']}：{corrupted[0]['原因']}）")
    if size_mismatch:
        lines.append(f"  分辨率不一致 {len(size_mismatch)} 帧（首帧 {size_mismatch[0]['文件']} 为 {size_mismatch[0]['尺寸']}，期望 {size_mismatch[0]['期望']}）")
    for w_msg in warnings:
        lines.append(f"  警告：{w_msg}")
    return data, lines


# ---------- 纯色/绿幕/品红幕确定性抠像 chroma-key ----------


def _smoothstep(a: float, b: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - a) / max(b - a, 1e-6), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def chroma_key(
    input_path: str,
    output: str,
    key: str,
    low: float | None,
    high: float | None,
    strong: float | None,
    edge_band: int,
    trim_pad: int | None,
    keep_interior: bool,
    dry_run: bool,
) -> tuple[dict, list[str]]:
    """纯色/绿幕/品红幕确定性边界漫水抠像、边缘去溢色与可选紧致裁边（零模型依赖）。"""
    key_norm = key.strip()
    key_lower = key_norm.lower()
    is_chroma = key_lower in ("green", "magenta")
    if not is_chroma and not _HEX.match(key_norm):
        raise UsageError("--key 只能是 green、magenta 或 #RRGGBB 纯色")

    lo = (25.0 if is_chroma else 18.0) if low is None else low
    hi = (150.0 if is_chroma else 48.0) if high is None else high
    st = (70.0 if is_chroma else lo) if strong is None else strong

    if not 0.0 <= lo < hi <= 255.0:
        raise UsageError("--low 与 --high 必须满足 0 <= --low < --high <= 255")
    if not 0.0 <= st <= 255.0:
        raise UsageError("--strong 必须在 0 到 255 之间")
    if not 0 <= edge_band <= 20:
        raise UsageError("--edge-band 必须在 0 到 20 之间")
    if trim_pad is not None and trim_pad < 0:
        raise UsageError("--trim-pad 不能小于 0")

    out = require_new_output(output, ALPHA_IMAGE)
    image = load(input_path)
    data = {
        "输入": _describe(image),
        "抠像模式": key_lower if is_chroma else key_norm.upper(),
        "阈值": {"low": lo, "high": hi, "strong": st, "edge_band": edge_band, "keep_interior": keep_interior},
        "自动裁边留白": trim_pad,
        "输出": out,
    }
    lines = [
        f"对 {image.width}x{image.height} 执行确定性抠像（模式 {data['抠像模式']}，low={lo}，high={hi}，边缘带 {edge_band}px）"
        + ("，仅抠外边界连通背景" if keep_interior else "")
        + (f"，并自动紧致裁边（留白 {trim_pad}px）" if trim_pad is not None else "")
    ]
    if dry_run:
        return data, lines

    src_rgba = np.asarray(image.convert("RGBA"), dtype=np.float32)
    rgb = src_rgba[..., :3]
    src_alpha = src_rgba[..., 3] / 255.0
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    h, w = r.shape

    if is_chroma:
        # 色度优势度 + 边界 4 连通漫水；非 --keep-interior 时允许穿通高纯度封闭绿幕孔洞（如提手/腿间镂空）
        k = (g - np.maximum(r, b)) if key_lower == "green" else (np.minimum(r, b) - g)
        seed = k > st
        lab, _ = _connected_components(seed)
        border_ids = np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))
        border_ids = border_ids[border_ids > 0]
        bg = np.isin(lab, border_ids) if len(border_ids) else np.zeros((h, w), dtype=bool)
        if not keep_interior:
            bg |= k > max(190.0, st)
        band = _dilate_mask(bg, edge_band)

        alpha = np.ones((h, w), dtype=np.float32)
        soft = 1.0 - _smoothstep(lo, hi, k)
        alpha[band] = soft[band]
        alpha[bg] = 0.0

        # 边缘半透明过渡带做绿/品红溢色钳制
        out_rgb = rgb.copy()
        edge = band & (alpha > 0.0)
        if key_lower == "green":
            out_rgb[..., 1] = np.where(edge, np.minimum(g, np.maximum(r, b) + 8.0), g)
        else:
            lim = g + 8.0
            out_rgb[..., 0] = np.where(edge, np.minimum(r, lim), r)
            out_rgb[..., 2] = np.where(edge, np.minimum(b, lim), b)
    else:
        kr, kg, kb = parse_color(key_norm)
        dist = np.maximum(np.maximum(np.abs(r - kr), np.abs(g - kg)), np.abs(b - kb))
        seed = dist <= st
        lab, _ = _connected_components(seed)
        border_ids = np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))
        border_ids = border_ids[border_ids > 0]
        bg = np.isin(lab, border_ids) if len(border_ids) else np.zeros((h, w), dtype=bool)
        band = _dilate_mask(bg, edge_band)

        alpha = np.ones((h, w), dtype=np.float32)
        soft = _smoothstep(lo, hi, dist)
        alpha[band] = soft[band]
        alpha[bg] = 0.0

        # 对纯色底半透明抗锯齿边缘做背景色反混去白边/黑边（限制最小除数 0.25 避免噪点放大）
        out_rgb = rgb.copy()
        edge = band & (alpha > 0.0) & (alpha < 1.0)
        if edge.any():
            key_vec = np.array([kr, kg, kb], dtype=np.float32)
            a_safe = np.maximum(alpha[edge], 0.25)[:, None]
            out_rgb[edge] = (rgb[edge] - (1.0 - alpha[edge, None]) * key_vec) / a_safe

    # 若原图已有透明通道，保留原有透明区不被覆盖为不透明
    final_alpha = alpha * src_alpha
    a_u8 = np.clip(np.rint(final_alpha * 255.0), 0, 255).astype(np.uint8)
    rgba = np.dstack([np.clip(np.rint(out_rgb), 0, 255).astype(np.uint8), a_u8])

    crop_box = Box(0, 0, w, h)
    if trim_pad is not None:
        ys, xs = np.nonzero(rgba[..., 3] > 8)
        if len(ys) == 0:
            raise StateError("抠像后整张图全部透明，无法裁边，请调高 --strong 或检查 --key 颜色")
        x0 = max(0, int(xs.min()) - trim_pad)
        y0 = max(0, int(ys.min()) - trim_pad)
        x1 = min(w, int(xs.max()) + 1 + trim_pad)
        y1 = min(h, int(ys.max()) + 1 + trim_pad)
        crop_box = Box(x0, y0, x1 - x0, y1 - y0)
        rgba = rgba[y0:y1, x0:x1]

    result_img = Image.fromarray(rgba, "RGBA")
    _write(result_img, out, image)

    trans_ratio = round(float((rgba[..., 3] == 0).mean()), 4)
    data["透明像素占比"] = trans_ratio
    data["输出尺寸"] = f"{result_img.width}x{result_img.height}"
    if trim_pad is not None:
        data["裁切范围"] = crop_box.text()
    lines.append(f"抠像完成：输出 {result_img.width}x{result_img.height} RGBA，完全透明占比 {trans_ratio:.2%}")
    return data, lines


# ---------- 透明拼版连通域自动拆图 split-sprites ----------


def split_sprites(
    input_path: str,
    out_dir: str,
    prefix: str | None,
    names_text: str | None,
    alpha_thresh: int,
    min_area: int,
    pad: int,
    row_band: int | None,
    dry_run: bool,
) -> tuple[dict, list[str]]:
    """按透明通道连通域自动拆出精灵/道具拼版，逐个按独立掩码裁切并原子落盘。"""
    if bool(prefix is not None) == bool(names_text is not None):
        raise UsageError("--prefix 与 --names 必须二选一（按序号命名用 --prefix，指定逐个名称用 --names）")
    if prefix is not None and (not prefix or _PREFIX_BAD.search(prefix)):
        raise UsageError("--prefix 不能为空，也不能含空格或路径符号")
    if not 1 <= alpha_thresh <= 255:
        raise UsageError("--alpha-thresh 必须在 1 到 255 之间")
    if min_area < 1:
        raise UsageError("--min-area 必须大于等于 1")
    if not 0 <= pad <= 128:
        raise UsageError("--pad 必须在 0 到 128 之间")
    if row_band is not None and row_band < 1:
        raise UsageError("--row-band 必须大于等于 1")

    custom_names: list[str] | None = None
    if names_text is not None:
        custom_names = [p.strip() for p in names_text.split(",") if p.strip()]
        if not custom_names:
            raise UsageError("--names 不能为空")
        for nm in custom_names:
            if _PREFIX_BAD.search(nm):
                raise UsageError(f"--names 中的「{nm}」不能含空格或路径符号")
        if len(set(custom_names)) != len(custom_names):
            raise UsageError("--names 中存在重复名称")

    directory = Path(out_dir)
    if not directory.is_dir():
        raise StateError(f"输出目录不存在：{directory}")

    image = load(input_path)
    has_alpha = "A" in image.getbands() or image.info.get("transparency") is not None
    if not has_alpha:
        raise StateError("输入图片没有透明通道，无法按透明连通域拆图，请先用 image chroma-key 去底")

    rgba = np.asarray(image.convert("RGBA"), dtype=np.uint8)
    alpha = rgba[..., 3]
    if not (alpha <= alpha_thresh).any():
        raise StateError("输入图片整图不透明（无低于透明阈值的背景），请先用 image chroma-key 去底")

    labels, comps = _connected_components(alpha > alpha_thresh)
    items = [c for c in comps if c["area"] >= min_area]
    if not items:
        raise StateError(f"未检出面积 >= {min_area} 像素的透明前景区域，请检查 --min-area 或 --alpha-thresh")

    # 按行聚类后从左到右排序，比固定像素整除更稳定
    heights = [c["y1"] - c["y0"] for c in items]
    band = row_band if row_band is not None else max(1, int(round(float(np.median(heights)) * 0.6)))
    items.sort(key=lambda c: ((c["y0"] + c["y1"]) * 0.5, (c["x0"] + c["x1"]) * 0.5))
    grouped_rows: list[list[dict]] = []
    row_anchors: list[float] = []
    for c in items:
        cy = (c["y0"] + c["y1"]) * 0.5
        if not grouped_rows or cy - row_anchors[-1] > band:
            grouped_rows.append([c])
            row_anchors.append(cy)
        else:
            grouped_rows[-1].append(c)
    ordered: list[dict] = []
    for row in grouped_rows:
        row.sort(key=lambda c: (c["x0"] + c["x1"]) * 0.5)
        ordered.extend(row)

    if custom_names is not None and len(custom_names) != len(ordered):
        raise StateError(f"检出 {len(ordered)} 个前景精灵，但 --names 给了 {len(custom_names)} 个名称，数量不一致，已拒绝写出")

    h, w = alpha.shape
    plan: list[tuple[dict, Box, Path]] = []
    for idx, c in enumerate(ordered, start=1):
        fname = f"{custom_names[idx - 1]}.png" if custom_names else f"{prefix}-{idx:02d}.png"
        target = require_new_output(directory / fname, ALPHA_IMAGE)
        x0 = max(0, c["x0"] - pad)
        y0 = max(0, c["y0"] - pad)
        x1 = min(w, c["x1"] + pad)
        y1 = min(h, c["y1"] + pad)
        plan.append((c, Box(x0, y0, x1 - x0, y1 - y0), target))
    require_distinct([t for _, _, t in plan])

    if not dry_run:
        temps: list[TempOutput] = []
        try:
            for c, box, target in plan:
                sub = rgba[box.y : box.bottom, box.x : box.right].copy()
                lab_sub = labels[box.y : box.bottom, box.x : box.right]
                # 只保留当前连通域及其相邻零值透明区，抹除落入包围盒的邻近精灵边缘像素
                other = (lab_sub != 0) & (lab_sub != c["id"])
                if other.any():
                    sub[other, 3] = 0
                temp = TempOutput(target)
                temps.append(temp)
                _save(Image.fromarray(sub, "RGBA"), temp.path, image)
            commit_all(temps)
        except Exception:
            for temp in temps:
                temp.discard()
            raise

    out_records = [{"文件": t, "尺寸": f"{b.w}x{b.h}", "原图范围": b.text(), "面积像素": c["area"]} for c, b, t in plan]
    data = {
        "输入": _describe(image),
        "拆出数量": len(plan),
        "行聚类高度": band,
        "精灵": out_records,
        "输出": [t for _, _, t in plan],
    }
    lines = [f"按透明连通域拆出 {len(plan)} 个精灵（行聚类高 {band}px，留白 {pad}px）："]
    for rec in out_records:
        lines.append(f"  {rec['文件'].name}：{rec['尺寸']}（原图 {rec['原图范围']}，面积 {rec['面积像素']} px）")
    return data, lines
