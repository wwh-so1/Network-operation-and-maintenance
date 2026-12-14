"""
网络故障诊断模型 - 增加模糊匹配版本
使用TF-IDF + 模糊匹配进行智能诊断
"""

import pandas as pd
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
import re
import joblib
from typing import List, Dict, Tuple
import difflib  # 用于模糊匹配


class NetworkTroubleshootingModel:
    """网络故障诊断模型"""

    def __init__(self):
        """初始化模型"""
        # 使用TF-IDF向量化器
        self.vectorizer = TfidfVectorizer(
            max_features=1500,
            min_df=1,
            max_df=0.9,
            token_pattern=r'(?u)\b\w+\b',
            ngram_range=(1, 2),
            stop_words=None
        )
        self.fault_vectors = None
        self.fault_descriptions = []
        self.causes = []
        self.solutions = []
        self.is_trained = False

        # 模糊匹配阈值
        self.fuzzy_threshold = 0.6

    def preprocess_text(self, text: str) -> str:
        """
        预处理文本

        Args:
            text: 原始文本

        Returns:
            处理后的文本
        """
        if not isinstance(text, str):
            return ""

        # 移除特殊字符，保留中文和基本标点
        text = re.sub(r'[^\w\s\u4e00-\u9fff，。；：！？、]', ' ', text)
        # 合并多个空格
        text = re.sub(r'\s+', ' ', text).strip()

        return text.lower()  # 转换为小写方便匹配

    def train(self, fault_list: List[str], cause_list: List[str], solution_list: List[str]) -> Tuple[bool, str]:
        """
        训练模型

        Args:
            fault_list: 故障描述列表
            cause_list: 原因列表
            solution_list: 解决方案列表

        Returns:
            (是否成功, 消息)
        """
        try:
            # 验证数据
            if len(fault_list) == 0:
                return False, "错误：故障数据为空"

            if len(fault_list) != len(cause_list) or len(fault_list) != len(solution_list):
                return False, "错误：数据长度不一致"

            # 预处理故障描述
            processed_faults = []
            valid_indices = []

            for i, fault in enumerate(fault_list):
                processed = self.preprocess_text(fault)
                if processed and len(processed.strip()) > 0:
                    processed_faults.append(processed)
                    valid_indices.append(i)

            if len(processed_faults) < 3:
                return False, "错误：有效故障描述太少（至少需要3条）"

            # 保存有效数据
            self.fault_descriptions = [fault_list[i] for i in valid_indices]
            self.causes = [cause_list[i] for i in valid_indices]
            self.solutions = [solution_list[i] for i in valid_indices]

            # 训练TF-IDF模型
            self.fault_vectors = self.vectorizer.fit_transform(processed_faults)
            self.is_trained = True

            # 计算训练信息
            vocab_size = len(self.vectorizer.vocabulary_) if hasattr(self.vectorizer, 'vocabulary_') else 0

            return True, f"✅ 模型训练成功！\n- 训练样本: {len(self.fault_descriptions)} 条\n- 词汇表大小: {vocab_size} 词"

        except Exception as e:
            return False, f"❌ 模型训练失败: {str(e)}"

    def fuzzy_match(self, query: str, text: str) -> float:
        """
        计算模糊匹配得分

        Args:
            query: 查询文本
            text: 目标文本

        Returns:
            匹配得分 (0-1)
        """
        # 使用difflib进行序列匹配
        return difflib.SequenceMatcher(None, query.lower(), text.lower()).ratio()

    def keyword_match(self, query: str, text: str) -> float:
        """
        计算关键词匹配得分

        Args:
            query: 查询文本
            text: 目标文本

        Returns:
            匹配得分 (0-1)
        """
        query_words = set(query.lower().split())
        text_words = set(text.lower().split())

        if not query_words:
            return 0.0

        # 计算Jaccard相似度
        intersection = query_words.intersection(text_words)
        union = query_words.union(text_words)

        if not union:
            return 0.0

        return len(intersection) / len(union)

    def hybrid_predict(self, query: str, top_k: int = 3, use_fuzzy: bool = True) -> List[Dict]:
        """
        混合预测：TF-IDF + 模糊匹配

        Args:
            query: 查询文本
            top_k: 返回前K个结果
            use_fuzzy: 是否使用模糊匹配

        Returns:
            预测结果列表
        """
        if not self.is_trained:
            return []

        try:
            processed_query = self.preprocess_text(query)
            if not processed_query or len(processed_query.strip()) == 0:
                return []

            results = []

            # 1. 先使用TF-IDF进行精确匹配
            query_vector = self.vectorizer.transform([processed_query])
            tfidf_similarities = cosine_similarity(query_vector, self.fault_vectors).flatten()

            # 2. 如果有模糊匹配需求，计算模糊匹配得分
            if use_fuzzy:
                for i, fault_desc in enumerate(self.fault_descriptions):
                    # 计算TF-IDF相似度
                    tfidf_score = tfidf_similarities[i]

                    # 计算模糊匹配得分
                    fuzzy_score = self.fuzzy_match(query, fault_desc)

                    # 计算关键词匹配得分
                    keyword_score = self.keyword_match(query, fault_desc)

                    # 综合得分（权重可调）
                    combined_score = (
                            tfidf_score * 0.5 +
                            fuzzy_score * 0.3 +
                            keyword_score * 0.2
                    )

                    if combined_score > 0.1:  # 阈值
                        results.append({
                            '故障表现': fault_desc,
                            '可能原因': self.causes[i],
                            '解决方案': self.solutions[i],
                            '相似度': float(combined_score),
                            'tfidf_score': float(tfidf_score),
                            'fuzzy_score': float(fuzzy_score),
                            'keyword_score': float(keyword_score),
                            '匹配类型': '混合匹配'
                        })
            else:
                # 仅使用TF-IDF
                for i, score in enumerate(tfidf_similarities):
                    if score > 0.1:
                        results.append({
                            '故障表现': self.fault_descriptions[i],
                            '可能原因': self.causes[i],
                            '解决方案': self.solutions[i],
                            '相似度': float(score),
                            '匹配类型': 'TF-IDF匹配'
                        })

            # 按相似度排序
            results.sort(key=lambda x: x['相似度'], reverse=True)

            # 返回前top_k个结果
            return results[:top_k]

        except Exception as e:
            return []

    def predict(self, query: str, top_k: int = 3, min_similarity: float = 0.1,
                use_fuzzy: bool = True) -> List[Dict]:
        """
        预测故障原因和解决方案（主函数）

        Args:
            query: 查询文本
            top_k: 返回前K个结果
            min_similarity: 最小相似度阈值
            use_fuzzy: 是否使用模糊匹配

        Returns:
            预测结果列表
        """
        # 调用混合预测
        results = self.hybrid_predict(query, top_k * 2, use_fuzzy)  # 获取更多结果进行过滤

        # 过滤低于阈值的
        filtered_results = [r for r in results if r['相似度'] >= min_similarity]

        # 返回前top_k个
        return filtered_results[:top_k]

    def save(self, filepath: str) -> Tuple[bool, str]:
        """
        保存模型到文件
        """
        try:
            model_data = {
                'vectorizer': self.vectorizer,
                'fault_vectors': self.fault_vectors,
                'fault_descriptions': self.fault_descriptions,
                'causes': self.causes,
                'solutions': self.solutions,
                'is_trained': self.is_trained
            }
            joblib.dump(model_data, filepath)
            return True, f"✅ 模型已保存到: {filepath}"
        except Exception as e:
            return False, f"❌ 保存失败: {str(e)}"

    def load(self, filepath: str) -> Tuple[bool, str]:
        """
        从文件加载模型
        """
        try:
            model_data = joblib.load(filepath)
            self.vectorizer = model_data['vectorizer']
            self.fault_vectors = model_data['fault_vectors']
            self.fault_descriptions = model_data['fault_descriptions']
            self.causes = model_data['causes']
            self.solutions = model_data['solutions']
            self.is_trained = model_data['is_trained']

            return True, f"✅ 模型加载成功，共 {len(self.fault_descriptions)} 条数据"
        except Exception as e:
            return False, f"❌ 加载失败: {str(e)}"

    def get_info(self) -> Dict:
        """
        获取模型信息
        """
        return {
            'is_trained': self.is_trained,
            'num_samples': len(self.fault_descriptions),
            'vocab_size': len(self.vectorizer.vocabulary_) if hasattr(self.vectorizer, 'vocabulary_') else 0,
            'fuzzy_enabled': True
        }