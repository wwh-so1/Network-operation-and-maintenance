# -*- coding: utf-8 -*-
"""网络运维工具手册——智能网络故障诊断系统（Streamlit 界面）。

运行方式：
    streamlit run app.py

界面结构：
- 运维控制台：知识库态势统计卡片与分布图表，并提供快速诊断入口；
- 故障诊断：输入故障现象，按综合相似度返回匹配案例，可生成大模型综合研判；
- 知识库浏览：按分类、严重程度、关键词筛选查看全部案例；
- 使用说明：系统介绍、算法原理、知识库扩展与常见问题。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from access_control import render_model_admin_access, require_console_access
from assistant_ui import (
    load_model_settings,
    render_assistant,
    render_model_settings,
    render_model_status,
)
from diagnosis import DEFAULT_MIN_SCORE, DiagnosisEngine, DiagnosisHit
from diagnosis_ai_ui import render_diagnosis_ai
from embedding_api import load_embedding_config
from hybrid_retrieval import HybridRetriever
from knowledge_base import (
    KnowledgeBase,
    KnowledgeBaseError,
    MAX_KNOWLEDGE_BASE_BYTES,
    load_knowledge_base,
    load_knowledge_base_bytes,
)
from knowledge_editor import render_case_editor
from knowledge_ui import render_knowledge_versions
from model_api import ModelConfig
from project_links import ARCHIVE_URL, CLONE_URL, REPOSITORY_URL
from quality_ui import (
    render_api_client_dashboard,
    render_audit_dashboard,
    render_evaluation_samples,
    render_feedback_dashboard,
    render_model_metrics,
    render_state_maintenance,
)
from troubleshooting_wizard import render_wizard
from session_state import clear_knowledge_dependent_state
from ui_theme import apply_console_theme
from usage_store import UsageStore, UsageStoreError

PROJECT_DIR = Path(__file__).resolve().parent
JSON_PATH = PROJECT_DIR / "data" / "fault_knowledge_base.json"
CSV_PATH = PROJECT_DIR / "data" / "fault_knowledge_base.csv"
MANUAL_PATH = PROJECT_DIR / "docs" / "企业组网案例故障排除手册.md"
SECRETS_PATH = PROJECT_DIR / ".streamlit" / "secrets.toml"

QUICK_EXAMPLES = [
    "电脑获取不到 IP，显示 169.254 开头的地址",
    "整个部门 VLAN 都上不了网，网关 ping 不通",
    "能上内网不能上网，NAT 可能有问题",
    "网页打不开，提示找不到服务器",
    "Wi-Fi 连上了但上不了网",
    "交换机登录不上，密码忘记了",
]

CONSOLE_EXAMPLES = [QUICK_EXAMPLES[0], QUICK_EXAMPLES[2], QUICK_EXAMPLES[4]]
BROWSE_PAGE_SIZE = 20

SEVERITY_ORDER = ("高", "中", "低")
SEVERITY_COLORS = {"高": "#b42318", "中": "#c08a00", "低": "#2f7d57"}
FREQUENCY_COLORS = {"高": "#27272a", "中": "#8b6508", "低": "#a1a1aa"}

st.set_page_config(
    page_title="智能网络故障诊断系统",
    layout="wide",
    initial_sidebar_state="expanded",
)

apply_console_theme()


# ---------- 数据加载 ----------
@st.cache_resource(max_entries=1, show_spinner="正在加载知识库并构建诊断引擎…")
def load_engine():
    """加载并缓存内置知识库；仅保留一个引擎实例。"""
    kb = load_knowledge_base()
    return kb, DiagnosisEngine(kb)


def load_custom_engine(kb_bytes: bytes):
    """构建当前会话的自定义引擎，不进入跨会话全局缓存。"""
    kb = load_knowledge_base_bytes(kb_bytes)
    return kb, DiagnosisEngine(kb)


def activate_custom_knowledge(
    custom_bytes: bytes,
    filename: str,
):
    """切换当前会话的 JSON 知识库，并在摘要变化时清理旧结果。"""
    digest = hashlib.sha256(custom_bytes).hexdigest()
    if digest != st.session_state["custom_kb_digest"]:
        clear_knowledge_dependent_state(st.session_state)
        st.session_state["custom_kb_digest"] = digest
        st.session_state["custom_kb_bundle"] = None
        try:
            st.session_state["custom_kb_bundle"] = load_custom_engine(custom_bytes)
            st.session_state["custom_kb_error"] = ""
        except (KnowledgeBaseError, ValueError) as exc:
            st.session_state["custom_kb_error"] = str(exc)
    bundle = st.session_state["custom_kb_bundle"]
    if bundle is not None and filename:
        st.session_state["custom_kb_filename"] = filename
    return bundle


@st.cache_data(max_entries=3, show_spinner=False)
def read_bytes(path_str: str) -> bytes:
    return Path(path_str).read_bytes()


def init_state() -> None:
    defaults = {
        "active_view": "运维控制台",
        "browse_page": 1,
        "browse_filter_signature": None,
        "query_input": "",
        "diagnosis_results": None,
        "diagnosis_query": "",
        "diagnosis_ai_signature": "",
        "diagnosis_ai_result": None,
        "diagnosis_ai_error": "",
        "run_requested": False,
        "console_query": "",
        "console_query_text": "",
        "console_results": None,
        "console_run_requested": False,
        "console_sync_done": False,
        "assistant_messages": [],
        "assistant_pending": "",
        "assistant_error": "",
        "custom_kb_digest": "",
        "custom_kb_bundle": None,
        "custom_kb_error": "",
        "custom_kb_filename": "",
        "loaded_kb_version": "",
        "kb_version_notice": "",
        "published_kb_cache_digest": "",
        "published_kb_cache_bytes": None,
        "published_kb_cache_filename": "",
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
    st.session_state["active_view"] = "故障诊断"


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
        .mark_arc(innerRadius=48, outerRadius=76, cornerRadius=0, padAngle=0.02)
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
    bars = base.mark_bar(cornerRadius=0, color="#27272a").encode(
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


def render_quick_console(kb: KnowledgeBase, engine: DiagnosisEngine, retriever: HybridRetriever | None = None) -> None:
    """渲染控制台左侧的快速诊断工作区。"""
    st.caption("快速排障")
    st.markdown("### 快速诊断")
    st.caption("描述故障现象，系统会匹配最接近的案例并给出首要原因与处置建议。")

    input_col, button_col = st.columns([3.2, 1])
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

    st.caption("试试这些常见场景")
    example_labels = ("IP 地址异常", "内网通、外网不通", "Wi-Fi 无法上网")
    console_example_cols = st.columns(3)
    for index, (example, label) in enumerate(
        zip(CONSOLE_EXAMPLES, example_labels)
    ):
        console_example_cols[index].button(
            label,
            key=f"console_example_{index}",
            on_click=use_console_example,
            args=(example,),
            width="stretch",
            help=example,
        )

    if console_run:
        query = st.session_state["console_query"].strip()
        if not query:
            st.warning("请先输入故障现象。")
        elif len(query) < 2:
            st.warning("描述过短，请补充更多故障细节。")
        else:
            with st.spinner("正在匹配案例…"):
                console_hits = retriever.search(query, top_k=3) if retriever else engine.diagnose(query, top_k=3)
            st.session_state["console_results"] = console_hits
            st.session_state["console_query_text"] = query

    console_results = st.session_state.get("console_results")
    if console_results is None:
        st.info("输入故障现象后点击“快速诊断”，这里会展示最多 3 个匹配案例。")
    elif not console_results:
        st.warning("未匹配到相似案例。可补充设备类型、报错信息或影响范围后再试。")
    else:
        st.markdown(f"**“{st.session_state['console_query_text']}”的匹配结果**")
        for rank, hit in enumerate(console_results, start=1):
            render_console_hit(hit, kb, rank)

        st.button(
            "转到「故障诊断」页查看更多结果",
            key="console_sync",
            on_click=sync_console_to_diagnosis,
            width="stretch",
        )
def render_console(
    kb: KnowledgeBase,
    engine: DiagnosisEngine,
    model_config: ModelConfig,
    model_config_error: str = "",
    principal: str = "local",
    retriever: HybridRetriever | None = None,
) -> None:
    """运维控制台：统计概览 + 快速诊断入口。"""
    total = kb.case_count
    severity_df = distribution_frame(kb, "severity")
    frequency_df = distribution_frame(kb, "frequency")
    high_severity = int(severity_df.loc[severity_df["等级"] == "高", "案例数"].iloc[0])
    high_frequency = int(frequency_df.loc[frequency_df["等级"] == "高", "案例数"].iloc[0])

    st.markdown("### 知识库态势")
    st.caption("掌握知识库覆盖范围与风险分布，快速确定排查方向。")

    kpis = [
        ("案例总数", str(total), "结构化案例持续沉淀"),
        ("故障分类", str(kb.category_count), "覆盖企业组网全链路"),
        ("高严重程度案例", str(high_severity), f"占比 {high_severity / total:.0%}，优先处置"),
        ("高频故障案例", str(high_frequency), f"占比 {high_frequency / total:.0%}，值班先查"),
    ]
    kpi_keys = ("kpi_cases", "kpi_categories", "kpi_severity", "kpi_frequency")
    with st.container(key="kpi_strip"):
        kpi_cols = st.columns(4, gap="small")
        for col, key, (label, value, note) in zip(kpi_cols, kpi_keys, kpis):
            with col:
                with st.container(border=True, key=key):
                    st.metric(label, value)
                    st.caption(note)

    st.markdown("#### 分布图表")
    chart_col1, chart_col2, chart_col3 = st.columns([1.7, 1, 1])
    with chart_col1:
        with st.container(border=True, key="chart_category"):
            st.markdown("**分类分布**")
            st.altair_chart(
                category_chart(kb),
                width="stretch",
                alt="各故障分类的案例数量，按数量从高到低排列",
            )
    with chart_col2:
        with st.container(border=True, key="chart_severity"):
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
        with st.container(border=True, key="chart_frequency"):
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

    st.markdown("### 运维工作区")
    st.caption("左侧快速匹配故障案例，右侧结合知识库继续追问；两个入口共享当前知识库。")
    workspace_left, workspace_right = st.columns([1.05, 1.15], gap="large")
    with workspace_left:
        with st.container(border=True, key="quick_panel"):
            render_quick_console(kb, engine, retriever)
    with workspace_right:
        with st.container(border=True, key="assistant_panel"):
            render_assistant(
                kb,
                engine,
                model_config,
                model_config_error,
                principal,
                retriever,
            )


def render_hero(
    kb: KnowledgeBase,
    model_config: ModelConfig,
    model_config_error: str,
) -> None:
    """渲染控制台顶部品牌区与知识库摘要。"""
    model_ready = model_config.is_ready and not model_config_error
    model_label = "模型助手已就绪" if model_ready else "模型助手待配置"
    model_class = "ready" if model_ready else "waiting"
    model_state = "链路正常" if model_ready else "等待配置"
    st.markdown(
        f"""
        <section class="hero-shell">
            <div class="hero-mark" aria-hidden="true"><span>NO</span><strong>01</strong></div>
            <div class="hero-copy">
                <div class="hero-kicker">企业网络运维工作台 / OPS–01</div>
                <h1>智能网络故障诊断系统</h1>
                <p>从故障现象出发，快速定位可能原因、验证路径与处置方案，让每一次排障都有据可循。</p>
                <div class="hero-badges">
                    <span>{kb.case_count} 条结构化案例</span>
                    <span>{kb.category_count} 个故障分类</span>
                    <span class="{model_class}">{model_label}</span>
                </div>
            </div>
            <div class="hero-meter" aria-hidden="true">
                <div class="meter-head"><span>运行面板</span><strong>OPS–01</strong></div>
                <div class="meter-stats">
                    <div class="meter-row"><span>知识条目</span><strong>{kb.case_count}</strong></div>
                    <div class="meter-row"><span>故障分类</span><strong>{kb.category_count}</strong></div>
                    <div class="meter-row"><span>模型链路</span><strong class="meter-state">{model_state}</strong></div>
                </div>
            </div>
        </section>
        """,
        unsafe_allow_html=True,
    )


def main() -> None:
    init_state()
    console_principal = require_console_access(SECRETS_PATH)
    if console_principal is None:
        return
    server_model_config, server_model_error = load_model_settings(SECRETS_PATH)
    model_config = st.session_state.get("model_session_config", server_model_config)
    model_config_error = "" if "model_session_config" in st.session_state else server_model_error

    try:
        kb, engine = load_engine()
    except KnowledgeBaseError as exc:
        st.error(str(exc))
        st.stop()
        return

    # 自定义知识库只保存在当前会话，不复用全局资源缓存。
    active_kb_bytes: bytes | None = None
    active_kb_filename = ""
    with st.sidebar:
        st.title("网络运维工具手册")
        st.caption("智能网络故障诊断系统")
        uploaded = st.file_uploader(
            "上传自定义知识库（JSON）",
            type=["json"],
            help="加载成功后本次会话使用自定义知识库；失败时回退内置知识库。",
        )
        if uploaded is not None:
            st.session_state.pop("loaded_kb_version", None)
            custom_bytes = uploaded.getvalue()
            safe_filename = Path(uploaded.name or "custom_knowledge_base.json").name
            if not safe_filename.lower().endswith(".json"):
                safe_filename += ".json"
            if len(custom_bytes) > MAX_KNOWLEDGE_BASE_BYTES:
                if (
                    st.session_state["custom_kb_digest"]
                    or st.session_state["custom_kb_bundle"] is not None
                ):
                    clear_knowledge_dependent_state(st.session_state)
                st.session_state["custom_kb_bundle"] = None
                st.session_state["custom_kb_digest"] = ""
                st.session_state["custom_kb_error"] = "知识库文件不能超过 2 MB"
            else:
                activate_custom_knowledge(custom_bytes, safe_filename)
            if st.session_state["custom_kb_bundle"] is not None:
                kb, engine = st.session_state["custom_kb_bundle"]
                active_kb_bytes = custom_bytes
                active_kb_filename = st.session_state["custom_kb_filename"]
            else:
                st.sidebar.error(
                    "自定义知识库加载失败，已回退内置知识库："
                    + st.session_state["custom_kb_error"]
                )
        else:
            loaded_digest = str(st.session_state.get("loaded_kb_version", ""))
            version = None
            published_cache_hit = False
            if loaded_digest and loaded_digest != "__builtin__":
                try:
                    version = UsageStore().load_knowledge_version(loaded_digest)
                except UsageStoreError as exc:
                    st.session_state["kb_version_notice"] = str(exc)
                if version is None:
                    st.session_state.pop("loaded_kb_version", None)
            elif not loaded_digest:
                try:
                    store = UsageStore()
                    metadata = store.published_knowledge_version_metadata()
                    if metadata is None:
                        st.session_state["published_kb_cache_digest"] = ""
                        st.session_state["published_kb_cache_bytes"] = None
                        st.session_state["published_kb_cache_filename"] = ""
                    elif (
                        metadata["digest"]
                        == st.session_state["published_kb_cache_digest"]
                        and isinstance(
                            st.session_state["published_kb_cache_bytes"], bytes
                        )
                    ):
                        published_cache_hit = True
                        version = {
                            "digest": metadata["digest"],
                            "filename": metadata["filename"],
                            "content": st.session_state["published_kb_cache_bytes"],
                        }
                    else:
                        version = store.load_knowledge_version(
                            str(metadata["digest"])
                        )
                        if version is not None:
                            st.session_state["published_kb_cache_digest"] = metadata[
                                "digest"
                            ]
                            st.session_state["published_kb_cache_bytes"] = version[
                                "content"
                            ]
                            st.session_state["published_kb_cache_filename"] = version[
                                "filename"
                            ]
                except UsageStoreError:
                    version = None
            if version is not None and isinstance(version.get("content"), bytes):
                if (
                    published_cache_hit
                    and st.session_state["custom_kb_digest"] == version["digest"]
                    and st.session_state["custom_kb_bundle"] is not None
                ):
                    bundle = st.session_state["custom_kb_bundle"]
                else:
                    bundle = activate_custom_knowledge(
                        version["content"],
                        str(version["filename"]),
                    )
                if bundle is not None:
                    kb, engine = bundle
                    active_kb_bytes = version["content"]
                    active_kb_filename = str(version["filename"])
            if active_kb_bytes is None:
                # 删除上传文件或版本后立即释放本会话持有的引擎引用。
                if (
                    st.session_state["custom_kb_digest"]
                    or st.session_state["custom_kb_bundle"] is not None
                ):
                    clear_knowledge_dependent_state(st.session_state)
                st.session_state["custom_kb_digest"] = ""
                st.session_state["custom_kb_bundle"] = None
                st.session_state["custom_kb_error"] = ""
                st.session_state["custom_kb_filename"] = ""

    effective_kb_bytes = active_kb_bytes or read_bytes(str(JSON_PATH))
    retriever = None
    try:
        embedding_config = load_embedding_config()
    except ValueError as exc:
        embedding_config = None
        st.sidebar.error(f"语义检索配置无效，已使用本地检索：{exc}")
    if embedding_config is not None and embedding_config.is_ready:
        retriever = HybridRetriever(engine, kb, embedding_config)

    with st.sidebar:
        st.markdown("---")
        render_model_status(model_config, model_config_error)
        model_admin_access = render_model_admin_access(SECRETS_PATH)
        render_model_settings(
            model_config,
            bool(model_config_error),
            server_model_config,
            model_admin_access,
            console_principal,
        )
        model_config = st.session_state.get("model_session_config", server_model_config)
        model_config_error = (
            "" if "model_session_config" in st.session_state else server_model_error
        )

        col1, col2 = st.columns(2)
        col1.metric("案例总数", kb.case_count)
        col2.metric("故障分类", kb.category_count)
        info = engine.engine_info()
        st.caption(
            f"词表规模 {info['vocab_size']:,} ｜ 同义词组 {info['synonym_groups']} ｜ "
            f"领域术语 {info['domain_terms']}"
        )
        st.caption(
            f"混合检索：已启用（{embedding_config.model}，权重 {embedding_config.weight:.0%}），Embeddings 失败时自动回退本地算法。"
            if retriever else "混合检索：未配置，当前使用本地综合相似度算法。"
        )
        render_knowledge_versions(
            model_admin_access,
            console_principal,
            active_kb_bytes,
            active_kb_filename,
            kb.case_count,
            kb.category_count,
            uploaded is not None,
            effective_kb_bytes,
        )

        st.markdown("---")
        st.markdown("**资料下载**")
        if active_kb_bytes is not None:
            st.download_button(
                "下载当前知识库（JSON）",
                data=active_kb_bytes,
                file_name=active_kb_filename,
                mime="application/json",
                width="stretch",
            )
            st.caption("当前正在使用自定义知识库；下方仍可下载内置原始资料。")
        else:
            st.caption("当前使用内置知识库与配套手册。")
        if JSON_PATH.exists():
            st.download_button(
                "下载内置知识库（JSON）",
                data=read_bytes(str(JSON_PATH)),
                file_name="fault_knowledge_base.json",
                mime="application/json",
                width="stretch",
            )
        if CSV_PATH.exists():
            st.download_button(
                "下载内置知识库（CSV）",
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
        st.markdown("**项目仓库**")
        st.link_button("打开 GitHub 仓库", REPOSITORY_URL, width="stretch")
        st.link_button("下载 main 分支压缩包", ARCHIVE_URL, width="stretch")
        st.caption(f"克隆地址：{CLONE_URL}")

        st.markdown("---")
        st.markdown("**诊断算法**")
        st.caption(
            "字符级 TF-IDF（1-3 gram，权重 0.62）+ 序列模糊匹配（0.20）+ "
            f"关键词覆盖（0.18），内置 {info['synonym_groups']} 组口语化同义词扩展。"
        )

    render_hero(kb, model_config, model_config_error)

    active_view = st.radio(
        "功能页面",
        ["运维控制台", "故障诊断", "知识库浏览", "使用说明"],
        key="active_view",
        horizontal=True,
        label_visibility="collapsed",
        width="stretch",
    )

    # ---------- 运维控制台 ----------
    def render_console_page() -> None:
        render_console(
            kb,
            engine,
            model_config,
            model_config_error,
            console_principal,
            retriever,
        )

    # ---------- 故障诊断 ----------
    def render_diagnosis_page() -> None:
        if st.session_state.pop("console_sync_done", False):
            st.success("已同步本次查询并自动执行，下面展示完整排序与案例详情。")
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
                    hits = (
                        retriever.search(query, top_k=top_k, min_score=min_score, use_fuzzy=use_fuzzy)
                        if retriever else
                        engine.diagnose(query, top_k=top_k, min_score=min_score, use_fuzzy=use_fuzzy)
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
            render_diagnosis_ai(
                model_config,
                model_config_error,
                console_principal,
                str(st.session_state["diagnosis_query"]),
                results,
            )
            for rank, hit in enumerate(results, start=1):
                render_hit(hit, kb, rank)
            render_wizard(kb, results[0], str(st.session_state["diagnosis_query"]))

    # ---------- 知识库浏览 ----------
    def render_browse_page() -> None:
        st.markdown("### 知识库浏览与筛选")

        chart_col, metric_col = st.columns([2.2, 1])
        with chart_col:
            with st.container(border=True, key="browse_chart"):
                st.markdown("**分类案例分布**")
                st.altair_chart(
                    category_chart(kb),
                    width="stretch",
                    alt="各故障分类的案例数量分布",
                )
        with metric_col:
            with st.container(border=True, key="browse_metrics"):
                st.markdown("**重点案例**")
                severity_counts = {"高": 0, "中": 0, "低": 0}
                frequency_counts = {"高": 0, "中": 0, "低": 0}
                for case in kb.iter_cases():
                    severity_counts[case["severity"]] = (
                        severity_counts.get(case["severity"], 0) + 1
                    )
                    frequency_counts[case["frequency"]] = (
                        frequency_counts.get(case["frequency"], 0) + 1
                    )
                st.metric("高严重程度案例", severity_counts["高"])
                st.metric("高频故障案例", frequency_counts["高"])
                st.caption("严重程度与发生频率均分为高、中、低三级。")

        with st.container(border=True, key="browse_filters"):
            filter_col1, filter_col2, filter_col3 = st.columns([1.4, 1, 1])
            category_options = ["全部分类"] + [
                category["name"] for category in kb.categories
            ]
            category_choice = filter_col1.selectbox("按分类筛选", category_options)
            severity_choice = filter_col2.multiselect(
                "按严重程度筛选", ["高", "中", "低"], default=["高", "中", "低"]
            )
            keyword = filter_col3.text_input(
                "关键词检索", placeholder="标题、现象、标签…"
            )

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

        filter_signature = (
            category_choice,
            tuple(severity_choice),
            keyword.strip().lower(),
        )
        if st.session_state["browse_filter_signature"] != filter_signature:
            st.session_state["browse_filter_signature"] = filter_signature
            st.session_state["browse_page"] = 1
        total_pages = max(
            1,
            (len(cases) + BROWSE_PAGE_SIZE - 1) // BROWSE_PAGE_SIZE,
        )
        current_page = min(
            max(1, int(st.session_state["browse_page"])),
            total_pages,
        )
        st.session_state["browse_page"] = current_page
        start_index = (current_page - 1) * BROWSE_PAGE_SIZE
        visible_cases = cases[start_index : start_index + BROWSE_PAGE_SIZE]

        st.caption(
            f"共筛选出 {len(cases)} 个案例　｜　第 {current_page} / {total_pages} 页　｜　"
            f"每页最多 {BROWSE_PAGE_SIZE} 条"
        )
        if len(cases) > BROWSE_PAGE_SIZE:
            previous_col, position_col, next_col = st.columns([1, 2, 1])
            if previous_col.button(
                "上一页",
                key="browse_previous",
                disabled=current_page <= 1,
                width="stretch",
            ):
                st.session_state["browse_page"] = current_page - 1
                st.rerun()
            position_col.markdown(
                f"<div style='text-align:center;padding-top:0.45rem'>"
                f"第 {start_index + 1}–{min(start_index + BROWSE_PAGE_SIZE, len(cases))} 条"
                "</div>",
                unsafe_allow_html=True,
            )
            if next_col.button(
                "下一页",
                key="browse_next",
                disabled=current_page >= total_pages,
                width="stretch",
            ):
                st.session_state["browse_page"] = current_page + 1
                st.rerun()
        if not cases:
            st.info("没有符合筛选条件的案例，请调整筛选条件。")
        for case in visible_cases:
            category = kb.category_name(case["category"])
            with st.expander(f"{case['id']}　{case['title']}（{category}）"):
                st.caption(
                    f"严重程度：{case['severity']}　｜　发生频率：{case['frequency']}　｜　"
                    f"标签：{'、'.join(case.get('tags', [])) or '无'}"
                )
                render_case_content(case)
        if len(cases) > BROWSE_PAGE_SIZE:
            st.caption(f"当前显示第 {current_page} / {total_pages} 页。")

    # ---------- 使用说明 ----------
    def render_help_page() -> None:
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
            4. 在“大模型综合研判”中按需生成初步判断、案例证据、待补信息、
               验证顺序和变更风险；正文只保存在当前会话，可下载 Markdown 报告；
            5. 查看按综合相似度排序的案例，展开“查看完整排查与处置建议”；
            6. 在首条结果下方展开“动态排障向导”，根据检查结果进入正常、
               异常处置或补充验证分支；可回退、提前结束并下载决策报告；
            7. 需要系统学习或值班查阅时，使用「知识库浏览」页按分类筛选，
               或下载《企业组网案例故障排除手册》；
            8. 配置模型后，可在「运维控制台」底部继续追问，助手会先检索相关案例再生成回答。
            """
        )

        st.markdown("### 大模型助手配置")
        st.markdown(
            """
            故障综合研判和控制台助手共用兼容 Chat Completions 协议的模型接口。在启动服务的终端设置
            `LLM_API_URL`（完整对话接口地址）、`LLM_MODEL`，按服务要求设置
            `LLM_API_KEY`，然后重启控制台；也可写入本机的 `.streamlit/secrets.toml`。
            密钥提交后只保存在服务端会话且不回显。未配置或模型服务不可用时，
            原有本地诊断与知识库浏览不受影响。也可在侧边栏「模型接口设置」中填写接口、
            模型和密钥并测试连接；该配置只保存在当前服务端会话，提交后密码框立即清空，
            重启控制台即失效。远程模型地址默认要求 HTTPS，单会话每小时默认最多调用
            20 次，测试连接同样计费并限制为每分钟一次；远程监听时，模型设置还需要独立的
            管理员口令。额度与登录锁定由服务端持久化，新开浏览器不会重置；以上额度、总超时、
            输入预算和重试次数都可在启动环境中调整。回答可由用户标记“有帮助”或“未解决”，
            系统只保存评价、引用案例、模型名称和时间，不保存问答正文。

            每次提问发送当前问题、最近 8 条成功对话和最多 3 条相关案例；追问会沿用上一轮
            检索主题，全部输入受总字符预算约束，回复以流式方式显示。更换模型接口或知识库
            会清除旧上下文。请勿输入密码、访问凭据或不便交给外部模型服务的生产信息。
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
            "python scripts/test_knowledge_base.py # 运行知识库边界测试\n"
            "python scripts/test_model_api.py # 运行模型适配层测试\n"
            "python scripts/test_ops_api.py   # 运行独立接口与限流测试\n"
            "python scripts/test_assistant_ui.py # 运行模拟模型对话测试\n"
            "python scripts/test_all.py       # 一次运行全部自动化测试\n"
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
              文件不得超过 2 MB、案例不得超过 1000 条；系统会自动回退到内置知识库。
            """
        )
        render_feedback_dashboard(model_admin_access)
        render_audit_dashboard(model_admin_access)
        render_model_metrics(model_admin_access)
        render_api_client_dashboard(model_admin_access, console_principal)
        render_evaluation_samples(model_admin_access)
        render_case_editor(
            model_admin_access,
            console_principal,
            kb,
            effective_kb_bytes,
        )
        render_state_maintenance(model_admin_access)

    if active_view == "运维控制台":
        render_console_page()
    elif active_view == "故障诊断":
        render_diagnosis_page()
    elif active_view == "知识库浏览":
        render_browse_page()
    else:
        render_help_page()

    st.markdown("---")
    st.caption(
        "网络运维工具手册 · 智能网络故障诊断系统 ｜ 内置知识库与手册由同源脚本生成 ｜ "
        "案例数据仅供排障参考，请结合现网设备与厂商文档验证。"
    )


if __name__ == "__main__":
    main()
