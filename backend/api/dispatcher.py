from sqlmodel import Session, select
from backend.core.database import engine
from backend.models import LearningMaterials, Items, Sessions, TestType, UserActiveStatus
from backend.crud import status as crud_status
from backend.crud import exercise as crud_ex
from backend.crud import learning as crud_learning
from backend.crud import knowledge_state as crud_ks
from backend.evaluator import eval_placement


def get_user_next_step(user_id: int):
    """
    根据用户状态表，分发下一步指令
    返回格式: {"action": str, "data": dict}
    """
    with Session(engine) as session:
        # 1. 查询用户的活跃状态
        status = crud_status.get_user_status(session, user_id)

        # --- 场景 A: 新用户或从未开始 ---
        if not status or status.current_stage == "PLACEMENT":
            # 检查摸底测试进度
            # 假设摸底测试的总题数是 24
            placement_session = crud_ex.get_placement_session(session, user_id)
            if not placement_session:
                return {
                    "action": "START_NEW_PLACEMENT",
                    "data": {"msg": "请先初始化摸底测试"}
                }
            # is_new_user = not placement_session

            # 查找是否有已提交的摸底记录
            has_submitted = crud_ex.check_session_has_answers(session, placement_session.session_id, user_id)
            not_finish_test = not has_submitted

            if not_finish_test:
                # 返回的是元组列表：[(1, "内容1"), (2, "内容2")]  Items.item_id, Items.content
                all_items = session.exec(select(Items).where(Items.test_type == TestType.PRE_TEST.value)).all()
                # print(f'-------总共有 {len(all_items)} 道题目-----')
                return {
                    "action": "DO_PLACEMENT_TEST_FULL_PAPER",
                    "data": {
                        "session_id": placement_session.session_id,
                        "items": [{"id": i.item_id, "content": i.content, 'options': i.options, 'item_type': i.item_type} for i in all_items]
                    }
                }
            else:
                # 已经交过卷了，但状态没切走，说明正在计算中或逻辑卡住了
                return {"action": "REDIRECT_TO_LEARNING", "data": {}}

        # --- 场景 B: 正在学习材料 ---
        if status.current_stage == "LEARNING":
            # 先看看有没有用户的知识状态
            state = crud_ks.get_user_knowledge_state(session, user_id)
            if not state:
                placement_session = crud_ex.get_placement_session(session, user_id)
                ans_data = crud_ex.get_answers_with_items_info(session, user_id, placement_session.session_id)
                if ans_data:  # placement的作答数据是统一提交，要么就全都有要么就全都没有
                    grammar_points_mastery_vec = eval_placement.evaluate_placement_test_optimized(ans_data)
                    eval_results = {
                        "grammar_vector": grammar_points_mastery_vec,
                        "state_vector": [-1] * 5,  # 需设计函数计算
                        "mastery_probs": [0.1] * len(grammar_points_mastery_vec),   # 需设计函数计算
                        "mastery_level": eval_placement.cal_mastery_level(grammar_points_mastery_vec),
                        "distance": 99,
                        "total_score": sum(grammar_points_mastery_vec),
                        "history_weight": 0.4
                    }
                    crud_ks.update_knowledge_state_with_history(session, user_id, eval_results)
                    crud_ks.sync_status_with_knowledge(session, user_id)
                else:
                    crud_status.update_user_stage(
                        session, user_id, stage='PLACEMENT'
                    )
                    return

            material = session.get(LearningMaterials, status.current_material_id)

            if not material:
                material = crud_learning.get_next_recommended_material(session, user_id)
                if not material:
                    return {"action": "CONGRATULATIONS", "data": {"msg": "已完成所有课程"}}
                status.current_material_id = material.material_id
                session.add(status)
                session.commit()

                crud_status.update_user_stage(
                    session, user_id, stage='LEARNING', current_material_id=material.material_id
                )

            return {
                "action": "SHOW_MATERIAL",
                "data": {
                    "material_id": material.material_id,
                    "title": material.material_title,
                    "content": material.material,
                    "grammar_id": material.grammar_point_id
                }
            }

        # --- 场景 C: 正在进行 LLM 练习轮次 ---
        if status.current_stage == "EXERCISING":
            # LLM生成题目函数待开发...

            # 现判断上一个session结束没有
            is_current_session_finished = crud_status.is_session_finished(session, status.current_session_id, user_id)

            if is_current_session_finished:
                # 调用出题
                return {
                    "action": "REQUIRE_SESSION_SETTLEMENT",
                    "data": {
                        "session_id": status.current_session_id,
                        "msg": "本单元练习已完成！"
                    }
                }

            next_item = crud_ex.get_next_item_in_session(session, user_id, status.current_session_id)
            if next_item:
                return {
                    "action": "CONTINUE_EXERCISE",
                    'data': {
                        "session_id": status.current_session_id,
                        'item_id': next_item.item_id,
                        "item_content": next_item.content,
                        "hint_word": next_item.hint_word,
                        "item_options": next_item.options,
                        "item_type": next_item.item_type,
                        "key": next_item.key
                    }
                }
            else:
                # 3. 兜底：没题目了也要求去结算
                return {
                    "action": "REQUIRE_SESSION_SETTLEMENT",
                    "data": {
                        "session_id": status.current_session_id,
                        "msg": "本单元练习已结束。"
                    }
                }

        # 等待用户决策分支 (放在 EXERCISING 分支下面)
        if status.current_stage == "WAITING_DECISION":
            return {
                "action": "WAITING_DECISION",
                "data": {}
            }

        if status.current_stage == "COMPLETED":
            return {"action": "CONGRATULATIONS", "data": {}}

    return {"action": "ERROR", "data": "Unknown state"}
