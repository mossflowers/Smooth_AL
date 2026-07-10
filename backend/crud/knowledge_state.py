from sqlmodel import Session, select
from backend.models import KnowledgeState, KnowledgeStateHistory, UserActiveStatus, LearningMaterials


def get_user_knowledge_state(db: Session, user_id: int) -> KnowledgeState:
    return db.exec(select(KnowledgeState).where(KnowledgeState.user_id == user_id)).first()


def update_knowledge_state_with_history(db: Session, user_id: int, eval_results: dict):
    """
    eval_results 格式应包含:
    state_vector, grammar_vector, mastery_probs, mastery_level, distance, total_score, # history_weight
    """

    # 1. 查找当前的 KnowledgeState
    current_state = db.exec(
        select(KnowledgeState).where(KnowledgeState.user_id == user_id)
    ).first()

    # 3. 更新或创建 KnowledgeState
    if current_state:
        # for key, value in state_data.items():
        #     setattr(current_state, key, value)
        current_state.state_vector = eval_results["state_vector"]
        current_state.grammar_vector = eval_results["grammar_vector"]
        current_state.mastery_probs = eval_results["mastery_probs"]
        current_state.mastery_level = eval_results["mastery_level"]
        # current_state.history_weight = eval_results["history_weight"]
        current_state.distance = eval_results.get('distance')
        current_state.total_score = eval_results.get('total_score')

        # --- 新增字段更新 ---
        # 存入数据库前，确保它们是 List 格式（如果是从 Tracker 拿到的 NumPy 数组，调用 .tolist()）
        current_state.counters = eval_results["counters"]
        current_state.mastered_status = eval_results["mastered_status"]

        # db.add(current_state)
    else:
        current_state = KnowledgeState(
            user_id=user_id,
            **eval_results
        )
        db.add(current_state)

    # 4. 插入 KnowledgeStateHistory  操作 History 表：永远是 INSERT
    state_history = {
        'user_id': user_id,
        'state_vector': eval_results.get('state_vector'),
        'grammar_vector': eval_results.get('grammar_vector'),
        'mastery_probs': eval_results.get('mastery_probs'),
        'mastery_level': eval_results.get('mastery_level'),
        # 'history_weight': eval_results.get('history_weight'),
        # --- 历史表也要同步记录 ---
        'counters': eval_results.get('counters'),
        'mastered_status': eval_results.get('mastered_status'),
    }

    history = KnowledgeStateHistory(**state_history)
    db.add(history)

    # 5. 统一提交
    db.commit()
    db.refresh(current_state)  # 刷新 state 以便返回最新数据（可选）


def sync_status_with_knowledge(db: Session, user_id: int, newly_unlocked: list, next_goal: str):
    status = db.exec(select(UserActiveStatus).where(UserActiveStatus.user_id == user_id)).first()
    if not status:
        return

    # 1. 映射：将字符串 'A1' 转为数据库 ID
    # 假设你有一个映射字典或工具函数
    attr_name_to_id = {'A1': 1, 'A2': 2, 'A3': 3, 'A4': 4, 'A5': 5}
    id_to_attr_name = {1: 'A1', 2: 'A2', 3: 'A3', 4: 'A4', 5: 'A5'}
    hierarchy = {
        'A1': [], 'A2': ['A1'], 'A3': [],
        'A4': ['A1', 'A2'], 'A5': ['A1', 'A2']
    }

    current_attr_name = id_to_attr_name.get(status.current_grammar_id)  # PLACEMENT的current_grammar_id为NULL
    prereqs = hierarchy.get(current_attr_name, [])
    # 判定回退：如果推荐的目标是当前目标的前驱，那一定是回退
    is_backtrack = next_goal in prereqs

    target_grammar_id = attr_name_to_id.get(next_goal)

    if target_grammar_id is None:
        target_grammar_id = status.current_grammar_id or 1

    # 2. 处理全通关情况
    if next_goal == "Mastery Complete":
        status.current_stage = "COMPLETED"
        db.add(status)
        db.commit()
        return

    # 3. 判断是否发生变动（无论是前进还是回退）
    # 只要当前的 grammar_id 不等于引擎推荐的 target_grammar_id，就触发切换
    if status.current_grammar_id != target_grammar_id:
        # is_backtrack = target_grammar_id < status.current_grammar_id
        direction_msg = "检测到基础薄弱，触发回退" if is_backtrack else "恭喜通关，进入下一阶段"
        print(f"用户 {user_id}: {direction_msg} -> 目标语法点 {target_grammar_id}")

        # 更新核心字段
        status.current_grammar_id = target_grammar_id

        # 同步更新教材 ID
        new_mat = db.exec(select(LearningMaterials).where(
            LearningMaterials.grammar_point_id == target_grammar_id
        )).first()
        status.current_material_id = new_mat.material_id if new_mat else None

        # 无论是前进还是回退，都建议先看教材 (LEARNING)
        status.current_stage = "LEARNING"

    else:
        # 4. 目标未变：说明还在攻克当前的语法点
        # 如果刚才没能进入 newly_unlocked，说明还没达到连续 2 次通过的要求
        if next_goal not in newly_unlocked:
            print(f"用户 {user_id}: 当前语法点 {next_goal} 尚未稳固，继续练习...")
            # status.current_stage = "EXERCISING"   # 未加返回学习材料功能的原逻辑，先注释换成下面的状态
            status.current_stage = "WAITING_DECISION"
        else:
            # 这种情况理论上不会发生，因为如果 unlocked 了，next_goal 会变
            pass

    db.add(status)
    db.commit()
