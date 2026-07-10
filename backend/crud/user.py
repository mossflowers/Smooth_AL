from typing import Optional
from sqlmodel import Session, select
from backend.models import Users
from backend.core.auth_utils import get_password_hash


def get_user_by_id(db: Session, user_id: int) -> Optional[Users]:
    """根据 ID 获取用户"""
    return db.get(Users, user_id)


def get_users_by_username(db: Session, username: str) -> Optional[Users]:
    """根据用户名获取用户（用于登录校验）"""
    statement = select(Users).where(Users.username == username)
    return db.exec(statement).first()


def create_user(db: Session, username: str, password: str) -> int:
    """创建新用户"""
    # 业务逻辑：哈希处理密码
    hashed_password = get_password_hash(password)

    new_user = Users(username=username, password=hashed_password)
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    return new_user.id


def update_user_status(db: Session, user_id: int, new_status: str) -> Optional[Users]:
    """更新用户状态（如从 IDLE 变为 EXERCISING）"""
    db_Users = get_user_by_id(db, user_id)
    if not db_Users:
        return None

    db_Users.status = new_status
    db.add(db_Users)
    db.commit()
    db.refresh(db_Users)
    return db_Users


# def delete_Users(db: Session, Users_id: int) -> bool:
#     """删除用户"""
#     db_Users = get_Users_by_id(db, Users_id)
#     if not db_Users:
#         return False
#     db.delete(db_Users)
#     db.commit()
#     return True
