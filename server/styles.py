"""VIP 消息样式：白名单、归一化与权限。

设计原则：
1. 样式是**结构化枚举**，不是自由文本——客户端不能塞 HTML、CSS 或任意字符串，
   避免渲染层被注入；颜色只接受调色板名称或严格的 #RRGGBB。
2. 样式的“有没有资格用”由服务端按用户 VIP 标记判定，客户端传什么都不作数。
3. 归一化后的结果才是落库、广播、回放使用的唯一形态，保证历史消息与实时消息一致。
"""
from __future__ import annotations

import re
from typing import Any

HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")

# 调色板：均为白底可读的中深色，命名同时作为协议里的 color 取值
PALETTE: dict[str, str] = {
    "rose": "#E11D48",
    "orange": "#EA580C",
    "amber": "#B45309",
    "green": "#15803D",
    "teal": "#0E7490",
    "blue": "#1D4ED8",
    "violet": "#7C3AED",
    "pink": "#DB2777",
    "slate": "#334155",
    "gold": "#A16207",
}

EFFECT_FLAGS = ("bold", "italic", "glow", "gradient")
EFFECTS = ("normal",) + EFFECT_FLAGS   # normal = 无额外效果，仅用于协议文档与兼容

# 渐变效果由客户端在首尾色之间插值；这里给出每种颜色对应的第二色，保证两端都在调色板内
GRADIENT_PARTNER = {
    "#E11D48": "#7C3AED",
    "#EA580C": "#DB2777",
    "#B45309": "#A16207",
    "#15803D": "#0E7490",
    "#0E7490": "#1D4ED8",
    "#1D4ED8": "#7C3AED",
    "#7C3AED": "#DB2777",
    "#DB2777": "#EA580C",
    "#334155": "#0E7490",
    "#A16207": "#EA580C",
}

MAX_EFFECT_COLOR = 500  # 渐变按字符着色，超长消息退化为单色，避免渲染卡顿


def resolve_color(value: str) -> str | None:
    """把调色板名称或 #RRGGBB 归一为大写十六进制；非法值返回 None。"""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text.lower() in PALETTE:
        return PALETTE[text.lower()]
    if HEX_COLOR.match(text):
        return text.upper()
    return None


def normalize_style(raw: Any) -> dict[str, Any] | None:
    """校验并归一化客户端提交的样式；None 表示不使用样式。

    效果支持多选：`effects` 为数组（如 ["bold","glow"]）；为兼容早期客户端，
    仍接受单个 `effect` 字符串（"normal" 表示无效果）。
    非法输入一律抛 ValueError，由调用方转成 INVALID_MESSAGE。
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("payload.style 必须是 JSON 对象")

    unknown = set(raw) - {"color", "effect", "effects"}
    if unknown:
        raise ValueError(f"payload.style 含未知字段: {', '.join(sorted(unknown))}")

    color = resolve_color(raw.get("color", ""))
    if color is None:
        raise ValueError("style.color 必须是调色板名称或 #RRGGBB")

    effects = raw.get("effects")
    if effects is None:
        legacy = raw.get("effect", "normal")
        if legacy not in EFFECTS:
            raise ValueError(f"style.effect 只能是 {', '.join(EFFECTS)}")
        effects = [] if legacy == "normal" else [legacy]
    elif isinstance(effects, str):
        effects = [effects]

    if not isinstance(effects, (list, tuple)):
        raise ValueError("style.effects 必须是数组")

    selected = []
    for effect in effects:
        if not isinstance(effect, str) or effect not in EFFECT_FLAGS:
            raise ValueError(f"style.effects 只能包含 {', '.join(EFFECT_FLAGS)}")
        if effect not in selected:
            selected.append(effect)

    # 固定顺序，保证同一组效果得到同一个标签与同一份落库 JSON
    return {"color": color, "effects": [effect for effect in EFFECT_FLAGS if effect in selected]}


def partner_color(color: str) -> str:
    return GRADIENT_PARTNER.get(color.upper(), "#7C3AED")


def is_vip(user: dict[str, Any] | None) -> bool:
    return bool(user and user.get("is_vip"))


class VipRequired(PermissionError):
    """非 VIP 用户提交了样式；单独成类以便返回 VIP_REQUIRED 而不是笼统的权限拒绝。"""

    code = "VIP_REQUIRED"


def style_brief(style: dict[str, Any] | None) -> str:
    """日志用的一句话描述（不含用户正文），兼容新旧两种结构。"""
    if not style:
        return "plain"
    effects = style.get("effects")
    if effects is None:
        legacy = style.get("effect", "normal")
        effects = [] if legacy == "normal" else [legacy]
    return f"{'+'.join(effects) or 'plain'}:{style.get('color')}"
