# -*- coding: utf-8 -*-
"""故障智能诊断引擎。

算法思路：
1. 中文文本预处理：全角转半角、小写、去除标点；
2. 同义词扩展：把“wifi / 上不了网 / 获取不到IP”等口语化描述映射为知识库术语；
3. TF-IDF 向量化：使用字符级 1-3 gram，避免中文分词依赖，计算余弦相似度；
4. 模糊匹配：使用 difflib 序列相似度，对标题、常见描述和故障现象取最大值；
5. 关键词匹配：基于网络运维术语表，计算查询词在案例中的加权覆盖率；
6. 综合打分：TF-IDF 0.62 + 模糊匹配 0.20 + 关键词 0.18（可关闭模糊匹配）。

最终按综合相似度降序返回，供界面展示原因、排查思路与解决方案。
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Dict, List, Sequence

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from knowledge_base import KnowledgeBase

# 综合得分权重（开启模糊匹配时）
WEIGHT_TFIDF = 0.62
WEIGHT_FUZZY = 0.20
WEIGHT_KEYWORD = 0.18
# 关闭模糊匹配时的权重
WEIGHT_TFIDF_NO_FUZZY = 0.78
WEIGHT_KEYWORD_NO_FUZZY = 0.22
DEFAULT_MIN_SCORE = 0.12
CONCEPT_QUERY_MARKERS = (
    "是什么",
    "什么是",
    "工作原理",
    "怎么工作",
    "有什么作用",
)
PROCUREMENT_QUERY_MARKERS = (
    "多少钱",
    "买什么",
    "怎么摆放",
    "怎么选",
    "哪个品牌好",
    "颜色",
)
NON_FAULT_SCENARIO_MARKERS = (
    "更换墨盒",
    "重装系统",
    "没有纸",
    "空调",
    "午饭",
    "周报",
    "忘记开机密码",
    "硬盘空间不足",
    "显示器没有信号",
    "数据库连接池",
    "页面颜色",
)
FAULT_SIGNAL_MARKERS = (
    "不通",
    "不能",
    "无法",
    "打不开",
    "失败",
    "错误",
    "异常",
    "故障",
    "断网",
    "掉线",
    "慢",
    "丢包",
    "超时",
    "冲突",
    "告警",
    "不上",
    "中断",
    "无响应",
    "不可用",
    "不亮",
    "宕机",
    "崩溃",
    "问题",
)

# 同义词扩展：canonical 为知识库中的规范术语，aliases 为用户常见说法
SYNONYM_GROUPS: Sequence[tuple] = (
    ("无线", ("wifi", "wi-fi", "wlan", "无线网", "无线信号")),
    ("无法上网", ("断网", "网络中断", "上不了网", "不能上网", "无法上网", "上不去网",
                  "连不上网", "没网", "网络不通")),
    ("掉线", ("掉线", "断线", "断开连接", "频繁断开", "闪断", "总掉线", "老是掉线")),
    ("速度慢", ("很慢", "缓慢", "变慢", "网速慢", "上网慢", "卡顿", "转圈")),
    ("延迟", ("延迟", "时延", "延时", "抖动", "ping值高")),
    ("丢包", ("丢包", "掉包", "丢数据包", "丢报文")),
    ("环路", ("环路", "广播风暴", "网络风暴", "loop")),
    ("获取不到IP", ("获取不到ip", "获取不了ip", "拿不到ip", "没有ip", "获取不到地址",
                    "获取不了地址", "自动私有地址", "169.254")),
    ("解析失败", ("解析失败", "解析不了", "打不开网页", "网页打不开", "找不到服务器",
                  "nxdomain", "域名无法解析")),
    ("解析慢", ("解析慢", "解析很慢", "解析超时")),
    ("登录失败", ("登录不上", "登不上", "登录失败", "密码错误", "忘记密码")),
    ("vpn", ("vpn", "虚拟专用网", "远程接入")),
    ("隧道", ("隧道", "tunnel", "ipsec", "gre")),
    ("双工", ("双工", "duplex")),
    ("光模块", ("光模块", "光衰", "光纤", "光功率")),
    ("打印机", ("打印机", "打印不了", "脱机", "打印队列")),
    ("会议", ("视频会议", "语音会议", "腾讯会议", "teams", "zoom", "会议")),
    ("ip电话", ("ip电话", "话机", "sip", "分机")),
    ("加域", ("加域", "加入域", "加不了域", "加入不了域", "无法加入域", "域控", "域控制器", "ad域")),
    ("证书", ("证书", "ssl", "https证书")),
    ("病毒", ("病毒", "勒索", "勒索软件", "木马", "中招")),
    ("监控", ("监控", "大屏", "告警")),
    ("出口", ("上不了外网", "访问不了外网", "外网不通", "无法访问互联网", "出口")),
    ("配置变更", ("变更", "割接", "升级后", "改造后", "配置修改")),
    ("地址池", ("地址池", "池满", "池耗尽", "没有地址")),
    ("私接", ("私接", "私自接", "小路由器")),
    ("认证", ("认证", "802.1x", "portal", "radius")),
    ("服务器", ("服务器", "业务系统", "应用系统")),
    ("存储", ("存储", "san", "nas", "iscsi")),
)

# 网络运维领域术语表：用于关键词加权匹配与可解释输出
DOMAIN_TERMS: Sequence[str] = (
    # 二层与接入
    "vlan", "trunk", "svi", "native vlan", "802.1q", "stp", "mstp", "rstp", "bpdu",
    "portfast", "root guard", "lacp", "链路聚合", "聚合", "arp", "mac地址", "mac漂移",
    "dai", "dhcp snooping", "端口安全", "err-disabled", "广播风暴", "环路",
    "端口", "交换机", "接入交换机", "网关", "网关mac",
    # 地址与解析
    "dhcp", "dhcp中继", "helper-address", "地址池", "租约", "169.254", "ip冲突",
    "dns", "域名", "解析", "劫持", "污染", "hosts", "srv记录",
    # 路由
    "ospf", "bgp", "eigrp", "邻居", "area", "路由", "静态路由", "默认路由",
    "路由环路", "重分发", "管理距离", "浮动路由", "traceroute", "tracert", "路由表",
    # 无线
    "无线", "wifi", "wi-fi", "wlan", "ssid", "ap", "ac", "信道", "干扰", "漫游",
    "信号", "信号弱", "覆盖", "802.1x", "portal", "radius", "访客", "带机量",
    # 安全与边界
    "防火墙", "策略", "acl", "nat", "vpn", "ipsec", "ike", "ssl vpn", "隧道",
    "感兴趣流", "预共享密钥", "加密", "证书", "暴力破解", "端口扫描", "ips", "ids",
    "病毒", "勒索", "钓鱼", "误报", "暴露面",
    # 链路与质量
    "mtu", "分片", "mss", "pmtud", "ping", "丢包", "时延", "延迟", "抖动",
    "卡顿", "拥塞", "带宽", "qos", "光模块", "光纤", "crc", "双工", "速率",
    "自协商", "late collisions", "错误计数", "大包", "小包", "速度慢",
    # 出口与运营商
    "出口", "运营商", "线路故障", "路由黑洞", "带宽不足", "双线冗余",
    # 设备与高可用
    "cpu", "内存", "性能", "日志", "备份", "配置丢失", "startup-config", "ntp",
    "时间同步", "hsrp", "vrrp", "虚拟ip", "双主", "track", "aaa", "认证失败",
    # 服务器与数据中心
    "服务器", "存储", "san", "nas", "smb", "iscsi", "raid", "多路径", "pxe",
    "tftp", "负载均衡", "健康检查", "502", "虚拟机",
    # 办公终端
    "打印机", "打印", "扫描", "扫描仪", "spooler", "语音", "视频", "会议",
    "sip", "ip电话", "voip", "加域", "域控", "kerberos", "会议室", "投屏",
    # 运维管理
    "监控", "告警", "大屏", "snmp", "变更", "回滚", "割接", "巡检",
    # 常见症状
    "上不了网", "无法上网", "不能上网", "断网", "掉线", "不通", "获取不到ip",
    "网络慢", "上网慢", "网速慢", "访问慢", "超时", "无响应", "频繁断开",
)


def normalize_text(text: str) -> str:
    """全角转半角、小写、合并空白，保留中文、字母、数字与空格。"""
    if text is None:
        return ""
    text = unicodedata.normalize("NFKC", str(text)).lower()
    text = re.sub(r"[^\u4e00-\u9fff0-9a-z\s]", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def expand_query(text: str) -> str:
    """在原始查询后追加同义词规范术语，提升召回率。"""
    raw = unicodedata.normalize("NFKC", str(text)).lower()
    additions: List[str] = []
    for canonical, aliases in SYNONYM_GROUPS:
        if any(alias in raw for alias in aliases):
            additions.append(canonical)
    base = normalize_text(raw)
    extra = normalize_text(" ".join(additions))
    return (base + " " + extra).strip()


def extract_terms(text: str, extra_terms: Sequence[str] = ()) -> set:
    """从文本中抽取命中的领域术语（含案例标签）。"""
    normalized = normalize_text(text)
    terms = {term for term in DOMAIN_TERMS if term in normalized}
    for term in extra_terms:
        if normalize_text(term) and normalize_text(term) in normalized:
            terms.add(term)
    return terms


def _term_specificity(df_ratio: float) -> float:
    """按术语在知识库中的出现比例计算具体性权重，抑制泛化词。"""
    if df_ratio <= 0.08:
        return 1.0
    if df_ratio <= 0.18:
        return 0.8
    if df_ratio <= 0.30:
        return 0.45
    return 0.18


@dataclass
class DiagnosisHit:
    """单条诊断结果。"""

    case: Dict
    score: float
    tfidf_score: float
    fuzzy_score: float
    keyword_score: float
    matched_terms: List[str] = field(default_factory=list)


class DiagnosisEngine:
    """基于 TF-IDF 与模糊匹配的故障诊断引擎。"""

    def __init__(self, knowledge_base: KnowledgeBase):
        self.knowledge_base = knowledge_base
        self.cases = list(knowledge_base.iter_cases())
        self._documents = [knowledge_base.case_search_text(case) for case in self.cases]
        self._normalized_documents = [normalize_text(doc) for doc in self._documents]

        self.vectorizer = TfidfVectorizer(
            analyzer="char",
            ngram_range=(1, 3),
            sublinear_tf=True,
            min_df=1,
            max_features=80000,
        )
        self.matrix = self.vectorizer.fit_transform(self._normalized_documents)
        self._case_terms = [
            extract_terms(doc, case.get("tags", []))
            for doc, case in zip(self._documents, self.cases)
        ]
        # 统计术语文档频率，用于降低“交换机”“网络”等泛化词的权重
        self._term_df: Dict[str, int] = {}
        for terms in self._case_terms:
            for term in terms:
                self._term_df[term] = self._term_df.get(term, 0) + 1

    # ---------- 内部计算 ----------
    def _fuzzy_score(self, query: str, case: Dict) -> float:
        candidates = [case["title"], *case.get("symptoms", []), case["phenomenon"]]
        best = 0.0
        for candidate in candidates:
            normalized = normalize_text(candidate)
            if not normalized:
                continue
            ratio = difflib.SequenceMatcher(None, query, normalized, autojunk=False).ratio()
            if ratio > best:
                best = ratio
        return best

    def _keyword_score(self, query_terms: set, case_terms: set) -> float:
        """按术语长度与具体性加权的查询覆盖率。

        分母使用查询词字符总长，泛化词的具体性系数较低，
        因此“只有交换机”这类查询不会获得很高的关键词得分。
        """
        if not query_terms:
            return 0.0
        total_chars = sum(len(term) for term in query_terms)
        if total_chars == 0:
            return 0.0
        matched_weight = 0.0
        for term in query_terms & case_terms:
            df_ratio = self._term_df.get(term, 0) / max(1, len(self.cases))
            matched_weight += len(term) * _term_specificity(df_ratio)
        return min(1.0, matched_weight / total_chars)

    # ---------- 对外接口 ----------
    def engine_info(self) -> Dict:
        return {
            "case_count": len(self.cases),
            "category_count": self.knowledge_base.category_count,
            "vocab_size": len(self.vectorizer.vocabulary_),
            "ngram_range": self.vectorizer.ngram_range,
            "synonym_groups": len(SYNONYM_GROUPS),
            "domain_terms": len(DOMAIN_TERMS),
        }

    def diagnose(
        self,
        query: str,
        top_k: int = 5,
        min_score: float = DEFAULT_MIN_SCORE,
        use_fuzzy: bool = True,
    ) -> List[DiagnosisHit]:
        """根据故障描述返回按综合相似度排序的案例列表。

        Args:
            query: 用户输入的故障现象，支持自然语言与口语化描述。
            top_k: 返回结果数量。
            min_score: 综合相似度阈值，低于阈值的候选不返回。
            use_fuzzy: 是否启用 difflib 模糊匹配。
        """
        if not str(query or "").strip():
            return []

        normalized_query = normalize_text(query)
        if len(normalized_query) < 2:
            return []

        expanded_query = expand_query(query)
        raw_query = unicodedata.normalize("NFKC", str(query)).lower()
        if any(marker in raw_query for marker in NON_FAULT_SCENARIO_MARKERS):
            return []
        has_fault_signal = any(
            marker in raw_query for marker in FAULT_SIGNAL_MARKERS
        )
        if not has_fault_signal and any(
            marker in raw_query
            for marker in (*CONCEPT_QUERY_MARKERS, *PROCUREMENT_QUERY_MARKERS)
        ):
            return []
        query_terms = extract_terms(expanded_query)
        if len(normalized_query) < 6 and not query_terms:
            return []
        query_vector = self.vectorizer.transform([expanded_query])
        tfidf_scores = cosine_similarity(query_vector, self.matrix).ravel()

        hits: List[DiagnosisHit] = []
        for index, case in enumerate(self.cases):
            tfidf_score = float(tfidf_scores[index])
            fuzzy_score = self._fuzzy_score(normalized_query, case) if use_fuzzy else 0.0
            keyword_score = self._keyword_score(query_terms, self._case_terms[index])

            if use_fuzzy:
                score = (
                    WEIGHT_TFIDF * tfidf_score
                    + WEIGHT_FUZZY * fuzzy_score
                    + WEIGHT_KEYWORD * keyword_score
                )
            else:
                score = (
                    WEIGHT_TFIDF_NO_FUZZY * tfidf_score
                    + WEIGHT_KEYWORD_NO_FUZZY * keyword_score
                )

            if score < min_score:
                continue

            matched = sorted(
                query_terms & self._case_terms[index],
                key=lambda term: (-len(term), term),
            )[:8]
            hits.append(DiagnosisHit(
                case=case,
                score=score,
                tfidf_score=tfidf_score,
                fuzzy_score=fuzzy_score,
                keyword_score=keyword_score,
                matched_terms=matched,
            ))

        hits.sort(key=lambda hit: hit.score, reverse=True)
        return hits[:top_k]
