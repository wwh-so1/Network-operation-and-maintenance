# -*- coding: utf-8 -*-
"""Streamlit 界面冒烟测试（基于 AppTest）。

用法：
    python scripts/test_app.py

覆盖内容：
1. 应用首屏渲染：自适应页签、控制台 KPI 卡片与 3 张分布图表；
2. 融合诊断：模型缺失时仍返回前 3 条本地证据、原因和处置；
3. 引导联动：从融合对话进入「故障诊断」页并自动完成诊断；
4. 原有页面回归：故障诊断页仍可正常出结果，知识库浏览筛选控件存在；
5. 未匹配输入的提示行为。
"""

from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
# 把项目根目录加入搜索路径，以便 AppTest 加载 app.py 并导入 knowledge_base
sys.path.insert(0, str(PROJECT_DIR))

# 界面测试绝不读取或写入真实本机会话数据库。
_STATE_DIR = tempfile.mkdtemp(prefix="ops-console-test-")
_PREVIOUS_STATE_DB = os.environ.get("CONSOLE_STATE_DB")
os.environ["CONSOLE_STATE_DB"] = str(Path(_STATE_DIR) / "console.sqlite3")


def _restore_state_environment() -> None:
    if _PREVIOUS_STATE_DB is None:
        os.environ.pop("CONSOLE_STATE_DB", None)
    else:
        os.environ["CONSOLE_STATE_DB"] = _PREVIOUS_STATE_DB
    shutil.rmtree(_STATE_DIR, ignore_errors=True)


atexit.register(_restore_state_environment)

from streamlit.testing.v1 import AppTest  # noqa: E402

from knowledge_base import load_knowledge_base  # noqa: E402
from usage_store import UsageStore  # noqa: E402

# 期望的页签结构与顺序（与 app.py 中 st.tabs 定义一致）
EXPECTED_VIEWS = [
    "运维控制台",
    "故障诊断",
    "知识库浏览",
    "管理",
    "使用说明",
]
# 融合诊断测试查询：刻意不加空格，模拟真实口语输入，应命中 INET-01
CONSOLE_QUERY = "能上内网不能上网，NAT可能有问题"

# 收集所有失败项，跑完统一汇总（而非首个失败即中止）
failures: list[str] = []


def check(condition: bool, description: str) -> None:
    """断言包装：打印单项结果，失败时记入 failures。"""
    print(f"[{'通过' if condition else '失败'}] {description}")
    if not condition:
        failures.append(description)


def markdown_text(at: AppTest) -> str:
    """把页面上全部 st.markdown 元素拼成一段文本，便于做包含性断言。"""
    return "\n".join(element.value for element in at.markdown)


def find_button(at: AppTest, label: str):
    """按可见文字查找按钮（同一页面可能存在多个按钮），找不到返回 None。"""
    matches = [button for button in at.button if button.label == label]
    return matches[0] if matches else None


def main() -> int:
    # 先加载知识库拿到预期案例内容，供后文断言摘要文本使用
    kb = load_knowledge_base()
    expected_case = kb.get_case("INET-01")
    assert expected_case is not None

    # 以无浏览器方式加载并运行整个 app.py（default_timeout 覆盖首次 TF-IDF 构建耗时）
    at = AppTest.from_file(str(PROJECT_DIR / "app.py"), default_timeout=120)
    at.run()

    # ---------- 1. 首屏渲染 ----------
    check(not at.exception, "应用首屏渲染无异常")
    view_picker = at.radio(key="active_view")
    check(view_picker.options == EXPECTED_VIEWS, "页面入口结构与顺序正确（含运维控制台）")

    chart_count = len(at.get("vega_lite_chart"))
    check(chart_count >= 3, f"仅控制台图表按需渲染：{chart_count}（至少 3）")

    metric_pairs = {(metric.label, metric.value) for metric in at.metric}
    for label, value in [
        ("案例总数", str(kb.case_count)),
        ("故障分类", str(kb.category_count)),
    ]:
        check((label, value) in metric_pairs, f"控制台 KPI 卡片：{label} = {value}")

    header_text = markdown_text(at)
    for header in ["知识库态势", "分类分布", "严重程度分布", "发生频率分布", "智能故障诊断"]:
        check(header in header_text, f"控制台区块渲染：{header}")
    theme_markup = next(
        value
        for value in (element.value for element in at.markdown)
        if 'class="back-to-top"' in value
    )
    check(
        theme_markup.startswith("<style>"),
        "主题与回到顶部 HTML 从行首注入，不会被识别成代码块",
    )
    check('class="back-to-top"' in theme_markup, "控制台提供固定定位的回到顶部入口")
    check('href="#page-top"' in theme_markup, "回到顶部入口指向页面顶端锚点")
    check("智能故障诊断" in header_text, "控制台渲染融合诊断与对话工作区")

    # ---------- 2. 融合诊断：模型不可用时仍返回本地结果 ----------
    at.text_area(key="assistant_question").set_value(CONSOLE_QUERY)
    diagnose_button = at.button(key="assistant_submit")
    check(not diagnose_button.disabled, "未配置模型时仍可开始本地诊断")
    diagnose_button.click()
    at.run()

    check(not at.exception, "融合诊断本地降级执行无异常")
    result_text = markdown_text(at)
    assistant_messages = at.session_state["assistant_messages"]
    check(assistant_messages[-1]["local_only"], "模型不可用时自动降级为本地诊断")
    check("INET-01" in result_text, "融合诊断 Top 结果命中 INET-01")
    check(
        "判断结果" in result_text and "结果来源" in result_text,
        "本地结果明确给出判断结果与来源",
    )
    check(
        "具体可能原因" in result_text and "建议先做" in result_text,
        "本地结果包含多条具体原因与处置",
    )
    check(expected_case["causes"][0] in result_text, "本地结果展示 INET-01 具体原因")
    check(expected_case["troubleshooting"][0] in result_text, "本地结果展示 INET-01 建议动作")
    check(expected_case["solutions"][0] in result_text, "本地结果展示 INET-01 处置方向")
    check("综合相似度" in result_text, "本地结果展示相似度")
    check(
        "查看完整诊断与执行参数" in "\n".join(e.label for e in at.expander),
        "本地结果提供完整诊断与执行参数入口",
    )
    check(
        len(assistant_messages[-1].get("matches", [])) == 3,
        "融合诊断保存前三名本地证据",
    )

    # ---------- 3. 引导到完整诊断页 ----------
    message_id = assistant_messages[-1]["message_id"]
    at.button(key=f"assistant_open_full_{message_id}").click()
    at.run()

    check(not at.exception, "从融合对话进入完整诊断页执行无异常")
    success_text = "\n".join(element.value for element in at.success)
    check("已同步本次查询" in success_text, "融合对话显示同步成功提示")
    check(
        f"针对“{CONSOLE_QUERY}”匹配到" in success_text,
        "故障诊断页已自动执行同一查询",
    )
    check("第 1 名" in markdown_text(at), "故障诊断页展示完整排序结果")

    # ---------- 4. 未匹配输入仍保留融合对话 ----------
    at.radio(key="active_view").set_value("运维控制台")
    at.run()
    at.text_area(key="assistant_question").set_value("今天午饭吃什么")
    at.button(key="assistant_submit").click()
    at.run()

    check(not at.exception, "未匹配输入执行无异常")
    check(
        "本地知识库暂未匹配到足够相似的案例"
        in at.session_state["assistant_messages"][-1]["content"],
        "未匹配输入给出明确本地诊断提示",
    )

    # ---------- 6. 原有页面回归 ----------
    # 故障诊断页：text_area 输入 + “开始诊断”按钮仍按原逻辑工作
    at.radio(key="active_view").set_value("故障诊断")
    at.run()
    at.text_area(key="query_input").set_value("打印机显示脱机，打印不了")
    start_button = find_button(at, "开始诊断")
    check(start_button is not None, "故障诊断页保留“开始诊断”按钮")
    start_button.click()
    at.run()

    check(not at.exception, "故障诊断页执行无异常")
    check("OFFICE-03" in markdown_text(at), "故障诊断页回归用例命中 OFFICE-03")
    check(
        "只读现场证据（可选）" in "\n".join(item.label for item in at.expander),
        "故障诊断页提供只读现场证据入口",
    )
    check(
        "记录现场验证结果" in "\n".join(item.label for item in at.expander),
        "故障诊断页提供现场验证回流入口",
    )
    check(
        "动态排障向导" in "\n".join(item.label for item in at.expander),
        "故障诊断展示动态排障向导",
    )
    at.button(key="wizard_abnormal").click()
    at.run()
    check(not at.exception, "向导异常分支切换无异常")
    wizard_path = list(at.session_state["wizard_path"])
    check(
        wizard_path[-1].endswith("::finding"),
        "检查结果异常时进入聚焦处置分支",
    )
    check(
        at.session_state["wizard_log"][-1]["result_label"] == "发现异常",
        "向导记录异常分支结果",
    )
    at.button(key="wizard_back").click()
    at.run()
    check(
        len(at.session_state["wizard_path"]) == 1,
        "向导可以回退到上一检查节点",
    )
    at.button(key="wizard_unknown").click()
    at.run()
    check(
        at.session_state["wizard_path"][-1].endswith("::verify"),
        "无法验证时进入补充验证分支",
    )
    at.button(key="wizard_skip").click()
    at.run()
    check(not at.exception, "补充验证跳过路径执行无异常")
    check(
        at.session_state["wizard_log"][-1]["action"] == "skip",
        "补充验证可保留疑点并继续后续检查",
    )

    at.radio(key="active_view").set_value("知识库浏览")
    at.run()
    select_labels = [select.label for select in at.selectbox]
    check("按分类筛选" in select_labels, "知识库浏览页保留分类筛选控件")
    text_input_labels = [item.label for item in at.text_input]
    check("关键词检索" in text_input_labels, "知识库浏览页保留关键词检索控件")
    case_expanders = [
        item
        for item in at.expander
        if "　" in item.label and item.label.endswith("）")
    ]
    check(len(case_expanders) == 20, "知识库浏览页首屏仅渲染一页 20 条案例")
    page_captions = "\n".join(item.value for item in at.caption)
    check("第 1 / 4 页" in page_captions, "知识库浏览页显示分页位置")
    at.button(key="browse_next").click()
    at.run()
    page_captions = "\n".join(item.value for item in at.caption)
    check(not at.exception, "知识库浏览页翻页执行无异常")
    check("第 2 / 4 页" in page_captions, "知识库浏览页可切换到第二页")
    at.radio(key="active_view").set_value("使用说明")
    at.run()
    check(not at.exception, "使用说明页渲染无异常")
    at.radio(key="active_view").set_value("管理")
    at.run()
    check(not at.exception, "管理中心渲染无异常")
    check(
        any("管理中心" in item.value for item in at.markdown),
        "管理员拥有独立管理中心入口",
    )
    check(
        "案例编辑与停用" in "\n".join(item.label for item in at.expander),
        "管理员案例编辑入口存在且按需渲染",
    )
    check(
        "创建新的 API 调用方" in "\n".join(item.label for item in at.expander),
        "管理员 API 调用方与限流入口存在",
    )
    at.text_input(key="api_client_create_name").set_value("界面测试调用方")
    create_client_button = find_button(at, "生成调用方和一次性密钥")
    check(create_client_button is not None, "管理员可提交新 API 调用方")
    if create_client_button is not None:
        create_client_button.click()
        at.run()
        check(not at.exception, "创建 API 调用方后页面渲染无异常")
        one_time = at.session_state["new_api_client_secret"]
        secret = one_time["secret"]
        check(len(secret) >= 40, "界面创建一次性高熵 API 密钥")
        authenticated = UsageStore().authenticate_api_client(secret)
        check(
            authenticated is not None
            and authenticated["display_name"] == "界面测试调用方",
            "界面创建的密钥可立即用于独立 API",
        )
        close_secret_button = find_button(at, "我已保存，关闭密钥显示")
        check(close_secret_button is not None, "创建后显示一次性密钥确认入口")
        if close_secret_button is not None:
            close_secret_button.click()
            at.run()
            check(
                "new_api_client_secret" not in at.session_state,
                "确认保存后可关闭并清除会话内一次性密钥",
            )
        revoke_buttons = [
            button
            for button in at.button
            if button.label.startswith("立即吊销")
        ]
        check(bool(revoke_buttons), "启用的 API 调用方提供吊销入口")
        if revoke_buttons:
            check(
                revoke_buttons[0].disabled,
                "API 调用方吊销按钮默认保持禁用",
            )
            revoke_confirmation = next(
                (
                    item
                    for item in at.checkbox
                    if str(item.key).startswith(
                        "api_client_revoke_confirm_"
                    )
                ),
                None,
            )
            check(
                revoke_confirmation is not None,
                "吊销 API 调用方前要求显式确认",
            )
            if revoke_confirmation is not None:
                revoke_confirmation.set_value(True)
                at.run()
                revoke_buttons = [
                    button
                    for button in at.button
                    if button.label.startswith("立即吊销")
                ]
                check(
                    bool(revoke_buttons) and not revoke_buttons[0].disabled,
                    "确认后吊销按钮才可执行",
                )

    store = UsageStore()
    version = store.save_knowledge_version(
        (PROJECT_DIR / "data" / "fault_knowledge_base.json").read_bytes(),
        "review-confirmation-test.json",
        "界面测试编辑",
        68,
        15,
        "发布确认测试版本",
    )
    store.submit_knowledge_version(
        str(version["digest"]),
        "界面测试编辑",
        "申请发布",
    )
    at.run()
    approve_button = find_button(at, "审核通过并发布")
    check(approve_button is not None, "待审核版本提供发布入口")
    if approve_button is not None:
        check(
            approve_button.disabled,
            "知识版本发布按钮默认保持禁用",
        )
        publish_confirmation = next(
            (
                item
                for item in at.checkbox
                if str(item.key).startswith(
                    "kb_version_publish_confirm_"
                )
            ),
            None,
        )
        check(
            publish_confirmation is not None,
            "发布知识版本前要求显式确认",
        )
        if publish_confirmation is not None:
            publish_confirmation.set_value(True)
            at.run()
            approve_button = find_button(at, "审核通过并发布")
            check(
                approve_button is not None and not approve_button.disabled,
                "确认后知识版本发布按钮才可执行",
            )

    backup_button = find_button(at, "生成状态数据库备份")
    check(backup_button is not None, "管理员可生成状态数据库备份")
    if backup_button is not None:
        backup_button.click()
        at.run()
        backup = at.session_state["state_backup_bytes"]
        check(not at.exception, "点击状态数据库备份按钮无异常")
        check(
            isinstance(backup, bytes)
            and backup.startswith(b"SQLite format 3"),
            "状态数据库备份内容有效",
        )
        check(
            str(at.session_state["state_backup_name"]).endswith(".sqlite3"),
            "状态数据库备份文件名有效",
        )

    print()
    if failures:
        print(f"结果：{len(failures)} 项失败")
        for item in failures:
            print(f"  - {item}")
        return 1
    print("结果：界面冒烟测试全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
