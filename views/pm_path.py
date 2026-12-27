"""公开教学路线，不使用模型或个人档案。"""
import streamlit as st

from core import data
from core.pm_path import COURSES, QUESTIONS, DEPTH, level


def _jump(open_course, cid, label):
    open_course(cid)
    st.session_state.tab1_section = label


def render(current, open_course):
    index = {item["id"]: item for item in data.COURSE_INDEX}
    cid = current["id"]
    with st.expander("AI 产品经理学习路线 · 15 门课与 24 道面试题", expanded=True):
        st.caption("企业应用方向 · 第 1 周模型与编程 → 第 2 周知识库 → 第 3 周智能问数与权限 → 第 4 周评测与面试")
        st.caption("先练 Q03、07、10，再练 Q22–24。案例均为模拟，技术重点是能选型、解释风险和验收，数学推导按岗补充。")
        mode = st.radio("学习方式", ["跟随当前课程", "按优先级选课", "按面试题找课"], horizontal=True, key="pm_mode")
        if mode == "按面试题找课":
            number = st.selectbox("面试练习", range(1, len(QUESTIONS)+1),
                                  format_func=lambda n: f"Q{n:02}　{QUESTIONS[n-1][0]}", key="pm_question")
            _, answer, refs = QUESTIONS[number-1]
            if st.checkbox("查看口述要点", key=f"pm_hint_{number}"):
                st.info(answer)
            targets = refs.split()
        else:
            if mode == "按优先级选课":
                tier = st.radio("学习优先级", list(DEPTH), horizontal=True, key="pm_level")
                options = [k for k in COURSES if level(k) == tier and k in index]
                cid = st.selectbox("路线课程", options, format_func=lambda k: k+"｜"+index[k]["name"],
                                   key=f"pm_course_{tier}")
            if cid not in COURSES:
                st.info("本课暂无复核路线。可切换到「按优先级选课」查看已有导读的课程。")
                return
            targets = [f"{cid}/{i}" for i in COURSES[cid][1]]
            related = [f"Q{i:02}" for i, (_, _, refs) in enumerate(QUESTIONS, 1)
                       if any(r.startswith(cid+"/") for r in refs.split())]
            if related:
                st.caption("关联面试题　" + "、".join(related))

        labels = {}
        for ref in targets:
            k, n = ref.split("/")
            item = index.get(k, {})
            course = data.KB["courses"].get(item.get("kb_name"), {})
            sections = course.get("summary", {}).get("sections", [])
            if course.get("reviewed_assets") and int(n) <= len(sections):
                labels[ref] = data.section_label(sections[int(n)-1])
        if not labels:
            st.warning("重点导读暂不可用，请检查课程资料。")
            return
        ref = st.selectbox("重点章节 · 复核导读", list(labels),
                           format_func=lambda r: r.replace("/", " 第 ")+" 节｜"+labels[r],
                           key="pm_section_"+"_".join(targets))
        k = ref.split("/")[0]
        week, _, focus, task, lessons = COURSES[k]
        tier = level(k)
        when = f"第 {week} 周 · " if week else ""
        st.markdown(f"**{when}{tier}　{k} {index[k]['name']}**")
        st.write(f"学习重点　{focus}　｜　{DEPTH[tier]}")
        st.markdown(f"**实战任务**　{task}")
        if lessons:
            st.caption(f"课件与源码 → 第 19 期第 {lessons} 讲（配套资料另行编号）")
        st.button("打开重点章节", key="pm_open", on_click=_jump, args=(open_course, k, labels[ref]))
