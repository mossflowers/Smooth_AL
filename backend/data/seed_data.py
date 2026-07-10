import os
import json
import random  # 引入随机模块
from sqlmodel import Session, select, SQLModel
from backend.core.database import engine, init_db
from backend.models import (
    Users, LearningMaterials, Items,
)
from backend.core.auth_utils import get_password_hash

# 1. 语法点与 5 维认知属性 (A1-A5) 对应表
GRAMMAR_DATA = [
    {"name": "A1非真实性识别", "a_vector": [1, 0, 0, 0, 0]},
    {"name": "A2时态回退逻辑", "a_vector": [1, 1, 0, 0, 0]},
    {"name": "A3命令语气逻辑", "a_vector": [0, 0, 1, 0, 0]},
    {"name": "A4固定句型触发", "a_vector": [1, 1, 0, 1, 0]},
    {"name": "A5主从句时态匹配", "a_vector": [1, 1, 0, 0, 1]},
]

pre_questions = []
post_questions = []

try:
    with open('pre_test_questions.json', 'r', encoding='utf-8') as f:
        pre_questions = json.load(f)
except FileNotFoundError:
    print(f"⚠️ 警告：找不到前测题目文件 pre_test_questions.json")

try:
    with open('post_test_questions.json', 'r', encoding='utf-8') as f:
        post_questions = json.load(f)
except FileNotFoundError:
    print(f"⚠️ 警告：找不到后测题目文件 post_test_questions.json")

# --- 修改处：分别打乱顺序 ---
random.shuffle(pre_questions)
random.shuffle(post_questions)


def shuffle_options(options_str: str) -> str:
    """辅助函数：打乱选项字符串的顺序"""
    options_list = options_str.split('|')
    random.shuffle(options_list)
    return '|'.join(options_list)


def read_md_file(filename: str) -> str:
    base_dir = os.path.dirname(os.path.abspath(__file__))
    filepath = os.path.join(base_dir, "", filename)
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        print(f"⚠️ 警告：找不到文件 {filepath}")
        return ""


def seed():
    init_db()

    from sqlalchemy import text
    with engine.connect() as conn:
        conn.execute(text("SET FOREIGN_KEY_CHECKS = 0;"))
        tables = [
            "answers", "items", "sessions", "useractivestatus", "learningmaterials",
            "users", "knowledgestate", "knowledgestatehistory", "chatlogs"
        ]
        for table in tables:
            conn.execute(text(f"DROP TABLE IF EXISTS {table};"))
        conn.execute(text("SET FOREIGN_KEY_CHECKS = 1;"))
        conn.commit()

    print("正在根据最新模型重建数据库表...")
    SQLModel.metadata.create_all(engine)

    with Session(engine) as session:
        print("正在创建测试用户...")
        user = Users(username="test_user", password=get_password_hash("123456"))
        session.add(user)
        session.flush()

        print("正在导入教学材料...")
        for i, g in enumerate(GRAMMAR_DATA):
            prefix = f"A{i + 1}"
            mat = LearningMaterials(
                material_title=g["name"],
                learning_order=i + 1,
                attribute_id=i + 1,
                grammar_point_id=i + 1,
                material=read_md_file(f"{prefix}_material.md") or f"### {g['name']} 教学内容",
                key_points_summary=read_md_file(f"{prefix}_summary.md") or f"### {g['name']} 重点总结"
            )
            session.add(mat)
        session.flush()

        # --- 分别插入前后测题目，并重置 item_number ---
        print(f"正在生成题目池（前测: {len(pre_questions)} 题, 后测: {len(post_questions)} 题）...")

        # 1. 处理前测题目 (Placement Test)
        for i, item_data in enumerate(pre_questions, 1):
            shuffled_options = shuffle_options(item_data.get('options', ""))
            p_item = Items(
                item_number=i,  # 使用 enumerate 提供的索引，实现从 1 开始的顺序编号
                item_type=item_data['item_type'],
                content=item_data['content'],
                options=shuffled_options,
                key=item_data['key'],
                test_type=item_data['test_type'],
                q_vector=item_data['q_vector'],
                grammar_points=item_data['grammar_points'],
                grammar_point_id=item_data['grammar_point_id'],
                score=item_data['score'],
                is_deleted=item_data.get('is_deleted', False)
            )
            session.add(p_item)

        # 2. 处理后测题目 (Session/Post Test)
        for i, item_data in enumerate(post_questions, 1):
            shuffled_options = shuffle_options(item_data.get('options', ""))
            p_item = Items(
                item_number=i,  # 独立计数，同样从 1 开始
                item_type=item_data['item_type'],
                content=item_data['content'],
                options=shuffled_options,
                key=item_data['key'],
                test_type=item_data['test_type'],
                q_vector=item_data['q_vector'],
                grammar_points=item_data['grammar_points'],
                grammar_point_id=item_data['grammar_point_id'],
                score=item_data['score'],
                is_deleted=item_data.get('is_deleted', False)
            )
            session.add(p_item)

        session.commit()
        print("\n 数据联调环境初始化完成！")
        print(f"前测题目已打乱并重新编号 (1-{len(pre_questions)})")
        print(f"后测题目已打乱并重新编号 (1-{len(post_questions)})")
        print(f"测试账号: test_user / 123456")


if __name__ == "__main__":
    seed()
