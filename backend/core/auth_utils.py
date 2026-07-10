import bcrypt


def get_password_hash(password: str) -> str:
    """将明文密码转换为哈希字符串"""
    # 1. 将字符串转为字节流 (utf-8)
    password_bytes = password.encode('utf-8')
    # 2. 生成盐并进行哈希 (默认 rounds=12)
    hashed = bcrypt.hashpw(password_bytes, bcrypt.gensalt())
    # 3. 将字节流转回字符串存入数据库
    return hashed.decode('utf-8')


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """验证明文密码是否匹配哈希"""
    # 将输入的明文和数据库的哈希都转为字节流进行对比
    return bcrypt.checkpw(
        plain_password.encode('utf-8'),
        hashed_password.encode('utf-8')
    )