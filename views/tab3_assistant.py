# -*- coding: utf-8 -*-
"""
views/tab3_assistant.py —— Tab3 课程 AI 助教

- 基于当前课程或章节问答，切换范围时清空对话。
- 联网回答核对引用，无密钥或生成失败时直接展示本地检索片段。
"""

import streamlit as st

from core import data, llm, materials, quality
from views import workspace_ui


QUICK_QUESTIONS = [
    "总结当前范围的核心知识点",
    "这些内容在面试中会怎么考？",
    "给我一个结合实际项目的例子",
]


def _render_evidence(evidence):
    """展示由本地知识库核对过的课程资料引用。"""
    if not evidence:
        st.warning("本次回答未标注可核对的资料出处，请谨慎参考。")
        return
    with st.expander(f"📎 课程资料出处（{len(evidence)}）"):
        workspace_ui.render_sources(evidence)


def _reply(course: dict, prompt: str, section: dict | None, api_key: str, model: str) -> dict:
    """优先生成带引用的回答，失败时复用同一批检索结果，不重复推理。"""
    evidence = None
    notice = ""
    if api_key:
        try:
            system, user, evidence = data.build_qa_request(course, prompt, section)
            if not evidence:
                return {"role": "assistant", "content": "当前范围未找到可引用的课程资料，请调整问题或学习范围。",
                        "evidence": [], "local_only": True}
            answer = llm.call_llm(user, system, api_key, model, max_tokens=1800)
            if answer and answer.strip():
                answer = data.finalize_answer(answer, evidence)
                citations = data.answer_citations(answer, evidence)
                abstained = quality.abstention(answer)
                if citations or abstained:
                    return {"role": "assistant", "content": answer,
                            "abstained": abstained, "evidence": citations}
                notice = "回答缺少可核对的出处，已切换为本地检索。"
            else:
                notice = "模型返回了空回答。"
        except Exception:
            # 服务错误可能包含请求正文或凭据，不写入对话。
            notice = "模型调用失败。"

    if evidence is None:
        try:
            evidence = data.learning_evidence(course, prompt, section)
        except Exception:
            return {"role": "assistant", "content": notice + "本地资料暂时无法读取，请检查资料目录后重试。",
                    "evidence": [], "local_only": True}
    if evidence:
        notice += "**本地检索结果**　以下是按相关性排列的资料片段，未生成 AI 回答。"
    else:
        notice += "当前范围未找到相关资料。请换个关键词，或切换到整门课程。"
    return {"role": "assistant", "content": notice, "evidence": evidence[:4], "local_only": True}


def render_tab3():
    """Tab3 入口：工作台式上下文、聊天与快捷提问面板。"""
    workspace_ui.render_section_heading("课程 AI 助教", "基于当前课程或章节文字进行问答")
    api_key = st.session_state.get("api_key", "").strip()
    model = st.session_state.get("llm_model", llm.DEFAULT_MODEL)

    current_course = st.session_state.get("current_course")
    if not current_course or not current_course.get("kb_name"):
        st.info("请先在「📖 课程大纲与导读」页选择一门已绑定 docx 的课程，即可针对该课程提问。")
        return

    section = st.session_state.get("current_section")
    scope_desc = f"章节「{section['title']}」" if section else "整门课程"

    # 切换课程后自动清空历史
    scope_key = (current_course["id"], (section or {}).get("id"), (section or {}).get("ts"), scope_desc)
    if st.session_state.get("chat_course_id") != scope_key:
        st.session_state.chat_msgs = []
        st.session_state.chat_course_id = scope_key

    course = data.KB["courses"].get(current_course["kb_name"]) or {}
    original = course.get("original") or {}
    sections = data.course_sections(course)
    prompt = None

    col_context, col_chat, col_tools = st.columns([.85, 2.05, .9], gap="medium")
    with col_context:
        with st.container(border=True):
            workspace_ui.render_section_heading("当前上下文", "助教只读取此范围")
            st.markdown(f"**{current_course['name']}**")
            st.caption(scope_desc)
            scope_note = ("检索原文、导读、PDF、课堂笔记和代码。" if materials.catalog()
                          else "检索原文、导读、课件摘要、笔记摘要和代码解读。")
            st.caption(scope_note
                       + ("命中片段与课程上下文将发送给所选模型。" if api_key else "本地检索不会发送资料。"))
            workspace_ui.render_badges(
                ["AI 模式", model] if api_key else ["离线模式", "本地检索"],
                key=f"assistant_status_{current_course['id']}",
            )
            st.divider()
            workspace_ui.render_metric(
                "课程章节", len(sections), "可定位学习单元",
                key=f"assistant_sections_{current_course['id']}",
            )
            workspace_ui.render_metric(
                "转写片段", len(original.get("segments") or []), "原文上下文来源",
                key=f"assistant_segments_{current_course['id']}",
            )

    with col_chat:
        with st.container(border=True):
            workspace_ui.render_section_heading("知识对话", "回答结合课程资料和最近对话" if api_key else "按问题查找相关资料")
            if not st.session_state.chat_msgs:
                st.info("可以让助教总结章节、解释概念，或把课程内容转换成面试回答。" if api_key
                        else "输入问题或关键词即可查看本地片段和出处。")
            for msg in st.session_state.chat_msgs:
                with st.chat_message(msg["role"]):
                    st.markdown(msg["content"])
                    if msg["role"] == "assistant" and msg.get("local_only"):
                        workspace_ui.render_sources(msg["evidence"])
                    elif msg["role"] == "assistant" and not msg.get("abstained"):
                        _render_evidence(msg.get("evidence") or [])
            prompt = st.chat_input(
                f"向助教提问《{current_course['name']}》…",
                key="assistant_chat_input",
            )

    with col_tools:
        with st.container(border=True):
            workspace_ui.render_section_heading("快捷提问", "从常用学习任务开始")
            for index, question in enumerate(QUICK_QUESTIONS):
                if st.button(
                    question,
                    key=f"assistant_quick_{index}",
                    use_container_width=True,
                ):
                    prompt = question
            st.divider()
            if api_key:
                st.success("AI 助教已就绪")
            else:
                st.caption("填写 API Key 后可生成回答。")

    if prompt:
        with col_chat, st.spinner("正在检索课程资料并生成回答…" if api_key else "正在检索本地资料…"):
            reply = _reply(current_course, prompt, section, api_key, model)
        st.session_state.chat_msgs.extend([
            {"role": "user", "content": prompt, "local_only": reply.get("local_only", False)},
            reply,
        ])
        st.rerun()
