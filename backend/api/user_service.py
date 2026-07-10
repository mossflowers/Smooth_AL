from sqlmodel import Session

from backend.core.database import engine
from backend.core.auth_utils import verify_password
from backend.crud.user import create_user, get_users_by_username


def register_user(username: str, password: str):
    """Create a user with a hashed password."""
    with Session(engine) as session:
        existing_user = get_users_by_username(session, username)
        if existing_user:
            return {"success": False, "msg": "User name is exist."}

        user_id = create_user(session, username, password)
        return {"success": True, "user_id": user_id}


def authenticate_user(username: str, password: str):
    """Validate login credentials."""
    with Session(engine) as session:
        existing_user = get_users_by_username(session, username)

        if not existing_user:
            return {"success": False, "msg": "User name is not exist."}

        if verify_password(password, existing_user.password):
            return {"success": True, "user_id": existing_user.id, "username": existing_user.username}
        return {"success": False, "msg": "????"}
