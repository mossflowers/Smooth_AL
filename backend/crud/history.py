from sqlmodel import Session, select, desc
from backend.models import ChatLogs, Items, Answers  # 确保导入了你的实体表


def get_recent_chat_logs(db: Session, user_id: int, grammar_point_id: int, limit: int = 5) -> str:
    """
    提取当前知识点下，学生和 AI 老师最近的 N 轮对话记录
    """
    # 1. 查出当前知识点下最新的几条聊天记录
    statement = (
        select(ChatLogs)
        .where(ChatLogs.user_id == user_id)
        .where(ChatLogs.grammar_point_id == grammar_point_id)
        .order_by(desc(ChatLogs.create_time))
        .limit(limit * 2)  # 一轮对话包含 user 和 assistant，所以 limit 翻倍
    )
    logs = db.exec(statement).all()

    if not logs:
        return ""

    # 2. 因为是按时间倒序查的（为了取最新），组装文本时需要反转回正序
    logs.reverse()

    # 3. 组装成大模型容易理解的纯文本格式
    chat_text_lines = []
    for log in logs:
        role_name = "Student" if log.role == "user" else "AI_Tutor"
        chat_text_lines.append(f"[{role_name}]: {log.content}")

    return "\n".join(chat_text_lines)


def get_recent_wrong_history(db: Session, user_id: int, grammar_point_id: int, limit: int = 5) -> str:
    """
    联表查询：提取当前知识点下，学生最近做错的 N 道题目及错选答案
    """
    # 1. 联表查询 Answers 和 Items，过滤出错题和当前知识点
    statement = (
        select(Answers, Items)
        .join(Items, Answers.item_id == Items.item_id)
        .where(Answers.user_id == user_id)
        .where(Items.grammar_point_id == grammar_point_id)
        .where(Answers.correct == False)  # 只查错题
        .order_by(desc(Answers.create_time))
        .limit(limit)
    )
    results = db.exec(statement).all()

    if not results:
        return ""

    # 2. 组装错题文本
    wrong_text_lines = ["近期错题记录："]
    for idx, (ans, item) in enumerate(results):
        # 如果是选择题，把选项也带上
        options_text = f" (选项: {item.options})" if item.options else ""

        # 组装一条清晰的错题记录
        record = (
            f"{idx + 1}. 题干: {item.content}{options_text}\n"
            f"   - 正确答案: {item.key}\n"
            f"   - 学生错答: {ans.answer}"
        )
        wrong_text_lines.append(record)

    return "\n".join(wrong_text_lines)


def get_current_context_chat_logs(
        db: Session,
        user_id: int,
        scene: str,
        reference_id: int,
        max_rounds: int = 5
) -> str:
    """
    精确提取当前用户在【当前特定界面（如特定的某道题、某篇教材）】的聊天记录。
    离开该界面进入下一个界面时，reference_id 改变，历史记录自动重新开始。
    """
    limit_messages = max_rounds * 2

    statement = (
        select(ChatLogs)
        .where(ChatLogs.user_id == user_id)
        .where(ChatLogs.scene == scene)  # 锁定场景
        .where(ChatLogs.reference_id == reference_id)  # 锁定具体是哪道题/哪篇教材
        .order_by(desc(ChatLogs.create_time))
        .limit(limit_messages)
    )
    logs = db.exec(statement).all()

    if not logs:
        return "暂无历史对话。"

    # 反转回正序
    logs.reverse()

    chat_text_lines = []
    for log in logs:
        role_label = "Student" if log.role == "user" else "AI_Tutor"
        chat_text_lines.append(f"{role_label}: {log.content}")

    return "\n".join(chat_text_lines)


def save_chat_message(
        db: Session,
        user_id: int,
        role: str,
        content: str,
        scene: str,
        reference_id: int,
        grammar_point_id: int | None = None,
        session_id: int | None = None,
) -> ChatLogs:
    """
    保存单条聊天记录到 ChatLogs 表

    参数说明:
    - db: 数据库会话
    - user_id: 用户ID
    - role: 角色 ('user' 或 'assistant')
    - content: 聊天文本内容
    - scene: 当前场景 ('LEARNING' 或 'EXERCISING')
    - reference_id: 锚点ID (material_id 或 item_id)
    - session_id: 所属练习 Session (如果是在 EXERCISING 场景下通常有)
    - grammar_point_id: 关联的知识点ID
    """

    # 构造新的聊天记录实体
    new_log = ChatLogs(
        user_id=user_id,
        role=role,
        content=content,
        scene=scene,
        reference_id=reference_id,
        session_id=session_id,
        grammar_point_id=grammar_point_id
    )

    # 执行落库
    try:
        db.add(new_log)
        db.commit()
        db.refresh(new_log)  # 刷新以获取数据库自动生成的 log_id 和 create_time
        return new_log
    except Exception as e:
        db.rollback()
        # 在生产环境中建议使用 logger.error
        print(f"❌ 保存聊天记录失败: {e}")
        raise e