# 只负责连接数据库（创建 engine 和 session）

from sqlmodel import SQLModel, create_engine, Session, text
from dotenv import load_dotenv
import os

load_dotenv()  # 加载.env的环境变量

DB_USER = os.getenv('DB_USER')
DB_PASS = os.getenv('DB_PASS')
DB_HOST = os.getenv('DB_HOST')
DB_NAME = os.getenv('DB_NAME')

# 腾讯云 MySQL 通常需要指定 charset=utf8mb4 来支持 emoji
DATABASE_URL = f'mysql+pymysql://{DB_USER}:{DB_PASS}@{DB_HOST}:3306/{DB_NAME}?charset=utf8mb4'

# 创建引擎
# echo=True 会在控制台打印生成的 SQL 语句，方便调试
engine = create_engine(DATABASE_URL, echo=True)


def get_session():
    """获取数据库会话的生成器"""
    with Session(engine) as session:
        yield session


def init_db():
    """初始化数据库：创建库（如果不存在）并创建所有表"""

    # 1. 临时连接到系统库，确保目标数据库存在
    temp_url = f'mysql+pymysql://{DB_USER}:{DB_PASS}@{DB_HOST}:3306/'
    temp_engine = create_engine(temp_url)
    with temp_engine.connect() as conn:
        # text 是执行命令用的，而 Text / TEXT 是定义表结构用的
        conn.execute(text(f'CREATE DATABASE IF NOT EXISTS {DB_NAME} CHARACTER SET utf8mb4'))
        print(f'{DB_NAME} is existed.')

    # 2. 创建所有定义的表
    # 导入models是为了确保SQLModel知道有哪些表要建
    from backend import models
    SQLModel.metadata.create_all(engine)
    # 上面命令的逻辑是 “如果没有这张表，就建表；如果有，就跳过”。但是，它无法处理“字段修改”。
    # 如：你已经建好了Student表，现在想增加一个email字段。如果只运行create_all，它什么都不会做，因为表已经存在了。
    # 你必须手动删表重来（数据会丢），或者使用数据库迁移工具。


if __name__ == "__main__":
    # 执行初始化
    init_db()
