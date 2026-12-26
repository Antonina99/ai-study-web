"""课程页的本课导学与第 19 期资料阅读区。"""
import streamlit as st

from pathlib import Path

from core import cloud_materials, data, materials


def _guide(tips):
    for label, text in zip(("学习重点", "实战案例", "面试考点"), tips):
        st.markdown(f"**{label}**　{text}")


def render_materials(title, course_id, open_course):
    link = materials.LINKS.get(title, {})
    related = link.get("lessons", [])
    key = f"materials_{course_id}"
    label = "本课学习重点、实战案例与面试考点" if link else "第 19 期资料库"
    with st.expander(label + " · 课件与源码"):
        if link:
            _guide(link["tips"])
        note = materials.local_note(title)
        if note:
            st.download_button("下载本课图文笔记（Word）", note.read_bytes(),
                               file_name=note.name, on_click="ignore")
        catalog = materials.catalog()
        summaries = {} if catalog else cloud_materials.lessons()
        if summaries:
            catalog = {n: {"title": rows[0]["course"] + " · " + rows[0]["section"].removesuffix(".pdf")}
                       for n, rows in summaries.items()}
        if not catalog:
            st.caption("当前环境没有配套资料，仍可使用课程原文及导读。")
            return
        st.divider()
        st.caption("第 19 期按资料原课号排列。本课关联项优先，拓展内容仅供对照。")

        def display(number):
            kind = "同题" if number == link.get("exact") else "拓展" if number in related else "其他"
            return f"{kind} ｜ {catalog[number]['title']}"

        options = [n for n in related if n in catalog] + [n for n in catalog if n not in related]
        number = st.selectbox("选择讲次或大赛专题", options, format_func=display, key=key)
        lesson = catalog[number]
        _guide(materials.LESSONS[number][0])
        sources = [item for item in data.COURSE_INDEX
                   if number in materials.LINKS.get(item.get("kb_name"), {}).get("lessons", [])]
        if sources:
            for item in sources:
                if item["kb_name"] == title:
                    st.caption(f"当前原文与导读　{title}")
                else:
                    st.button("查看原文与导读 · " + item["kb_name"], key=f"{key}_goto_{item['id']}",
                              on_click=open_course, args=(item["id"],))
        else:
            st.caption("独立专题，暂无直接对应的原文与导读。")
        if summaries:
            st.caption("这里提供配套资料的学习摘要。页码和行号指向原件，摘要用语经过整理。")
            for row in summaries[number]:
                st.text(f"[{row['id']}] {row['section']} · {row['marker']}")
                st.write(row["text"])
            return
        entries = lesson["files"]
        types = {".txt": "课堂笔记", ".py": "重点代码", ".pdf": "课件"}
        names = [name for ext in types for name in entries if name.endswith(ext)]
        if not names:
            return
        name = st.selectbox("阅读或下载", names,
                            format_func=lambda n: f"{types[Path(n).suffix]} ｜ {n}",
                            key=f"{key}_{number}")
        path = materials.FILES / number / name
        st.caption(f"资料位置　{lesson['title']}/{entries[name]}")
        _read(path)


def _read(path):
    try:
        if path.suffix == ".pdf":
            st.download_button("下载 PDF 课件", path.read_bytes(), file_name=path.name,
                               mime="application/pdf", on_click="ignore")
            return
        text = path.read_text(encoding="utf8")
        if path.suffix == ".py":
            st.caption("代码供阅读，敏感配置行已做规则过滤，运行请使用原项目环境。")
        st.code(text, language="python" if path.suffix == ".py" else None,
                line_numbers=path.suffix == ".py", wrap_lines=True, height=370)
        st.download_button("下载阅读副本", text, file_name=path.name, on_click="ignore",
                           key=f"read_{path.parent.name}_{path.name}")
    except (OSError, UnicodeError):
        st.warning("资料副本缺失或无法读取，请重新导入第 19 期资料。")
