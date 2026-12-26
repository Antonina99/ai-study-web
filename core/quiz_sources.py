"""在混合检索结果内划定可出题的句子，保留原始文本、编号和定位信息用于复核。"""
import re

from core import quality


# 单独命中这些词不能证明配套资料讲的是当前章节。
_GENERIC = set(("需要 可以 处理 使用 通过 服务 方法 方式 进行 结构 任务 如何 不同 一个 数据 问题 模型 "
                "信息 内容 影响 结果 工作 课程 选择 系统 说明 不是 不能 自动 之间 应用 示例 课堂 "
                "案例 资料 当前 回答 例子 场景 介绍 项目 业务 相关 实际 主要 可用 方案 支持").split())


def _terms(text: str) -> set[str]:
    """保留完整英文技术词和中文双字词，排除泛用词。"""
    text = text.casefold()
    words = set(re.findall(r"[a-z][a-z0-9_+-]+", text))
    words.update(re.findall(r"(?=([\u4e00-\u9fff]{2}))", text))
    return words - _GENERIC


def _on_topic(text: str, heading: set[str], guide: set[str]) -> bool:
    """标题命中须有独立的导读线索。相邻二元词如“上下”和“下文”只算一处。"""
    words = _terms(text)
    shared = (heading & words) - {"代码", "工具", "生成"}
    corroborated = (guide & words) - {"代码", "工具", "生成"}
    for word in shared:
        if word.isascii() and len(word) >= 3 and word in guide:
            return True
        # 标题词未出现在导读时，单个偶合的二元词不能确定本节讨论的是同一件事。
        if word not in guide and len(corroborated) < 2:
            continue
        if any(other != word and other[0] != word[-1] and other[-1] != word[0]
               for other in corroborated):
            return True
    return False


def _eligible(entry: dict, heading: set[str], guide: set[str], corrected: bool):
    """逐句筛选。代码可依赖同一代码块的上下文，其余资料要逐句符合章节主题。"""
    original = entry["id"].startswith("original-")
    supplement = not original and not entry["id"].startswith("guide-")
    code = entry["id"].startswith("code-") and not entry.get("summary_only")
    # 复核导读明确指出需校订时，保留原文供阅读，不从口误或未经核实的例子构题。
    if original and corrected:
        return
    if supplement and not heading:
        return
    if code and not _on_topic(entry["text"], heading, guide):
        return
    lines = entry["text"].splitlines() if code else re.split(r"(?<=[。！？])|\n", entry["text"])
    for line in lines:
        sentence = line.strip()
        if not sentence or quality._source_sentence(entry, sentence) != sentence:
            continue
        # 这类话只有连上前文才知道主语，无法独立出题。
        if not code and re.match(r"^(?:外部)?(?:校订[：:]\s*)?(?:前者|后者|上述两者|该做法|该方案|它们|他在|她在)", sentence):
            continue
        if original:
            words = _terms(sentence)
            # 只从有导读印证的转写中抽题。尤其避免把转写错的英文词当成标准术语。
            if (sentence.startswith(("就因为", "所以他", "所以它", "就说明"))
                    or not words & heading or len(words & guide) < 2
                    or any(w.isascii() for w in words - guide - heading)
                    or re.search(r"比如说|的话|对不对|是不是|同学|大家|就是说|你看|东西|其实|这个位置|长这个样子|"
                                 r"希望说|我希望|我们希望|[?？]", sentence)):
                continue
        if supplement and not code and not _on_topic(sentence, heading, guide):
            continue
        yield sentence


def select(entries: list[dict], section: dict | str | None) -> list[dict]:
    """只约束指定章节。无章节或没有复核导读的旧资料仍采用原检索范围。"""
    if not section:
        return entries
    title = section if isinstance(section, str) else section.get("title", "")
    guide_text = "\n".join(e["text"] for e in entries if e["id"].startswith("guide-"))
    if not guide_text:
        return entries
    heading, guide = _terms(title or ""), _terms(guide_text)
    result = []
    for entry in entries:
        sentences = list(_eligible(entry, heading, guide, "校订" in guide_text))
        if sentences:
            result.append({**entry, "quiz_sentences": sentences})
    # 先看本节导读，再看补充依据，保持同类来源内部的检索排序。
    return sorted(result, key=lambda e: not e["id"].startswith("guide-"))


def prompt_text(entries: list[dict]) -> str:
    """每行一条备选句，不能从上下文另挑一段未获准的转写。"""
    blocks = []
    for entry in entries:
        header = f"[{entry['id']} | {entry['course']} | {entry['section']} | {entry['marker']}]"
        sentences = entry.get("quiz_sentences")
        if sentences:
            blocks.append(header + "\n" + "\n".join(sentences))
        else:
            blocks.append(header + " " + entry["text"])
    return "\n\n".join(blocks)
