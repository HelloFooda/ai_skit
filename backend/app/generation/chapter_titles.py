"""章节标题的规范化与排序：中文数字、自动补序号、序章最前 / 终章最后。

## 为什么需要规范化

用户在第 2 条需求里的真实痛点是「每章都得手打『第一章：』标题行」。改成结构化
输入后，标题只是一个**名字**（「雨夜来客」），序号由位置决定。但下游有两处依赖
标题里的章节标记：

1. `archive._chapter_dir_name` 取标题主名做目录名——没有「第X章」就退化成整行标题；
2. `asset_store._chapter_sort_key` 排序——没有数字就落到最后一档。

所以服务端统一补序号。**产出中文数字**，与磁盘现有目录（`第一章/`）一致；
若产出阿拉伯数字，同一本书重跑会多出 `第2章/` 而旧的 `第二章/` 不自动清理
（归档层明确「不做静默清理」），资产库里同一章会显示两次。

## 只动元数据

本模块只处理标题字符串，**绝不接触正文**。正文的逐字保真由
`generation/graph.py` 到 `agent.run_chapter_agent` 那条链路负责。

## 排序的三档

```
(0, 0, name)     序章 / 序幕 / 楔子 / 引子        —— 永远最前
(1, n, name)     第X章（中文或阿拉伯数字都可）    —— 按数字
(1, 9999, name)  其它（纯名字、番外等）           —— 正文档末尾
(2, 0, name)     终章 / 尾声 / 后记 / 番外        —— 永远最后
```
"""

from __future__ import annotations

import re

#: 前置节：排在最前。
PRELUDE = frozenset({"序章", "序幕", "楔子", "引子"})
#: 收尾节：排在最后。
CODA = frozenset({"终章", "尾声", "后记", "番外"})

#: 章节标题主名。与 `archive._HEADING_MAIN`、`chapters._HEADING_RE` 同一口径
#: （第X章/回/节/部/篇/集 + 惯用节名）。
#:
#: **必须锚定在标题开头**（`^`）。用不带锚点的 `search` 会把「标题里恰好含这几个字」
#: 的普通标题误判成「已含章节标记」：`序章的雨` 会被当成前置节排到全书最前、
#: `回忆第一章的雨夜` 会与真正的第一章同号、排序退化成字符串比较，
#: 而磁盘目录名跟着错（`第一章` 撞名变成 `第一章-2`）。三章里两章序号错，
#: 用户还看不到任何提示。`chapters._HEADING_RE` 本来就是行首锚定的，这里对齐它。
#: 「第X章」后面可以跟任意标题正文（`第二章：雨夜来客`），但惯用节名（序章/楔子/
#: 终章…）是**整词**——它们本身就是一个完整标题。`序章的雨` 是「标题叫『序章的雨』」，
#: 不是「序章 + 的雨」；把它当章节标记会排错档、并让后续章节序号全错。
#: 所以惯用节名只允许后面跟分隔符（`序章：xxx`）或直接结束。
_HEADING_MAIN = re.compile(
    r"^[ \t]*(?:[^\w\s]{1,3}[ \t]*)?(?P<label>"
    r"(?:第[零〇一二三四五六七八九十百千万两0-9]+[章节回部篇集]"
    r"|(?:序章|序幕|楔子|引子|终章|尾声|后记|番外)(?=[ \t]*[：:、.．]|[ \t]*$))"
    r")"
)
#: 从标题里抽数字部分（中文或阿拉伯）。
_NUM = re.compile(r"第([零〇一二三四五六七八九十百千万两0-9]+)")

_CN_DIGITS = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000}
_CN_OUT = "零一二三四五六七八九"


def _parse_number(text: str) -> int | None:
    """`一` / `十二` / `一百零一` / `12` → int。解析不了返回 None。"""
    if not text:
        return None
    if text.isdigit():
        return int(text)
    total = 0
    current = 0
    for char in text:
        if char in _CN_DIGITS:
            current = _CN_DIGITS[char]
        elif char in _CN_UNITS:
            unit = _CN_UNITS[char]
            # 「十二」= 1*10 + 2；单独一个「十」前面没有数字时按 1 算
            total += (current or 1) * unit
            current = 0
        else:
            return None
    return total + current


def cn_number(number: int) -> str:
    """1..999 → 中文数字。超出范围退回阿拉伯数字（不抛异常，别把生成链路带崩）。

    调用方（`normalize_chapter_title`）的 `index` 从 1 起，正常不会越界；
    但函数本身不假设调用方守规矩——返回 `"0"` / `"-1"` 虽然难看，总比抛异常
    把整条生成链路带崩好。`str()` 兜底同时挡住了 `bool`（`True` 会变成 `"True"`，
    但没人会拿布尔当章号；真要挡得写 `isinstance`，这里不值得）。
    """
    if not isinstance(number, int) or number <= 0 or number > 999:
        return str(number)
    if number < 10:
        return _CN_OUT[number]
    if number < 20:
        return "十" + (_CN_OUT[number % 10] if number % 10 else "")
    if number < 100:
        tens, ones = divmod(number, 10)
        return _CN_OUT[tens] + "十" + (_CN_OUT[ones] if ones else "")
    hundreds, rest = divmod(number, 100)
    head = _CN_OUT[hundreds] + "百"
    if not rest:
        return head
    if rest < 10:
        return head + "零" + _CN_OUT[rest]
    # 110 要说「一百一十」而不是「一百十」：十位是 1 时也要显式写出「一」
    tens, ones = divmod(rest, 10)
    middle = (_CN_OUT[tens] if tens else "") + "十"
    return head + middle + (_CN_OUT[ones] if ones else "")


def normalize_chapter_title(raw: str, index: int) -> str:
    """规范化标题：空 → `第N章`；已含章节标记 → 原样；纯名字 → `第N章：名字`。

    只处理标题元数据，不碰正文。`index` 从 1 起。
    """
    text = (raw or "").strip()
    if not text:
        return f"第{cn_number(index)}章"
    if _HEADING_MAIN.match(text):
        # 标题**以**「第X章」或惯用节名开头：原样保留，避免出现「第二章：第二章：…」
        return text
    return f"第{cn_number(index)}章：{text}"


def chapter_label(name: str) -> str:
    """取标题的「主名」（`第一章` / `序章` / …）。取不到返回空串。

    归档层用它决定章节目录名。**必须与 `chapter_sort_key` 同口径**——两处各写
    一份正则就会分叉：同一标题在排序里是普通章节、在目录名里成了前置节。
    """
    match = _HEADING_MAIN.match(name or "")
    return match.group("label") if match else ""


def chapter_sort_key(name: str) -> tuple[int, int, str]:
    """章节排序键：前置节 < 正文章节（按数字）< 其它 < 收尾节。"""
    match = _HEADING_MAIN.match(name or "")
    label = match.group("label") if match else (name or "")
    if label in PRELUDE:
        return (0, 0, name)
    if label in CODA:
        return (2, 0, name)
    number = _parse_number_from_label(label)
    if number is not None:
        return (1, number, name)
    # 没有章节标记的纯名字：归到正文档末尾，不混进前置/收尾
    return (1, 9999, name)


def _parse_number_from_label(label: str) -> int | None:
    """从「第二章」这样的主名里抽数字。没有「第…」结构返回 None。"""
    match = _NUM.search(label or "")
    if not match:
        return None
    return _parse_number(match.group(1))
