# -*- coding: utf-8 -*-
"""网络运维工具手册——智能网络故障诊断系统（Streamlit 界面）。

运行方式：
    streamlit run app.py

界面结构：
- 运维控制台：知识库态势统计卡片与分布图表，并提供快速诊断入口；
- 故障诊断：输入故障现象，按综合相似度返回匹配案例与完整处置建议；
- 知识库浏览：按分类、严重程度、关键词筛选查看全部案例；
- 使用说明：系统介绍、算法原理、知识库扩展与常见问题。
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from diagnosis import DEFAULT_MIN_SCORE, DiagnosisEngine, DiagnosisHit
from knowledge_base import KnowledgeBase, KnowledgeBaseError, load_knowledge_base

PROJECT_DIR = Path(__file__).resolve().parent
JSON_PATH = PROJECT_DIR / "data" / "fault_knowledge_base.json"
CSV_PATH = PROJECT_DIR / "data" / "fault_knowledge_base.csv"
MANUAL_PATH = PROJECT_DIR / "docs" / "企业组网案例故障排除手册.md"

QUICK_EXAMPLES = [
    "电脑获取不到 IP，显示 169.254 开头的地址",
    "整个部门 VLAN 都上不了网，网关 ping 不通",
    "能上内网不能上网，NAT 可能有问题",
    "网页打不开，提示找不到服务器",
    "Wi-Fi 连上了但上不了网",
    "交换机登录不上，密码忘记了",
]

CONSOLE_EXAMPLES = [QUICK_EXAMPLES[0], QUICK_EXAMPLES[2], QUICK_EXAMPLES[4]]

SEVERITY_ORDER = ("高", "中", "低")
SEVERITY_COLORS = {"高": "#d1495b", "中": "#e9b44c", "低": "#4c9f70"}
FREQUENCY_COLORS = {"高": "#1f6feb", "中": "#74a4f5", "低": "#c3d7fb"}

st.set_page_config(
    page_title="智能网络故障诊断系统",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
    .block-container {padding-top: 2.2rem; padding-bottom: 2rem;}
    div[data-testid="stMetricValue"] {font-size: 1.45rem;}
    </style>
    """,
    unsafe_allow_html=True,
)


# ---------- 数据加载 ----------
@st.cache_resource(show_spinner="正在加载知识库并构建诊断引擎…")
def load_engine(kb_bytes: bytes | None = None):
    """加载知识库并构建诊断引擎；支持传入自定义知识库文件内容。"""
    if kb_bytes:
        fd, temp_name = tempfile.mkstemp(suffix=".json")
        temp_path = Path(temp_name)
        os.close(fd)
        temp_path.write_bytes(kb_bytes)
        try:
            kb = load_knowledge_base(temp_path)
        finally:
            temp_path.unlink(missing_ok=True)
    else:
        kb = load_knowledge_base()
    return kb, DiagnosisEngine(kb)


@st.cache_data(show_spinner=False)
def read_bytes(path_str: str) -> bytes:
    return Path(path_str).read_bytes()


def init_state() -> None:
    defaults = {
        "query_input": "",
        "diagnosis_results": None,
        "diagnosis_query": "",
        "run_requested": False,
        "console_query": "",
        "console_query_text": "",
        "console_results": None,
        "console_run_requested": False,
        "console_sync_done": False,
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def use_example(text: str) -> None:
    st.session_state["query_input"] = text
    st.session_state["run_requested"] = True


def use_console_example(text: str) -> None:
    st.session_state["console_query"] = text
    st.session_state["console_run_requested"] = True


def sync_console_to_diagnosis() -> None:
    """把控制台的诊断查询同步到完整诊断页，并触发一次诊断。"""
    query = (
        st.session_state.get("console_query_text")
        or st.session_state.get("console_query")
        or ""
    )
    if not query:
        return
    st.session_state["query_input"] = query
    st.session_state["run_requested"] = True
    st.session_state["console_sync_done"] = True


# ---------- 通用渲染 ----------
def render_case_content(case: dict) -> None:
    """渲染单个案例的完整内容（与手册结构保持一致）。"""
    st.markdown("**故障表现**")
    st.markdown(case["phenomenon"])
    if case.get("symptoms"):
        st.caption("常见描述：" + "；".join(case["symptoms"]))

    st.markdown("**可能原因**")
    st.markdown("\n".join(f"- {item}" for item in case["causes"]))

    st.markdown("**排查思路**")
    st.markdown(
        "\n".join(
            f"{index}. {item}"
            for index, item in enumerate(case["troubleshooting"], start=1)
        )
    )

    st.markdown("**解决方案**")
    st.markdown(
        "\n".join(
            f"{index}. {item}"
            for index, item in enumerate(case["solutions"], start=1)
        )
    )

    if case.get("commands"):
        st.markdown("**相关命令**")
        st.code("\n".join(case["commands"]), language="text")

    if case.get("tags"):
        st.caption("标签：" + "、".join(case["tags"]))


def render_hit(hit: DiagnosisHit, kb: KnowledgeBase, rank: int) -> None:
    case = hit.case
    category = kb.category_name(case["category"])
    with st.container(border=True):
        st.markdown(f"#### 第 {rank} 名　{case['id']}　{case['title']}")
        st.caption(
            f"分类：{category}　｜　严重程度：{case['severity']}　｜　"
            f"发生频率：{case['frequency']}"
        )
        st.progress(min(1.0, max(0.0, hit.score)))
        col1, col2, col3, col4 = st.columns(4)
        col1.metric("综合相似度", f"{hit.score:.1%}")
        col2.metric("TF-IDF", f"{hit.tfidf_score:.1%}")
        col3.metric("模糊匹配", f"{hit.fuzzy_score:.1%}")
        col4.metric("关键词覆盖", f"{hit.keyword_score:.1%}")
        if hit.matched_terms:
            st.caption("命中术语：" + "、".join(hit.matched_terms))
        with st.expander("查看完整排查与处置建议", expanded=(rank == 1)):
            render_case_content(case)


def distribution_frame(kb: KnowledgeBase, field: str) -> pd.DataFrame:
    """统计严重程度或发生频率的分级数量，固定按 高/中/低 排序。"""
    counts = {level: 0 for level in SEVERITY_ORDER}
    for case in kb.iter_cases():
        level = case.get(field, "")
        if level in counts:
            counts[level] += 1
    return pd.DataFrame({"等级": list(counts.keys()), "案例数": list(counts.values())})


def donut_chart(df: pd.DataFrame, colors: dict) -> alt.Chart:
    """生成环形占比图，用于严重程度与发生频率分布。"""
    return (
        alt.Chart(df)
        .mark_arc(innerRadius=48, outerRadius=76, cornerRadius=4, padAngle=0.03)
        .encode(
            theta=alt.Theta("案例数:Q", stack=True),
            color=alt.Color(
                "等级:N",
                scale=alt.Scale(domain=list(colors.keys()), range=list(colors.values())),
                legend=alt.Legend(orient="bottom", title=None, labelFontSize=12),
            ),
            tooltip=[
                alt.Tooltip("等级:N", title="等级"),
                alt.Tooltip("案例数:Q", title="案例数"),
            ],
        )
        .properties(height=230)
    )


def category_chart(kb: KnowledgeBase) -> alt.Chart:
    """生成按案例数降序排列的分类分布横向条形图。"""
    df = pd.DataFrame(kb.category_stats()).rename(columns={"name": "分类", "count": "案例数"})
    df = df.sort_values("案例数", ascending=False)
    max_count = int(df["案例数"].max()) if len(df) else 1
    base = alt.Chart(df).encode(
        x=alt.X(
            "案例数:Q",
            title=None,
            axis=alt.Axis(tickMinStep=1),
            scale=alt.Scale(domain=(0, max_count + 2)),
        ),
        y=alt.Y("分类:N", sort="-x", title=None),
    )
    bars = base.mark_bar(cornerRadius=4, color="#1f6feb").encode(
        tooltip=[
            alt.Tooltip("分类:N", title="分类"),
            alt.Tooltip("案例数:Q", title="案例数"),
        ]
    )
    labels = base.mark_text(align="left", dx=4, color="#57606a", fontSize=11).encode(
        text=alt.Text("案例数:Q")
    )
    return (bars + labels).properties(height=340)


def render_console_hit(hit: DiagnosisHit, kb: KnowledgeBase, rank: int) -> None:
    """控制台内的匹配摘要卡片。"""
    case = hit.case
    with st.container(border=True):
        title_col, score_col = st.columns([4, 1])
        title_col.markdown(f"**第 {rank} 名　{case['id']}　{case['title']}**")
        score_col.markdown(f"**综合相似度 {hit.score:.1%}**")
        st.caption(
            f"分类：{kb.category_name(case['category'])}　｜　严重程度：{case['severity']}"
            f"　｜　发生频率：{case['frequency']}"
        )
        st.progress(min(1.0, max(0.0, hit.score)))
        cause = case["causes"][0] if case.get("causes") else "暂无"
        solution = case["solutions"][0] if case.get("solutions") else "暂无"
        col1, col2 = st.columns(2)
        col1.markdown("**首要原因**")
        col1.markdown(cause)
        col2.markdown("**首要解决方案**")
        col2.markdown(solution)
        with st.expander("查看完整排查与处置建议", expanded=(rank == 1)):
            render_case_content(case)


def render_console(kb: KnowledgeBase, engine: DiagnosisEngine) -> None:
    """运维控制台：统计概览 + 快速诊断入口。"""
    total = kb.case_count
    severity_df = distribution_frame(kb, "severity")
    frequency_df = distribution_frame(kb, "frequency")
    high_severity = int(severity_df.loc[severity_df["等级"] == "高", "案例数"].iloc[0])
    high_frequency = int(frequency_df.loc[frequency_df["等级"] == "高", "案例数"].iloc[0])

    st.markdown("### 知识库态势")
    st.caption("掌握知识库覆盖范围与风险分布，快速确定排查方向。")

    kpi_cols = st.columns(4)
    kpis = [
        ("案例总数", str(total), "结构化案例持续沉淀"),
        ("故障分类", str(kb.category_count), "覆盖企业组网全链路"),
        ("高严重程度案例", str(high_severity), f"占比 {high_severity / total:.0%}，优先处置"),
        ("高频故障案例", str(high_frequency), f"占比 {high_frequency / total:.0%}，值班先查"),
    ]
    for col, (label, value, note) in zip(kpi_cols, kpis):
        with col:
            with st.container(border=True):
                st.metric(label, value)
                st.caption(note)

    st.markdown("#### 分布图表")
    chart_col1, chart_col2, chart_col3 = st.columns([1.7, 1, 1])
    with chart_col1:
        st.markdown("**分类分布**")
        st.altair_chart(
            category_chart(kb),
            width="stretch",
            alt="各故障分类的案例数量，按数量从高到低排列",
        )
    with chart_col2:
        st.markdown("**严重程度分布**")
        severity_caption = "　｜　".join(
            f"{row['等级']} {row['案例数']}" for _, row in severity_df.iterrows()
        )
        severity_takeaway = "，".join(
            f"{row['等级']} {row['案例数']} 个" for _, row in severity_df.iterrows()
        )
        st.altair_chart(
            donut_chart(severity_df, SEVERITY_COLORS),
            width="stretch",
            alt=f"严重程度分布：{severity_takeaway}",
        )
        st.caption(severity_caption)
    with chart_col3:
        st.markdown("**发生频率分布**")
        frequency_caption = "　｜　".join(
            f"{row['等级']} {row['案例数']}" for _, row in frequency_df.iterrows()
        )
        frequency_takeaway = "，".join(
            f"{row['等级']} {row['案例数']} 个" for _, row in frequency_df.iterrows()
        )
        st.altair_chart(
            donut_chart(frequency_df, FREQUENCY_COLORS),
            width="stretch",
            alt=f"发生频率分布：{frequency_takeaway}",
        )
        st.caption(frequency_caption)

    st.markdown("---")
    st.markdown("### 快速诊断")
    st.caption(
        "无需切换页面，输入故障现象即可按综合相似度查看匹配案例摘要（最多 3 个）；"
        "可展开完整案例，或一键同步到「故障诊断」页查看更多结果。"
    )

    input_col, button_col = st.columns([4, 1])
    with input_col:
        st.text_input(
            "故障现象",
            key="console_query",
            placeholder="例如：电脑获取不到 IP，显示 169.254 开头的地址",
            label_visibility="collapsed",
        )
    with button_col:
        console_run = st.button("快速诊断", type="primary", width="stretch")
    if st.session_state.pop("console_run_requested", False):
        console_run = True

    st.markdown("示例：")
    console_example_cols = st.columns(3)
    for index, example in enumerate(CONSOLE_EXAMPLES):
        console_example_cols[index].button(
            example,
            key=f"console_example_{index}",
            on_click=use_console_example,
            args=(example,),
            width="stretch",
        )

    if console_run:
        query = st.session_state["console_query"].strip()
        if not query:
            st.warning("请先输入故障现象。")
        elif len(query) < 2:
            st.warning("描述过短，请补充更多故障细节。")
        else:
            with st.spinner("正在匹配案例…"):
                console_hits = engine.diagnose(query, top_k=3)
            st.session_state["console_results"] = console_hits
            st.session_state["console_query_text"] = query

    console_results = st.session_state.get("console_results")
    if console_results is None:
        st.info("输入故障现象后点击“快速诊断”，这里会展示最多 3 个匹配案例的摘要。")
        return
    if not console_results:
        st.warning("未匹配到相似案例。可补充设备类型、报错信息或影响范围后再试。")
        return

    st.markdown(f"**“{st.session_state['console_query_text']}”的匹配结果**")
    for rank, hit in enumerate(console_results, start=1):
        render_console_hit(hit, kb, rank)

    sync_col, hint_col = st.columns([1.6, 2.4])
    with sync_col:
        st.button(
            "在「故障诊断」页查看更多结果",
            key="console_sync",
            on_click=sync_console_to_diagnosis,
            width="stretch",
        )
    if st.session_state.pop("console_sync_done", False):
        hint_col.success("已同步本次查询，点击顶部「故障诊断」页签即可查看完整排序与案例详情。")


def main() -> None:
    init_state()

    try:
        kb, engine = load_engine()
    except KnowledgeBaseError as exc:
        st.error(str(exc))
        st.stop()
        return

    # 自定义知识库优先
    custom_bytes = None
    with st.sidebar:
        st.title("网络运维工具手册")
        st.caption("智能网络故障诊断系统")
        uploaded = st.file_uploader(
            "上传自定义知识库（JSON）",
            type=["json"],
            help="加载成功后本次会话使用自定义知识库；失败时回退内置知识库。",
        )
        if uploaded is not None:
            custom_bytes = uploaded.getvalue()
    if custom_bytes is not None:
        try:
            kb, engine = load_engine(custom_bytes)
        except (KnowledgeBaseError, ValueError) as exc:
            st.sidebar.error(f"自定义知识库加载失败，已回退内置知识库：{exc}")

    with st.sidebar:
        col1, col2 = st.columns(2)
        col1.metric("案例总数", kb.case_count)
        col2.metric("故障分类", kb.category_count)
        info = engine.engine_info()
        st.caption(
            f"词表规模 {info['vocab_size']:,} ｜ 同义词组 {info['synonym_groups']} ｜ "
            f"领域术语 {info['domain_terms']}"
        )

        st.markdown("---")
        st.markdown("**资料下载**")
        st.caption("以下为内置知识库与配套手册，不受自定义上传影响。")
        if JSON_PATH.exists():
            st.download_button(
                "下载知识库（JSON）",
                data=read_bytes(str(JSON_PATH)),
                file_name="fault_knowledge_base.json",
                mime="application/json",
                width="stretch",
            )
        if CSV_PATH.exists():
            st.download_button(
                "下载知识库（CSV）",
                data=read_bytes(str(CSV_PATH)),
                file_name="fault_knowledge_base.csv",
                mime="text/csv",
                width="stretch",
            )
        if MANUAL_PATH.exists():
            st.download_button(
                "下载排障手册（Markdown）",
                data=read_bytes(str(MANUAL_PATH)),
                file_name="企业组网案例故障排除手册.md",
                mime="text/markdown",
                width="stretch",
            )

        st.markdown("---")
        st.markdown("**诊断算法**")
        st.caption(
            "字符级 TF-IDF（1-3 gram，权重 0.62）+ 序列模糊匹配（0.20）+ "
            f"关键词覆盖（0.18），内置 {info['synonym_groups']} 组口语化同义词扩展。"
        )

    st.title("智能网络故障诊断系统")
    st.caption(
        "面向企业组网与运维场景：输入故障现象，按综合相似度推荐可能原因、排查思路与解决方案，"
        "并联动《企业组网案例故障排除手册》。"
    )

    tab_console, tab_diagnose, tab_browse, tab_help = st.tabs(
        ["运维控制台", "故障诊断", "知识库浏览", "使用说明"]
    )

    # ---------- 运维控制台 ----------
    with tab_console:
        render_console(kb, engine)

    # ---------- 故障诊断 ----------
    with tab_diagnose:
        st.markdown("### 描述你遇到的故障现象")
        st.caption("支持口语化描述，例如“Wi-Fi 连上了但上不了网”、“加不了域”、“ping 丢包严重”。")

        st.text_area(
            "故障现象",
            key="query_input",
            height=110,
            placeholder="例如：办公室整片区域上不了网，交换机灯狂闪，怀疑有环路……",
            label_visibility="collapsed",
        )

        st.markdown("示例：")
        example_cols = st.columns(3)
        for index, example in enumerate(QUICK_EXAMPLES):
            example_cols[index % 3].button(
                example,
                key=f"example_{index}",
                on_click=use_example,
                args=(example,),
                width="stretch",
            )

        col_a, col_b, col_c = st.columns([1.2, 1, 1])
        top_k = col_a.slider("返回案例数量", min_value=1, max_value=10, value=5)
        min_score = col_b.slider(
            "综合相似度阈值",
            min_value=0.05,
            max_value=0.50,
            value=float(DEFAULT_MIN_SCORE),
            step=0.01,
            help="低于阈值的候选不展示；结果不理想时可适当降低。",
        )
        use_fuzzy = col_c.checkbox(
            "启用模糊匹配",
            value=True,
            help="关闭后仅使用 TF-IDF 与关键词加权，适合标准术语查询。",
        )

        run_now = st.button("开始诊断", type="primary")
        if st.session_state.pop("run_requested", False):
            run_now = True

        if run_now:
            query = st.session_state["query_input"].strip()
            if not query:
                st.warning("请先输入故障现象。")
            elif len(query) < 2:
                st.warning("描述过短，请补充更多故障细节。")
            else:
                with st.spinner("正在计算综合相似度…"):
                    hits = engine.diagnose(
                        query,
                        top_k=top_k,
                        min_score=min_score,
                        use_fuzzy=use_fuzzy,
                    )
                st.session_state["diagnosis_results"] = hits
                st.session_state["diagnosis_query"] = query

        results = st.session_state.get("diagnosis_results")
        if results is None:
            st.info(
                "输入故障现象并点击“开始诊断”，系统将从知识库中按综合相似度推荐案例。"
                "初次使用可点击上方示例快速体验。"
            )
        elif not results:
            st.warning(
                "未匹配到相似案例。可尝试补充设备类型、报错信息或影响范围，"
                "或适当降低综合相似度阈值。"
            )
        else:
            st.success(
                f"针对“{st.session_state['diagnosis_query']}”匹配到 {len(results)} 个案例，"
                "按综合相似度从高到低排列。"
            )
            st.caption(
                "综合相似度用于排序参考：得分越高代表文本与案例越接近，"
                "仍需结合现场信息验证根因。"
            )
            for rank, hit in enumerate(results, start=1):
                render_hit(hit, kb, rank)

    # ---------- 知识库浏览 ----------
    with tab_browse:
        st.markdown("### 知识库浏览与筛选")

        stats = kb.category_stats()
        df_stats = pd.DataFrame(stats)
        df_stats = df_stats.rename(columns={"name": "分类", "count": "案例数"})
        chart_col, metric_col = st.columns([2.2, 1])
        with chart_col:
            st.bar_chart(
                df_stats.set_index("分类")["案例数"],
                height=260,
                alt="各故障分类的案例数量分布",
            )
        with metric_col:
            severity_counts = {"高": 0, "中": 0, "低": 0}
            frequency_counts = {"高": 0, "中": 0, "低": 0}
            for case in kb.iter_cases():
                severity_counts[case["severity"]] = severity_counts.get(case["severity"], 0) + 1
                frequency_counts[case["frequency"]] = frequency_counts.get(case["frequency"], 0) + 1
            st.metric("高严重程度案例", severity_counts["高"])
            st.metric("高频故障案例", frequency_counts["高"])
            st.caption("严重程度与发生频率均分为高、中、低三级。")

        st.markdown("---")
        filter_col1, filter_col2, filter_col3 = st.columns([1.4, 1, 1])
        category_options = ["全部分类"] + [category["name"] for category in kb.categories]
        category_choice = filter_col1.selectbox("按分类筛选", category_options)
        severity_choice = filter_col2.multiselect(
            "按严重程度筛选", ["高", "中", "低"], default=["高", "中", "低"]
        )
        keyword = filter_col3.text_input("关键词检索", placeholder="标题、现象、标签…")

        cases = list(kb.iter_cases())
        if category_choice != "全部分类":
            target_id = next(
                category["id"]
                for category in kb.categories
                if category["name"] == category_choice
            )
            cases = [case for case in cases if case["category"] == target_id]
        if severity_choice:
            cases = [case for case in cases if case["severity"] in severity_choice]
        if keyword.strip():
            needle = keyword.strip().lower()
            cases = [
                case
                for case in cases
                if needle in case["id"].lower()
                or needle in case["title"].lower()
                or needle in case["phenomenon"].lower()
                or any(needle in item.lower() for item in case.get("symptoms", []))
                or any(needle in item.lower() for item in case.get("tags", []))
            ]

        st.caption(f"共筛选出 {len(cases)} 个案例。")
        if not cases:
            st.info("没有符合筛选条件的案例，请调整筛选条件。")
        for case in cases:
            category = kb.category_name(case["category"])
            with st.expander(f"{case['id']}　{case['title']}（{category}）"):
                st.caption(
                    f"严重程度：{case['severity']}　｜　发生频率：{case['frequency']}　｜　"
                    f"标签：{'、'.join(case.get('tags', [])) or '无'}"
                )
                render_case_content(case)

    # ---------- 使用说明 ----------
    with tab_help:
        st.markdown("### 系统说明")
        st.markdown(
            """
            本系统面向企业组网与网络运维场景，内置 15 个故障分类、68 个结构化案例，
            覆盖终端接入、VLAN、STP、ARP、DHCP、DNS、路由、无线、防火墙与 VPN、
            链路质量、互联网出口、网络设备、服务器、办公终端、安全与运维管理等常见故障。

            **使用步骤**

            1. 在「运维控制台」查看知识库态势与分布图表，并可直接输入故障现象发起快速诊断；
            2. 需要完整参数与更多结果时，切换到「故障诊断」页输入故障现象；
            3. 按需调整返回数量、综合相似度阈值与模糊匹配开关；
            4. 查看按综合相似度排序的案例，展开“查看完整排查与处置建议”；
            5. 需要系统学习或值班查阅时，使用「知识库浏览」页按分类筛选，
               或下载《企业组网案例故障排除手册》。
            """
        )

        st.markdown("### 诊断原理")
        st.markdown(
            """
            1. **文本预处理**：全角转半角、统一小写、去除标点，保留中文、字母、数字与空格；
            2. **同义词扩展**：将“Wi-Fi、上不了网、获取不到 IP、加不了域”等口语描述
               映射为知识库规范术语，提升召回率；
            3. **TF-IDF 向量化**：采用字符级 1-3 gram，规避中文分词依赖，
               计算查询与案例的余弦相似度（权重 0.62）；
            4. **模糊匹配**：用序列相似度对比标题、常见描述与故障现象，取最大值（权重 0.20）；
            5. **关键词加权**：基于网络运维术语表计算查询覆盖率，
               并按术语在知识库中的出现频率降低“交换机、网络”等泛化词权重（权重 0.18）；
            6. **综合排序**：加权求和后按综合相似度降序返回，默认过滤低于 0.12 的结果。
            """
        )

        st.markdown("### 知识库扩展")
        st.code(
            "python scripts/build_kb.py       # 校验数据并生成 JSON / CSV\n"
            "python scripts/build_manual.py   # 重新生成排障手册\n"
            "python scripts/test_diagnosis.py # 运行诊断回归测试\n"
            "python scripts/test_app.py       # 运行界面冒烟测试\n"
            "streamlit run app.py             # 启动本系统",
            language="bash",
        )
        st.markdown(
            """
            新增案例时编辑 `scripts/kb_part1.py` ~ `scripts/kb_part3.py`，
            按现有结构填写故障现象、常见描述、可能原因、排查思路、解决方案、相关命令与标签，
            编号遵循“分类代码-序号”，然后依次执行上述构建、手册与测试脚本。
            字段要求详见手册附录 B。
            """
        )

        st.markdown("### 常见问题")
        st.markdown(
            """
            - **诊断结果不理想**：补充设备类型、报错信息与影响范围；适当降低综合相似度阈值；
              或关闭模糊匹配改用标准术语查询。
            - **中文显示异常（命令行窗口）**：一键启动脚本已自动设置 UTF-8；手动运行脚本时先执行
              `set PYTHONUTF8=1`，或使用 PowerShell 7 / Windows Terminal。
            - **端口被占用**：使用 `启动控制台.bat 8502` 指定其他端口，或执行
              `streamlit run app.py --server.port 8502`。
            - **自定义知识库加载失败**：对照手册附录 B 检查必填字段、列表字段与取值，
              系统会自动回退到内置知识库。
            """
        )

    st.markdown("---")
    st.caption(
        "网络运维工具手册 · 智能网络故障诊断系统 ｜ 内置知识库与手册由同源脚本生成 ｜ "
        "案例数据仅供排障参考，请结合现网设备与厂商文档验证。"
    )


if __name__ == "__main__":
    main()
