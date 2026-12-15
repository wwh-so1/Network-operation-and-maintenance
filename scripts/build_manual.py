# -*- coding: utf-8 -*-
"""生成《企业组网案例故障排除手册》Markdown 文档。

用法：
    python scripts/build_manual.py

数据源：
    data/fault_knowledge_base.json（由 scripts/build_kb.py 生成）

输出：
    docs/企业组网案例故障排除手册.md

手册内容与知识库数据保持严格一致：修改案例后请重新执行本脚本，
不要手工编辑生成的 Markdown 文件。
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
JSON_PATH = PROJECT_DIR / "data" / "fault_knowledge_base.json"
MD_PATH = PROJECT_DIR / "docs" / "企业组网案例故障排除手册.md"

# 固定章节「一、排障方法论」：内容与具体案例无关，原样嵌入每份手册
METHODOLOGY = """## 一、排障方法论

网络故障排查强调“先恢复业务、再定位根因”，在时间压力下可先执行回滚、切换备用链路等止损操作，随后再按下列方法系统定位。

### 1.1 分层排查法

按 OSI 模型自下而上逐层验证，避免跳层猜测：

1. 物理层：网线、光模块、光功率、接口指示灯、供电与模块在位状态；
2. 数据链路层：端口 Up/Down、VLAN、Trunk、STP、MAC 地址表、ARP；
3. 网络层：IP 地址与掩码、网关、路由表、NAT、ACL；
4. 传输与应用层：端口监听、DNS 解析、证书、应用日志与业务健康检查。

经验上，“单点故障多查接入层，成片故障多查汇聚与网关，跨网段故障多查路由与策略”。

### 1.2 分段定位法

以故障边界为切入点，用 ping / traceroute 逐跳缩小范围：从终端到网关、网关到核心、核心到出口、出口到公网，确认第一个不通或异常增大的节点，再针对该节点深入排查。

### 1.3 对比法

对比正常与异常对象：同楼层换端口、同 VLAN 换终端、同时段对比双线路、变更前后对比配置（show run diff / 配置备份比对），快速判断问题与“位置、终端、时间、配置”哪一维相关。

### 1.4 替换法

用已知正常的部件替换疑似故障部件（网线、光模块、跳线、AP、电源），替换后现象消失即可确认故障件。替换前记录原状态，避免破坏现场证据。

### 1.5 抓包与证据固化

在关键节点镜像抓包（终端、上行口、防火墙内外侧），结合 Wireshark 分析重传、乱序、DNS 超时、TLS 握手失败等特征。处理完毕后保存日志、配置、告警截图与抓包文件，便于复盘和知识库沉淀。

> 提示：本手册中的“排查思路”按由低成本到高成本的顺序编排，现场可结合业务影响裁剪执行顺序。

"""


def load_payload() -> dict:
    """读取 build_kb.py 生成的知识库 JSON，缺失或结构异常时直接报错退出。"""
    if not JSON_PATH.exists():
        raise SystemExit(
            f"知识库文件不存在：{JSON_PATH}\n请先运行 python scripts/build_kb.py 生成知识库。"
        )
    with JSON_PATH.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not payload.get("categories") or not payload.get("faults"):
        raise SystemExit("知识库缺少 categories 或 faults 字段，请检查数据文件。")
    return payload


def md_escape(text: str) -> str:
    """转义单元格文本中的竖线，避免破坏 Markdown 表格结构。"""
    return str(text).replace("|", "\\|").strip()


def render_case(case: dict, category_name: str, lines: list) -> None:
    """把单个案例渲染为手册中的四级小节，追加到 lines。"""
    # 案例标题：#### 编号　标题
    lines.append(f"#### {case['id']}　{case['title']}")
    lines.append("")
    # 元信息行：分类｜严重程度｜发生频率｜标签
    tags = "、".join(case.get("tags", [])) or "无"
    lines.append(
        f"- 所属分类：{category_name}　｜　严重程度：{case['severity']}　｜　"
        f"发生频率：{case['frequency']}　｜　标签：{tags}"
    )
    lines.append("")

    # 故障表现：现象描述 + 用户常见描述（口语化说法）
    lines.append("**故障表现**")
    lines.append("")
    lines.append(case["phenomenon"])
    symptoms = case.get("symptoms", [])
    if symptoms:
        lines.append("")
        lines.append(f"常见描述：{'；'.join(symptoms)}。")
    lines.append("")

    # 排查思路：有序步骤列表
    lines.append("**排查思路**")
    lines.append("")
    for index, step in enumerate(case.get("troubleshooting", []), start=1):
        lines.append(f"{index}. {step}")
    lines.append("")

    # 可能原因：无序列表
    lines.append("**可能原因**")
    lines.append("")
    for cause in case.get("causes", []):
        lines.append(f"- {cause}")
    lines.append("")

    # 解决方案：有序列表
    lines.append("**解决方案**")
    lines.append("")
    for index, solution in enumerate(case.get("solutions", []), start=1):
        lines.append(f"{index}. {solution}")
    lines.append("")

    # 相关命令：代码块（案例无命令时整段省略）
    commands = case.get("commands", [])
    if commands:
        lines.append("**相关命令**")
        lines.append("")
        lines.append("```text")
        lines.extend(commands)
        lines.append("```")
        lines.append("")
    # 案例之间的水平分隔线
    lines.append("---")
    lines.append("")


def build_glossary() -> str:
    """附录 C 术语表：固定条目，渲染为两列 Markdown 表格。"""
    entries = [
        ("VLAN", "虚拟局域网，在二层隔离广播域，不同 VLAN 需经三层网关互通。"),
        ("Trunk", "承载多个 VLAN 的干道链路，需两端允许列表与 Native VLAN 一致。"),
        ("SVI", "交换机虚拟接口，作为 VLAN 的三层网关地址。"),
        ("STP / MSTP / RSTP", "生成树协议族，用于阻塞冗余链路、防止二层环路。"),
        ("BPDU Guard", "在接入口收到 BPDU 时直接关闭端口，防止私接交换机引发环路。"),
        ("LACP", "链路聚合控制协议，将多条物理链路捆绑为一条逻辑链路。"),
        ("ARP", "地址解析协议，将 IP 地址解析为 MAC 地址；ARP 欺骗与冲突常引发断网。"),
        ("DAI / DHCP Snooping", "动态 ARP 检测与 DHCP 监听，用于防御 ARP 欺骗和私接 DHCP。"),
        ("DHCP", "动态主机配置协议，自动分配 IP、掩码、网关与 DNS；跨网段需中继。"),
        ("DNS", "域名解析系统，负责域名与 IP 的映射，解析失败常表现为“能 ping 通 IP 但打不开网页”。"),
        ("OSPF", "链路状态内部网关协议，邻居需经历 Down/Init/2-Way/ExStart/Exchange/Loading/Full。"),
        ("BGP", "边界网关协议，用于自治系统间路由交换，关注邻居状态、路由策略与通告。"),
        ("NAT", "网络地址转换，出口常见 SNAT/PAT，配置或地址池异常会导致能上内网不能上网。"),
        ("ACL", "访问控制列表，按五元组等条件过滤流量，规则顺序错误会误拦截业务。"),
        ("IPsec VPN", "基于 IKE 协商与 ESP 加密的站点到站点 VPN，分第一阶段（IKE）与第二阶段（IPsec SA）。"),
        ("SSL VPN", "基于 TLS 的远程接入 VPN，常见问题集中在证书、门户与授权。"),
        ("MTU / MSS", "最大传输单元与最大报文段长度，隧道场景常因 MTU 不一致导致大包不通。"),
        ("QoS", "服务质量，通过分类、标记、队列与限速保障关键业务带宽与时延。"),
        ("HSRP / VRRP", "网关冗余协议，提供虚拟 IP 与主备切换，可能出现双主或切换异常。"),
        ("NTP", "网络时间协议，时间不同步会影响日志追溯、证书校验与认证。"),
        ("SAN / NAS", "集中存储形态，SAN 提供块存储（FC/iSCSI），NAS 提供文件共享（SMB/NFS）。"),
        ("PXE", "预启动执行环境，配合 DHCP 与 TFTP 实现网络装机。"),
        ("802.1X / Portal", "有线无线接入认证方式，认证失败常表现为连上网络但无法上网。"),
        ("DF / IP 分片", "禁止分片标志，配合路径 MTU 发现可避免大包被丢弃。"),
    ]
    lines = ["## 附录 C 术语表", ""]
    lines.append("| 术语 | 说明 |")
    lines.append("| --- | --- |")
    for term, desc in entries:
        lines.append(f"| {md_escape(term)} | {md_escape(desc)} |")
    lines.append("")
    return "\n".join(lines)


def build_manual(payload: dict) -> str:
    """按固定章节顺序渲染整份手册，返回完整 Markdown 文本。"""
    metadata = payload.get("metadata", {})
    categories = payload["categories"]
    faults = payload["faults"]
    category_name = {category["id"]: category["name"] for category in categories}
    updated = metadata.get("updated", date.today().isoformat())

    lines: list[str] = []
    # 手册头部：标题、版本与统计信息、"自动生成勿手改"声明
    lines.append("# 企业组网案例故障排除手册")
    lines.append("")
    lines.append("> 网络运维工具手册 · 智能网络故障诊断系统 配套文档")
    lines.append(">")
    lines.append(
        f"> 版本：{metadata.get('version', '1.0.0')}　｜　知识库更新：{updated}　｜　"
        f"案例数：{len(faults)}　｜　分类数：{len(categories)}"
    )
    lines.append(">")
    lines.append("> 本文档由 scripts/build_manual.py 根据 data/fault_knowledge_base.json 自动生成，请勿手工编辑。")
    lines.append("")
    # 前言与目录（目录中的分类清单按知识库顺序动态生成）
    lines.append("## 前言")
    lines.append("")
    lines.append(
        "本手册面向企业组网与日常网络运维场景，按故障分类整理了终端接入、VLAN、STP、ARP、DHCP、DNS、"
        "路由、无线、防火墙与 VPN、链路质量、互联网出口、网络设备、服务器、办公终端、安全与运维管理等"
        "常见故障案例。每个案例包含故障表现、排查思路、可能原因、解决方案与相关命令，与结构化知识库"
        "一一对应。"
    )
    lines.append("")
    lines.append(
        "手册可直接用于值班排障与新人培训，也可配合 Streamlit 诊断工具使用：在工具中输入用户口述的故障"
        "现象，系统基于 TF-IDF 文本向量化与模糊匹配按相似度推荐案例，再回到本手册查看完整处置步骤。"
    )
    lines.append("")
    lines.append("### 目录")
    lines.append("")
    lines.append("- 一、排障方法论")
    lines.append("- 二、故障分类速览")
    lines.append("- 三、案例详解")
    for index, category in enumerate(categories, start=1):
        lines.append(f"  - 3.{index} {category['name']}（{category['code']}）")
    lines.append("- 附录 A 常用排障命令速查")
    lines.append("- 附录 B 知识库字段说明")
    lines.append("- 附录 C 术语表")
    lines.append("- 附录 D 知识库维护与工具联动")
    lines.append("")

    # 第一章：排障方法论（固定内容）
    lines.append(METHODOLOGY)

    # 第二章：分类速览表，案例数按分类实时统计
    lines.append("## 二、故障分类速览")
    lines.append("")
    lines.append("| 分类 | 代码 | 案例数 | 排查重点 |")
    lines.append("| --- | --- | --- | --- |")
    for category in categories:
        count = sum(1 for case in faults if case["category"] == category["id"])
        focus = "；".join(category.get("focus", [])[:3])
        lines.append(
            f"| {md_escape(category['name'])} | {md_escape(category['code'])} | {count} "
            f"| {md_escape(focus)} |"
        )
    lines.append("")

    # 第三章：案例详解，每个分类一节（导语 + 排查重点 + 案例小节）
    lines.append("## 三、案例详解")
    lines.append("")
    for index, category in enumerate(categories, start=1):
        cases = [case for case in faults if case["category"] == category["id"]]
        lines.append(f"### 3.{index} {category['name']}（{category['code']}）")
        lines.append("")
        lines.append(category.get("intro", ""))
        lines.append("")
        focus = category.get("focus", [])
        if focus:
            lines.append("排查重点：")
            lines.append("")
            for item in focus:
                lines.append(f"- {item}")
            lines.append("")
        lines.append(f"本章共 {len(cases)} 个案例。")
        lines.append("")
        for case in cases:
            render_case(case, category_name[case["category"]], lines)

    # 附录 A：按分类汇总命令，按首次出现去重
    lines.append("## 附录 A 常用排障命令速查")
    lines.append("")
    lines.append("以下命令按案例首次引用顺序汇总，仅作速查提示；不同厂商设备命令存在差异，请以现网设备文档为准。")
    lines.append("")
    seen_commands = set()
    for category in categories:
        cases = [case for case in faults if case["category"] == category["id"]]
        entries = []
        for case in cases:
            for command in case.get("commands", []):
                key = command.strip()
                if not key or key in seen_commands:
                    continue
                seen_commands.add(key)
                entries.append((key, case["id"], case["title"]))
        if not entries:
            continue
        lines.append(f"### {category['name']}（{category['code']}）")
        lines.append("")
        for command, case_id, title in entries:
            lines.append(f"- `{command}` —— 见案例 {case_id} {title}")
        lines.append("")

    # 附录 B：字段说明（取自知识库 metadata 的 fields 定义，与 JSON 保持一致）
    lines.append("## 附录 B 知识库字段说明")
    lines.append("")
    fields = metadata.get("fields", {})
    lines.append("| 字段 | 说明 |")
    lines.append("| --- | --- |")
    for field, desc in fields.items():
        lines.append(f"| `{field}` | {md_escape(desc)} |")
    lines.append("")
    lines.append(
        "补充约定：`symptoms / causes / troubleshooting / solutions / commands / tags` 均为字符串列表；"
        "`severity` 与 `frequency` 取值均为 高 / 中 / 低。JSON 为知识库主数据，CSV 为便于表格软件查看的"
        "等价导出，多值字段以“；”分隔。"
    )
    lines.append("")

    # 附录 C：术语表
    lines.append(build_glossary())

    # 附录 D：知识库维护流程与工具联动说明（固定内容）
    lines.append("## 附录 D 知识库维护与工具联动")
    lines.append("")
    lines.append("### D.1 数据文件")
    lines.append("")
    lines.append("- `scripts/kb_categories.py`：15 个故障分类的定义（编号、名称、导语、排查重点）；")
    lines.append("- `scripts/kb_part1.py`：终端、VLAN、STP、ARP、DHCP 案例；")
    lines.append("- `scripts/kb_part2.py`：DNS、路由、无线、防火墙与 VPN 案例；")
    lines.append("- `scripts/kb_part3.py`：链路质量、互联网出口、网络设备、服务器、办公终端、安全与运维案例。")
    lines.append("")
    lines.append("### D.2 新增或修改案例")
    lines.append("")
    lines.append("1. 在对应 `scripts/kb_part*.py` 中按现有结构新增案例，编号遵循“分类代码-序号”；")
    lines.append("2. 执行 `python scripts/build_kb.py` 校验并重新生成 JSON 与 CSV；")
    lines.append("3. 执行 `python scripts/build_manual.py` 重新生成本手册，保持文档与数据一致；")
    lines.append("4. 执行 `python scripts/test_diagnosis.py` 确认诊断效果没有回归；")
    lines.append("5. 启动 `streamlit run app.py` 在界面中抽查诊断与浏览功能。")
    lines.append("")
    lines.append("### D.3 一致性约定")
    lines.append("")
    lines.append("- 手册、JSON、CSV 均由脚本生成，禁止直接手工修改生成产物；")
    lines.append("- 案例编号全局唯一，分类引用必须存在于分类定义中；")
    lines.append("- 新增术语时同步维护 `diagnosis.py` 中的同义词组与领域术语表，提升口语化描述的召回率；")
    lines.append("- 字段完整性、严重程度与频率取值由 `build_kb.py` 校验，校验失败会中止生成。")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append(f"本手册生成日期：{date.today().isoformat()}。")

    return "\n".join(lines) + "\n"


def main() -> int:
    # 主流程：读知识库 JSON → 渲染 Markdown → 写入 docs/ 并打印统计
    payload = load_payload()
    content = build_manual(payload)
    MD_PATH.parent.mkdir(parents=True, exist_ok=True)
    MD_PATH.write_text(content, encoding="utf-8")
    print(f"手册生成完成：{MD_PATH}")
    print(f"  分类数：{len(payload['categories'])}  案例数：{len(payload['faults'])}  "
          f"字符数：{len(content)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
