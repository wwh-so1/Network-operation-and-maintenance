#!/usr/bin/env python3
"""
一键启动脚本
"""

import os
import sys
import subprocess


def check_dependencies():
    """检查并安装依赖"""
    print("正在检查依赖包...")
    print("-" * 40)

    requirements = [
        'streamlit',
        'pandas',
        'scikit-learn',
        'openpyxl',
        'joblib',
        'numpy'
    ]

    for package in requirements:
        try:
            __import__(package)
            print(f"✅ {package:15} 已安装")
        except ImportError:
            print(f"❌ {package:15} 未安装，正在安装...")
            try:
                subprocess.check_call([sys.executable, '-m', 'pip', 'install', package])
                print(f"✅ {package:15} 安装完成")
            except:
                print(f"⚠️  {package:15} 安装失败，请手动安装")

    print("-" * 40)


def main():
    print("=" * 60)
    print("      网络运维工具手册 - 智能故障诊断系统")
    print("=" * 60)
    print()

    # 检查依赖
    check_dependencies()

    # 确定主文件
    main_files = ['main_complete.py', 'main.py']
    main_file = None

    for file in main_files:
        if os.path.exists(file):
            main_file = file
            break

    if not main_file:
        print("❌ 错误: 找不到主程序文件")
        print("请确保 main_complete.py 或 main.py 存在")
        return 1

    print(f"📄 主程序: {main_file}")
    print()
    print("🚀 正在启动应用...")
    print("请稍候，应用将在浏览器中打开")
    print("访问地址: http://localhost:8501")
    print("按 Ctrl+C 停止应用")
    print("-" * 60)

    try:
        # 启动Streamlit
        cmd = [sys.executable, '-m', 'streamlit', 'run', main_file, '--server.port', '8501']
        subprocess.run(cmd)
    except KeyboardInterrupt:
        print("\n👋 应用已停止")
    except Exception as e:
        print(f"❌ 启动失败: {e}")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())