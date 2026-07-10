import json
from typing import Dict, Any
import numpy as np
from fastapi import FastAPI, Depends, HTTPException, Body
from fastapi.responses import StreamingResponse
from sqlmodel import Session, select
from backend.core.database import get_session
from backend.api.dispatcher import get_user_next_step
from backend.api.user_service import authenticate_user
from backend.evaluator.eval_placement import cal_mastery_level  # , cal_total_score
from backend.crud.exercise import submit_answer, get_placement_session, update_answer_feedback, \
    get_all_answers_with_items_info, get_forbidden_concepts, get_answer_record, is_finished_post_test
from backend.crud.status import get_user_status, update_session_finish_status, is_session_finished, \
    check_and_mark_session_finished, update_session_n_correct
from backend.crud.knowledge_state import get_user_knowledge_state, update_knowledge_state_with_history, \
    sync_status_with_knowledge
from backend.crud.learning import get_next_recommended_material, get_learning_material_key_points
from backend.evaluator.npcdm import get_user_items_weights, LearningTracker, DiagnosticSystem, prepare_npcdm_data
from backend.models import Items, TestType, UserActiveStatus, Sessions, LearningMaterials, Answers
from backend.agent.adaptive_agents import CurriculumContext, generate_adaptive_session_items, summarize_student_profile
from backend.crud.history import get_recent_wrong_history, get_recent_chat_logs, get_current_context_chat_logs, \
    save_chat_message
from backend.agent.explanation_agent import generate_error_explanation, get_latest_historical_profile, \
    generate_ai_report_summary
from backend.agent.tutor_agent import chat_with_ai_tutor
from pydantic import BaseModel
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(title="Smooth AL Backend")

# 允许跨域请求
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # 生产环境建议改成你的前端域名
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# --- 请求模型 ---
class LoginRequest(BaseModel):
    username: str
    password: str


# --- 接口实现 ---
@app.post("/auth/login")
def login(data: LoginRequest, db: Session = Depends(get_session)):
    """登录接口"""
    res = authenticate_user(data.username, data.password)
    if res["success"]:
        # 检查该用户是否存在已完成的后测 Session
        finished = is_finished_post_test(db, res['user_id'])
        if finished:
            res["has_finished_post_test"] = finished
        return res
    raise HTTPException(status_code=401, detail=res["msg"])


@app.get("/flow/next-step/{user_id}")
def next_step(user_id: int):
    """分发器接口：决定前端显示什么"""
    return get_user_next_step(user_id)


@app.post("/flow/init-placement/{user_id}")
def init_placement(user_id: int, db: Session = Depends(get_session)):
    """
    为新用户初始化摸底测试 Session
    """
    placement_sess = get_placement_session(db, user_id)
    if not placement_sess:
        n_items = db.query(Items).filter(Items.test_type == TestType.PRE_TEST.value).count()
        placement_sess = Sessions(
            user_id=user_id,
            test_type=TestType.PRE_TEST.value,  # 对应数字 1
            material_id=1,  # 初始关联
            n_items=n_items,
            n_correct=0,
            is_finished=False
        )
        db.add(placement_sess)
        db.flush()

    status = db.exec(select(UserActiveStatus).where(UserActiveStatus.user_id == user_id)).first()
    if not status:
        status = UserActiveStatus(
            user_id=user_id,
            current_stage="PLACEMENT",
            current_session_id=placement_sess.session_id  # 初始指向摸底 Session
        )
        db.add(status)
    else:
        # 更新已存在的状态（可选，根据业务需求）
        status.current_stage = "PLACEMENT"
        status.current_session_id = placement_sess.session_id
    db.commit()

    return {'success': True}


@app.post("/flow/init-session-exercise/{user_id}")
def init_session_exercise(user_id: int, db: Session = Depends(get_session)):
    """
    为用户初始化练习 Session (由 AI 动态出题)
    """
    # 现获取 grammar_point_id
    # 应该用CDM来分析应该生成针对哪些认知属性的题目
    status = get_user_status(db, user_id)
    is_finished = is_session_finished(db, status.current_session_id, user_id)
    if not is_finished:  # 没做完就继续做该session
        return {'success': True, 'status': 'NOT_FINISHED', 'data': {}}
    else:
        # 更新上一个session做对的题数
        update_session_n_correct(db, status.current_session_id, user_id)

    status = get_user_status(db, user_id)

    # 改为用KnowledgeState的grammar_vector来判断是否更好
    # 但目前grammar_vector没有更新，所以有个bug
    grammar_point_id = status.current_grammar_id
    if not grammar_point_id or grammar_point_id == 0:
        grammar_point_id = 1

    # ==========================================
    # 准备 AI 出题的上下文数据
    # ==========================================
    # 获取教材内容（作为出题范围限制）
    # material = get_learning_material_key_points(db, grammar_point_id)
    material = db.get(LearningMaterials, grammar_point_id)

    if not material:
        raise HTTPException(status_code=400, detail=f"找不到ID为 {grammar_point_id} 的知识点大纲，无法出题")

    # 从真实数据库拉取该用户的历史记录
    chat_logs = get_recent_chat_logs(db, user_id, grammar_point_id, limit=5)
    wrong_history = get_recent_wrong_history(db, user_id, grammar_point_id, limit=5)

    forbidden_concepts = get_forbidden_concepts(grammar_point_id)

    # 针对不同知识点的认知层级，定制专属的“出题指导方针”
    ASSESSMENT_GUIDELINES = {
        1: (
            "【认知层级：A1 概念领会与情景识别 (Sense of Unreality)】\n"
            "【最高级红色警戒】：本级别测验的是学生能否通过【纯英文语法形态】辨别出说话人的主观期望和事件发生概率。这是概念测试，绝对不能变成词汇逻辑猜谜或套路盲猜！\n"
            "【核心出题规则】：\n"
            "1. 题型必须为单选题(item_type=1)，绝对禁止输出下划线 '___' 或括号提示词。\n"
            "2. 【废除猜现实题型】：绝对禁止使用 'What is the actual situation?' 这种提问方式！\n"
            "3. 【强制采用高阶题型】：必须且只能使用以下两种题型框架之一：\n"
            "   - 框架A【双人平行对比】：设置两个人在相同情境下，一个用真实条件句(If + do + will)，一个用虚拟条件句(If + did + would)。提问两者在心理预期/发生概率上的差异。\n"
            "   - 框架B【概率预期判断】：单人说出条件句。注意：必须在真实条件句(If do, will)和虚拟条件句(If did, would)之间随机出题！提问说话人对这件事发生可能性的主观判断。\n"
            "4. 选项设计：选项必须是关于'发生概率(probability)'、'说话人态度(attitude/expectation)'的描述。绝对避免让学生产生“全选想象/不可能”的套路感！\n\n"
            "【Few-Shot 标准样例】（请严格按照以下 JSON 字段名出题，确保 options 包含所有选项并用 | 分隔）：\n\n"
            "【正例 1 (框架A 双人对比)】\n"
            "content: Two students are waiting for their teacher, Mr. Smith, who is usually on time. \nStudent A says: 'If Mr. Smith comes late today, we will wait for him.' \nStudent B says: 'If Mr. Smith came late today, we would wait for him.' \nWhat is the difference between their thoughts?\n"
            "hint_word: null\n"
            "options: Student B thinks it is very unlikely that Mr. Smith will be late, while Student A thinks it is a real possibility. | Student A doesn't want to wait, but Student B does. | Student B is talking about yesterday, while Student A is talking about today. | Both students are completely sure Mr. Smith will be late.\n"
            "（解析：极佳！完美排除了常识干扰，options 包含了正确项和三个干扰项。）\n\n"
            "【正例 2 (框架B 虚拟概率判断)】\n"
            "content: Mike is discussing weekend plans with his brother. He says: 'If I found a hundred dollars on the street tomorrow, I would take you out for a big dinner.' How does Mike view finding the money?\n"
            "hint_word: null\n"
            "options: He views it as a highly unlikely imagination, not a realistic expectation. | He believes he will definitely find the money. | He has already found the money and is keeping it a secret. | He is planning to drop money on the street intentionally.\n"
            "（解析：考察虚拟语气传递的低概率语义，格式严格遵循 options 拼接规范。）\n\n"
            "【正例 3 (框架B 真实概率判断)】\n"
            "content: Emma is waiting for her exam results. She tells her mom: 'If I pass the math test tomorrow, I will buy everyone ice cream.' How does Emma view passing the test?\n"
            "hint_word: null\n"
            "options: She views it as a real possibility that might actually happen. | She thinks it is highly unlikely to happen. | She is completely sure she has already passed. | She knows she failed but is just imagining.\n"
            "（解析：真实条件句测试，确保学生必须看时态。注意 options 格式。）\n"
        ),

        2: (
            "【认知层级：A2 时态回退逻辑规则应用 (Backshifting Rule)】\n"
            "重点考查：标准 If 条件句中的动词时态回退原则（主从句同步回退）。\n"
            "【严格限制 1 - 绝对禁止混合时间线】：主句和从句必须处于同一个时间线上（同为现在，同为过去，或同为未来）。如果题干中有时间状语，主从句的时间必须完全一致。严禁使用 'by now' 这种引发混合虚拟的高阶时间词！\n"
            "【严格限制 2 - 严禁科幻与超纲语境】：绝对禁止使用 quantum, galaxy 等脱离日常的词汇。必须是买东西、考试、天气等初中/A2级别的基础生活语境！\n"
            " 错误题干示范（混合时间且词汇超纲，严禁！）：If our quantum drive were functional, we would have traveled to the Andromeda galaxy by now.\n"
            " 正确题干示范（纯正A2，同步回退，日常词汇）：If I ___ enough money right now, I ___ that new phone.\n"
            "题型可以包含单选题和填空题。\n"
            "【考点分布】：\n"
            "1. 与现在事实相反：从句用过去式（be统一用were），主句用 would/could/might + 动词原形。\n"
            "2. 与过去事实相反：从句用过去完成时(had done)，主句用 would/could/might + have done。\n"
            "3. 与未来事实相反：从句用 should/were to do，主句用 would/could/might + 动词原形。\n"
            "干扰项设计（针对单选）：必须包含未回退的陈述语气动词（如 am/is/are, will, have done），以及错误搭配（如 would went）。"
        ),

        3: (
            "【认知层级：A3 命令语气逻辑 (Mandative Subjunctive)】\n"
            "重点考查：特定触发词后的“动词原形冻结”现象（(should) + 动词原形）。\n"
            "题型可以包含单选题和填空题。\n"
            "【考点分布】：\n"
            "1. 动词触发：suggest, insist, order, demand, recommend 等词后的 that 从句。\n"
            "2. 形容词触发：It is important/essential/necessary that... 句型。\n"
            "3. 否定形式：考查原形的否定直接加 not（如 not tell, not be）。\n"
            "干扰项设计：必须包含受主语人称干扰的变形（如 goes, has, is/are）、受主句时态干扰的变形（如主句是 suggested 时，干扰项设为 went 或 was），以及带 to 的不定式。"
        ),

        4: (
            "【认知层级：A4 固定句型触发 (Fixed Patterns Recognition)】\n"
            "重点考查：识别四大特殊句式，并应用其专属的时态回退规则。\n"
            "题型可以包含单选题和填空题。\n"
            "【考点分布】：\n"
            "1. I wish 句型：分清是对现在(过去式)、过去(had done)还是未来(would do)的愿望。\n"
            "2. would rather 句型：考查宁愿“别人”做某事（现在/未来退到过去式，过去退到 had done）。\n"
            "3. as if / as though：判断表象与事实不符的回退。\n"
            "4. It is (high) time：考查固定只退到一般过去时（过去式）。\n"
            "干扰项设计：在 It is high time 题型中放入 had done 作为强干扰；在 would rather 题型中放入带 to 的动词或现在时态。"
        ),

        5: (
            "【认知层级：A5 混合时间线高阶应用 (Mixed Conditionals)】\n"
            "【核心考点】：If 从句和主句的时间线不一致时，“各退各的”独立回退逻辑。\n"
            "【强制题型与挖空规范（极度重要！）】：\n"
            "1. 题干(content)中绝对禁止出现括号提示词（严禁出现 `___ (go)` 这种格式）！\n"
            "2. 防双空填空 Bug：如果挖 2 个空，【必须且只能】出成单选题（item_type=1）！选项内用逗号隔开（例：had checked, would not be）。绝对禁止出2个空的填空题！\n"
            "3. 防畸形提示词 Bug：如果是 1 个空的填空题(item_type=2)，`hint_word` 必须且只能是一个【纯净的动词原形】（如 'check'）。绝对禁止填入多个词或带括号（严禁 'not work' 或 '(work)(not work)'）！如果需要考查否定，必须在题干里用中文或 not 标出。\n"
            "4. 防语法暗示 Bug（极其致命）：如果挖空，【必须挖掉整个谓语动词词组】（如整个 `would have done`, `had done`, `would be`）！绝对禁止把助动词或情态动词（如 would, have, had）留在空格外面当提示词（例如严禁写成 `would have ___` 或 `had ___`），否则会导致严重漏题！\n"
            "【语法与语境要求】：\n"
            "1. 强制时间锚点：题干中**必须**出现极其明显的双重“时间状语”（例如从句用 yesterday，主句用 now），作为解题的绝对线索。\n"
            "2. 常见混搭 1：过去动作（因，had done）导致 现在状态（果，would do）。\n"
            "3. 常见混搭 2：现在长期状态（因，were/did）导致 过去行为（果，would have done）。\n\n"
            "【Few-Shot 标准样例】（请严格模仿以下样例的 JSON 结构与逻辑出题）：\n\n"
            "【正例 1 (2空 必须为单选题 item_type=1)】\n"
            "content: If we ___ the train schedule last night, we ___ waiting at the station in the cold right now.\n"
            "hint_word: null\n"
            "options: had checked, would not be | checked, will not be | had checked, would not have been | check, are not\n"
            "（解析：挖两空必须是单选题，包含明显的锚点 last night 和 right now。）\n\n"
            "【正例 2 (1空 填空题 item_type=2 - 词组完整挖空示范)】\n"
            "content: If my parents were not so busy at work these days, they ___ to my school concert last Friday.\n"
            "hint_word: come\n"
            "options: null\n"
            "（解析：极佳！整个 'would have come' 全部挖掉，没有把 would have 留在外面漏题！强迫学生自己结合 last Friday 推导出混合时态。）\n\n"
            "【正例 3 (1空 单选题 item_type=1 - 常识逻辑示范)】\n"
            "content: If I had caught the early flight this morning, I ___ in the meeting room with you now.\n"
            "hint_word: null\n"
            "options: would be | would have been | am | will be\n"
            "（解析：只挖主句的完整空 'would be'，过去动作影响现在状态，符合真实人类因果逻辑。）\n"
        ),
    }

    # 提取当前知识点对应的指导方针，如果没有则给个默认值
    current_guideline = ASSESSMENT_GUIDELINES.get(
        grammar_point_id,
        "综合考察该知识点的语法变形与实际应用，题型可以是单选和填空各一半。"
    )

    # 构建教研约束
    curriculum = CurriculumContext(
        target_skill=material.material_title,
        material_summary=material.key_points_summary,  # 确保你的 LearningMaterials 里有类似字段
        forbidden_concepts=forbidden_concepts,  # 可选：动态限制高级语法
        assessment_guideline=current_guideline  # 把指令传进去
    )

    # ==========================================
    # 替换点 2: 启动 AI 出题流水线 (原 items_generator)
    # ==========================================
    try:
        profile = summarize_student_profile(curriculum.target_skill, chat_logs, wrong_history)
        # target_count 设定为 5 题，你可以动态修改
        ai_generated_items = generate_adaptive_session_items(profile, curriculum, target_count=5)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI出题失败: {e}")

    n_items = len(ai_generated_items)

    if n_items == 0:
        raise HTTPException(status_code=400, detail="AI未能生成及格的题目")

    # 插入 Sessions 表
    exercise_sess = Sessions(
        user_id=user_id,
        test_type=TestType.EXERCISE.value,  # 对应数字 2
        material_id=grammar_point_id,  # 此处设定 material_id == grammar_point_id
        target_grammar_id=grammar_point_id,
        n_items=n_items,
        n_correct=0,
        student_profile=profile.model_dump()
    )
    db.add(exercise_sess)
    db.flush()  # 拿到 session_id

    grammar_id2q_vec = {
        1: [1, 0, 0, 0, 0],
        2: [1, 1, 0, 0, 0],
        3: [0, 0, 1, 0, 0],
        4: [1, 1, 0, 1, 0],
        5: [1, 1, 0, 0, 1],
    }
    q_vec = grammar_id2q_vec[grammar_point_id]
    first_item_info = {}
    # 插入 Items 表
    for idx, raw_item in enumerate(ai_generated_items):
        n_options = 0

        # 不管传过来的是啥，强行变成普通字典
        if not isinstance(raw_item, dict):
            item = raw_item.model_dump() if hasattr(raw_item, "model_dump") else raw_item.dict()
        else:
            item = raw_item

        if item.get('options') and item.get('options').strip():
            n_options = len(item.get('options').split('|'))

        e_item = Items(
            item_number=idx + 1,
            item_type=item.get('item_type'),  # 2
            content=item.get('content'),
            hint_word=item.get('hint_word'),
            options=item.get('options'),
            n_options=n_options,
            key=item.get('key'),
            test_type=TestType.EXERCISE.value,  # 2
            q_vector=q_vec,
            grammar_points=q_vec,
            grammar_point_id=grammar_point_id,
            score=item.get('score', 1),
            session_id=exercise_sess.session_id,  # 新的session_id 关联 Sessions 表主键
            is_deleted=False
        )
        db.add(e_item)

        if idx == 0:
            db.flush()  # 立刻落库第一题以获取 item_id
            first_item_info = {
                "item_id": e_item.item_id,
                "item_content": item.get('content'),
                "hint_word": item.get('hint_word'),
                "item_options": item.get('options').split('|') if item.get('options') else [],  # 发给前端切片好的 List
                "item_type": item.get('item_type'),
                # "key": item.key # 建议：如果不想前端作弊，可以把这行注释掉
            }

    status.current_stage = "EXERCISING"
    status.current_grammar_id = grammar_point_id
    status.current_session_id = exercise_sess.session_id  # 指向刚生成的练习 Session
    status.current_material_id = grammar_point_id  # 保持 material 指针同步

    db.commit()
    return {
        'success': True,
        'status': 'NEW_SESSION_ITEMS',
        'data': {
            "session_id": exercise_sess.session_id,
            'item_id': first_item_info["item_id"],
            "item_content": first_item_info["item_content"],
            "hint_word": first_item_info.get("hint_word"),
            "item_options": first_item_info["item_options"],
            "item_type": first_item_info["item_type"],
            # "key": first_item_info["key"]
        }
    }


@app.post("/eval/placement/{user_id}")
def run_placement_eval(user_id: int, db: Session = Depends(get_session)):
    """摸底测试评估接口"""
    # 1. 获取数据
    ans_data = get_all_answers_with_items_info(db, user_id)
    if not ans_data:
        raise HTTPException(status_code=404, detail="No answer data found")

    # 2. 构造 NPCDM 所需的输入 (q_matrix, responses, history)
    # 这一步建议封装成一个私有函数，因为在 /eval/npcdm 里也要用
    q_matrix, responses, history, n_correct = prepare_npcdm_data(ans_data)

    # 3. 运行 NPCDM 引擎
    engine = DiagnosticSystem(q_matrix)

    # 摸底测试开始前，tracker 是全新的 [0,0,0,0,0]
    tracker = LearningTracker()

    # 摸底测试不需要旧权重，或者权重设为全 1.0
    weights = {iid: 1.0 for iid in q_matrix.keys()}

    # 诊断出摸底画像 (profile)
    profile, distance = engine.diagnose(responses, weights)

    # 4. 关键：针对摸底测试的“加速通关”逻辑
    # 因为你每个点设了 3~5 题，如果学生在摸底中表现极好，我们可以直接让他“确认掌握”
    # 我们手动更新 tracker，根据 profile 结果初始化 counter
    for idx, is_mastered in enumerate(profile):
        if is_mastered == 1:
            # 摸底表现好，直接给满分计数器，实现跳级
            tracker.counters[idx] = 2
            tracker.mastered_status[idx] = True
        else:
            tracker.counters[idx] = 0
            tracker.mastered_status[idx] = False

    # 5. 构造最终存入数据库的 eval_results
    grammar_vec = [1 if x else 0 for x in tracker.mastered_status]
    eval_results = {
        "state_vector": profile.tolist(),
        "grammar_vector": grammar_vec,
        "mastery_probs": [1.0 if x else 0.0 for x in profile],
        "mastery_level": cal_mastery_level(grammar_vec),
        "distance": distance,
        "total_score": n_correct,
        "counters": tracker.counters.tolist(),
        "mastered_status": tracker.mastered_status.tolist(),
        # "history_weight": 0.6  # 摸底作为基准，给高权重
    }

    # 6. 持久化并同步状态机
    update_knowledge_state_with_history(db, user_id, eval_results)

    # 计算第一个目标并同步 UserActiveStatus
    next_goal = engine.select_next_goal(tracker.get_confirmed_profile())
    # sync_status_with_knowledge(db, user_id, [], next_goal)

    # 修复 BUG 2：不要调用 sync_status_with_knowledge，以免触发自动跳转
    # 改为手动更新目标，但保持 stage 为 PLACEMENT
    status = get_user_status(db, user_id)
    if status:
        attr_name_to_id = {'A1': 1, 'A2': 2, 'A3': 3, 'A4': 4, 'A5': 5}
        target_grammar_id = attr_name_to_id.get(next_goal, 1)

        status.current_grammar_id = target_grammar_id
        # 强制让他停留在 PLACEMENT，等他看完报告点击“开始学习”再变
        status.current_stage = "PLACEMENT"
        db.add(status)
        db.commit()

    return {"success": True, "next_goal": next_goal, 'grammar_mastery_vector': grammar_vec}


@app.get("/flow/placement-report/{user_id}")
def get_placement_report(user_id: int, db: Session = Depends(get_session)):
    """
    获取用户的摸底测试报告
    """
    knowledge_state = get_user_knowledge_state(db, user_id)
    if not knowledge_state:
        return {"success": False, "msg": "未找到评估报告"}

    grammar_names = ["非真实性识别", "时态回退逻辑", "命令语气逻辑", "固定句型触发", "主从句时态匹配"]
    grammar_vector = knowledge_state.grammar_vector
    if isinstance(grammar_vector, str):
        grammar_vector = json.loads(grammar_vector)

    placement_sess = get_placement_session(db, user_id)
    update_session_n_correct(db, placement_sess.session_id, user_id)

    report_items = []
    mastered_points = []
    weak_points = []

    # 1. 结构化分类数据，供前端画图或列表使用
    for name, score in zip(grammar_names, grammar_vector):
        is_mastered = bool(score)
        report_items.append({"name": name, "mastered": is_mastered})
        if is_mastered:
            mastered_points.append(name)
        else:
            weak_points.append(name)

    # 2. 极其轻量的 AI 评语生成 (耗时通常在 1-2 秒内)
    ai_summary = generate_ai_report_summary(mastered_points, weak_points)

    return {
        "success": True,
        "report": report_items,
        "mastered": mastered_points,  # 方便前端直接取用
        "weak": weak_points,
        "ai_summary": ai_summary,  #  AI 寄语
        "score_percent": int((len(mastered_points) / len(grammar_names)) * 100)  # 算个百分制分数
    }


@app.post("/flow/start-learning/{user_id}")
def start_learning(user_id: int, db: Session = Depends(get_session)):
    """
    点击按钮后，正式将状态从 PLACEMENT 切换到 LEARNING
    """
    # status = db.exec(select(UserActiveStatus).where(UserActiveStatus.user_id == user_id)).first()
    status = get_user_status(db, user_id)
    if status:
        # 逻辑：找到第一个没掌握(0)的语法点，跳转到对应的 material_id
        # 这里简化处理：直接切到 LEARNING 阶段，Dispatcher 会负责分发具体的 material
        status.current_stage = "LEARNING"
        target_material = get_next_recommended_material(db, user_id)

        if target_material:
            status.current_material_id = target_material.material_id
            # 同时更新当前正在攻克的语法点 ID，方便后续练习追踪
            status.current_grammar_id = target_material.grammar_point_id

            # --- 新增修复逻辑：更新 Session ID ---
            # 查找该用户针对当前材料的“练习类型”Session
            exercise_sess = db.exec(
                select(Sessions).where(
                    Sessions.user_id == user_id,
                    Sessions.material_id == target_material.material_id,
                    Sessions.test_type == TestType.EXERCISE.value
                )
            ).first()

            if exercise_sess:
                status.current_session_id = exercise_sess.session_id
            # -----------------------------------
        else:
            # 如果全部掌握了，可以跳到“全部完成”页面或学习最后一个
            # st.warning("恭喜！摸底结果显示您已掌握全部内容。")
            return {"success": False, "msg": "已全部掌握，需补充跳转终结页面的逻辑"}
        db.add(status)
        db.commit()
        return {"success": True}
    return {"success": False, "msg": "用户状态异常"}


@app.post("/flow/start-exercise/{user_id}")
def start_exercise(user_id: int, db: Session = Depends(get_session)):
    # status = db.exec(select(UserActiveStatus).where(UserActiveStatus.user_id == user_id)).first()
    status = get_user_status(db, user_id)
    if status and status.current_stage == "LEARNING":
        # 核心：将状态改为练习中
        status.current_stage = "EXERCISING"
        db.add(status)
        db.commit()
        return {"success": True}
    return {"success": False}


@app.post("/eval/npcdm")
def npcdm_diagnosis(payload: dict = Body(...), db: Session = Depends(get_session)):
    """非参认知诊断模拟接口 (预留)"""
    # 模拟返回 A1-A5 的掌握情况
    user_id = payload['user_id']
    all_answers = get_all_answers_with_items_info(db, user_id)

    q_matrix, responses, history, n_correct = prepare_npcdm_data(all_answers)

    engine = DiagnosticSystem(q_matrix)
    knowledge_state = get_user_knowledge_state(db, user_id)
    tracker = LearningTracker()
    if knowledge_state:
        # 核心：将存储的 List 恢复为 NumPy 数组，供 Engine 使用
        tracker.counters = np.array(knowledge_state.counters, dtype=int)
        tracker.mastered_status = np.array(knowledge_state.mastered_status, dtype=bool)

    # 1. 拿旧的确认状态算权重 (用于给前测/旧题降权)
    confirmed_vec = tracker.get_confirmed_profile()
    weights = get_user_items_weights(history, confirmed_vec)

    # 2. 诊断出瞬时画像
    profile, distance = engine.diagnose(responses, weights)

    # 3. 更新并获取最新确认状态
    # 找到你的 user status，拿到当前的 grammar_id
    # (假设你的 A1 对应的 current_grammar_id 是 1，在数组里索引是 0，所以减 1)
    status = get_user_status(db, user_id)
    # current_idx = (status.current_grammar_id - 1) if (status and status.current_grammar_id) else 0
    if status and status.current_grammar_id:
        current_grammar_id = status.current_grammar_id
    else:
        current_grammar_id = None

    newly_unlocked, _ = tracker.update_and_check(
        profile,
        current_grammar_id=current_grammar_id
    )

    # 4. 基于最新状态推荐
    latest_confirmed = tracker.get_confirmed_profile()
    next_goal = engine.select_next_goal(latest_confirmed)

    # 5. 保存并返回
    # await db.save_tracker(user_id, tracker)
    # return {"next_goal": next_goal, "new_unlocks": newly_unlocked}

    return {
        'state_vector': profile.tolist(),  # estimated_state_vec,
        'mastery_probs': [1.0 if x else 0.0 for x in profile],
        'distance': distance,
        'n_correct': n_correct,

        # 路径引导关键字段
        'next_goal': next_goal,
        'newly_unlocked': newly_unlocked,

        # 追踪器持久化字段
        'counters': tracker.counters.tolist(),
        'mastered_status': tracker.mastered_status.tolist()
    }


@app.post("/api/tutor/chat")
def tutor_chat_endpoint(payload: dict = Body(...), db: Session = Depends(get_session)):
    user_id = payload.get('user_id')
    scene = payload.get('scene')
    ref_id = payload.get('reference_id')

    # 优先使用前端传来的 session_id，若后续查表发现不一致以表里为准
    current_session_id = payload.get('session_id')
    current_grammar_id = None

    # 用于喂给大模型的上下文变量
    material_content_text = ""
    item_info_text = ""
    item_feedback_text = ""
    student_profile_text = ""

    # ==========================================
    # 1. 智能提取上下文参数 & 准备大模型 Prompt 物料
    # ==========================================
    if scene == "LEARNING":
        material = db.get(LearningMaterials, ref_id)
        if material:
            current_grammar_id = material.grammar_point_id
            material_content_text = material.material  # 提取教材内容给 AI

    elif scene == "EXERCISING":
        item = db.get(Items, ref_id)  # 此时 ref_id 就是 item_id
        if item:
            current_grammar_id = item.grammar_point_id
            current_session_id = item.session_id

            # 核心补全：查询该学生在这道题上的作答记录
            ans_record = get_answer_record(db, user_id, ref_id, current_session_id)
            user_wrong_ans = ans_record.answer if ans_record else "未知"
            item_feedback_text = ans_record.feedback if ans_record else "暂无系统解析"

            # 组装题目信息
            item_info_text = (
                f"题干: {item.content}\n"
                f"选项: {item.options}\n"
                f"正确答案: {item.key}\n"
                f"学生错答: {user_wrong_ans}"
            )

            # 获取历史错题画像 (调用之前我们写的函数)
            student_profile_text = get_latest_historical_profile(
                db, user_id, current_grammar_id, current_session_id
            )

    # ==========================================
    # 2. 保存用户的提问到数据库
    # ==========================================
    save_chat_message(
        db=db,
        user_id=user_id,
        role="user",
        content=payload.get("message"),
        scene=scene,
        reference_id=ref_id,
        session_id=current_session_id,
        grammar_point_id=current_grammar_id
    )

    # ==========================================
    # 3. 获取极其干净的当前页聊天记录
    # ==========================================
    history_chat = get_current_context_chat_logs(
        db, user_id, scene, ref_id
    )

    def generate_and_save():
        full_reply = ""
        try:
            # 这里的 stream_chat_with_ai_tutor 会一个字一个字地吐出内容
            for chunk in chat_with_ai_tutor(
                    user_query=payload.get("message"),
                    scene=scene,
                    history_chat=history_chat,
                    material_content=material_content_text,
                    item_info=item_info_text,
                    item_feedback=item_feedback_text,
                    student_profile=student_profile_text
            ):
                full_reply += chunk  # 悄悄地把所有的字拼接起来
                yield chunk  # 实时把字推给前端

        except Exception as e:
            print(f"流式输出异常: {e}")
            error_msg = "\n*(抱歉，网络开小差了，请重试)*"
            full_reply += error_msg
            yield error_msg

        finally:
            # ==========================================
            # 【保存点 2】：保存 AI 的回答
            # 当 for 循环结束（大模型说完了），或者异常中断了
            # 就会触发 finally。此时我们将拼好的完整字符串 full_reply 存入数据库
            # ==========================================
            if full_reply.strip():  # 确保不是空字符串
                save_chat_message(
                    db=db,
                    user_id=user_id,
                    role="assistant",
                    content=full_reply,
                    scene=scene,
                    reference_id=ref_id,
                    session_id=current_session_id,
                    grammar_point_id=current_grammar_id
                )

    # 3. 立即返回流式响应（此时不会阻塞，后台会运行上面的 generate_and_save）
    return StreamingResponse(generate_and_save(), media_type="text/plain")


@app.post("/api/exercise/submit")
def item_submit(payload: dict = Body(...), db: Session = Depends(get_session)):
    item_id = payload.get("item_id")
    user_answer = payload.get("user_answer")
    user_id = payload.get("user_id")
    session_id = payload.get('session_id')

    # 1. 获取题目
    item = db.get(Items, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")

    # 2. 判断对错 (不区分大小写和首尾空格)
    is_correct = user_answer.strip().lower() == item.key.strip().lower()

    # 3. 调用 CRUD 存入 Answers 表
    submit_answer(db, user_id, item, user_answer, is_correct)
    check_and_mark_session_finished(db, session_id, user_id)
    is_finished = is_session_finished(db, session_id, user_id)

    # 3. 如果 Session 真的结束了，立刻执行“自动推进”逻辑
    if is_finished:
        # 更新session的n_correct
        update_session_n_correct(db, session_id, user_id)

    # 4. 返回结果
    return {
        "success": True,
        "is_correct": is_correct,
        "correct_answer": item.key,
        "is_session_finished": is_finished
    }


@app.post("/api/placement/submit-batch")
def submit_batch_answers(payload: dict = Body(...), db: Session = Depends(get_session)):
    user_id = payload.get("user_id")
    session_id = payload.get("session_id")
    answers_map = payload.get("answers")  # { "item_id": "ans" }

    if session_id is None:
        # print('============ 重设session_id ============')
        status = get_user_status(db, user_id)
        session_id = status.current_session_id

    for item_id, ans_text in answers_map.items():
        item = db.get(Items, int(item_id))
        item.session_id = session_id
        if item:
            # 判断对错
            is_correct = (ans_text.strip().lower() == item.key.strip().lower())
            # 调用 crud 写入 answers 表
            submit_answer(db, user_id, item, ans_text, is_correct)
    update_session_finish_status(db, session_id, user_id)
    return {"success": True}


@app.post("/update/session-status/{user_id}")
def update_status(payload: dict = Body(...), db: Session = Depends(get_session)):
    user_id = payload.get('user_id')

    # 1. 接收来自 NPCDM 和 Tracker 的最新结果
    # 注意：这里的 counters 和 mastered_status 已经是转换后的 List
    counters = payload.get('counters')
    mastered_status = payload.get('mastered_status')  # 对应 A1-A5 的确认状态
    state_vector = payload.get('state_vector')  # 瞬时诊断结果
    next_goal = payload.get('next_goal')  # 引擎推荐的下一个目标名
    newly_unlocked = payload.get('newly_unlocked', [])  # 本次新点亮的属性名

    distance = payload.get('distance')
    mastery_probs = payload.get('mastery_probs')
    n_correct = payload.get('n_correct')

    # 2. 获取当前用户状态
    status = get_user_status(db, user_id)
    if not status:
        raise HTTPException(status_code=404, detail="User status not found")

    # 3. 更新 Session 状态
    update_session_finish_status(db, status.current_session_id, user_id)

    # 4. 构造评估结果
    # 注意：现在的 grammar_vector 直接由 mastered_status 转换而来 (True/False -> 1/0)
    grammar_vec = [1 if x else 0 for x in mastered_status]

    eval_results = {
        "state_vector": state_vector,
        "grammar_vector": grammar_vec,   # 这里的 1/0 序列完全同步于 Tracker
        "mastery_probs": mastery_probs,  # payload.get('mastery_probs'),
        "mastery_level": cal_mastery_level(grammar_vec),  # 掌握了几个技能就是几级
        "distance": distance,
        "total_score": n_correct,  # payload.get('n_correct', 0),  # 这里建议改为 session 得分
        "counters": counters,
        "mastered_status": mastered_status,
    }

    # 5. 更新知识状态和历史记录
    update_knowledge_state_with_history(db, user_id, eval_results)

    # 6. 同步 UserActiveStatus
    # 传入 newly_unlocked 和 next_goal，让 sync 函数决定是前进、回退还是原地练习
    sync_status_with_knowledge(db, user_id, newly_unlocked, next_goal)

    # 7. 检查下一步动作
    status = get_user_status(db, user_id)

    # 如果没通关（next_goal 没变）且状态是 EXERCISING，则出新题
    if status.current_stage == "EXERCISING":
        init_session_exercise(user_id, db)

    return {
        "success": True,
        "next_stage": status.current_stage,
        "newly_unlocked": newly_unlocked,  # 给前端
        "next_goal": next_goal             # 给前端
    }


@app.post("/api/exercise/explanation")
def generate_explanation(payload: dict = Body(...), db: Session = Depends(get_session)):
    user_id = payload.get("user_id")
    session_id = payload.get("session_id")
    item_id = payload.get("item_id")
    user_ans = payload.get("user_answer")

    # ==========================================
    # 1. 查库：获取题目真实信息 (防篡改 & 补全选项)
    # ==========================================
    item = db.get(Items, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="找不到该题目")

    # 解析选项列表
    item_options_list = item.options.split('|') if item.options else []

    # ==========================================
    # 2. 查库：获取上下文 (知识点 + 学生画像)
    # ==========================================
    # 获取 Session 中的学生画像快照
    # 通过 grammar_point_id 去查之前的 Session
    student_profile_text = get_latest_historical_profile(
        db=db,
        user_id=user_id,
        grammar_point_id=item.grammar_point_id,
        current_session_id=session_id
    )

    material = get_learning_material_key_points(db, item.grammar_point_id)
    key_points_summary = material if material else "暂无该知识点的详细教研总结。"

    # ==========================================
    # 3. 调用 AI 解析 Agent
    # ==========================================
    try:
        # 调用 explanation_agent.py 里的函数
        agent_result = generate_error_explanation(
            item_content=item.content,
            item_options=item_options_list,
            student_wrong_ans=user_ans,
            correct_key=item.key,
            # grammar_concept=grammar_concept,
            key_points_summary=key_points_summary,
            student_profile=student_profile_text
        )

        if agent_result["status"] == "error":
            raise Exception("AI 生成解析失败")

        final_explanation = agent_result["explanation"]

    except Exception as e:
        # 兜底策略：如果大模型抽风或网络超时，返回一个标准的降级解析
        print(f"解析生成异常: {e}")
        formatted_summary = key_points_summary.replace('\n', '\n> ') if key_points_summary else "暂无规则说明"

        final_explanation = (
            f"💡 **正确答案**：{item.key}\n\n"
            f"很遗憾，你选择了 '{user_ans}'。\n\n"
            f"**核心规则回顾**：\n> {formatted_summary}\n\n"
            f"*(注：AI 导师暂时开了个小差，请先复习上方教材规则，或稍后再试哦！)*"
        )

    # ==========================================
    # 4. 保存到数据库的 feedback 字段
    # ==========================================
    # 确保你的 update_answer_feedback 能够正确根据 user_id, session_id, item_id 找到那条 Answers 记录并更新
    update_answer_feedback(db, user_id, session_id, item_id, final_explanation)

    return {
        "success": True,
        "explanation": final_explanation
    }


# 后测API
# 在 main_api.py 中添加以下内容

from typing import List


# 1. 获取指定语法点的后测题目 (test_type=2)
@app.post("/api/post_test/questions")
async def get_post_test_questions(
        payload: dict = Body(...),
        db: Session = Depends(get_session)
):
    # 1. 打印原始数据（你已经做过了）

    # 2. 数据清洗：从字典中提取所有的 grammar_point_id 的值
    # 针对你打印的格式 {'test_type_1': 2, 'grammar_point_id_1_1': 4, ...}
    raw_ids = payload.get("grammar_point_ids", [])

    processed_ids = []
    if isinstance(raw_ids, dict):
        # 如果收到的是字典，提取所有包含 'grammar_point_id' 关键词的键对应的值
        processed_ids = [
            int(v) for k, v in raw_ids.items()
            if "grammar_point_id" in k
        ]
    elif isinstance(raw_ids, list):
        # 如果收到的是列表，确保元素是整数
        processed_ids = [int(x) for x in raw_ids]


    # 3. 执行查询
    if not processed_ids:
        return []

    statement = select(Items).where(
        Items.test_type == TestType.POST_TEST.value,  # 后测
        Items.grammar_point_id.in_(processed_ids),
        Items.is_deleted == False
    )

    questions = db.exec(statement).all()
    return questions


# 2. 提交后测答案
@app.post("/api/post_test/submit")
async def submit_post_test(
    payload: List[dict] = Body(...),
    db: Session = Depends(get_session)
):
    if not payload:
        return {"status": "error", "message": "No data submitted"}

    user_id = payload[0]["user_id"]
    if not user_id:
        return {"status": "error", "message": "No data"}

    total_questions = len(payload)  # 计算题目总数
    correct_count = sum(1 for ans in payload if ans["is_correct"])  # 计算正确题数
    # user_id = payload[0]["user_id"] if payload else None

    # 尝试找一个现有的后测会话，没有就建一个
    post_session_stmt = select(Sessions).where(
        Sessions.user_id == user_id,
        Sessions.test_type == TestType.POST_TEST.value
    )
    post_session = db.exec(post_session_stmt).first()

    if not post_session:
        post_session = Sessions(
            user_id=user_id,
            test_type=TestType.POST_TEST.value,  # 标记为后测会话
            is_finished=True,
            material_id=1,
            n_items=total_questions,
            n_correct=correct_count,
            response_time=0.0
        )
        db.add(post_session)
        db.flush()  # 获取生成的 session_id
        db.refresh(post_session)

        if post_session.session_id is None or post_session.session_id <= 0:
            # 如果还是拿不到，尝试通过 session_id 属性的正确名称（可能是 id）获取
            # 部分模型定义可能是 id 而不是 session_id
            real_sid = getattr(post_session, "session_id", getattr(post_session, "id", None))
        else:
            real_sid = post_session.session_id

    for i, ans_data in enumerate(payload):
        # 这里可以直接调用你已有的 submit_answer 逻辑或手动插入
        # submit_answer(db, user_id, item, user_answer, is_correct)
        new_answer = Answers(
            user_id=ans_data["user_id"],
            item_id=ans_data["item_id"],
            item_number=i + 1,
            answer=ans_data["user_answer"],
            correct=ans_data["is_correct"],
            is_correct=ans_data["is_correct"],
            feedback='',
            response_time=0.0,
            session_id=real_sid
        )
        db.add(new_answer)
    db.commit()
    return {"status": "success", "message": "后测结果已保存"}


# 处理结算失败后的用户分流
@app.post("/flow/user-decision/{user_id}")
def handle_user_decision(user_id: int, choice: str = Body(embed=True), db: Session = Depends(get_session)):
    status = get_user_status(db, user_id)
    if not status or status.current_stage != "WAITING_DECISION":
        raise HTTPException(status_code=400, detail="当前状态无法进行此操作")

    if choice == "exercise":
        # 直接调用 AI 出题器，会自动把 stage 改回 EXERCISING 并绑定新的 session_id！
        init_session_exercise(user_id, db)
    elif choice == "learning":
        # 选择复习，直接把状态切回 LEARNING 即可。
        # 此时 material_id 和 grammar_id 依然保留着当前的难点记录，完美对接！
        status.current_stage = "LEARNING"
        db.add(status)
        db.commit()
    else:
        raise HTTPException(status_code=400, detail="未知的选择")

    return {"success": True}


@app.get("/api/post_test/report/{user_id}")
async def get_filtered_test_report(user_id: int, db: Session = Depends(get_session)):
    try:
        grammar_map = {
            1: "A1 非真实性识别",
            2: "A2 时态回退逻辑",
            3: "A3 命令语气逻辑",
            4: "A4 固定句型触发",
            5: "A5 主从句时态匹配"
        }

        # 过滤掉用户本次没选的题目
        post_stmt = select(Answers, Items.grammar_point_id).join(
            Items, Answers.item_id == Items.item_id
        ).where(
            Answers.user_id == user_id,
            Items.test_type == 4  # 只看后测
        )
        post_results = db.exec(post_stmt).all()

        # 提取后测涉及到的语法点集合
        active_grammar_ids = {g_id for _, g_id in post_results}

        if not active_grammar_ids:
            return []

        # 获取这些特定语法点的前测数据
        pre_stmt = select(Answers, Items.grammar_point_id).join(
            Items, Answers.item_id == Items.item_id
        ).where(
            Answers.user_id == user_id,
            Items.test_type == 1,
            Items.grammar_point_id.in_(list(active_grammar_ids))
        )
        pre_results = db.exec(pre_stmt).all()

        # 初始化统计（仅针对 active_grammar_ids）
        stats = {
            g_id: {
                "name": grammar_map.get(g_id, f"未知-{g_id}"),
                "pre": {"correct": 0, "total": 0},
                "post": {"correct": 0, "total": 0}
            }
            for g_id in active_grammar_ids
        }

        # 填充后测数据
        for ans, g_id in post_results:
            stats[g_id]["post"]["total"] += 1
            if ans.correct:
                stats[g_id]["post"]["correct"] += 1

        # 填充前测数据
        for ans, g_id in pre_results:
            stats[g_id]["pre"]["total"] += 1
            if ans.correct:
                stats[g_id]["pre"]["correct"] += 1

        # 计算结果
        report_data = []
        for g_id, data in stats.items():
            pre_rate = (data["pre"]["correct"] / data["pre"]["total"] * 100) if data["pre"]["total"] > 0 else 0
            post_rate = (data["post"]["correct"] / data["post"]["total"] * 100) if data["post"]["total"] > 0 else 0

            report_data.append({
                "name": data["name"],
                "pre_rate": round(pre_rate, 1),
                "post_rate": round(post_rate, 1),
                "improvement": round(post_rate - pre_rate, 1)
            })

        return report_data
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/user/{user_id}/stats", response_model=Dict[str, Any])
def get_user_stats(user_id: int, db: Session = Depends(get_session)):
    """
    获取用户的总得分和学习进度。
    数据来源: KnowledgeState 表
    """
    # 查询当前用户最新的知识状态
    knowledge_state = get_user_knowledge_state(db, user_id)

    if not knowledge_state:
        # 如果是刚注册还没做摸底测试的用户，进度和分数都是 0
        return {
            "success": True,
            "data": {
                "score": 0,
                "progress": 0,
                "mastered_count": 0,
                "total_points": 5  # 假设默认有5个知识点
            }
        }

    # 1. 获取总得分
    total_score = knowledge_state.total_score

    # 2. 计算学习进度
    # mastered_status 形式类似: [True, False, False, True, False]
    mastered_array = knowledge_state.mastered_status or []

    total_points = len(mastered_array) if mastered_array else 5
    mastered_count = sum(1 for status in mastered_array if status is True)

    # 防止除以 0，计算百分比
    progress_percent = int((mastered_count / total_points) * 100) if total_points > 0 else 0

    return {
        "success": True,
        "data": {
            "score": total_score,
            "progress": progress_percent,
            "mastered_count": mastered_count,
            "total_points": total_points
        }
    }
