"""对生成结果做可复现的结构和证据检查，不把规则命中当成语义正确。"""
import re
import unicodedata

from core import evidence


def _evidence_issue(q: dict, entries: list[dict]) -> str:
    """返回拒收原因。只信任本轮可定位的片段，不接受模型提供的位置。"""
    known = {e["id"]: e for e in entries}
    ids = q.get("citation_ids", [])
    quotes = q.get("evidence_quotes") or {}
    if not ids or len(ids) > 2 or set(quotes) != set(ids):
        return "缺少证据摘录或编号不一致"
    if any(key not in known or not evidence.supports_quote(known[key], quote)
           for key, quote in quotes.items()):
        return "摘录无法在指定片段中复核"
    # 只检查明确要求读数的同单位选择题，计算和换算题不能按字面数字判断。
    if re.search(r"表中|表格|记录的|实测值|配置的", q["q"]) and not re.search(
            r"换算|计算|相差|比例|倍数|合计", q["q"]):
        numbers = [re.fullmatch(r"(\d+(?:\.\d+)?)\s*(毫秒|秒|ms|s|%|个|条)?", opt)
                   for opt in q["options"]]
        if all(numbers) and len({m[2] for m in numbers}) == 1:
            value = numbers[q["answer"]][1]
            if not re.search(r"(?<![\d.])" + re.escape(value) + r"(?!\d|\.\d)", "\n".join(quotes.values())):
                return "选择的读数未在对应摘录中出现"
    reason = q.get("analysis", {}).get("correct_reason") or q.get("explain", "")
    for piece in re.findall(r"""['‘“"]([^'’”"\n]{6,100})['’”"]""", reason):
        if re.search(r"[\u4e00-\u9fff]", piece) and not any(
                evidence.supports_quote(known[key], piece) for key in quotes):
            return "解析中的直接引语没有对应原句"
    # 组件能做什么不能单独证明它是某个场景下唯一、最优的选项。
    preference = r"最(?:应|适合|合理|优)|更(?:适合|适配)|应优先|应如何(?:选择|组织|选型)"
    if re.search(preference, q["q"]) and not any(
            re.search(r"优先|首选|更适合|建议先|更适配", clause) and
            not re.search(r"不|未必|禁止|无法", clause)
            for quote in quotes.values() for clause in re.split(r"[。；，\n]", quote)):
        return "技术取舍缺少直接比较或优先级依据"
    return ""


def _option_key(value: str) -> str:
    """排除仅空格、大小写、全半角和小数尾零有区别的选项。"""
    text = "".join(unicodedata.normalize("NFKC", value).casefold().split())
    number = re.fullmatch(r"([+-]?)(\d+)(?:\.(\d+))?([a-z%毫秒分钟个条]*)", text)
    if not number:
        return text
    fraction = (number[3] or "").rstrip("0")
    integer = number[2].lstrip("0") or "0"
    sign = "-" if number[1] == "-" and (integer != "0" or fraction) else ""
    return sign + integer + ("." + fraction if fraction else "") + number[4]


def _source_sentence(entry: dict, quote: str) -> str:
    """定位到本地完整行或句，避免从句中截掉否定、前提或数值单位。"""
    text, quote = entry["text"], quote.strip()
    start = text.find(quote)
    if start < 0 or text.find(quote, start + 1) >= 0:
        return ""
    end = start + len(quote)
    separators = "\n" if entry["id"].startswith("code-") else "\n。！？"
    left = max(text.rfind(c, 0, start) for c in separators) + 1
    if text[end - 1] not in separators:
        end = next((pos + 1 for pos in range(end, len(text)) if text[pos] in separators), len(text))
    sentence = text[left:end].strip()
    if (not 8 <= len(sentence) <= 240 or sentence.startswith(("…", "Q：", "Q:"))
            or sentence.endswith(("…", "？", "?")) or re.search(r"____|~~~|```|敏感配置已省略", sentence)):
        return ""
    return sentence


def _masked_sentence(sentence: str, term: str) -> str:
    """仅掩去一个完整的术语或数值，禁止把 FastMCP 中的 MCP 单独挖空。"""
    if len(term) > len(sentence) / 2 or sentence.casefold().count(term.casefold()) != 1:
        return ""
    left = r"(?<![a-zA-Z0-9_])" if term[0].isascii() and term[0].isalnum() else ""
    right = r"(?![a-zA-Z0-9_])" if term[-1].isascii() and term[-1].isalnum() else ""
    if re.fullmatch(r"\d+(?:\.\d+)?", term):
        left += r"(?<!\d\.)(?<![-−])"
        right += r"(?!\.\d)"
    return re.sub(left + re.escape(term) + right, "____", sentence, count=1) if term in sentence else ""


def _verified_cloze(q: dict, entries: list[dict]) -> tuple[list[dict], str, str]:
    """逐项代入同一上下文，完整句须且只能由答案项还原。"""
    options, answer = q["options"], q["answer"]
    if len({_option_key(v) for v in options}) < 4 or any(
            not re.search(r"\w", v) or len(v) > 56 or re.search(
                r"[\r\n]|____|https?://|]\(|(?:original|guide|code|note|pdf)-\d", v) for v in options):
        return [], "", "选项重复或包含不可用内容"
    known = {e["id"]: e for e in entries}
    term = options[answer]
    sources = []
    for key in q["citation_ids"]:
        quote = q["evidence_quotes"][key]
        sentence = _source_sentence(known[key], quote)
        stem = _masked_sentence(sentence, term)
        if term not in quote or "____" not in stem:
            return [], "", "无法在所引资料中唯一定位完整答案和上下文"
        for i, choice in enumerate(options):
            restored = stem.replace("____", choice)
            if i != answer and any(evidence.supports_quote(e, restored) for e in entries):
                return [], "", "存在能还原另一条资料原句的干扰项"
        sources.append({**known[key], "quote": sentence})
    return sources, _masked_sentence(sources[0]["quote"], term), ""


def verified_quiz(q: dict, entries: list[dict]) -> tuple[dict | None, str]:
    """保留核对过的原句和选项，由本地构造题干及解析，不使用模型猜测的理由。"""
    issue = _evidence_issue(q, entries)
    if issue:
        return None, issue
    sources, stem, issue = _verified_cloze(q, entries)
    if issue:
        return None, issue
    source = sources[0]
    quote = source["quote"]
    options, answer = q["options"], q["answer"]
    label = "来源摘要" if source.get("summary_only") else {
        "code": "示例代码", "pdf": "课件", "note": "课堂笔记",
        "original": "课程转写", "guide": "课程导读"}.get(source["id"].split("-")[0], "课程资料")
    if q.get("task") == "verify" and len(quote) <= 100 and "\n" not in quote and label != "示例代码":
        prompt = f"核对{label}中的案例或原理，哪一项完整保留了资料中的表述？"
        options = [stem.replace("____", v) for v in options]
    else:
        prompt = f"根据{label}，补全下列内容中的空白处。\n\n```text\n{stem}\n```"
    reason = f"{label}中可核对的完整内容为\n\n```text\n{quote}\n```"
    analysis = {"correct_reason": reason, "wrong_reasons": "其余三项替换了这一处的内容，均无法还原该条记录。",
                "interview_tips": "面试时可以说明这段代码的输入、处理过程和输出。" if label == "示例代码"
                else "面试时可以结合材料中的场景，说明这一结论的适用条件。"}
    return {"q": prompt, "options": options, "answer": answer, "analysis": analysis, "explain": reason,
            "citations": sources, "citation_status": f"已核对{label}及答案唯一性",
            "question_kind": "course_ai", "verified_completion": True, "tested_term": q["options"][answer]}, ""


def quiz_signature(question: dict) -> tuple[str, str]:
    """按资料句和考查目标去重，避免转成不同题型后再次出同一题。"""
    citations = question.get("citations") or [{}]
    quote = citations[0].get("quote") or question["q"]
    term = question.get("tested_term") or question["options"][question["answer"]]
    return _option_key(quote), _option_key(term)


def quiz_issue(q: dict, entries: list[dict]) -> str:
    """返回与在线出题完全一致的拒收原因。"""
    return verified_quiz(q, entries)[1]


def remap_letters(text: str, indices: list[int]) -> str:
    """只同步解析里的选项标号，不改 API、模型名称和普通英文。"""
    labels = {chr(65 + old): chr(65 + new) for new, old in enumerate(indices)}
    return re.sub(r"(?:(?<=选项)|(?<=选择)|(?<=选)|(?<![A-Za-z0-9_])"
                  r"(?=[A-D]\s*(?:错|对|项|选项|正确|不对|不成立|虽然?|属于?|违反|中|是|[：:、，,]|和\s*[A-D])))"
                  r"([A-D])(?![A-Za-z0-9_])", lambda m: labels.get(m[1], m[1]), text)


def abstention(answer: str) -> bool:
    """只识别首句或整段明确声明无法作答的情况，保留局部缺资料的有效解答。"""
    answer = answer.strip().replace("**", "")
    first = re.split(r"[。！？\n]", answer, maxsplit=1)[0]
    return bool(re.match(r"^(?:本轮|当前|所给|本课)(?:检索到的|课程)?资料(?:中)?(?:未提供|没有提供|未提及|无法确定)", first)
                and not re.search(r"但|不过|然而|另一方面|可以确认", answer)
                and (answer.rstrip("。") == first or answer.rstrip("。").endswith("本轮资料未提供该信息")))


def guided_practice(course: dict, title: str, section: dict | None, count: int):
    """从本课导读抽取可逐字复核的术语填空，供缺题时使用。"""
    if count <= 0:
        return
    summary = course.get("summary") or {}
    keywords = summary.get("keywords") or []
    pool = {}
    for word in keywords:
        term = word.strip()
        if 2 <= len(term) <= 40 and "____" not in term:
            pool.setdefault(term.casefold(), term)
    if len(pool) < 3:
        return
    used, used_sentences, used_stems = set(), set(), set()
    # 关键词可能只列英文名称。限定中文复合词的两部分，避免截取“选择模型”之类的动宾短语。
    compound = re.compile(
        r"(?:^|[^\u4e00-\u9fff]|[的和与或等给将为用按把在])"
        r"((?:向量|语义|关键词|全文|图像|文本|多模态|混合|结构化|关系型|商品|订单|业务|企业|"
        r"工具|函数|流程|任务|模型|前缀|解码|语言|视觉|生成式|本地|分布式|并行|量化)"
        r"(?:数据库|知识库|检索|查询|调用|缓存|协议|模型|编排|推理|训练|部署|算法))")
    for entry in evidence.guides(course, title, section):
        if entry["id"].startswith("guide-0-"):
            continue
        terms = [*pool.values(), *re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,}(?: [A-Za-z][A-Za-z0-9_-]+)*",
                                            entry["marker"])]
        for sentence in re.split(r"(?<=[。！？])", entry["text"]):
            sentence = sentence.strip()
            folded = sentence.casefold()
            if not 18 <= len(sentence) <= 230 or folded in used_sentences or "____" in sentence:
                continue
            for term in sorted(terms, key=len, reverse=True) + compound.findall(sentence):
                if (term not in sentence or term.casefold() in used or len(term) > len(sentence) / 2
                        or term in {"使用", "处理", "区别", "如何"}):
                    continue
                # 不将 MCP 从 FastMCP 中挖掉。相同术语多次出现时必须同时遮盖。
                pattern = rf"(?<![A-Za-z0-9_-]){re.escape(term)}(?![A-Za-z0-9_-])"
                stem = re.sub(pattern, "____", sentence)
                if term.casefold() in stem.casefold() or stem.casefold() in used_stems:
                    continue
                options = [v for k, v in pool.items() if k not in folded and term.casefold() not in k
                           and (term.isascii() or not v.endswith(term[-2:]))
                           and stem.replace("____", v) not in entry["text"]]
                if len(options) < 3:
                    continue
                options.sort(key=lambda v: (v.isascii() != term.isascii(), abs(len(v) - len(term))))
                used.add(term.casefold())
                used_sentences.add(folded)
                used_stems.add(stem.casefold())
                yield {"q": "按本课导读原句，空白处应填哪个词？\n\n" + stem,
                       "options": [term, *options[:3]], "answer": 0, "explain": sentence,
                       "question_kind": "course_text", "source": "导读填空题（本地补题）",
                       "citations": [{**entry, "quote": sentence}], "citation_status": "已核对导读原句"}
                count -= 1
                if not count:
                    return
                break
