# -*- coding: utf-8 -*-
"""诊断引擎回归测试。

用法：
    python scripts/test_diagnosis.py

检查内容：
1. 知识库结构与案例数量；
2. 典型故障描述的 Top1 匹配是否命中预期案例；
3. 口语化 / 同义说法（wifi、上不了网、加不了域等）能否正确召回；
4. 无关输入、空输入、参数边界的行为。
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
# 把项目根目录加入搜索路径，以便导入 diagnosis / knowledge_base 模块
sys.path.insert(0, str(PROJECT_DIR))

from diagnosis import DiagnosisEngine, DEFAULT_MIN_SCORE  # noqa: E402
from knowledge_base import REQUIRED_CASE_FIELDS, load_knowledge_base  # noqa: E402

# 严格用例：(查询描述, 期望 Top1 案例编号)，要求期望案例排在第 1 位，
# 覆盖 15 个分类最典型的故障描述；查询刻意不加空格，模拟真实口语输入
STRICT_CASES = [
    ("电脑获取不到IP，显示169.254开头的地址", "DHCP-01"),
    ("整个部门同一个VLAN都上不了网，网关也ping不通", "VLAN-01"),
    ("网络时断时续还伴随广播风暴，交换机CPU很高", "STP-01"),
    ("能上内网不能上网，NAT可能有问题", "INET-01"),
    ("网页打不开，提示找不到服务器，DNS解析失败", "DNS-01"),
    ("IP地址冲突，系统弹窗提示检测到IP冲突", "T-02"),
    ("交换机登录不上，密码忘记了", "DEV-01"),
    ("打印机显示脱机，打印不了", "OFFICE-03"),
    ("电脑加不了域，提示找不到域控制器", "OFFICE-05"),
    ("IPsec VPN隧道建立不起来，IKE第一阶段失败", "FWVPN-01"),
    ("OSPF邻居一直卡在EXSTART状态", "RT-01"),
    ("中了勒索病毒，大量文件被加密", "SEC-01"),
    ("网站通过负载均衡访问报502错误", "SRV-05"),
    ("核心交换机CPU使用率持续过高", "DEV-03"),
    ("局域网内ARP欺骗，部分用户断网", "ARP-01"),
]

# 宽容用例：(查询描述, 可接受案例编号集合)，期望案例出现在前 3 名即算通过，
# 覆盖无线信号弱、丢包、视频会议卡顿等边界模糊的口语场景
FLEX_CASES = [
    ("无线信号只有一格，上网很慢", {"WLAN-01", "WLAN-04"}),
    ("WiFi连上了但是上不了网", {"WLAN-02", "INET-01"}),
    ("网络丢包严重，ping外网断断续续", {"LINK-02", "LINK-01"}),
    ("视频会议卡顿，声音断断续续", {"OFFICE-01", "LINK-01"}),
    ("跨交换机同一VLAN不通，trunk可能有问题", {"VLAN-02"}),
]

# 无关与边界输入：闲聊、空串、空白、单字符，均应返回 0 条结果
NO_MATCH_CASES = ["今天午饭吃什么", "", "   ", "a"]


def check_schema(kb) -> None:
    """校验知识库基础结构。"""
    assert kb.case_count >= 60, f"案例数量异常：{kb.case_count}"
    assert kb.category_count == 15, f"分类数量异常：{kb.category_count}"
    for case in kb.iter_cases():
        for field in REQUIRED_CASE_FIELDS:
            assert field in case, f"{case.get('id')} 缺少字段 {field}"
        assert case["title"].strip(), f"{case.get('id')} 标题为空"


def run() -> int:
    # 加载知识库并做结构校验，随后构建诊断引擎（TF-IDF 向量化在此完成）
    kb = load_knowledge_base()
    check_schema(kb)
    engine = DiagnosisEngine(kb)
    info = engine.engine_info()

    print("诊断引擎信息：")
    print(f"  案例数量：{info['case_count']}  分类数量：{info['category_count']}")
    print(f"  词表规模：{info['vocab_size']}  n-gram：{info['ngram_range']}")
    print(f"  同义词组：{info['synonym_groups']}  领域术语：{info['domain_terms']}")
    print()

    failures = 0
    total = 0

    print("== 严格用例（要求 Top1 命中） ==")
    for query, expected in STRICT_CASES:
        total += 1
        # 取前 3 名：第 1 名必须等于期望编号，其余仅用于失败时人工分析
        hits = engine.diagnose(query, top_k=3)
        top1 = hits[0].case["id"] if hits else "无结果"
        ok = top1 == expected
        mark = "通过" if ok else "失败"
        print(f"[{mark}] {query}")
        print(f"    期望 {expected}，实际 {top1}")
        if hits:
            for rank, hit in enumerate(hits, start=1):
                print(f"      {rank}. {hit.case['id']:<8} {hit.case['title']:<30} "
                      f"score={hit.score:.3f}")
        if not ok:
            failures += 1
    print()

    print("== 宽容用例（要求 Top3 命中） ==")
    for query, expected_set in FLEX_CASES:
        total += 1
        hits = engine.diagnose(query, top_k=3)
        ids = [hit.case["id"] for hit in hits]
        # 前 3 名与可接受集合有交集即通过
        ok = bool(set(ids) & expected_set)
        mark = "通过" if ok else "失败"
        print(f"[{mark}] {query}")
        print(f"    可接受 {sorted(expected_set)}，实际 Top3 {ids}")
        if not ok:
            failures += 1
    print()

    print("== 无关与边界输入 ==")
    for query in NO_MATCH_CASES:
        total += 1
        # 低于默认阈值的无关输入应被全部过滤，返回空列表
        hits = engine.diagnose(query, top_k=5)
        ok = len(hits) == 0
        mark = "通过" if ok else "失败"
        print(f"[{mark}] 输入 {query!r} -> {len(hits)} 条结果（期望 0）")
        if not ok:
            failures += 1

    # 参数边界一：关闭模糊匹配（仅 TF-IDF + 关键词）后仍能给出合理结果
    total += 1
    hits = engine.diagnose("DHCP地址池耗尽，新终端拿不到IP", top_k=3, use_fuzzy=False)
    top1 = hits[0].case["id"] if hits else "无结果"
    ok = top1 in {"DHCP-02", "DHCP-01"}
    print(f"[{'通过' if ok else '失败'}] 关闭模糊匹配：DHCP地址池耗尽 -> {top1}")
    if not ok:
        failures += 1

    # 参数边界二：综合相似度阈值调到 0.99 时，弱相关查询应被全部过滤
    total += 1
    hits = engine.diagnose("网络有点慢", top_k=5, min_score=0.99)
    ok = len(hits) == 0
    print(f"[{'通过' if ok else '失败'}] 高阈值过滤：min_score=0.99 -> {len(hits)} 条")
    if not ok:
        failures += 1

    # 回归：带“是什么”的真实故障问句不能被概念问题门控误拦截
    total += 1
    hits = engine.diagnose("VLAN不通是什么原因", top_k=3)
    ok = bool(hits)
    print(
        f"[{'通过' if ok else '失败'}] 故障问句意图识别："
        f"VLAN不通是什么原因 -> {len(hits)} 条结果"
    )
    if not ok:
        failures += 1

    print()
    passed = total - failures
    print(f"结果：{passed}/{total} 项通过，{failures} 项失败")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(run())
