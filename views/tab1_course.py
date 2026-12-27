# -*- coding: utf-8 -*-
"""
views/tab1_course.py —— Tab1 课程大纲与导读

- 左侧：模块 → 课程 → 章节 三级级联目录（重点模块高亮）。
- 右侧：课程详情看板，采用「二级 Tab」减负：
  关键词/摘要置顶 → （✨ 课程精华 | 🧠 知识图谱 | 🎯 考点与测评 | 📚 章节速览）。
- 课程内「求职实战模拟测评」：独立状态键（cans_ / current_submitted / current_quiz），与 Tab2 互不干扰。
"""

from html import escape

import streamlit as st

from core import data, llm
from views import tab4_review, workspace_ui
from views.materials import render_materials

# 无默认选择的占位选项（用户未主动选择前，提交会被拦截）
PLACEHOLDER = "（请选择答案）"


def _render_question_evidence(q, index):
    """在课程测评解析中展示已核对的本地原文。"""
    citations = q.get("citations") or []
    if citations:
        with st.expander(f"📎 查看课程资料出处（{len(citations)}）", key=f"course_evidence_{index}"):
            workspace_ui.render_sources(citations)
    else:
        st.warning(q.get("citation_status") or "没有可核对的课程资料出处。")


def _render_keywords(keywords):
    """稳定渲染关键词标签：优先 st.tags（Streamlit 1.45+），旧版本/异常时回退 Markdown 胶囊。"""
    if not keywords:
        st.caption("（暂无关键词，配置 API Key 后可由 AI 自动提取）")
        return
    if hasattr(st, "tags"):
        try:
            st.tags(list(keywords))
            return
        except Exception:
            pass
    st.markdown("　".join(f"`{k}`" for k in keywords))


def _render_tree_node(label, tags=None, priority=False, detail=""):
    """渲染知识树中的课程或知识节点。"""
    tag_html = "".join(
        f'<span class="knowledge-tree-tag {escape(kind)}">{escape(text)}</span>'
        for text, kind in (tags or [])
    )
    priority_class = " is-priority" if priority else ""
    detail_html = f'<small>{escape(detail)}</small>' if detail else ""
    st.markdown(
        f'<div class="knowledge-tree-node{priority_class}">'
        f'<i></i><span class="knowledge-tree-label">{escape(label)}{detail_html}</span>'
        f'<span class="knowledge-tree-tags">{tag_html}</span></div>',
        unsafe_allow_html=True,
    )


def _render_career_course_tree(current_item, career_direction):
    """按模块展示可折叠课程路径，并标记当前岗位重点课程。"""
    career = data.CAREER_DIRECTIONS.get(career_direction, {})
    current_name = current_item.get("name") or ""
    current_key = data.kb.normalize(current_name)
    bound_keys = {
        data.kb.normalize(course.get("name"))
        for course in data.COURSE_INDEX if course.get("kb_name")
    }
    variant = None
    options = data.CAREER_PATH_VARIANTS.get(career_direction, {})
    if options:
        variant = st.radio("课程路径侧重点", list(options),
                           format_func=options.get, horizontal=True,
                           key=f"path_variant_{career_direction}")
        st.caption("侧重点用于下方课程路径；问答和测评仍使用侧边栏的求职方向。")
    path = variant or career_direction
    title = options.get(variant, career.get("name", career_direction))
    st.markdown(
        f'<div class="knowledge-tree-root"><span>学习路径</span>'
        f'<strong>{escape(title)}</strong>'
        '<small>基础必学 → 岗位核心 → 专项选学 · 求职准备</small></div>',
        unsafe_allow_html=True,
    )
    st.caption("课程定位依据当前大纲；未入库课程的具体覆盖范围待原文确认。未标记课程可按需浏览。")
    if data.PATH_GAPS.get(path):
        st.info(data.PATH_GAPS[path])
    query = st.text_input("查找路线课程", placeholder="输入课程名称，例如 RAG、Agent",
                          key="graph_search")
    scope = st.radio("显示课程", ["全部课程", "已有文字", "岗位核心"],
                     horizontal=True, key="graph_scope")
    shown = 0
    for module in data.MODULES:
        if module.get("no") == data.EXT_MODULE_NO:
            continue
        courses = module.get("courses", [])
        profiles = {name: data.course_learning_profile(name, career_direction, variant)
                    for name in courses}
        courses = [name for name in courses
                   if _matches_path_course(name, profiles[name], bound_keys, query, scope)]
        if not courses:
            continue
        shown += len(courses)
        core_count = sum(profiles[name].get("level") == "岗位核心" for name in courses)
        contains_current = any(data.kb.normalize(name) == current_key for name in courses)
        with st.expander(f"{module['name']} · {len(courses)} 门" +
                         (f" / {core_count} 门岗位核心" if core_count else ""),
                         expanded=contains_current or bool(query.strip())):
            for name in courses:
                _render_career_node(name, profiles[name], current_key, bound_keys)
    if not shown:
        st.info("没有符合条件的课程，请清空搜索或切换到全部课程。")


def _matches_path_course(name: str, profile: dict, bound_keys: set,
                         query: str, scope: str) -> bool:
    """按名称、资料状态和岗位等级筛选，不改变课程推荐映射。"""
    if query.strip().casefold() not in name.casefold():
        return False
    if scope == "已有文字":
        return data.kb.normalize(name) in bound_keys
    return scope != "岗位核心" or profile.get("level") == "岗位核心"


def _render_career_node(name, profile, current_key, bound_keys):
    """展示课程等级、推荐理由和明确的学习范围。"""
    kinds = {"基础必学": "foundation", "岗位核心": "priority",
             "专项选学": "optional", "求职准备": "preparation"}
    level = profile.get("level")
    tags = [(level, kinds[level])] if level else []
    normalized = data.kb.normalize(name)
    if normalized == current_key:
        tags.append(("当前课程", "current"))
    tags.append(("已有文字", "ready") if normalized in bound_keys else ("待补原文", "optional"))
    detail = (f"{profile['reason']} · 学习范围：{profile['scope']}" if profile else "")
    item = next((course for course in data.COURSE_INDEX if course["name"] == name), None)
    with st.container(border=True, key=f"graph_course_{item['id']}" if item else None):
        st.button(
            name, key=f"open_graph_course_{item['id']}" if item else None,
            type="tertiary", width="stretch", disabled=not item or not item.get("kb_name"),
            help="打开本课课程精华" if item and item.get("kb_name") else "待补原文后可阅读",
            on_click=_open_graph_course, args=(item["id"] if item else "",),
        )
        st.markdown(" ".join(
            f'<span class="knowledge-tree-tag {escape(kind)}">{escape(text)}</span>'
            for text, kind in tags
        ), unsafe_allow_html=True)
        if detail:
            st.caption(detail)


def _open_graph_course(course_id: str) -> None:
    """在按钮回调中同步目录和详情页，跳转到目标课程的整课精华。"""
    item = next((course for course in data.COURSE_INDEX if course["id"] == course_id), None)
    if not item or not item.get("kb_name"):
        return
    module = next((m for m in data.MODULES if m["no"] == item["module_no"]), None)
    if not module:
        return
    st.session_state.tab1_module = module["name"]
    st.session_state.tab1_course = f"{item['id']}｜{item['name']}"
    st.session_state.tab1_section = "整门课程"
    st.session_state.tab1_detail = "✨ 课程精华"
    st.session_state.current_course = item
    st.session_state.current_section = None


def _render_course_knowledge_tree(item, groups):
    """渲染当前课程内部的可折叠知识分支。"""
    st.markdown(
        f'<div class="knowledge-tree-root course"><span>当前课程</span>'
        f'<strong>{escape(item.get("name") or "当前课程")}</strong>'
        f'<small>{len(groups)} 个知识分支，可逐层展开查看</small></div>',
        unsafe_allow_html=True,
    )
    for index, group in enumerate(groups):
        items = group.get("items") or []
        with st.expander(f"{group['name']}　·　{len(items)} 个节点", expanded=index == 0):
            for value in items:
                _render_tree_node(str(value))


def _submit_course_quiz(quiz):
    """提交课程内测评：校验完整性，并把错题记录到 Session State 错题本（不落盘 SQLite）。"""
    for i, q in enumerate(quiz):
        if data.ans_index(q, st.session_state.get(f"cans_{i}")) is None:
            st.warning("还有题目未作答，请完成所有题目后再提交。")
            return
    for i, q in enumerate(quiz):
        user_ans = data.ans_index(q, st.session_state.get(f"cans_{i}"))
        if user_ans != q["answer"]:
            tab4_review.record_wrong_question(q, user_ans)
    st.session_state.current_submitted = True
    st.rerun()


def render_chapter_completion_toggle(chapter_id):
    """章节学习打卡：勾选后计入 Session State 学习进度（侧边栏进度条实时更新）。"""
    is_completed = chapter_id in st.session_state.completed_chapters
    if st.checkbox("✅ 标记本节为已完成", value=is_completed, key=f"chk_{chapter_id}"):
        st.session_state.completed_chapters.add(chapter_id)
    else:
        st.session_state.completed_chapters.discard(chapter_id)


def render_course_quiz():
    """课程详情页「求职实战测评」渲染器：读取 st.session_state.current_quiz。

    - 独立作答状态（cans_ / current_submitted），与 Tab2 的 ans_ / submitted 互不干扰；
    - 复用 opt_labels / ans_index 与结构化解析（为什么对 / 其他选项错在哪 / 面试加分点）。
    """
    quiz = st.session_state.get("current_quiz") or []
    if not quiz:
        return
    submitted = st.session_state.get("current_submitted", False)

    st.markdown(f"**共 {len(quiz)} 道测评题**" + ("（已提交，可查看解析）" if submitted else ""))
    if len(quiz) < 3:
        st.caption("当前范围可核对的题目不足 3 道，仅展示有依据的题目。")
    for i, q in enumerate(quiz):
        col_l, col_r = st.columns([3, 2])
        with col_l:
            st.markdown(
                f"**第 {i + 1} 题**　`{q.get('source', '课程测评题')}`"
            )
            st.write(q["q"])
            options = q.get("options") or []
            st.radio(
                "你的答案",
                options=[PLACEHOLDER, *options],
                format_func=lambda value: value if value == PLACEHOLDER else (
                    f"{chr(65 + options.index(value))}. {value}"
                ),
                key=f"cans_{i}",
                disabled=submitted,
            )
        with col_r:
            if submitted:
                user_ans = data.ans_index(q, st.session_state.get(f"cans_{i}"))
                is_right = user_ans == q["answer"]
                correct_letter = chr(65 + q["answer"])
                if is_right:
                    st.success("✅ 回答正确")
                else:
                    st.error("❌ 回答错误")
                    st.markdown(f"正确答案：**{correct_letter}**")
                analysis = q.get("analysis") or {}
                if analysis.get("correct_reason"):
                    st.success(f"**为什么选 {correct_letter}**：{analysis['correct_reason']}")
                if analysis.get("wrong_reasons"):
                    st.warning(f"**其他选项错在哪**：{analysis['wrong_reasons']}")
                if analysis.get("interview_tips"):
                    st.info(analysis["interview_tips"])
                elif q.get("explain") and not analysis.get("correct_reason"):
                    st.markdown(f"**解析**：{q['explain']}")
                _render_question_evidence(q, i)
        st.divider()

    if not submitted:
        if st.button("提交答案并查看解析", type="primary", key="btn_submit_course_quiz"):
            _submit_course_quiz(quiz)
    else:
        correct = sum(
            1 for i, q in enumerate(quiz)
            if data.ans_index(q, st.session_state.get(f"cans_{i}")) == q["answer"]
        )
        st.success(f"🎉 得分：**{correct} / {len(quiz)}**")
        if st.button("🔄 重新作答", key="btn_reset_course_quiz"):
            st.session_state.current_submitted = False
            for k in [k for k in st.session_state.keys() if k.startswith("cans_")]:
                del st.session_state[k]
            st.rerun()


def _render_original_browser(course, item):
    """渲染课程原文关键词检索和分页浏览。"""
    query = st.text_input(
        "搜索课程原文",
        placeholder="输入一个或多个关键词，例如：多模态 注意力",
        key=f"original_search_{item['id']}",
    )
    matches = data.kb.search_course_segments(course, query)
    all_entries = data.kb.course_original_entries(course)
    if query:
        st.caption(f"找到 {len(matches)} 个片段；多个关键词需同时出现在同一片段中。")
    else:
        st.caption(f"共 {len(all_entries)} 个原文片段，可按页连续浏览。")
    if not matches:
        st.info("没有找到匹配片段，请缩短关键词或检查原文内容。")
        return

    page_size = 12
    page_count = (len(matches) + page_size - 1) // page_size
    page = st.selectbox(
        "浏览页",
        options=list(range(page_count)),
        format_func=lambda value: f"第 {value + 1} / {page_count} 页",
        key=f"original_page_{item['id']}_{query}",
    )
    start = page * page_size
    for entry in matches[start:start + page_size]:
        preview = entry["text"].replace("\n", " ")[:48]
        with st.expander(f"{entry['marker']} · {preview}{'…' if len(entry['text']) > 48 else ''}"):
            st.caption(f"片段标识：{entry['id']}")
            st.markdown(entry["text"])


def render_course_detail(item, section=None, career_direction=None):
    """渲染一门课程的详情看板（P2 减负：二级 Tab 拆解长页面）。

    - section 非 None：章节聚焦视图，直接展示该章节清洗后的干货正文；
    - 整门课程视图：
      A. 关键资产置顶：核心关键词 + 全文摘要；
      B. 二级 Tab：✨ 课程精华 | 🧠 知识图谱 | 🎯 考点与测评 | 📚 章节速览。
    """
    kb_name = item.get("kb_name")
    workspace_ui.render_section_heading(
        item["name"],
        "课程知识与转写文字工作区",
    )
    if section:
        st.caption(f"课程 ID：`{item['id']}`　·　当前章节：**{data.section_label(section)}**")
    else:
        st.caption(f"课程 ID：`{item['id']}`　·　整门课程")
    render_materials(kb_name, item["id"], _open_graph_course)
    if not kb_name:
        st.warning("该课程暂未在「课程原文及导读」文件夹中找到对应 docx（`课程名_原文` / `课程名_导读`）。放入文件后刷新页面即可自动解析并绑定。")
        return
    course = data.KB["courses"][kb_name]
    sm = course.get("summary") or {}
    original = course.get("original")
    org = original or {}
    original_segments = org.get("segments") or []
    tag_parts = ["导读 ✓"] if sm else []
    if original_segments:
        tag_parts.append("原文 ✓")
    elif original is not None:
        tag_parts.append("原文为空")
    else:
        tag_parts.append("未提供原文")
    workspace_ui.render_badges(tag_parts, key=f"course_assets_{item['id']}")

    api_key = st.session_state.get("api_key", "").strip()
    model = st.session_state.get("llm_model", data.llm.DEFAULT_MODEL)

    # ---------- 章节聚焦视图 ----------
    if section:
        body = data.kb.clean_text(section.get("body") or "")
        heading = "章节原文" if section.get("source") == "original" else "章节干货正文"
        st.markdown(f"**📄 {heading}（已去噪清洗）**")
        if body:
            st.markdown(body)
            if section.get("citation_ids"):
                st.caption("原文依据：" + "、".join(section["citation_ids"]))
        else:
            st.info("该章节暂无可阅读文字。")
        chapter_segments = data.kb.section_original_segments(course, section)
        if chapter_segments and section.get("source") != "original":
            with st.expander(f"查看本章原文（{len(chapter_segments)} 个片段）"):
                for segment in chapter_segments:
                    marker = segment.get("ts") or "无时间戳"
                    st.markdown(f"**{marker}**　{segment.get('text') or ''}")
        st.divider()
        # 学习打卡：勾选后计入本次会话学习进度（不落盘）
        section_id = section.get("id") or section.get("ts") or section.get("title")
        render_chapter_completion_toggle(f"{item['id']}::{section_id}")
        st.caption("💡 提示：完整的关键词、摘要、课程精华与可折叠知识图谱请在「整门课程」视图查看。")
        return

    # ---------- 整门课程视图 ----------
    data_pack = data.get_clean_course_data(item, career_direction, api_key, model)
    career_name = data.CAREER_DIRECTIONS.get(career_direction, {}).get("name", career_direction)
    if data_pack["total_chunks"]:
        workspace_ui.render_badges(
            [f"章节整理 {data_pack['processed_chunks']}/{data_pack['total_chunks']} 块"],
            key=f"course_clean_progress_{item['id']}",
        )

    st.caption(f"{len(data.course_sections(course))} 个学习主题 · {len(original_segments)} 段原文 · {career_name}")
    with st.expander("课程概览 · 关键词与全文摘要", expanded=False):
        _render_keywords(data_pack["keywords"])
        if data_pack["summary"]:
            st.info(data_pack["summary"])
        else:
            st.caption("暂无摘要，可先阅读课程原文。")

    # B. 二级 Tab 拆解长页面（P2 减负）
    t_essence, t_mind, t_quiz, t_sec, t_original = st.tabs(
        ["✨ 课程精华", "🧠 知识图谱", "🎯 考点与测评", "📚 章节速览", "🔎 原文查找"],
        key="tab1_detail", on_change="rerun",
    )

    with t_essence:
        st.markdown("### ✨ 课程精华")
        if data_pack.get("review_notes"):
            st.caption("已通读课程文字并复核关键知识；校订依据、适用条件及待核内容见下方说明。未做音频回听。")
            with st.expander("术语校订与依据"):
                for note in data_pack["review_notes"]:
                    st.markdown(f"- {note}")
        else:
            st.caption("已进行口语过滤、去重与已知术语纠错；原始转写可在“原文查找”核对。")
        if data_pack["summary_points"]:
            st.markdown("**本课核心结论**")
            for index, point in enumerate(data_pack["summary_points"], 1):
                st.markdown(f"{index}. {point}")
        if data_pack["summary_points"] and data_pack["clean_text"]:
            st.divider()
        if data_pack["clean_text"]:
            st.markdown("**结构化课程干货**")
            with st.container(border=True, key="course_reading"):
                st.markdown(data_pack["clean_text"])
        else:
            st.info("该课程暂无可整理的知识内容。")

    with t_mind:
        mode = st.radio("知识导航", ["本课知识", "岗位路线"],
                        horizontal=True, key="knowledge_view")
        if mode == "本课知识":
            st.caption("按分支梳理本课内容；展开查看主题、脉络与考点。")
            if data_pack["knowledge_groups"]:
                _render_course_knowledge_tree(item, data_pack["knowledge_groups"])
            else:
                st.info("本课暂无知识分支，可先阅读课程精华或原文。")
        else:
            st.caption("按求职方向选课。点击已入库课程，直接打开课程精华。")
            _render_career_course_tree(item, career_direction)

    with t_quiz:
        # 实战/面试考点
        if data_pack["interview_points"]:
            st.markdown("**🎯 实战 / 面试考点**")
            for x in data_pack["interview_points"]:
                st.markdown(f"- {x}")
            st.divider()

        # 求职实战模拟测评：AI 优先，失败或无 Key 时按课程文字离线生成。
        st.markdown("### 📝 求职实战模拟测评")
        quiz_scope_key = "|".join(filter(None, [
            item["id"],
            str((section or {}).get("id") or ""),
            str((section or {}).get("ts") or ""),
            str((section or {}).get("title") or ""),
        ]))
        # 切换课程或章节后清掉上一范围的题目，避免串用。
        if st.session_state.get("current_quiz_course") != quiz_scope_key:
            st.session_state.pop("current_quiz", None)
            st.session_state["current_quiz_course"] = quiz_scope_key
            st.session_state["current_submitted"] = False

        if not api_key:
            st.caption("🔌 离线模式：将优先使用当前课程文字出题，不足时以通用内置题补齐。")
        else:
            st.caption("AI 出题会将原文、导读与相关课件、笔记、代码片段发送给所选模型。无有效引用时回退到课程文字题。")
        if st.button("🎯 生成本课程测评", key=f"btn_gen_course_quiz_{quiz_scope_key}"):
            with st.spinner("正在根据当前课程范围生成测评题..."):
                quiz_list = data.generate_course_assessment(
                    item, section, data_pack["clean_text"], career_direction,
                    api_key, st.session_state.get("llm_model", llm.DEFAULT_MODEL),
                    num_q=3,
                )
            if quiz_list:
                st.session_state["current_quiz"] = quiz_list
                st.session_state["current_submitted"] = False
                for k in [k for k in st.session_state.keys() if k.startswith("cans_")]:
                    del st.session_state[k]
                kinds = {question.get("question_kind") for question in quiz_list}
                labels = []
                if "course_ai" in kinds:
                    labels.append("AI 课程资料题")
                if "course_text" in kinds:
                    labels.extend(dict.fromkeys(q["source"] for q in quiz_list if q.get("question_kind") == "course_text"))
                if "general_offline" in kinds:
                    labels.append("通用内置题")
                st.success(f"✅ 已生成本课程测评：{' + '.join(labels)}。")
            else:
                st.warning("当前课程和内置题库均未能生成可用题目。")
        render_course_quiz()

    with t_sec:
        sections = data.course_sections(course)
        if sections:
            section_type = "章节" if sm.get("sections") else "转写片段"
            unit = "章" if sm.get("sections") else "段"
            st.markdown(f"**📚 {section_type}速览**（{len(sections)} {unit}）")
            for s in sections:
                with st.expander(data.section_label(s)):
                    st.write(s.get("body", "") or "（无正文）")
        else:
            st.info("该课程暂无可阅读文字。请检查原文 docx 是否为空或格式是否正确。")

    with t_original:
        _render_original_browser(course, item)


def _render_course_directory(selected_job):
    """渲染三级课程目录，返回当前课程与章节。"""
    workspace_ui.render_section_heading("课程目录", "模块 → 课程 → 章节")
    module_labels = [m["name"] for m in data.MODULES]
    sel_module = st.radio("选择模块", options=module_labels, key="tab1_module")
    module_no = next(mm["no"] for mm in data.MODULES if mm["name"] == sel_module)
    module = next((mm for mm in data.MODULES if mm["no"] == module_no), data.MODULES[0])

    courses = [c for c in data.COURSE_INDEX if c["module_no"] == module_no]
    course_labels = [f"{c['id']}｜{c['name']}" for c in courses]
    sel_course = st.selectbox("选择课程", options=course_labels, key="tab1_course")
    course_id = sel_course.split("｜")[0]
    current_course = next(c for c in data.COURSE_INDEX if c["id"] == course_id)

    section_labels = ["整门课程"]
    sections = []
    if current_course.get("kb_name"):
        sections = data.course_sections(data.KB["courses"][current_course["kb_name"]])
        section_labels += [data.section_label(section) for section in sections]
    selected_label = st.selectbox("选择章节（可选）", section_labels, key="tab1_section")
    current_section = None
    if current_course.get("kb_name") and selected_label != "整门课程":
        current_section = sections[section_labels.index(selected_label) - 1]

    st.divider()
    st.markdown(f"**模块说明**　{module['desc']}")
    focus = data.CAREER_DIRECTIONS[selected_job]["focus"]
    if data.module_hits(module, focus):
        workspace_ui.render_badges(["重点模块"], key=f"module_hot_{module_no}_{selected_job}")
    st.caption(module["why"])
    bound_status = "课程文字已入库" if current_course["kb_name"] else "等待课程文字"
    workspace_ui.render_badges([f"{len(courses)} 门课", bound_status], key=f"module_meta_{module_no}")
    return current_course, current_section


def render_tab1(selected_job):
    """Tab1 入口：工作台式三级目录 + 课程详情。"""
    col_dir, col_detail = st.columns([0.82, 2.18], gap="medium")

    with col_dir:
        with st.container(border=True, key="course_directory"):
            current_course, current_section = _render_course_directory(selected_job)
            st.session_state.current_course = current_course
            st.session_state.current_section = current_section

    with col_detail:
        if selected_job == "ai_pm_architect":
            from views import pm_path
            pm_path.render(current_course, _open_graph_course)
        with st.container(border=True, key="course_detail"):
            render_course_detail(st.session_state.current_course, st.session_state.current_section, selected_job)
