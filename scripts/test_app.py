# -*- coding: utf-8 -*-
"""Streamlit 界面冒烟测试（基于 AppTest）。

用法：
    python scripts/test_app.py

覆盖内容：
1. 应用首屏渲染：4 个页签、控制台 KPI 卡片与 3 张分布图表；
2. 控制台快速诊断：输入故障现象、示例按钮触发、前 3 条匹配摘要展示；
3. 引导联动：同步查询到「故障诊断」页并自动完成诊断；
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
EXPECTED_VIEWS = ["运维控制台", "故障诊断", "知识库浏览", "使用说明"]
# 控制台快速诊断的测试查询：刻意不加空格，模拟真实口语输入，应命中 INET-01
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
    for header in ["知识库态势", "分类分布", "严重程度分布", "发生频率分布", "快速诊断"]:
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
    check("大模型运维助手" in header_text, "控制台渲染大模型对话区")

    # ---------- 2. 控制台快速诊断（手动输入） ----------
    # 模拟用户在控制台输入框填入查询并点击“快速诊断”按钮
    at.text_input(key="console_query").set_value(CONSOLE_QUERY)
    diagnose_button = find_button(at, "快速诊断")
    check(diagnose_button is not None, "控制台存在“快速诊断”按钮")
    diagnose_button.click()
    at.run()

    check(not at.exception, "控制台快速诊断执行无异常")
    result_text = markdown_text(at)
    check("INET-01" in result_text, "快速诊断 Top 结果命中 INET-01")
    check("首要原因" in result_text and "首要解决方案" in result_text, "摘要包含首要原因与解决方案")
    check(expected_case["causes"][0] in result_text, "摘要展示 INET-01 的首要原因内容")
    check(expected_case["solutions"][0] in result_text, "摘要展示 INET-01 的首要解决方案内容")
    check("相似度" in result_text, "摘要展示相似度")
    check("查看完整排查与处置建议" in "\n".join(e.label for e in at.expander), "结果卡片提供完整案例展开入口")

    # ---------- 3. 引导到完整诊断页 ----------
    # 点击“转到「故障诊断」页查看更多结果”：查询应带入诊断页并自动执行
    sync_button = at.button(key="console_sync")
    sync_button.click()
    at.run()

    check(not at.exception, "同步到故障诊断页执行无异常")
    success_text = "\n".join(element.value for element in at.success)
    check("已同步本次查询" in success_text, "控制台显示同步成功提示")
    check(
        f"针对“{CONSOLE_QUERY}”匹配到" in success_text,
        "故障诊断页已自动执行同一查询",
    )
    check("第 1 名" in markdown_text(at), "故障诊断页展示完整排序结果")

    # ---------- 4. 控制台示例按钮 ----------
    # 示例按钮应把预置查询填入输入框并自动触发诊断
    at.radio(key="active_view").set_value("运维控制台")
    at.run()
    at.button(key="console_example_0").click()
    at.run()

    check(not at.exception, "控制台示例按钮执行无异常")
    check(
        "DHCP-01" in markdown_text(at),
        "示例“电脑获取不到 IP”触发诊断并命中 DHCP-01",
    )

    # ---------- 5. 未匹配输入提示 ----------
    # 与网络运维无关的输入应显示 warning 提示而非报错或空结果
    at.text_input(key="console_query").set_value("今天午饭吃什么")
    find_button(at, "快速诊断").click()
    at.run()

    check(not at.exception, "未匹配输入执行无异常")
    warning_text = "\n".join(element.value for element in at.warning)
    check("未匹配到相似案例" in warning_text, "未匹配输入给出明确提示")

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
    check(not at.exception, "使用说明页包含管理面板时渲染无异常")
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
