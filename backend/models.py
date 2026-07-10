# 只负责定义数据结构
from enum import IntEnum
from sqlmodel import Field, SQLModel, Column, JSON, Text, text, UniqueConstraint
from datetime import datetime


class ItemType(IntEnum):
    MULTIPLE_CHOICE = 1
    FILL_BLANK = 2


class TestType(IntEnum):
    PRE_TEST = 1
    EXERCISE = 2
    REVIEW = 3
    POST_TEST = 4


class Users(SQLModel, table=True):
    # # 表名，如果不指定则使用类名的小写形式
    # __tablename__ = "users"
    __table_args__ = {"extend_existing": True}  # 依然保留这个

    id: int | None = Field(default=None, primary_key=True)
    username: str = Field(unique=True)
    password: str = Field(max_length=128)  # 必须hashed
    create_time: datetime = Field(
        default=None,
        sa_column_kwargs={
            'server_default': text('CURRENT_TIMESTAMP'),  # 当插入新记录时，如果不指定该字段，数据库会自动填充当前时间
            'nullable': False  # 但在实际数据库中，由于设置了 nullable=False，它实际上不会为 NULL
        }
    )


class Sessions(SQLModel, table=True):
    __table_args__ = {"extend_existing": True}
    session_id: int = Field(primary_key=True, index=True)
    user_id: int = Field(foreign_key='users.id', ondelete='CASCADE', index=True)
    material_id: int = Field(foreign_key='learningmaterials.material_id')  # 为了方便后续分析
    test_type: int
    ## target_grammar: str | None = None   # 本轮重点练习的语法点
    student_profile: dict | None = Field(default=None, sa_column=Column(JSON))
    target_grammar_id: int = Field(default=0)  # 本轮重点练习的语法点
    n_items: int  # 本轮题数 5
    n_correct: int = Field(default=0)  # 答对题数  轮次结束后更新
    is_finished: bool = Field(default=False)  # 判断本session是否已经结束
    create_time: datetime = Field(
        sa_column_kwargs={'server_default': text('CURRENT_TIMESTAMP'), 'nullable': False}
    )


class Items(SQLModel, table=True):
    __table_args__ = {"extend_existing": True}
    item_id: int | None = Field(default=None, primary_key=True, index=True)
    item_number: int
    item_type: int  # 单选题，填空题
    content: str = Field(sa_column=Column(Text))  # 若是选择题
    hint_word: str | None = Field(default=None)
    options: str | None = Field(default=None, sa_column=Column(Text))  # 形式如：would|will|were
    n_options: int = Field(default=0)  # 在插入表的时候就要计算，免得每次算知识状态都要split一次
    key: str = Field(default=None, sa_column=Column(Text))  # 答案
    test_type: int  # pre-test, exercise, review, post-test
    q_vector: list[int] = Field(sa_column=Column(JSON))
    grammar_points: list[int] = Field(sa_column=Column(JSON))  # 和q_vector一样的是向量
    grammar_point_id: int
    score: int  # 前端界面，答对题目的得分
    session_id: int | None = Field(default=None, index=True)  # user_id_round  round初始为0，每生成一轮+1
    is_deleted: bool
    create_time: datetime = Field(
        default=None,
        sa_column_kwargs={
            'server_default': text('CURRENT_TIMESTAMP'),
            'nullable': False
        }
    )


class Answers(SQLModel, table=True):
    __table_args__ = {"extend_existing": True}
    answer_id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key='users.id', ondelete='CASCADE', index=True)
    item_id: int
    item_number: int  # 题号
    session_id: int = Field(foreign_key='sessions.session_id', ondelete='CASCADE', index=True)  # 建索引方便查询某一轮的所有答案
    answer: str
    correct: bool
    response_time: float
    feedback: str | None = Field(default=None, sa_column=Column(Text))  # 存储 LLM 针对该错题的解析
    create_time: datetime = Field(
        default=None,
        sa_column_kwargs={
            'server_default': text('CURRENT_TIMESTAMP'),
            'nullable': False
        }
    )

    # 定义复合唯一约束
    # 这种约束能确保同一个 Session 中，同一个题号只能有一条答题记录，从而防止前端重复提交或逻辑错误导致的脏数据。
    __table_args__ = (
        UniqueConstraint("session_id", "item_number", name="uq_session_item"),
    )


class KnowledgeState(SQLModel, table=True):
    __table_args__ = {"extend_existing": True}
    state_id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key='users.id', ondelete='CASCADE', index=True)
    state_vector: list[int] = Field(sa_column=Column(JSON))   # 每完成一个session再更新state
    grammar_vector: list[int] = Field(sa_column=Column(JSON))  #
    mastery_probs: list[float] = Field(sa_column=Column(JSON))   # 1 - (distance / num_items)
    mastery_level: int   # 根据state_vector来判定，比如掌握了多少个skills就是什么level

    # --- 必须添加的追踪器字段 ---
    # 记录当前的连续正确计数，用于下一次诊断时恢复 Tracker 状态
    counters: list[int] = Field(sa_column=Column(JSON), default=[0, 0, 0, 0, 0])
    # 记录当前真正“通关”的状态，用于权重计算和推荐
    mastered_status: list[bool] = Field(sa_column=Column(JSON), default=[False, False, False, False, False])

    distance: float
    total_score: int = Field(default=0)   # 前端界面的总分
    # history_weight: float  # 0.3~0.6 history_weight * Probs_old + (1 - history_weight) * Probs_new
    update_time: datetime = Field(
        default=None,
        sa_column_kwargs={
            'server_default': text('CURRENT_TIMESTAMP'),
            'onupdate': text('CURRENT_TIMESTAMP'),   # 更新时自动设置
            'nullable': False
        }
    )


class KnowledgeStateHistory(SQLModel, table=True):
    __table_args__ = {"extend_existing": True}
    history_id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key='users.id', ondelete="CASCADE")  # 删除用户时，自动删除相关历史记录
    state_vector: list[int] = Field(sa_column=Column(JSON))  # 和q_vector一样的vector。
    grammar_vector: list[int] = Field(sa_column=Column(JSON))  # 同上，但记录的是掌握的语法点
    mastery_probs: list[float] = Field(sa_column=Column(JSON))
    mastery_level: int

    # --- 必须添加的追踪器字段 ---
    # 记录当前的连续正确计数，用于下一次诊断时恢复 Tracker 状态
    counters: list[int] = Field(sa_column=Column(JSON), default=[0, 0, 0, 0, 0])
    # 记录当前真正“通关”的状态，用于权重计算和推荐
    mastered_status: list[bool] = Field(sa_column=Column(JSON), default=[False, False, False, False, False])

    # history_weight: float    # 0.3~0.6 history_weight * Probs_old + (1 - history_weight) * Probs_new
    create_time: datetime = Field(
        default=None,
        sa_column_kwargs={
            'server_default': text('CURRENT_TIMESTAMP'),
            'nullable': False
        }
    )


class LearningMaterials(SQLModel, table=True):
    __table_args__ = {"extend_existing": True}
    material_id: int | None = Field(default=None, primary_key=True)
    material_title: str
    learning_order: int = Field(index=True)  # 学习顺序
    attribute_id: int
    grammar_point_id: int
    material: str = Field(sa_column=Column(Text))
    key_points_summary: str = Field(sa_column=Column(Text))
    create_time: datetime = Field(
        sa_column_kwargs={'server_default': text('CURRENT_TIMESTAMP')}
    )


class UserActiveStatus(SQLModel, table=True):
    __table_args__ = {"extend_existing": True}
    user_id: int = Field(primary_key=True, foreign_key="users.id")

    # 当前状态类型：1.'PLACEMENT' (摸底), 2.'LEARNING' (学习), 3.'EXERCISING' (练习), 4.'FINAL' (后测)
    current_stage: str = Field(default='PLACEMENT')
    current_grammar_id: int | None  # = Field(foreign_key='learningmaterials.grammar_point_id')

    # 关联 ID
    current_session_id: int | None = Field(default=None)
    current_material_id: int | None = Field(default=None)

    # 断点位置（可选）：比如学习材料读到了第 500 个字符，或视频第 120 秒
    # last_position: int = Field(default=0)

    update_time: datetime = Field(
        sa_column_kwargs={
            'server_default': text('CURRENT_TIMESTAMP'),
            'onupdate': text('CURRENT_TIMESTAMP')
        }
    )


#############################################
# 缺少conversation_id
#############################################
class ChatLogs(SQLModel, table=True):
    """记录学生与 AI 老师的对话历史"""
    __table_args__ = {"extend_existing": True}

    log_id: int | None = Field(default=None, primary_key=True, index=True)
    user_id: int = Field(index=True)
    session_id: int | None = Field(default=None, index=True)  # 发生在哪个练习 Session 中
    grammar_point_id: int | None = Field(default=None, index=True)  # 关联的知识点

    # ==========================================
    # 实现“页面级”上下文隔离
    # ==========================================
    scene: str = Field(max_length=20, index=True)
    # 取值示例: 'LEARNING' (看教材界面), 'EXERCISING' (做题/看解析界面)

    reference_id: int = Field(index=True)
    # 锚点ID：
    # 如果 scene == 'LEARNING'，这里存的就是 material_id
    # 如果 scene == 'EXERCISING'，这里存的就是 item_id (题目ID)
    # ==========================================

    # 角色: 'user' 代表学生提问, 'assistant' 代表 AI 老师回答
    role: str = Field(max_length=20)
    content: str = Field(sa_column=Column(Text))

    create_time: datetime = Field(
        default=None,
        sa_column_kwargs={
            'server_default': text('CURRENT_TIMESTAMP'),
            'nullable': False
        }
    )
