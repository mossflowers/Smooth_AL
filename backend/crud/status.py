from sqlmodel import Session, select, update, func
from backend.models import UserActiveStatus, Sessions, Answers, TestType


def get_user_status(db: Session, user_id: int) -> UserActiveStatus:
    return db.exec(select(UserActiveStatus).where(UserActiveStatus.user_id == user_id)).first()


def update_session_finish_status(db: Session, session_id: int, user_id: int):
    # result =
    db.exec(update(Sessions).where(
        Sessions.session_id == session_id,
        Sessions.user_id == user_id
    ).values(is_finished=True))
    db.commit()
    # return result.rowcount > 0


def update_session_n_correct(db: Session, session_id: int, user_id: int):
    # 构建查询：统计同时满足 session_id 匹配 且 correct 为 True 的记录数
    statement = (
        select(func.count(Answers.answer_id))
        .where(Answers.session_id == session_id)
        .where(Answers.correct == True)
    )

    # 执行查询并获取单个结果
    correct_count = db.exec(statement).one()

    db.exec(update(Sessions).where(
        Sessions.session_id == session_id,
        Sessions.user_id == user_id
    ).values(n_correct=correct_count))
    db.commit()


def is_session_finished(db: Session, session_id: int, user_id: int) -> bool:
    """
    负责【读】：只查表，不计算，效率极高
    """
    # session_info = db.get(Sessions, session_id)
    session_info = db.query(Sessions).filter(
        Sessions.session_id == session_id,
        Sessions.user_id == user_id
    ).first()

    # 直接返回字段值
    return session_info.is_finished if session_info else False


def update_user_stage(db: Session, user_id: int, stage: str, **kwargs):
    status = get_user_status(db, user_id)
    if status:
        status.current_stage = stage
        for key, value in kwargs.items():
            setattr(status, key, value)
        db.add(status)
        db.commit()
        db.refresh(status)
    return status


# status.py

def check_and_mark_session_finished(db: Session, session_id: int, user_id: int):
    """检查答题数量是否达到要求，若达到则标记完成"""
    session_info = db.get(Sessions, session_id)
    if not session_info:
        return

    # 统计当前 session 已回答的题目数
    ans_count = db.exec(
        select(func.count(Answers.answer_id)).where(
            Answers.session_id == session_id,
            Answers.user_id == user_id
        )
    ).one()

    # 这个逻辑没问题，但需要CDM的评估结果兜底
    if ans_count >= session_info.n_items:
        session_info.is_finished = True
        db.add(session_info)
        db.commit()
