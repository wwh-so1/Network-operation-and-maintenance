#!/usr/bin/env python3
"""
网络运维工具手册 - 完整版本
包含完整的模型训练和诊断功能
"""

import streamlit as st
import pandas as pd
import numpy as np
import io
import tempfile
from datetime import datetime
import sys
import os

# 添加当前目录到路径
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

# 导入模型
try:
    from model import NetworkTroubleshootingModel

    MODEL_IMPORT_SUCCESS = True
except ImportError as e:
    MODEL_IMPORT_SUCCESS = False

# 页面配置
st.set_page_config(
    page_title="网络运维工具手册",
    page_icon="🔧",
    layout="wide",
    initial_sidebar_state="expanded"
)

# 初始化session state
if 'model' not in st.session_state:
    st.session_state.model = None
if 'df' not in st.session_state:
    st.session_state.df = None
if 'model_trained' not in st.session_state:
    st.session_state.model_trained = False
if 'training_log' not in st.session_state:
    st.session_state.training_log = ""

# 标题
st.title("🔧 网络运维工具手册 - 智能故障诊断系统")
st.markdown("---")

# 侧边栏
with st.sidebar:
    st.header("📊 控制面板")

    # 数据上传部分
    st.subheader("1. 数据导入")
    uploaded_file = st.file_uploader(
        "上传故障数据文件",
        type=['xlsx', 'xls', 'csv'],
        help="支持Excel和CSV格式，需包含：故障表现、可能原因、解决方案"
    )

    if uploaded_file is not None:
        try:
            # 读取文件
            if uploaded_file.name.endswith('.csv'):
                df = pd.read_csv(uploaded_file)
            else:
                df = pd.read_excel(uploaded_file)

            # 检查必要列
            required_cols = ['故障表现', '可能原因', '解决方案']
            missing_cols = [col for col in required_cols if col not in df.columns]

            if missing_cols:
                st.error(f"❌ 文件缺少以下列: {', '.join(missing_cols)}")
            else:
                # 数据清洗
                for col in required_cols:
                    df[col] = df[col].fillna('').astype(str)

                # 保存数据
                st.session_state.df = df
                st.success(f"✅ 成功加载 {len(df)} 条故障记录")

                # 显示数据统计
                with st.expander("📈 数据统计", expanded=True):
                    col1, col2 = st.columns(2)
                    with col1:
                        st.metric("总记录数", len(df))
                        st.metric("故障类型", df['故障表现'].nunique())
                    with col2:
                        # 计算平均长度
                        avg_len = df['故障表现'].apply(len).mean()
                        st.metric("平均长度", f"{avg_len:.0f}字")

                        # 数据质量
                        null_count = df.isnull().sum().sum()
                        quality = 100 - (null_count / df.size) * 100
                        st.metric("数据质量", f"{quality:.1f}%")

        except Exception as e:
            st.error(f"❌ 文件读取失败: {str(e)}")

    # 模型训练部分
    st.subheader("2. 模型训练")

    if not MODEL_IMPORT_SUCCESS:
        st.error("❌ 模型模块导入失败")
        st.info("请确保 model.py 文件存在且依赖已安装")
    elif st.session_state.df is None:
        st.info("📁 请先上传数据文件")
    else:
        # 训练参数设置
        with st.expander("⚙️ 训练参数", expanded=False):
            top_k = st.slider("返回结果数", 1, 10, 3)
            min_similarity = st.slider("相似度阈值", 0.0, 1.0, 0.1, 0.05)
            st.caption("相似度阈值越低，匹配结果越多")

        # 训练按钮
        if st.button("🚀 开始训练模型", type="primary", use_container_width=True):
            with st.spinner("正在训练模型，请稍候..."):
                try:
                    df = st.session_state.df

                    # 准备训练数据
                    faults = df['故障表现'].tolist()
                    causes = df['可能原因'].tolist()
                    solutions = df['解决方案'].tolist()

                    # 创建和训练模型
                    model = NetworkTroubleshootingModel()
                    success, message = model.train(faults, causes, solutions)

                    if success:
                        st.session_state.model = model
                        st.session_state.model_trained = True
                        st.session_state.training_log = message

                        # 显示训练结果
                        st.success("✅ 模型训练完成！")

                        # 显示模型信息
                        model_info = model.get_info()
                        with st.expander("📋 模型详情", expanded=True):
                            st.write(f"**训练样本数:** {model_info['num_samples']}")
                            st.write(f"**词汇表大小:** {model_info['vocab_size']}")
                            st.write(f"**平均故障描述长度:** {model_info['avg_fault_length']:.1f}字")
                            st.write(f"**模型状态:** 已训练 ✅")
                    else:
                        st.error(f"❌ {message}")

                except Exception as e:
                    st.error(f"❌ 训练过程出错: {str(e)}")

    # 模型管理部分
    if st.session_state.model_trained:
        st.subheader("3. 模型管理")

        col1, col2 = st.columns(2)

        with col1:
            if st.button("💾 保存模型", use_container_width=True):
                try:
                    # 保存模型到临时文件并提供下载
                    with tempfile.NamedTemporaryFile(delete=False, suffix='.pkl') as tmp:
                        model = st.session_state.model
                        success, message = model.save(tmp.name)

                        if success:
                            with open(tmp.name, 'rb') as f:
                                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                                st.download_button(
                                    label="📥 下载模型文件",
                                    data=f.read(),
                                    file_name=f"network_model_{timestamp}.pkl",
                                    mime="application/octet-stream",
                                    use_container_width=True
                                )
                except Exception as e:
                    st.error(f"保存失败: {str(e)}")

        with col2:
            uploaded_model = st.file_uploader(
                "上传已有模型",
                type=['pkl'],
                label_visibility="collapsed"
            )

            if uploaded_model is not None:
                try:
                    with tempfile.NamedTemporaryFile(delete=False, suffix='.pkl') as tmp:
                        tmp.write(uploaded_model.getvalue())
                        tmp.flush()

                        model = NetworkTroubleshootingModel()
                        success, message = model.load(tmp.name)

                        if success:
                            st.session_state.model = model
                            st.session_state.model_trained = True
                            st.success("✅ 模型加载成功！")
                        else:
                            st.error(f"❌ {message}")

                except Exception as e:
                    st.error(f"❌ 加载失败: {str(e)}")

    # 系统信息
    st.markdown("---")
    st.caption(f"🕒 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

# 主内容区
tab1, tab2, tab3 = st.tabs(["🎯 故障诊断", "📊 数据管理", "📖 系统说明"])

with tab1:
    st.header("智能故障诊断")

    if not st.session_state.model_trained:
        st.warning("⚠️ 请先上传数据并训练模型")
        st.info("""
        **使用流程：**
        1. **上传数据** - 在左侧上传包含故障记录的文件
        2. **训练模型** - 点击"开始训练模型"按钮
        3. **开始诊断** - 在此输入故障描述进行智能诊断

        **支持的文件格式：**
        - Excel (.xlsx, .xls)
        - CSV (.csv)

        **必需的数据列：**
        - 故障表现
        - 可能原因
        - 解决方案
        """)

        # 显示示例数据
        with st.expander("📝 示例数据格式", expanded=True):
            example_data = {
                '故障表现': [
                    '用户无法访问互联网，网络连接中断',
                    '网页加载缓慢，下载文件速度极慢',
                    '无线网络频繁断开，信号不稳定'
                ],
                '可能原因': [
                    '网络线路物理故障；路由器配置错误；DNS服务器无法解析',
                    '网络带宽不足；服务器负载过高；存在网络拥塞',
                    '无线信号干扰；设备兼容性问题；AP功率设置不当'
                ],
                '解决方案': [
                    '检查网线连接状态；重启路由器设备；更换DNS服务器地址',
                    '升级网络带宽套餐；优化服务器资源配置；实施流量控制策略',
                    '更换无线信道避免干扰；更新网卡驱动程序；调整AP发射功率'
                ]
            }
            st.dataframe(pd.DataFrame(example_data))

    else:
        # 诊断界面
        st.subheader("输入故障描述")

        # 使用表单收集输入
        with st.form("diagnosis_form"):
            query = st.text_area(
                "详细描述故障现象：",
                placeholder="例如：\n• 办公室网络完全中断，所有设备无法上网\n• 视频会议卡顿严重，语音断续\n• 远程桌面连接频繁断开",
                height=120,
                key="diagnosis_input"
            )

            # 参数设置
            col1, col2 = st.columns(2)
            with col1:
                top_k = st.slider("返回结果数", 1, 10, 3, key="diagnosis_top_k")
            with col2:
                min_sim = st.slider("相似度阈值", 0.0, 1.0, 0.1, 0.05, key="diagnosis_sim")

            # 提交按钮
            submitted = st.form_submit_button("🔍 开始智能诊断", type="primary")

        # 快速示例
        st.subheader("💡 快速示例")
        example_cols = st.columns(4)
        examples = [
            "网络无法连接",
            "网速非常慢",
            "无线信号弱",
            "远程访问失败"
        ]

        # 创建示例按钮
        example_clicked = None
        for i, example in enumerate(examples):
            with example_cols[i]:
                if st.button(example, key=f"example_{i}", use_container_width=True):
                    # 使用session state记录点击的示例
                    st.session_state.last_example = example
                    st.rerun()

        # 如果有示例被点击，更新输入
        if 'last_example' in st.session_state:
            query = st.session_state.last_example
            del st.session_state.last_example

        # 执行诊断
        if submitted and query:
            with st.spinner("🔍 正在分析故障，请稍候..."):
                try:
                    model = st.session_state.model
                    results = model.predict(query, top_k=top_k, min_similarity=min_sim)

                    if results:
                        st.success(f"✅ 找到 {len(results)} 个相关故障案例")

                        # 显示结果
                        for i, result in enumerate(results):
                            similarity = result['相似度']

                            with st.expander(
                                    f"案例 {i + 1} - 匹配度: {similarity:.1%}",
                                    expanded=(i == 0)
                            ):
                                # 两列布局
                                col_a, col_b = st.columns(2)

                                with col_a:
                                    st.markdown("**📋 故障表现**")
                                    st.info(result['故障表现'])

                                    st.markdown("**🔍 可能原因**")
                                    causes = str(result['可能原因']).replace('；', ';').split(';')
                                    for cause in causes:
                                        if cause.strip():
                                            st.markdown(f"• {cause.strip()}")

                                with col_b:
                                    st.markdown("**🛠️ 解决方案**")
                                    solutions = str(result['解决方案']).replace('；', ';').split(';')
                                    for solution in solutions:
                                        if solution.strip():
                                            st.markdown(f"✓ {solution.strip()}")

                                    # 相似度可视化
                                    st.progress(similarity)
                                    st.caption(f"匹配度: {similarity:.1%}")

                    else:
                        st.warning("⚠️ 未找到相关故障案例")
                        st.info("""
                        **💡 建议：**
                        1. 使用更具体的故障描述
                        2. 尝试不同的关键词组合
                        3. 降低相似度阈值重新尝试
                        4. 检查数据集中是否包含类似故障
                        """)

                except Exception as e:
                    st.error(f"❌ 诊断过程中出错: {str(e)}")

with tab2:
    st.header("数据管理与分析")

    if st.session_state.df is not None:
        df = st.session_state.df

        # 数据概览
        st.subheader("📈 数据概览")
        cols = st.columns(4)

        stats = [
            ("总记录数", len(df), ""),
            ("故障类型数", df['故障表现'].nunique(), ""),
            ("平均描述长度", f"{df['故障表现'].apply(len).mean():.0f}", "字"),
            ("数据完整率", f"{100 - (df.isnull().sum().sum() / df.size) * 100:.1f}", "%")
        ]

        for i, (title, value, unit) in enumerate(stats):
            with cols[i]:
                st.metric(title, f"{value}{unit}")

        # 数据表格
        st.subheader("📋 完整数据")
        st.dataframe(df, use_container_width=True, height=400)

        # 数据导出
        st.subheader("📤 数据导出")

        export_col1, export_col2 = st.columns(2)

        with export_col1:
            # CSV导出
            csv_data = df.to_csv(index=False, encoding='utf-8-sig').encode('utf-8-sig')
            st.download_button(
                label="📥 导出为CSV",
                data=csv_data,
                file_name="网络故障数据库.csv",
                mime="text/csv",
                use_container_width=True
            )

        with export_col2:
            # Excel导出
            try:
                output = io.BytesIO()
                with pd.ExcelWriter(output, engine='openpyxl') as writer:
                    df.to_excel(writer, index=False, sheet_name='故障数据')

                excel_data = output.getvalue()

                st.download_button(
                    label="📥 导出为Excel",
                    data=excel_data,
                    file_name="网络故障数据库.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    use_container_width=True
                )
            except Exception as e:
                st.error(f"❌ Excel导出失败: {str(e)}")

    else:
        st.info("📁 暂无数据，请先上传文件")

with tab3:
    st.header("📖 系统说明与帮助")

    st.markdown("""
    ## 网络运维工具手册 - 用户指南

    ### 🎯 系统简介

    本系统是一个基于机器学习的智能网络故障诊断工具，能够：
    - 自动学习历史故障数据模式
    - 智能匹配当前故障与历史案例
    - 提供精准的可能原因和解决方案
    - 支持数据管理和模型更新

    ### 📋 核心功能

    1. **智能模型训练**
       - 基于TF-IDF算法提取文本特征
       - 使用余弦相似度进行智能匹配
       - 支持模型保存和加载

    2. **故障诊断**
       - 输入自然语言故障描述
       - 实时返回匹配的历史案例
       - 显示相似度和详细解决方案

    3. **数据管理**
       - 支持Excel和CSV格式
       - 数据预览和统计分析
       - 多种格式导出

    ### ⚙️ 技术架构

    - **前端界面**: Streamlit
    - **机器学习**: Scikit-learn (TF-IDF + 余弦相似度)
    - **数据处理**: Pandas, NumPy
    - **模型持久化**: Joblib

    ### 💡 最佳实践

    1. **数据准备**
       - 确保数据质量，避免空值和异常
       - 故障描述要详细具体
       - 原因和解决方案要对应准确

    2. **模型训练**
       - 数据量建议至少10条以上
       - 定期更新数据并重新训练
       - 保存训练好的模型备用

    3. **故障诊断**
       - 使用具体的技术术语
       - 描述要尽可能详细
       - 参考匹配度评估结果可靠性

    ### 🔧 安装要求

    ```bash
    # 必需依赖
    pip install streamlit pandas scikit-learn openpyxl joblib

    # 可选依赖（用于更复杂的分析）
    pip install numpy matplotlib seaborn
    ```

    ### 📞 技术支持

    **遇到问题怎么办？**

    1. **数据问题**
       - 检查文件格式和编码
       - 确保包含必要的列
       - 验证数据质量

    2. **模型问题**
       - 确保有足够的数据量
       - 检查依赖包是否正确安装
       - 查看错误日志信息

    3. **使用问题**
       - 参考本使用说明
       - 尝试重新启动应用
       - 联系技术支持

    **联系方式：**
    - 📧 邮箱: support@network-ops.com
    - 📞 电话: 400-123-4567
    - 🕐 工作时间: 工作日 9:00-18:00

    ### 📄 版本信息

    - 版本: 2.0.0 (完整版)
    - 更新日期: 2024年
    - 开发者: 网络智能运维团队
    - 许可证: MIT
    """)

# 页脚
st.markdown("---")
footer_col1, footer_col2, footer_col3 = st.columns(3)

with footer_col1:
    st.caption("© 2024 网络智能运维系统")

with footer_col2:
    st.caption(f"版本 2.0 | 更新时间: {datetime.now().strftime('%Y-%m-%d')}")

with footer_col3:
    st.caption("🔧 专业网络故障诊断工具")

# 运行提示
st.sidebar.markdown("---")
st.sidebar.caption("💡 提示: 使用 `streamlit run main_complete.py` 启动")