# -*- coding: utf-8 -*-
"""真实 Chromium 关键流程与响应式冒烟测试。"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

PROJECT_DIR = Path(__file__).resolve().parent.parent
URL = os.environ.get("CONSOLE_TEST_URL", "http://127.0.0.1:8765")
OUTPUT = PROJECT_DIR / "artifacts"


def _visible_box(page, selector: str, timeout_ms: int = 30_000):
    """等待并返回连续稳定后的首个可见元素边界框。"""
    deadline = time.monotonic() + timeout_ms / 1000
    previous = None
    while time.monotonic() < deadline:
        for locator in page.locator(selector).all():
            if locator.is_visible():
                box = locator.bounding_box()
                if box is not None:
                    if (
                        previous is not None
                        and all(
                            abs(float(box[key]) - float(previous[key])) <= 0.1
                            for key in ("x", "y", "width", "height")
                        )
                    ):
                        return box
                    previous = box
                    break
        else:
            previous = None
        page.wait_for_timeout(100)
    raise AssertionError(f"在 {timeout_ms} 毫秒内未找到可见元素：{selector}")


def _assert_tool_row_alignment(page, *, compact: bool = False) -> None:
    """验证加号、回答方式、模型入口和发送按钮处于同一水平中线。"""
    deadline = time.monotonic() + 30
    last_error = "底部工具行尚未完成渲染"
    while time.monotonic() < deadline:
        try:
            plus = _visible_box(
                page,
                ".st-key-assistant_image_upload_action button",
                timeout_ms=5_000,
            )
            mode = _visible_box(
                page,
                '.st-key-assistant_mode_selector .react-aria-ComboBox > [role="group"]',
                timeout_ms=5_000,
            )
            model = _visible_box(
                page,
                ".st-key-assistant_model_setup_action button",
                timeout_ms=5_000,
            )
            submit = _visible_box(
                page,
                ".st-key-assistant_submit button",
                timeout_ms=5_000,
            )
            arrow = _visible_box(
                page,
                '.st-key-assistant_submit [data-testid="stIconMaterial"]',
                timeout_ms=5_000,
            )
            centers = [
                box["y"] + box["height"] / 2
                for box in (plus, mode, model, submit)
            ]
            left_gap = mode["x"] - (plus["x"] + plus["width"])
            right_gap = submit["x"] - (model["x"] + model["width"])
            submit_cx = submit["x"] + submit["width"] / 2
            submit_cy = submit["y"] + submit["height"] / 2
            arrow_cx = arrow["x"] + arrow["width"] / 2
            arrow_cy = arrow["y"] + arrow["height"] / 2
            if max(centers) - min(centers) > 1.0:
                last_error = f"底部工具行未水平对齐：{centers}"
            elif not all(
                abs(box["height"] - 40) <= 1.0
                for box in (plus, mode, model, submit)
            ):
                last_error = "底部工具行控件高度不一致"
            elif not 0 < left_gap <= (16 if compact else 35):
                last_error = f"加号与回答方式间距异常：{left_gap}"
            elif not 0 < right_gap <= (16 if compact else 25):
                last_error = f"模型入口与发送按钮间距异常：{right_gap}"
            elif abs(submit_cx - arrow_cx) > 1.0:
                last_error = "发送箭头未水平居中"
            elif abs(submit_cy - arrow_cy) > 1.0:
                last_error = "发送箭头未垂直居中"
            else:
                return
        except AssertionError as exc:
            last_error = str(exc)
        page.wait_for_timeout(150)
    raise AssertionError(last_error)


def _assert_accessible_controls(page) -> None:
    """检查可见按钮与链接均有无障碍名称，并确认键盘焦点可见。"""
    missing = page.locator("button:visible, a[href]:visible").evaluate_all(
        """
        elements => elements.filter(element => {
            const text = (element.innerText || '').trim();
            const label = element.getAttribute('aria-label') || '';
            const title = element.getAttribute('title') || '';
            return !text && !label.trim() && !title.trim();
        }).map(element => element.outerHTML.slice(0, 200))
        """
    )
    assert not missing, f"存在缺少无障碍名称的控件：{missing[:3]}"
    page.keyboard.press("Tab")
    focused = page.evaluate(
        """
        () => {
            const element = document.activeElement;
            if (!element || element === document.body) return null;
            const rect = element.getBoundingClientRect();
            return {tag: element.tagName, width: rect.width, height: rect.height};
        }
        """
    )
    assert focused is not None, "键盘 Tab 未聚焦到可交互元素"
    assert focused["width"] > 0 and focused["height"] > 0, "键盘焦点元素不可见"
    for selector, expected in (
        (".st-key-assistant_submit button p", "发送"),
        (
            ".st-key-assistant_image_upload_action button p",
            "添加故障截图",
        ),
    ):
        label = page.locator(selector).first
        assert label.inner_text().strip() == expected
        style = label.evaluate(
            """element => {
                const style = getComputedStyle(element);
                return {
                    display: style.display,
                    width: style.width,
                    height: style.height,
                    overflow: style.overflow,
                };
            }"""
        )
        assert style["display"] != "none"
        assert style["width"] == "1px" and style["height"] == "1px"
        assert style["overflow"] == "hidden"


def _assert_composer_in_viewport(page, *, page_name: str) -> None:
    """验证首屏输入卡与主要操作完整可见，不能被底部裁切。"""
    viewport_height = page.evaluate("() => window.innerHeight")
    controls = {
        "输入卡": ".st-key-assistant_composer_form .stForm",
        "发送按钮": ".st-key-assistant_submit button",
        "添加截图": ".st-key-assistant_image_upload_action button",
        "模型入口": (
            ".st-key-assistant_model_setup_action button, "
            ".st-key-assistant_model_edit_action button, "
            ".st-key-assistant_dialog_model"
        ),
    }
    for name, selector in controls.items():
        box = _visible_box(page, selector)
        top = float(box["y"])
        bottom = top + float(box["height"])
        assert top >= -1, (
            f"{page_name}的{name}超出视口顶部：{top:.1f}px"
        )
        assert bottom <= viewport_height + 1, (
            f"{page_name}的{name}被视口底部裁切："
            f"底部 {bottom:.1f}px，视口高度 {viewport_height}px"
        )


def main() -> int:
    OUTPUT.mkdir(exist_ok=True)
    with sync_playwright() as playwright:
        channel = os.environ.get("CONSOLE_BROWSER_CHANNEL", "").strip()
        launch_options = {"channel": channel} if channel else {}
        browser = playwright.chromium.launch(**launch_options)
        page = browser.new_page(viewport={"width": 1440, "height": 1024})
        page.goto(URL, wait_until="networkidle")
        page.evaluate("() => document.fonts.ready")
        page.get_by_text(
            "你想让我们在 运维手册 中诊断什么？",
            exact=True,
        ).wait_for()
        page.locator(".st-key-unified_diagnosis_panel").wait_for()
        page.locator(".st-key-assistant_composer").wait_for()
        assert page.locator("main code").count() == 0, "主题 HTML 被渲染成代码块"
        caption_color = page.locator(
            '[data-testid="stCaptionContainer"] p'
        ).first.evaluate("element => getComputedStyle(element).color")
        assert caption_color == "rgb(111, 111, 107)", (
            f"说明文字对比度颜色不符：{caption_color}"
        )
        background_image = page.locator(".stApp").evaluate(
            "element => getComputedStyle(element).backgroundImage"
        )
        assert background_image == "none", "新工作区不应保留工业网格背景"
        desktop_overflow = page.evaluate(
            "document.documentElement.scrollWidth - innerWidth"
        )
        assert desktop_overflow <= 0, f"桌面页面横向溢出 {desktop_overflow}px"
        _assert_composer_in_viewport(page, page_name="桌面首屏")
        _assert_accessible_controls(page)
        _assert_tool_row_alignment(page)
        page.wait_for_function(
            """() => document.querySelector('a.back-to-top')
                ?.dataset.scrollVisible === 'false'"""
        )
        assert not page.locator("a.back-to-top").is_visible(), (
            "位于页面顶部时不应显示“回到顶部”按钮"
        )
        page.screenshot(path=str(OUTPUT / "desktop-console.png"), full_page=False)
        upload_trigger = page.locator(
            ".st-key-assistant_image_upload_action button"
        ).first
        upload_trigger.click()
        page.get_by_role("button", name="选择文件").wait_for()
        page.get_by_role("button", name="选择图片").wait_for()
        upload_trigger.click()
        model_trigger = page.locator(
            ".st-key-assistant_model_setup_action button"
        ).first
        model_trigger.click()
        provider_selector = page.get_by_role(
            "combobox",
            name="模型服务商",
        )
        provider_selector.click()
        page.get_by_text("DeepSeek", exact=True).click()
        page.wait_for_timeout(250)
        common_model = page.get_by_role("combobox", name="常用模型")
        assert common_model.input_value() == "deepseek-chat"
        provider_selector.click()
        page.get_by_text("OpenAI", exact=True).click()
        page.wait_for_timeout(250)
        assert common_model.input_value() == "gpt-4.1-mini", (
            "切换服务商后必须使用新服务商的默认模型"
        )
        provider_selector.click()
        page.get_by_text("自定义 OpenAI 兼容接口", exact=True).click()
        page.wait_for_timeout(250)
        page.get_by_label("API 密钥（可选）").fill("not-a-real-key")
        page.get_by_role("button", name="保存并启用").click()
        page.get_by_text(
            "请先填写模型接口地址、模型名称。",
            exact=True,
        ).wait_for()
        model_trigger.click()
        page.locator("main").evaluate("element => element.scrollTop = element.scrollHeight")
        page.wait_for_function(
            """() => document.querySelector('a.back-to-top')
                ?.dataset.scrollVisible === 'true'"""
        )
        page.locator("a.back-to-top").click()
        page.wait_for_function("document.querySelector('main').scrollTop === 0")
        page.wait_for_function(
            """() => document.querySelector('a.back-to-top')
                ?.dataset.scrollVisible === 'false'"""
        )
        page.wait_for_function(
            "document.documentElement.dataset.assistantEnterBound"
            " === 'true'"
        )
        composer = page.get_by_label("描述故障现象或继续追问")
        composer.focus()
        page.get_by_text(
            "Enter 发送 · Shift+Enter 换行",
            exact=True,
        ).wait_for()
        assert page.get_by_text(
            "Press Ctrl+Enter to submit form",
            exact=True,
        ).count() == 0, "输入框不应继续显示旧的 Ctrl+Enter 英文提示"
        composer.fill("第一行")
        composer.press("Shift+Enter")
        composer.type("第二行")
        assert composer.input_value() == "第一行\n第二行", (
            "Shift+Enter 应输入换行而不是发送"
        )
        assert page.get_by_text("当前未调用大模型", exact=False).count() == 0
        composer.evaluate(
            """element => element.dispatchEvent(
                new KeyboardEvent("keydown", {
                    key: "Enter",
                    bubbles: true,
                    cancelable: true,
                    isComposing: true,
                })
            )"""
        )
        page.wait_for_timeout(200)
        assert page.get_by_text("当前未调用大模型", exact=False).count() == 0, (
            "输入法组合态下的 Enter 不应发送"
        )
        composer.evaluate(
            """element => element.dispatchEvent(
                new KeyboardEvent("keydown", {
                    key: "Enter",
                    bubbles: true,
                    cancelable: true,
                    repeat: true,
                })
            )"""
        )
        page.wait_for_timeout(200)
        assert page.get_by_text("当前未调用大模型", exact=False).count() == 0, (
            "长按 Enter 的重复按键事件不应重复发送"
        )
        composer.fill("能上内网不能上网，NAT可能有问题")
        page.wait_for_timeout(250)
        send_color = page.locator(
            ".st-key-assistant_submit button"
        ).evaluate("element => getComputedStyle(element).backgroundColor")
        assert send_color == "rgb(13, 13, 13)", (
            f"输入问题后发送按钮应进入可用状态：{send_color}"
        )
        composer.press("Enter")
        answer = page.get_by_text(
            "当前未调用大模型",
            exact=False,
        ).first
        answer.wait_for()
        page.wait_for_timeout(700)
        answer_box = answer.bounding_box()
        assert answer_box is not None
        assert 0 <= answer_box["y"] < 500, (
            f"提交后应定位到新回答开头，实际位置 {answer_box['y']}"
        )
        page.get_by_text("判断结果：", exact=False).wait_for()
        page.get_by_text("结果来源：本地知识库案例", exact=False).wait_for()
        page.get_by_text(
            "具体可能原因（来源：本地知识库案例",
            exact=False,
        ).wait_for()
        page.get_by_text(
            "建议先做（来源：本地知识库案例",
            exact=False,
        ).wait_for()
        page.get_by_text(
            "鉴别诊断与排除（来源：本地知识库候选）",
            exact=True,
        ).wait_for()
        page.get_by_text(
            "还需补充的信息（来源：系统诊断规则）",
            exact=True,
        ).wait_for()
        assert page.get_by_text(
            "本地诊断依据（前 3 条）",
            exact=True,
        ).count() == 0, "本地降级回答不应重复列出本地诊断依据"
        page.get_by_text(
            "查看完整诊断与执行参数",
            exact=True,
        ).click()
        page.get_by_text(
            "回答中已汇总前 3 条本地候选",
            exact=False,
        ).wait_for()
        assert page.get_by_text("厂商配置建议", exact=False).count() == 1, (
            "厂商配置建议在本地回答中不应重复出现"
        )
        page.get_by_text(
            "配置模型后可使用：继续深入、验证命令和风险检查。",
            exact=True,
        ).wait_for()
        page.get_by_text("参考资料 3 条", exact=False).wait_for()
        page.get_by_text("引用核验通过：", exact=False).wait_for()
        page.get_by_text(
            "引用核验通过：全部 3 条均被引用",
            exact=False,
        ).wait_for()
        assert page.get_by_text("本次参考资料", exact=False).count() == 0, (
            "参考案例编号不应在元数据中重复列出"
        )
        assert page.get_by_role("button", name="继续深入").count() == 0, (
            "未配置模型时不应展示不可用的追问按钮"
        )
        download_button = page.locator(
            '[class*="st-key-assistant_answer_download_"] button'
        ).first
        download_button.wait_for()
        with page.expect_download() as download_info:
            download_button.click()
        download = download_info.value
        download_path = download.path()
        assert download_path is not None
        downloaded = Path(download_path).read_text(encoding="utf-8")
        assert "# 智能故障诊断回答" in downloaded
        assert "原始问题：能上内网不能上网，NAT可能有问题" in downloaded
        assert "回答模型：本地知识库" in downloaded
        assert "参考案例：INET-01、WLAN-05、T-03" in downloaded
        assert "引用核验通过：" in downloaded
        assert "## 回答正文" in downloaded
        page.get_by_role("button", name="新建诊断").click()
        page.get_by_text(
            "当前对话会归档到会话历史，并清空截图与待处理输入。",
            exact=True,
        ).wait_for()
        assert page.get_by_text(
            "能上内网不能上网，NAT可能有问题",
            exact=True,
        ).first.is_visible(), "打开新建诊断确认前不应清空当前对话"
        page.get_by_role("button", name="归档并开始新诊断").click()
        page.get_by_text(
            "你想让我们在 运维手册 中诊断什么？",
            exact=True,
        ).wait_for()
        old_question = page.get_by_text(
            "能上内网不能上网，NAT可能有问题",
            exact=True,
        ).first
        old_question.wait_for(state="detached")
        assert not old_question.is_visible(), "确认新建诊断后才应清空当前对话"
        page.get_by_role("button", name="历史诊断").click()
        page.locator(
            '[class*="st-key-assistant_history_load_"] button'
        ).first.click()
        restored_question = page.get_by_text(
            "能上内网不能上网，NAT可能有问题",
            exact=True,
        ).first
        restored_question.wait_for()
        assert restored_question.is_visible(), "历史会话应可恢复原对话内容"
        page.get_by_role("button", name="新建诊断").click()
        page.get_by_role("button", name="归档并开始新诊断").click()
        page.get_by_text(
            "你想让我们在 运维手册 中诊断什么？",
            exact=True,
        ).wait_for()
        page.get_by_role("button", name="历史诊断").click()
        page.locator(
            '[class*="st-key-assistant_history_delete_"] button'
        ).first.click()
        page.locator(
            '[class*="st-key-assistant_history_load_"] button'
        ).first.wait_for(state="detached")
        page.get_by_role(
            "button",
            name="历史诊断",
            exact=True,
        ).wait_for(
            state="detached"
        )
        page.get_by_text("知识库浏览", exact=True).click()
        page.get_by_role(
            "heading",
            name="知识库浏览与筛选",
        ).wait_for()
        keyword_box = page.get_by_label("关键词检索").bounding_box()
        assert keyword_box is not None and keyword_box["y"] < 500, (
            "知识库页首屏应先展示查找控件"
        )
        assert not page.get_by_text("分类案例分布", exact=True).is_visible()
        page.get_by_label("关键词检索").fill("打印机")
        page.get_by_role("button", name="应用筛选").click()
        page.get_by_text(
            "共筛选出 1 个案例",
            exact=False,
        ).wait_for()
        page.get_by_text(
            "OFFICE-03",
            exact=False,
        ).first.wait_for()
        page.get_by_role("button", name="重置筛选").click()
        page.get_by_text(
            "共筛选出 68 个案例",
            exact=False,
        ).wait_for()
        page.get_by_text("故障诊断", exact=True).click()
        page.get_by_role("heading", name="描述你遇到的故障现象").wait_for()
        assert page.locator(".workspace-hero").count() == 0, (
            "任务页不应重复展示宣传头图"
        )
        page.get_by_role("textbox", name="故障现象", exact=True).fill(
            "华为交换机跨VLAN不通，Trunk可能有问题"
        )
        page.get_by_role("button", name="开始诊断").click()
        page.get_by_text(
            "匹配到 5 个案例",
            exact=False,
        ).wait_for()
        first_result = page.get_by_role("heading").filter(
            has_text="第 1 名"
        ).first.bounding_box()
        wizard_entry = page.get_by_text(
            "动态排障向导",
            exact=True,
        ).bounding_box()
        second_result = page.get_by_role("heading").filter(
            has_text="第 2 名"
        ).first.bounding_box()
        assert first_result and wizard_entry and second_result
        assert (
            first_result["y"] < wizard_entry["y"] < second_result["y"]
        ), "动态排障向导应位于首条结果之后、其余候选项之前"
        page.get_by_text("管理", exact=True).click()
        page.get_by_text("管理中心", exact=True).wait_for()
        page.get_by_role("heading", name="API 调用方与限流").wait_for()
        page.get_by_role(
            "tab",
            name="知识运营与状态",
        ).click()
        page.get_by_text("案例编辑与停用", exact=True).wait_for()

        zoomed = browser.new_page(
            viewport={"width": 720, "height": 900},
            device_scale_factor=2,
        )
        zoomed.goto(URL, wait_until="networkidle")
        zoomed.locator(".st-key-assistant_composer").wait_for()
        zoom_overflow = zoomed.evaluate(
            "document.documentElement.scrollWidth - innerWidth"
        )
        assert zoom_overflow <= 0, f"高缩放比例页面横向溢出 {zoom_overflow}px"
        _assert_composer_in_viewport(zoomed, page_name="高缩放首屏")
        zoomed.screenshot(path=str(OUTPUT / "zoomed-console.png"), full_page=False)

        short = browser.new_page(viewport={"width": 720, "height": 600})
        short.goto(URL, wait_until="networkidle")
        short.locator(".st-key-assistant_composer").wait_for()
        short.locator(".st-key-assistant_composer_form").wait_for()
        _assert_composer_in_viewport(short, page_name="矮窗口首屏")
        short.screenshot(path=str(OUTPUT / "short-console.png"), full_page=False)

        mobile = browser.new_page(viewport={"width": 390, "height": 844})
        mobile.emulate_media(reduced_motion="reduce")
        mobile.goto(URL, wait_until="networkidle")
        collapse_sidebar = mobile.get_by_role(
            "button", name="Collapse sidebar"
        )
        if collapse_sidebar.count() and collapse_sidebar.first.is_visible():
            collapse_sidebar.first.click()
        mobile.wait_for_timeout(500)
        nav_boxes = mobile.locator(
            '[data-testid="stRadioOption"]'
        ).evaluate_all(
            """elements => elements.map(element => {
                const rect = element.getBoundingClientRect();
                return {
                    x: rect.x,
                    y: rect.y,
                    width: rect.width,
                    height: rect.height,
                };
            })"""
        )
        assert len(nav_boxes) == 5
        assert all(box["height"] >= 44 for box in nav_boxes), (
            f"手机导航触控高度不足：{nav_boxes}"
        )
        assert abs(nav_boxes[0]["y"] - nav_boxes[2]["y"]) <= 1
        assert abs(nav_boxes[3]["y"] - nav_boxes[4]["y"]) <= 1
        assert nav_boxes[3]["y"] > nav_boxes[0]["y"], "手机导航应排列为两行"
        _assert_composer_in_viewport(mobile, page_name="手机首屏")
        _assert_tool_row_alignment(mobile, compact=True)
        mobile.get_by_text("知识库浏览", exact=True).click()
        mobile.get_by_role(
            "heading",
            name="知识库浏览与筛选",
        ).wait_for()
        mobile_keyword = mobile.get_by_label("关键词检索").bounding_box()
        assert mobile_keyword is not None and mobile_keyword["y"] < 700, (
            "手机端知识库查找控件应位于首屏"
        )
        mobile.get_by_text("故障诊断", exact=True).click()
        mobile.get_by_role("heading", name="描述你遇到的故障现象").wait_for()
        start_box = mobile.get_by_role(
            "button",
            name="开始诊断",
        ).bounding_box()
        assert start_box is not None and start_box["y"] < 844, (
            "手机端首要操作“开始诊断”应位于首屏"
        )
        mobile.get_by_text(
            "不确定怎么描述？查看示例问题",
            exact=True,
        ).click()
        example_labels = (
            "电脑获取不到 IP，显示 169.254 开头的地址",
            "整个部门 VLAN 都上不了网，网关 ping 不通",
            "能上内网不能上网，NAT 可能有问题",
        )
        example_boxes = [
            mobile.get_by_role("button", name=label).bounding_box()
            for label in example_labels
        ]
        assert all(box is not None for box in example_boxes)
        assert abs(example_boxes[0]["x"] - example_boxes[1]["x"]) <= 2
        assert abs(example_boxes[1]["x"] - example_boxes[2]["x"]) <= 2
        assert example_boxes[1]["y"] > example_boxes[0]["y"]
        assert example_boxes[2]["y"] > example_boxes[1]["y"]
        overflow = mobile.evaluate("document.documentElement.scrollWidth - innerWidth")
        assert overflow <= 0, f"手机页面横向溢出 {overflow}px"
        mobile.screenshot(path=str(OUTPUT / "mobile-console.png"), full_page=False)
        # Streamlit 会懒加载剩余内容，滚动高度增长后需再次定位到真正的页面底部。
        for _ in range(3):
            mobile.locator("main").evaluate(
                """element => {
                    if (document.activeElement instanceof HTMLElement) {
                        document.activeElement.blur();
                    }
                    element.style.scrollBehavior = "auto";
                    element.scrollTop = element.scrollHeight;
                }"""
            )
            mobile.wait_for_timeout(300)
        mobile.locator("a.back-to-top").wait_for(state="visible")
        clearance = mobile.evaluate(
            """() => {
                const main = document.querySelector('main');
                const fab = document.querySelector('a.back-to-top');
                const footer = [...document.querySelectorAll('main p')]
                    .find(element =>
                        element.textContent.includes(
                            '网络运维工具手册 · 智能网络故障诊断系统'
                        )
                    );
                if (!main || !fab || !footer) return null;
                const fabRect = fab.getBoundingClientRect();
                const footerRect = footer.getBoundingClientRect();
                return {
                    scrollTop: main.scrollTop,
                    clientHeight: main.clientHeight,
                    scrollHeight: main.scrollHeight,
                    fabTop: fabRect.top,
                    footerBottom: footerRect.bottom,
                };
            }"""
        )
        assert clearance is not None
        assert (
            clearance["scrollTop"] + clearance["clientHeight"]
            >= clearance["scrollHeight"] - 4
        ), f"手机页面应已滚动到底部：{clearance}"
        assert (
            clearance["footerBottom"] <= clearance["fabTop"] + 1
        ), f"回到顶部按钮遮挡了页面底部内容：{clearance}"

        mobile_chat = browser.new_page(viewport={"width": 390, "height": 844})
        mobile_chat.goto(URL, wait_until="networkidle")
        mobile_chat.wait_for_function(
            "document.documentElement.dataset.assistantEnterBound"
            " === 'true'"
        )
        chat_composer = mobile_chat.get_by_label("描述故障现象或继续追问")
        chat_composer.fill("能上内网不能上网，NAT可能有问题")
        chat_composer.press("Enter")
        helpful_button = mobile_chat.get_by_role("button", name="有帮助")
        helpful_button.wait_for()
        helpful_box = helpful_button.bounding_box()
        unsolved_box = mobile_chat.get_by_role(
            "button",
            name="未解决",
        ).bounding_box()
        assert helpful_box is not None and unsolved_box is not None
        assert abs(helpful_box["y"] - unsolved_box["y"]) <= 1, (
            "手机端有帮助和未解决按钮应并排显示"
        )
        assert helpful_box["width"] > 120 and unsolved_box["width"] > 120
        helpful_button.scroll_into_view_if_needed()
        mobile_chat.wait_for_timeout(200)
        mobile_chat.screenshot(
            path=str(OUTPUT / "mobile-answer-actions.png"),
            full_page=False,
        )
        helpful_button.click()
        mobile_chat.get_by_text("你的反馈：有帮助", exact=True).wait_for()
        browser.close()
    print("浏览器关键流程测试通过，截图已写入 artifacts/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
