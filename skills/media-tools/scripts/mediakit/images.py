"""图片处理：裁切、切分、拼板、并排、对比、区域替换、按像素合成、尺寸整理。

所有操作都是确定性的：同样的输入得到同样的输出。
替换和合成会在落盘后重新读取输出文件，逐像素核验改动范围之外与底图一致。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

from .errors import EnvError, StateError, UsageError
from .outputs import IMAGE_EXT, LOSSLESS_IMAGE, TempOutput, require_distinct, require_input, require_new_output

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
