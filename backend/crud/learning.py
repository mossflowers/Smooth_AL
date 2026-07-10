import json
from sqlmodel import Session, select
from backend.models import LearningMaterials, UserActiveStatus, KnowledgeState


def get_next_material_by_current(db: Session, user_id: int):
    """
    根据用户当前的资料 ID，自动寻找下一个顺序的资料
    """
    # 1. 获取用户当前关联的资料 ID
    status = db.exec(
        select(UserActiveStatus).where(UserActiveStatus.user_id == user_id)
    ).first()

    if not status or not status.current_material_id:
        return None

    # 2. 找到当前资料的顺序号
    current_mat = db.get(LearningMaterials, status.current_material_id)
    if not current_mat:
        return None

    # 3. 寻找下一个 order
    next_mat = db.exec(
        select(LearningMaterials)
        .where(LearningMaterials.learning_order == current_mat.learning_order + 1)
    ).first()

    return next_mat


def get_next_recommended_material(db: Session, user_id: int):
    # 1. 获取用户的掌握情况 [1, 0, 0, 1, 0]
    state = db.exec(select(KnowledgeState).where(KnowledgeState.user_id == user_id)).first()
    if not state or not state.grammar_vector:
        return

    # 解析掌握向量
    mastery_grammar_vec = state.grammar_vector if isinstance(state.grammar_vector, list) else json.loads(state.grammar_vector)
    # vec = json.loads(state.grammar_vector) if isinstance(state.grammar_vector, str) else state.grammar_vector
    # 2. 找到第一个未掌握（值为 0）的索引
    # 比如索引 0 是 'If', 索引 1 是 'Wish'...
    first_unmastered_idx = next((i for i, v in enumerate(mastery_grammar_vec) if v == 0), None)
    if first_unmastered_idx is not None:
        # 因为learning materials表里面的grammar_point_id是从1开始的，因此要加1
        target_id = first_unmastered_idx + 1

        material = db.exec(
            select(LearningMaterials).where(LearningMaterials.grammar_point_id == target_id)
        ).first()
        return material


def get_learning_material_key_points(db: Session, grammar_point_id: int):
    return db.exec(
        select(LearningMaterials.key_points_summary).where(LearningMaterials.grammar_point_id == grammar_point_id)
    ).first()


# def get_learning_material_content(db: Session, grammar_point_id: int):
#     return db.exec(
#         select(LearningMaterials.material).where(LearningMaterials.grammar_point_id == grammar_point_id)
#     ).first()
