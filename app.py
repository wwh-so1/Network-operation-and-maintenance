# -*- coding: utf-8 -*-
"""网络运维工具手册——智能网络故障诊断系统（Streamlit 界面）。

运行方式：
    streamlit run app.py

界面结构：
- 运维控制台：本地故障检索与大模型对话融合的智能诊断工作区；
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

from access_control import (
    permission_granted,
    render_model_admin_access,
    require_console_access,
)
from assistant_ui import (
    load_model_settings,
    render_assistant,
    render_model_settings,
    render_model_status,
)
from diagnosis import DEFAULT_MIN_SCORE, DiagnosisEngine, DiagnosisHit
from diagnosis_ai_ui import render_diagnosis_ai
from device_evidence import (
    MAX_EVIDENCE_FILES,
    DeviceEvidenceError,
    build_device_evidence_context,
    prepare_device_evidence_files,
)
from embedding_api import load_embedding_config
from hybrid_retrieval import EmbeddingVectorCache, HybridRetriever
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
from ui_theme import (
    apply_console_theme,
    apply_pending_scroll,
    queue_scroll_to_anchor,
    render_scroll_anchor,
)
from usage_store import UsageStore, UsageStoreError
from vendor_knowledge import catalog_summary
from vendor_ui import render_vendor_guidance
from verification_ui import (
    render_case_verification,
    render_verification_dashboard,
)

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
    "华为交换机跨 VLAN 不通，Trunk 可能有问题",
]

BROWSE_PAGE_SIZE = 20

SEVERITY_ORDER = ("高", "中", "低")
SEVERITY_COLORS = {"高": "#dc2626", "中": "#d97706", "低": "#16a34a"}
FREQUENCY_COLORS = {"高": "#18181b", "中": "#8b5cf6", "低": "#a1a1aa"}

st.set_page_config(
    page_title="智能网络故障诊断系统",
    layout="wide",
    initial_sidebar_state="collapsed",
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


@st.cache_resource(max_entries=8, show_spinner=False)
def load_embedding_vector_cache(
    kb_digest: str,
    api_url: str,
    model: str,
) -> EmbeddingVectorCache:
    """按知识库内容与向量模型复用案例向量，避免页面重跑重复调用。"""
    return EmbeddingVectorCache()


def init_state() -> None:
    defaults = {
        "active_view": "运维控制台",
        "browse_page": 1,
        "browse_filter_signature": None,
        "browse_category_filter": "全部分类",
        "browse_severity_filter": ["高", "中", "低"],
        "browse_keyword_filter": "",
        "query_input": "",
        "diagnosis_results": None,
        "diagnosis_query": "",
        "diagnosis_ai_signature": "",
        "diagnosis_ai_result": None,
        "diagnosis_ai_error": "",
        "run_requested": False,
        "console_sync_done": False,
        "assistant_messages": [],
        "assistant_history": [],
        "assistant_pending": "",
        "assistant_pending_images": [],
        "assistant_pending_mode": "standard",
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


def reset_browse_filters() -> None:
    """在下一次页面重绘前恢复知识库浏览的默认筛选。"""
    st.session_state["browse_category_filter"] = "全部分类"
    st.session_state["browse_severity_filter"] = ["高", "中", "低"]
    st.session_state["browse_keyword_filter"] = ""
    st.session_state["browse_page"] = 1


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
    bars = base.mark_bar(cornerRadius=4, color="#18181b").encode(
        tooltip=[
            alt.Tooltip("分类:N", title="分类"),
            alt.Tooltip("案例数:Q", title="案例数"),
        ]
    )
    labels = base.mark_text(align="left", dx=4, color="#71717a", fontSize=11).encode(
        text=alt.Text("案例数:Q")
    )
    return (bars + labels).properties(height=340)


def render_console(
    kb: KnowledgeBase,
    engine: DiagnosisEngine,
    model_config: ModelConfig,
    model_config_error: str = "",
    principal: str = "local",
    retriever: HybridRetriever | None = None,
    model_editable: bool = False,
) -> None:
    """运维控制台：融合诊断对话与知识库概览。"""
    total = kb.case_count
    severity_df = distribution_frame(kb, "severity")
    frequency_df = distribution_frame(kb, "frequency")
    high_severity = int(severity_df.loc[severity_df["等级"] == "高", "案例数"].iloc[0])
    high_frequency = int(frequency_df.loc[frequency_df["等级"] == "高", "案例数"].iloc[0])

    with st.container(border=False, key="unified_diagnosis_panel"):
        render_assistant(
            kb,
            engine,
            model_config,
            model_config_error,
            principal,
            retriever,
            model_editable=model_editable,
        )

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
    effective_kb_digest = hashlib.sha256(effective_kb_bytes).hexdigest()
    retriever = None
    try:
        embedding_config = load_embedding_config()
    except ValueError as exc:
        embedding_config = None
        st.sidebar.error(f"语义检索配置无效，已使用本地检索：{exc}")
    if embedding_config is not None and embedding_config.is_ready:
        vector_cache = load_embedding_vector_cache(
            effective_kb_digest,
            embedding_config.api_url,
            embedding_config.model,
        )
        retriever = HybridRetriever(
            engine,
            kb,
            embedding_config,
            vector_cache=vector_cache,
        )

    with st.sidebar:
        st.markdown("---")
        render_model_status(model_config, model_config_error)
        model_admin_access = render_model_admin_access(SECRETS_PATH)
        console_roles = set(
            st.session_state.get("console_roles", set())
        )
        knowledge_editor_access = permission_granted(
            "knowledge_editor",
            model_admin_access,
            groups=console_roles,
        )
        knowledge_review_access = permission_granted(
            "knowledge_reviewer",
            model_admin_access,
            groups=console_roles,
        )
        api_admin_access = permission_granted(
            "api_admin",
            model_admin_access,
            groups=console_roles,
        )
        audit_viewer_access = permission_granted(
            "audit_viewer",
            model_admin_access,
            groups=console_roles,
        )
        state_admin_access = permission_granted(
            "state_admin",
            model_admin_access,
            groups=console_roles,
        )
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
        vendor_summary = catalog_summary()
        st.caption(
            f"词表规模 {info['vocab_size']:,} ｜ 同义词组 {info['synonym_groups']} ｜ "
            f"领域术语 {info['domain_terms']}"
        )
        st.caption(
            f"厂商配置知识：{vendor_summary['vendor_count']} 家主流厂商 ｜ "
            f"{vendor_summary['scenario_count']} 组分类场景"
        )
        st.caption(
            f"混合检索：已启用（{embedding_config.model}，权重 {embedding_config.weight:.0%}），Embeddings 失败时自动回退本地算法。"
            if retriever else "混合检索：未配置，当前使用本地综合相似度算法。"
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

    navigation_pages = ["运维控制台", "故障诊断", "知识库浏览"]
    if any(
        (
            knowledge_editor_access,
            knowledge_review_access,
            api_admin_access,
            audit_viewer_access,
            state_admin_access,
        )
    ):
        navigation_pages.append("管理")
    navigation_pages.append("使用说明")
    if st.session_state.get("active_view") not in navigation_pages:
        st.session_state["active_view"] = "运维控制台"
    active_view = st.radio(
        "功能页面",
        navigation_pages,
        key="active_view",
        horizontal=True,
        label_visibility="collapsed",
        width="stretch",
    )
    # 控制台以居中诊断入口为主；任务页直接展示操作区，避免重复宣传头图。

    # ---------- 运维控制台 ----------
    def render_console_page() -> None:
        render_console(
            kb,
            engine,
            model_config,
            model_config_error,
            console_principal,
            retriever,
            model_editable=model_admin_access,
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
        with st.expander("只读现场证据（可选）", expanded=False):
            evidence_files = st.file_uploader(
                "上传配置片段、接口状态或日志",
                type=["txt", "log", "cfg", "conf", "json"],
                accept_multiple_files=True,
                key="diagnosis_evidence_files",
                help=(
                    f"最多 {MAX_EVIDENCE_FILES} 份、单份 500 KB。"
                    "内容只在当前服务端进程内读取，发送模型前会脱敏口令、密钥和团体字。"
                ),
            )
            st.caption(
                "现场证据仅用于研判，不会连接设备，也不会执行文件中的任何命令。"
                "JSON 可使用 device.vendor、device.model、device.version 和 content 字段。"
            )
        evidence_context = ""
        if evidence_files:
            try:
                prepared_evidence = prepare_device_evidence_files(
                    [
                        (
                            str(getattr(item, "name", "evidence.txt")),
                            item.getvalue(),
                        )
                        for item in evidence_files
                    ]
                )
                evidence_context = build_device_evidence_context(
                    prepared_evidence,
                    str(st.session_state.get("query_input", "")),
                )
                redacted = sum(item.redacted_count for item in prepared_evidence)
                mutating = sum(
                    item.mutating_line_count for item in prepared_evidence
                )
                st.caption(
                    f"已加载 {len(prepared_evidence)} 份只读证据，"
                    f"脱敏 {redacted} 处；检测到 {mutating} 行变更类命令，"
                    "仅作为证据保留，不会自动执行。"
                )
            except DeviceEvidenceError as exc:
                st.error(f"现场证据无法使用：{exc}")

        with st.expander("不确定怎么描述？查看示例问题", expanded=False):
            example_cols = st.columns(3)
            for index, example in enumerate(QUICK_EXAMPLES):
                example_cols[index % 3].button(
                    example,
                    key=f"example_{index}",
                    on_click=use_example,
                    args=(example,),
                    width="stretch",
                )

        with st.expander("检索设置（可选）", expanded=False):
            col_a, col_b, col_c = st.columns([1.2, 1, 1])
            top_k = col_a.slider(
                "返回案例数量",
                min_value=1,
                max_value=10,
                value=5,
            )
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
                if hits:
                    queue_scroll_to_anchor("diagnosis-results")
                else:
                    st.session_state.pop("pending_scroll_anchor", None)

        results = st.session_state.get("diagnosis_results")
        if results is None:
            st.info(
                "输入故障现象并点击“开始诊断”，系统将从知识库中按综合相似度推荐案例。"
                "初次使用可点击上方示例快速体验。"
            )
        elif not results:
            st.session_state.pop("pending_scroll_anchor", None)
            st.warning(
                "未匹配到相似案例。可尝试补充设备类型、报错信息或影响范围，"
                "或适当降低综合相似度阈值。"
            )
        else:
            render_scroll_anchor("diagnosis-results")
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
                # 最佳匹配后的下一步是现场验证或排障，避免用户穿过全部候选和厂商长文后再寻找。
                if rank == 1:
                    render_wizard(
                        kb,
                        results[0],
                        str(st.session_state["diagnosis_query"]),
                    )
            render_diagnosis_ai(
                model_config,
                model_config_error,
                console_principal,
                str(st.session_state["diagnosis_query"]),
                results,
                evidence_context,
            )
            render_case_verification(
                str(results[0].case["id"]),
                console_principal,
                key_prefix="full_diagnosis",
            )
            render_vendor_guidance(
                str(st.session_state["diagnosis_query"]),
                results[0].case["category"],
                key_prefix="full_diagnosis",
            )
            apply_pending_scroll("diagnosis-results")

    # ---------- 知识库浏览 ----------
    def render_browse_page() -> None:
        st.markdown("### 知识库浏览与筛选")

        with st.container(border=True, key="browse_filters"):
            with st.form("browse_filter_form", border=False):
                filter_col1, filter_col2, filter_col3, filter_col4 = st.columns(
                    [1.4, 1.25, 1.5, 0.8],
                    vertical_alignment="bottom",
                )
                category_options = ["全部分类"] + [
                    category["name"] for category in kb.categories
                ]
                category_choice = filter_col1.selectbox(
                    "按分类筛选",
                    category_options,
                    key="browse_category_filter",
                )
                severity_choice = filter_col2.multiselect(
                    "按严重程度筛选",
                    ["高", "中", "低"],
                    key="browse_severity_filter",
                )
                keyword = filter_col3.text_input(
                    "关键词检索",
                    placeholder="标题、现象、标签…",
                    key="browse_keyword_filter",
                )
                filter_col4.form_submit_button(
                    "应用筛选",
                    type="primary",
                    width="stretch",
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

        summary_col, reset_col = st.columns(
            [5, 1],
            vertical_alignment="center",
        )
        summary_col.caption(
            f"共筛选出 {len(cases)} 个案例　｜　第 {current_page} / {total_pages} 页　｜　"
            f"每页最多 {BROWSE_PAGE_SIZE} 条"
        )
        filters_active = bool(
            category_choice != "全部分类"
            or severity_choice != ["高", "中", "低"]
            or keyword.strip()
        )
        if filters_active:
            reset_col.button(
                "重置筛选",
                key="browse_reset_filters",
                on_click=reset_browse_filters,
                width="stretch",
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

        with st.expander("知识库分布概览（可选）", expanded=False):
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

    # ---------- 管理中心 ----------
    def render_management_page() -> None:
        st.markdown("### 管理中心")
        st.caption(
            "这里只显示当前账号有权限使用的管理工具。"
            "发布、停用和吊销操作应结合变更记录与影响范围审慎处理。"
        )
        tab_specs: list[tuple[str, object]] = []
        if api_admin_access:
            tab_specs.append(
                (
                    "API 调用方",
                    lambda: render_api_client_dashboard(
                        api_admin_access,
                        console_principal,
                    ),
                )
            )
        if audit_viewer_access:
            tab_specs.extend(
                [
                    (
                        "反馈与审计",
                        lambda: (
                            render_feedback_dashboard(
                                audit_viewer_access
                            ),
                            render_audit_dashboard(
                                audit_viewer_access
                            ),
                            render_verification_dashboard(
                                audit_viewer_access
                            ),
                        ),
                    ),
                    (
                        "模型与评测",
                        lambda: (
                            render_model_metrics(
                                audit_viewer_access,
                                config=model_config,
                            ),
                            render_evaluation_samples(
                                audit_viewer_access
                            ),
                        ),
                    ),
                ]
            )
        if (
            knowledge_editor_access
            or knowledge_review_access
            or state_admin_access
        ):
            tab_specs.append(
                (
                    "知识运营与状态",
                    lambda: (
                        render_knowledge_versions(
                            knowledge_editor_access,
                            console_principal,
                            active_kb_bytes,
                            active_kb_filename,
                            kb.case_count,
                            kb.category_count,
                            uploaded is not None,
                            effective_kb_bytes,
                            reviewer=knowledge_review_access,
                        ),
                        render_case_editor(
                            knowledge_editor_access,
                            console_principal,
                            kb,
                            effective_kb_bytes,
                        ),
                        render_state_maintenance(
                            state_admin_access
                        ),
                    ),
                )
            )
        if not tab_specs:
            st.info("当前账号没有可用的管理工具。")
            return
        tabs = st.tabs([label for label, _ in tab_specs])
        for tab, (_, render) in zip(tabs, tab_specs):
            with tab:
                render()

    # ---------- 使用说明 ----------
    def render_help_page() -> None:
        st.markdown("### 系统说明")
        st.markdown(
            """
            本系统面向企业组网与网络运维场景，内置 15 个故障分类、68 个结构化案例，
            覆盖终端接入、VLAN、STP、ARP、DHCP、DNS、路由、无线、防火墙与 VPN、
            链路质量、互联网出口、网络设备、服务器、办公终端、安全与运维管理等常见故障。

            **使用步骤**

            1. 在「运维控制台」输入故障现象或上传截图，开始融合本地检索与大模型研判的智能诊断；
            2. 需要完整参数与更多结果时，切换到「故障诊断」页输入故障现象；
            3. 按需调整返回数量、综合相似度阈值与模糊匹配开关；
            4. 在“大模型综合研判”中按需生成初步判断、案例证据、待补信息、
               验证顺序和变更风险；正文只保存在当前会话，可下载 Markdown 报告；
            5. 查看按综合相似度排序的案例，展开“查看完整排查与处置建议”；
            6. 在首条结果下方展开“动态排障向导”，根据检查结果进入正常、
               异常处置或补充验证分支；可回退、提前结束并下载决策报告；
            7. 需要系统学习或值班查阅时，使用「知识库浏览」页按分类筛选，
               或下载《企业组网案例故障排除手册》；
            8. 配置模型后，可在「运维控制台」底部继续追问，助手会先检索相关案例再生成回答；
               输入后按 `Enter` 发送，按 `Shift+Enter` 换行。
            """
        )

        st.markdown("### 大模型助手配置")
        st.markdown(
            """
            融合诊断、故障综合研判和控制台对话共用模型接口，内置 OpenAI、DeepSeek、
            通义千问、智谱、Kimi、硅基流动、Anthropic Claude、Google Gemini、
            Ollama 和自定义兼容网关。在启动服务的终端设置 `LLM_PROVIDER`、`LLM_MODEL`，
            按服务要求设置 `LLM_API_KEY`，然后重启控制台；也可写入本机的
            `.streamlit/secrets.toml`。选择已知服务商后可省略 `LLM_API_URL` 并自动使用
            默认地址；OpenAI 兼容地址可只填以版本号结尾的基地址。
            如文本和视觉模型名称不同，可另外设置 `LLM_VISION_MODEL`；图片问题优先使用
            视觉模型，文字问题使用对话区当前选择的模型。`LLM_AUTH_MODE` 留空时采用服务商
            预设，也可显式设为 `bearer` 或 `api-key`。Anthropic 与 Gemini 使用原生协议，
            其余预设使用 OpenAI 兼容协议。
            密钥提交后只保存在服务端会话且不回显。未配置或模型服务不可用时，
            原有本地诊断与知识库浏览不受影响。也可在侧边栏「模型接口设置」中填写接口、
            模型和密钥并测试连接。输入卡右下角的「配置模型／模型接口」入口可以快速选择
            服务商和常用模型、填写密钥并保存或测试连接，地址留空时自动采用推荐默认值。
            连接测试同样计入调用额度并遵守 60 秒冷却和令牌预算。已配置后可
            通过“对话模型”切换当前供应商的常用模型或使用自定义模型名；切换对话模型会
            清空旧对话。该配置只保存在当前服务端会话，
            提交后密码框立即清空，
            重启控制台即失效。远程模型地址默认要求 HTTPS，单会话每小时默认最多调用
            20 次，测试连接同样计费并限制为每分钟一次；远程监听时，模型设置还需要独立的
            管理员口令。额度与登录锁定由服务端持久化，新开浏览器不会重置；以上额度、总超时、
            输入预算和重试次数都可在启动环境中调整。最近 24 小时输入与输出令牌可设置总预算，
            并可按输入、输出每百万令牌单价估算费用；预算耗尽后只保留本地诊断。回答可由用户
            标记“有帮助”或“未解决”，
            系统只保存评价、引用案例、模型名称和时间，不保存问答正文。

            每次提问发送当前问题、最近 8 条成功对话和最多 3 条相关案例；追问会沿用上一轮
            检索主题，全部输入受总字符预算约束，回复以流式方式显示。更换模型接口或知识库
            会清除旧上下文。也可上传最多 3 张 PNG、JPEG 或 WebP 故障截图，图片会先移除
            EXIF、GPS 等元数据并压缩后发送，完整图片只随当前问题发送；所选模型需要支持
            图片理解。请勿输入密码、访问凭据或不便交给外部模型服务的生产信息。
            """
        )

        st.markdown("### 厂商设备配置建议")
        st.markdown(
            """
            系统内置华为、H3C、锐捷、思科和深信服的结构化配置排障知识。诊断结果会根据
            问题中的厂商名称、可区分设备型号和命中的故障分类，展示只读检查、配置核对点、正常判定证据、
            配置备份方式与变更边界。未说明厂商时可查看五家厂商页签，系统不会自行猜测
            设备厂商；服务器和办公终端问题不会附加无关的网络设备命令。

            厂商资料会按配置档去重后与前三条本地候选共同进入大模型上下文，并要求模型只引用已匹配厂商
            资料中的专用命令。重复资料不会重复计入上下文。资料仅用于辅助诊断和变更前核验，不会自动登录设备或下发
            配置；不同型号与软件版本的命令和界面路径应以厂商正式文档为准。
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
    if active_view == "运维控制台":
        render_console_page()
    elif active_view == "故障诊断":
        render_diagnosis_page()
    elif active_view == "知识库浏览":
        render_browse_page()
    elif active_view == "管理":
        render_management_page()
    else:
        render_help_page()

    st.markdown("---")
    st.caption(
        "网络运维工具手册 · 智能网络故障诊断系统 ｜ 内置知识库与手册由同源脚本生成 ｜ "
        "案例数据仅供排障参考，请结合现网设备与厂商文档验证。"
    )


if __name__ == "__main__":
    main()
