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
    """比较选项时统一全半角和等值读数，用精确分数避免小数换算误差。"""
    from fractions import Fraction

    text = "".join(unicodedata.normalize("NFKC", value).casefold().split())
    if len(text) > 80:
        return text
    number = re.fullmatch(r"([+−-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+))([a-z%μ微毫秒分钟个条]*)", text)
    if not number:
        return text
    amount = Fraction(number[1].replace("−", "-"))
    unit = number[2]
    micros = {"微秒": 1, "μs": 1, "us": 1, "毫秒": 1000, "ms": 1000,
              "秒": 1000000, "秒钟": 1000000, "s": 1000000, "分钟": 60000000, "min": 60000000}
    if unit in micros:
        return f"{amount * micros[unit]}μs"
    if unit == "%":
        return str(amount / 100)
    return f"{amount}{unit}"


def _source_sentence(entry: dict, quote: str) -> str:
    """定位到本地完整行或句，避免从句中截掉否定、前提或数值单位。"""
    text, quote = entry["text"], quote.strip()
    start = text.find(quote)
    if start < 0 or text.find(quote, start + 1) >= 0:
        return ""
    end = start + len(quote)
    separators = "\n" if entry["id"].startswith("code-") and not entry.get("summary_only") else "\n。！？"
    left = max(text.rfind(c, 0, start) for c in separators) + 1
    if text[end - 1] not in separators:
        end = next((pos + 1 for pos in range(end, len(text)) if text[pos] in separators), len(text))
    sentence = text[left:end].strip()
    if (not 8 <= len(sentence) <= 240 or sentence.startswith(("…", "Q：", "Q:"))
            or sentence.endswith(("…", "？", "?")) or re.search(r"____|~~~|```|敏感配置已省略", sentence)):
        return ""
    if "quiz_sentences" in entry and sentence not in entry["quiz_sentences"]:
        return ""
    return sentence


def _masked_sentence(sentence: str, term: str) -> str:
    """仅掩去一个完整的术语或数值，禁止把 FastMCP 中的 MCP 单独挖空。"""
    if (not term or term not in sentence or len(term) > len(sentence) / 2
            or sentence.casefold().count(term.casefold()) != 1):
        return ""
    before, _, after = sentence.partition(term)
    if (re.search(r"[a-zA-Z0-9_]{2}$", before[-1:] + term[0])
            or re.match(r"[a-zA-Z0-9_]{2}", term[-1] + after[:1])):
        return ""
    # 带单位的数字也必须保留原有符号和完整小数，例如不能从 -20.5°C 挖出 20.5°C。
    boundaries = (len(before), len(before) + len(term))
    for number in re.finditer(r"(?:[-−＋+－]\s*)?(?:\d+(?:[.．]\d+)?|[.．]\d+)", sentence):
        if any(number.start() < edge < number.end() for edge in boundaries):
            return ""
    return before + "____" + after


def _alias_conflict(sentence: str, term: str, choices: list[str]) -> bool:
    """检查原句明示的括号别名，防止把同一术语的原名和简称同时列为选项。"""
    text = "".join(unicodedata.normalize("NFKC", sentence).casefold().split())
    target = _option_key(term)
    others = {_option_key(choice) for choice in choices} - {target}
    for pair in re.finditer(r"\(([^()]{1,100})\)", text):
        prefix = text[:pair.start()]
        aliases = {re.sub(r"^(?:即|简称|又称|缩写为)", "", word)
                   for word in re.split(r"[,、/]", pair[1])}
        if ((prefix.endswith(target) and aliases & others)
                or (target in aliases and prefix.endswith(tuple(others)))):
            return True
    return False


def _open_choice(stem: str, term: str, choices: list[str]) -> bool:
    """识别缺少排他条件的选择、可能性和否定，保留有明确限定的案例。"""
    clause = next((part for part in re.split(r"[。；]", stem) if "____" in part), "")
    if re.search(r"(?:不代表|不意味着|不保证|并不能说明)\s*____|____\s*(?:并)?不是对", clause):
        return True
    if re.search(r"____\s*(?:是|属于)(?:一种|一个)?可选|(?:可能|也许)(?:会)?需要\s*____[，,]?$", clause):
        return True
    if re.search(r"(?:可使用|可以使用|可用)不同\s*____\s*(?:分别|来|去|处理)", clause):
        return True
    if "或" in term and re.search(r"(?:优先|建议|可以)[^，]{0,10}____", clause):
        return True
    if re.search(r"(?:以|根据|依据)\s*____\s*(?:决定|判断|评估)[^，]*是否", clause):
        return True
    # 同一批和随机抽取描述不同维度，不能以一个修饰语排除另一个。
    if term.startswith(("同一", "相同", "统一", "固定")) and len(term) >= 4:
        for choice in choices:
            if choice == term or choice.startswith(("不同", "另一", "独立")):
                continue
            if choice.endswith(term[2:]):
                return True
            if (term.endswith(("数据集", "测试集", "样本集", "验证集", "样本"))
                    and re.search(r"随机|抽样|采样|分层", choice)
                    and choice.endswith(("集", "样本", "数据"))):
                return True
    return False


def _ambiguous_stem(stem: str, term: str, choices: list[str]) -> bool:
    """即使只有一个选项逐字匹配，开放列举、归类和否定推断仍可能有多解。"""
    if _open_choice(stem, term, choices):
        return True
    # 会话里的“最新输入”和“用户输入的最后一句”可能指向同一个事件。
    for event in ("输入", "消息", "请求", "发言"):
        if event in term and re.search(r"最新|最后|末次", term) and any(
                c != term and event in c and re.search(r"最新|最后|末次", c) for c in choices):
            return True
    if re.search(r"(?:不能|不可|不足以|无法|不应)[^。；]{0,30}"
                 r"(?:推断|断言|认定|得出|说明|证明|判断)[^。；]*____", stem):
        return True
    if re.search(r"(?:还包括|还包含|还具有|也包含|例如|比如|包括但不限于)\s*____[。！.]?$", stem):
        return True
    # 单独否定一个类别时，许多无关物也能代入。后文有明确正向定义的对照句不在此列。
    if re.search(r"(?:不是|并非|不属于|不等于)\s*____[。！.]?$", stem):
        return True
    if re.search(r"(?:可采用|可以采用|可选用|可以采取)\s*____[。！.]?$", stem):
        return True
    # 只有宽泛用途的可选工具通常有多种实现。给出了具体参数或协议时保留。
    if re.search(r"(?:可用|可以用|可以使用|可采用|可通过)\s*____\s*(?:进行|实现|做)?"
                 r"(?:限流|同步|并发控制|检索|缓存|调度|存储|排序)[，；。]", stem):
        return True
    if re.search(r"(?:把|将)\s*____\s*(?:当作|归入|归为|视作|视为|看作)", stem):
        return True
    for clause in re.split(r"[。；]", stem):
        if not ("____" in clause and "、" in clause):
            continue
        if re.search(r"确认|核查|检查|核对|是不同指标", clause):
            return True
        # 有明确验收对象和分项要求时允许检查清单。其他已列出的项目不能再作干扰项。
        if "验证" in clause and (not re.search(r"分别验证|要验证|须验证|需验证", clause)
                                or any(c != term and c in clause for c in choices)):
            return True
        # 开放的选型依据并非穷举；仅挖掉其中一项时，其他合理指标也能填入。
        if re.search(r"应(?:该)?(?:通过|依据|考虑|结合|比较)|分别配置", clause) and re.search(
                r"(?:、|与|和|及)\s*____|____\s*(?:、|与|和|及)", clause):
            return True
    if re.search(r"(?:一个|一种)(?:模型|算法|组件|结构|工具|方法|系统)[，,]?"
                 r"(?:叫做|叫作|名为|称作)\s*____[。！.]?$", stem):
        return True
    # 可选做法不能仅凭同一类名区分两个不同维度的修饰语。
    return bool(re.search(r"(?:可让|可以让|可以使用|可用|可以用|可选用)\s*____", stem)
                and len(term) > 2 and any(c != term and c.endswith(term[-2:]) for c in choices))


def _verified_cloze(q: dict, entries: list[dict]) -> tuple[list[dict], str, str]:
    """逐项代入同一上下文，完整句须且只能由答案项还原。"""
    options, answer = q["options"], q["answer"]
    if len({_option_key(v) for v in options}) < 4 or any(
            not re.search(r"\w", v) or len(v) > 56 or re.search(
                r"[\r\n]|____|https?://|]\(|(?:original|guide|code|note|pdf)-\d", v) for v in options):
        return [], "", "选项重复或包含不可用内容"
    known = {e["id"]: e for e in entries}
    term = options[answer]
    # 复合协议或限定字段名可能包含答案，如 SSE 与 HTTP+SSE、ID 与 task_id。
    if re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]+", term) and any(
            i != answer and (term.casefold() in re.split(r"\s*[+/]\s*", v.casefold())
                             or (term.isupper() and "_" not in term
                                 and v.casefold().endswith("_" + term.casefold())))
            for i, v in enumerate(options)):
        return [], "", "干扰项的组合名称包含答案"
    sources = []
    for key in q["citation_ids"]:
        quote = q["evidence_quotes"][key]
        sentence = _source_sentence(known[key], quote)
        stem = _masked_sentence(sentence, term)
        if term not in quote or "____" not in stem:
            return [], "", "无法在所引资料中唯一定位完整答案和上下文"
        if not key.startswith("code-") or known[key].get("summary_only"):
            if _alias_conflict(sentence, term, options):
                return [], "", "干扰项与资料中标注的术语别名重合"
            if _ambiguous_stem(stem, term, options):
                return [], "", "语境不足以排除其他合理选项"
        for i, choice in enumerate(options):
            restored = stem.replace("____", choice)
            if i != answer and any(evidence.supports_quote(e, restored) for e in entries):
                return [], "", "存在能还原另一条资料原句的干扰项"
        source = {**known[key], "quote": sentence}
        source.pop("quiz_sentences", None)
        sources.append(source)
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
        prompt = f"根据{label}，哪一项能逐字还原下列内容？\n\n```text\n{stem}\n```"
    reason = f"{label}中可核对的完整内容为\n\n```text\n{quote}\n```"
    analysis = {"correct_reason": reason, "wrong_reasons": "其余三项替换了这一处的内容，均无法还原该条记录。",
                "interview_tips": "面试时可以说明这段代码的输入、处理过程和输出。" if label == "示例代码"
                else "面试时可以结合材料中的场景，说明这一结论的适用条件。"}
    return {"q": prompt, "options": options, "answer": answer, "analysis": analysis, "explain": reason,
            "citations": sources, "citation_status": f"已核对{label}，仅一项可还原原句",
            "question_kind": "course_ai", "verified_completion": True, "tested_term": q["options"][answer]}, ""


def quiz_signature(question: dict) -> tuple[str, str]:
    """按资料句和考查目标去重，避免转成不同题型后再次出同一题。"""
    citations = question.get("citations") or [{}]
    quote = citations[0].get("quote") or question["q"]
    term = question.get("tested_term") or question["options"][question["answer"]]
    return _option_key(quote), _option_key(term)


def repeat_issue(question: dict, kept: list[dict]) -> str:
    """同一句换空会泄露彼此的答案，同一术语换句也只保留一题。"""
    quote, term = quiz_signature(question)
    for other in kept:
        previous, target = quiz_signature(other)
        if previous == quote:
            return "同一原句重复出题"
        if target == term:
            return "重复考点"
        # 问英文全名时，另一题题干直接给出该名称就会泄题。普通技术词可在相邻问题中复用。
        for source, sibling in ((question, other), (other, question)):
            name = source.get("tested_term", "")
            if (re.fullmatch(r"[A-Z][A-Za-z0-9]+(?: [A-Z][A-Za-z0-9]+){2,}", name)
                    and name in sibling.get("q", "")):
                return "其他题干已给出完整名称"
    return ""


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


def guided_practice(course: dict, title: str, section: dict | None, count: int,
                    existing: list[dict] | None = None):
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
    signatures = [quiz_signature(q) for q in existing or []]
    used = {term for _, term in signatures}
    used_sentences = {quote for quote, _ in signatures}
    used_stems = set()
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
            if not 18 <= len(sentence) <= 230 or _option_key(sentence) in used_sentences or "____" in sentence:
                continue
            for term in sorted(terms, key=len, reverse=True) + compound.findall(sentence):
                if (term not in sentence or _option_key(term) in used or len(term) > len(sentence) / 2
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
                used.add(_option_key(term))
                used_sentences.add(_option_key(sentence))
                used_stems.add(stem.casefold())
                yield {"q": "按本课导读原句，空白处应填哪个词？\n\n" + stem,
                       "options": [term, *options[:3]], "answer": 0, "explain": sentence,
                       "question_kind": "course_text", "source": "导读填空题（本地补题）",
                       "citations": [{**entry, "quote": sentence}], "citation_status": "已核对导读原句"}
                count -= 1
                if not count:
                    return
                break
