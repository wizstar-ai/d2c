#!/usr/bin/env python3
"""figma_fidelity.py — 高保真 CSS 换算工具（借鉴 figma-to-code）。

集中放置与「还原度」强相关、且不依赖本 skill IR 结构的纯函数：
  - 弧度和像素单位换算
  - 渐变精确换算：线性(stop 投影到渐变线)、径向(椭圆+圆心)、角向(起始角+圆心)
  - 元素旋转 bake 进渐变角度（避免 CSS rotate 改变渐变方向）
  - letter-spacing 百分比→px 换算

所有函数输入为「Figma 原始/归一化后的朴素 dict/数值」，输出为 CSS 字符串或数值，
不读写本 skill 的 IR 对象，便于单测与跨 skill 复用。
"""
from __future__ import annotations

import math
import re
from typing import Any, Callable, Dict, Optional


# ─── 单位换算 ──────────────────────────────────────────────────────────

def rad_to_deg(rad: float) -> float:
    """弧度 → 度。Figma REST 的 rotation 字段为弧度，CSS 需要度。"""
    return rad * (180.0 / math.pi)


def px(value: float) -> str:
    """数值 → px；保留 2 位小数以忠实还原亚像素尺寸（取整会产生 1px 边界伪影）。"""
    rounded = round(float(value), 2)
    return f"{int(rounded)}px" if rounded == int(rounded) else f"{rounded:g}px"


# ─── 渐变 ────────────────────────────────────────────────────────────────

def gradient_css(
    paint: Dict[str, Any],
    node_w: float,
    node_h: float,
    color_css: Callable[[Dict[str, Any]], Optional[str]],
) -> Optional[str]:
    """把一个渐变 paint 精确换算为 CSS 渐变字符串。

    - 线性：按 node 宽高把 handle 转像素向量算角度，并把每个 stop **投影到渐变线**
      得到真实百分比（而非直接套用 Figma 的归一化 position，后者在非 45°/非正方形
      节点上会偏移）。
    - 径向：由三个 handle 还原 `ellipse rx% ry% at cx% cy%`。
    - 角向：还原 `from Ndeg at cx% cy%`。
    - 菱形：降级为径向椭圆（CSS 无原生菱形渐变）。

    color_css: 把归一化 color dict 渲染为 CSS 颜色串的回调（本 skill 传 css_rgb；
    其 alpha 已在 IR 阶段 bake 了 paint opacity）。
    """
    ptype = paint.get("type")
    stops = paint.get("gradientStops") or []
    handles = paint.get("gradientHandlePositions") or []
    W = float(node_w) or 1.0
    H = float(node_h) or 1.0

    def stop_color(s: Dict[str, Any]) -> str:
        return color_css(s.get("color")) or "rgba(0,0,0,0)"

    def simple_stops() -> str:
        # 句柄缺失时的降级：直接按归一化 position 排布（不做投影）
        ordered = sorted(stops, key=lambda s: float(s.get("position", 0) or 0))
        return ", ".join(
            f"{stop_color(s)} {round(float(s.get('position', 0) or 0) * 100, 2):g}%" for s in ordered
        )

    if not stops:
        return None

    if ptype == "GRADIENT_LINEAR":
        if len(handles) < 2:
            return f"linear-gradient(180deg, {simple_stops()})"  # 降级：默认自上而下
        h0, h1 = handles[0], handles[1]
        dx = (float(h1.get("x", 1)) - float(h0.get("x", 0))) * W
        dy = (float(h1.get("y", 0)) - float(h0.get("y", 0))) * H
        angle_rad = math.atan2(dx, -dy)
        deg = round((rad_to_deg(angle_rad) + 360) % 360, 1)
        line_len = abs(W * math.sin(angle_rad)) + abs(H * math.cos(angle_rad))
        start_x = W / 2 - line_len / 2 * math.sin(angle_rad)
        start_y = H / 2 + line_len / 2 * math.cos(angle_rad)
        parts = []
        for s in stops:
            t = float(s.get("position", 0) or 0)
            pxv = (float(h0.get("x", 0)) + t * (float(h1.get("x", 1)) - float(h0.get("x", 0)))) * W
            pyv = (float(h0.get("y", 0)) + t * (float(h1.get("y", 0)) - float(h0.get("y", 0)))) * H
            proj = (pxv - start_x) * math.sin(angle_rad) + (pyv - start_y) * (-math.cos(angle_rad))
            pct = round(proj / line_len * 100, 2) if line_len else 0
            parts.append(f"{stop_color(s)} {pct:g}%")
        return f"linear-gradient({deg:g}deg, {', '.join(parts)})"

    if ptype == "GRADIENT_RADIAL" or ptype == "GRADIENT_DIAMOND":
        if len(handles) < 3:
            return f"radial-gradient(circle, {simple_stops()})"  # 降级
        c, hx, hy = handles[0], handles[1], handles[2]
        rw = round(math.hypot(float(hx.get("x", 0)) - float(c.get("x", 0)),
                              float(hx.get("y", 0)) - float(c.get("y", 0))) * 100, 1)
        rh = round(math.hypot(float(hy.get("x", 0)) - float(c.get("x", 0)),
                              float(hy.get("y", 0)) - float(c.get("y", 0))) * 100, 1)
        cx = round(float(c.get("x", 0.5)) * 100, 1)
        cy = round(float(c.get("y", 0.5)) * 100, 1)
        parts = [f"{stop_color(s)} {round(float(s.get('position', 0) or 0) * 100, 1):g}%" for s in stops]
        return f"radial-gradient(ellipse {rw:g}% {rh:g}% at {cx:g}% {cy:g}%, {', '.join(parts)})"

    if ptype == "GRADIENT_ANGULAR":
        if len(handles) < 2:
            return f"conic-gradient(from 0deg, {simple_stops()})"  # 降级
        c, h = handles[0], handles[1]
        deg = round(rad_to_deg(math.atan2(float(h.get("y", 0)) - float(c.get("y", 0)),
                                          float(h.get("x", 1)) - float(c.get("x", 0)))), 1)
        cx = round(float(c.get("x", 0.5)) * 100, 1)
        cy = round(float(c.get("y", 0.5)) * 100, 1)
        parts = [f"{stop_color(s)} {round(float(s.get('position', 0) or 0) * 100, 1):g}%" for s in stops]
        return f"conic-gradient(from {deg:g}deg at {cx:g}% {cy:g}%, {', '.join(parts)})"

    return None


def bake_rotation_into_linear_gradient(value: str, rotation_deg: float) -> str:
    """把元素旋转角度 bake 进 linear-gradient 的角度，避免再叠加 CSS rotate()。

    screen_angle = (local_angle + rotation_deg) % 360。仅处理 linear-gradient；
    其余渐变原样返回。
    """
    if not value or "linear-gradient(" not in value:
        return value

    def _replace(m):
        local = float(m.group(1))
        adjusted = round((local + rotation_deg + 360) % 360, 2)
        return f"linear-gradient({adjusted:g}deg,"

    return re.sub(r"linear-gradient\(([0-9.]+)deg,", _replace, value)


# ─── 排版 ────────────────────────────────────────────────────────────────

def letter_spacing_css(typography: Dict[str, Any]) -> Optional[str]:
    """letter-spacing：PERCENT 单位按字号换算为 px（CSS 不接受 letter-spacing 百分比）。"""
    ls = typography.get("letterSpacing")
    if ls in (None, 0):
        return None
    if typography.get("letterSpacingUnit") == "PERCENT":
        font_size = float(typography.get("fontSize") or 0)
        if not font_size:
            return None
        return px(ls / 100.0 * font_size)
    return px(ls)
