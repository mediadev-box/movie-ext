#!/usr/bin/env python3
"""简介/富文本清洗：把资源站 CMS 的脏文本变成详情页能直接显示的纯文本。

现场遇到的三种脏法（都来自同一批 CMS 数据，只是坏在不同环节）：

1. 原样下发：`<p>13岁的美丽小女孩米雅…</p><p>…</p>`。飞牛详情页不渲染 HTML，
   标签会当正文显示。
2. 实体没解：`&nbsp;诡异末世降临…`。`&` 还在，解一次就干净。
3. 实体被拆过一层：`nbsp;诡异末世降临…`（只剩后半截），或者 `&amp;nbsp;`（二次
   转义）。这类文本里 `&` 已经在源头被吃掉，只反转义救不回来，必须把孤立的
   实体残骸（`nbsp;` / `amp;` / `quot;` / `#39;` …）当垃圾清掉。

所以这里做四件事，顺序不能换：**多轮反转义 → 块级标签转换行 → 去其余标签 →
清孤立实体残骸**，最后压空白。只处理展示文本，不碰播放字段、集数、季号。
"""
from __future__ import annotations

import html
import re

# 块级标签：换成换行，保留分段；其余标签直接去掉
_BLOCK_TAG = re.compile(r"<\s*(?:br|/p|/div|/li|/h[1-6]|/tr|/section|/article)\s*/?\s*>", re.I)
_ANY_TAG = re.compile(r"<[^>]{1,400}>")

# 孤立实体残骸：前面不是 & 也不是字母数字才算（完整的 `&nbsp;` 走反转义那条路）。
# 例：`nbsp;`、`amp;`、`quot;`、`#39;`、`#x27;`。不带上 & 就说明源头已经拆坏了。
_ORPHAN_ENTITY = re.compile(
    r"(?i)(?<![&0-9a-z_])(?:nbsp|amp|quot|apos|lsquo|rsquo|ldquo|rdquo|hellip|mdash|ndash|"
    r"ensp|emsp|thinsp|zwnj|zwj|shy|#\d{1,6}|#x[0-9a-f]{1,6});")

# 各种“看起来是空白”的字符，统一成普通空格
_SPACES = dict.fromkeys(map(ord, "\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005"
                                "\u2006\u2007\u2008\u2009\u200a\u200b\u202f\u205f"
                                "\u3000\ufeff"), " ")

MAX_UNESCAPE = 3   # `&amp;nbsp;` 这种最多拆三层，再多就是恶意构造了
MAX_TAG_ROUNDS = 2  # 去完标签可能又露出新的（`<scr<p>ipt>` 之类），再来一轮


def clean(value) -> str:
    """把一段 CMS 富文本洗成可显示的纯文本；非字符串按空串处理。"""
    text = value if isinstance(value, str) else ("" if value is None else str(value))
    if not text:
        return ""

    for _ in range(MAX_UNESCAPE):
        unescaped = html.unescape(text)
        if unescaped == text:
            break
        text = unescaped

    for _ in range(MAX_TAG_ROUNDS):
        before = text
        text = _BLOCK_TAG.sub("\n", text)
        text = _ANY_TAG.sub("", text)
        if text == before:
            break

    text = text.translate(_SPACES)
    text = _ORPHAN_ENTITY.sub(" ", text)

    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def clip(value, limit: int = 500) -> str:
    """清洗 + 截断（列表/详情卡片的 500 字上限）。"""
    return clean(value)[:limit]
