from sqlmodel import Session, select, func
from backend.models import Sessions, Answers, Items, TestType


def get_placement_session(db: Session, user_id: int):
    """获取用户唯一的摸底测试会话"""
    return db.exec(
        select(Sessions).where(
            Sessions.user_id == user_id,
            Sessions.test_type == TestType.PRE_TEST.value
        )
    ).first()


def is_finished_post_test(db: Session, user_id: int):
    stmt = select(Sessions).where(
        Sessions.user_id == user_id,
        Sessions.test_type == TestType.POST_TEST.value,
        Sessions.is_finished == True
    )
    finished_session = db.exec(stmt).first()
    return finished_session is not None


def check_session_has_answers(db: Session, session_id: int, user_id: int) -> bool:
    """检查某个会话是否已经有了提交记录"""
    # 只要有一条记录，就说明试卷已提交（针对整卷提交场景）
    first_ans = db.exec(
        select(Answers).where(Answers.session_id == session_id, Answers.user_id == user_id)
    ).first()
    return first_ans is not None


def count_session_answers(db: Session, session_id: int, user_id: int) -> bool:
    """统计session中的题目数量"""
    return db.exec(
        select(func.count(Answers.answer)).where(Answers.session_id == session_id, Answers.user_id == user_id)
    ).one()


def get_next_item_in_session(db: Session, user_id: int, session_id: int):
    # 1. 找出这个 Session 所有的题目 ID
    # 2. 找出该用户在这个 Session 已经做过的题目 ID
    subquery = select(Answers.item_id).where(
        Answers.user_id == user_id,
        Answers.session_id == session_id
    )

    # 3. 找出一个不在已做列表中的题目
    statement = select(Items).where(
        Items.session_id == session_id,
        Items.item_id.not_in(subquery)  # 排除已做的
    ).order_by(Items.item_number.asc())

    return db.exec(statement).first()


def get_all_answers_with_items_info(db: Session, user_id: int):
    """
    一次性获取用户所有作答结果及其对应的语法点向量
    """
    # 使用 join 同时查询 Answers 和 Items
    # 我们只需要 Answers 的 correct 字段和 Items 的 test_type grammar_points 字段

    statement = (
        select(
            Answers.item_id.label("item_id"),
            Answers.correct.label("correct"),
            Items.test_type.label("test_type"),
            Items.item_type.label("item_type"),
            Items.n_options.label("n_options"),
            Items.grammar_points.label("grammar_points"),
            Items.session_id.label("session_id")
        )
        .join(Items, Answers.item_id == Items.item_id)
        .where(Answers.user_id == user_id)
    )
    return db.exec(statement).all()


def get_answer_record(db: Session, user_id: int, item_id: int, session_id: int):
    statement = select(Answers).where(
        Answers.user_id == user_id,
        Answers.item_id == item_id,
        Answers.session_id == session_id
    )
    return db.exec(statement).first()


# 新增：保存答案时记录题目类型
# def submit_answer(db: Session, user_id: int, item: Items, user_ans: str, is_correct: bool, feedback: str = '', response_time: float = 0.0):
#     new_ans = Answers(
#         user_id=user_id,
#         item_id=item.item_id,
#         item_number=item.item_number,
#         session_id=item.session_id,
#         answer=user_ans,
#         correct=is_correct,
#         # 核心：将题目本身的类型记录到答案表中
#         item_type=item.item_type,
#         feedback=feedback,
#         response_time=response_time
#     )
#     db.add(new_ans)
#     db.commit()


def submit_answer(db: Session, user_id: int, item: Items, user_ans: str, is_correct: bool, feedback: str = '', response_time: float = 0.0):
    # 1. 先去数据库里查，这道题是不是已经答过了？
    statement = select(Answers).where(
        Answers.user_id == user_id,
        Answers.session_id == item.session_id,
        Answers.item_id == item.item_id
    )
    existing_record = db.exec(statement).first()

    if existing_record:
        # 2. 如果已经存在，直接【更新】答案即可，不要新增！
        existing_record.answer = user_ans
        existing_record.correct = is_correct
        # 如果有其他字段也顺便更新
        db.add(existing_record)
    else:
        # 3. 如果没查到，说明是第一次答，正常【新增】插入
        new_ans = Answers(
            user_id=user_id,
            item_id=item.item_id,
            item_number=item.item_number,
            session_id=item.session_id,
            answer=user_ans,
            correct=is_correct,
            # 核心：将题目本身的类型记录到答案表中
            item_type=item.item_type,
            feedback=feedback,
            response_time=response_time
        )
        db.add(new_ans)

    db.commit()  # 最后统一提交


def update_answer_feedback(db: Session, user_id: int, session_id: int, item_id: int, feedback: str):
    """
    根据用户、会话和题目ID，更新对应答题记录的反馈（解析）字段
    """
    statement = select(Answers).where(
        Answers.user_id == user_id,
        Answers.session_id == session_id,
        Answers.item_id == item_id
    )
    ans_record = db.exec(statement).first()
    if ans_record:
        ans_record.feedback = feedback
        db.add(ans_record)
        db.commit()
        db.refresh(ans_record)
    return ans_record


def get_forbidden_concepts(grammar_id: int):
    """
    根据当前的知识点ID（A1~A5），动态生成严禁 LLM 使用的超纲语法点列表。
    主干线: A1(1) -> A2(2) -> A4(4) -> A5(5)
    独立线: A3(3)
    """

    # 明确定义每个高阶技能的“特征描述”，方便大模型理解并避开
    # 注意：描述要具体到句型或标志词
    CONCEPT_A2 = "时态回退规则（绝对禁止考察对过去的假设使用 past perfect 'had done'，只允许涉及最基础的 present 假设）"
    CONCEPT_A3 = "命令语气/Mandative Subjunctive（绝对禁止在题干或选项中出现 suggest, insist, order, essential, important 等要求从句动词用原形的句式）"
    CONCEPT_A4 = "固定句型触发（绝对禁止出现 wish, would rather, it is high time, as if, as though 等特殊虚拟引导词）"
    CONCEPT_A5 = "混合时间/错综虚拟（绝对禁止主从句时间不一致的句式，如 if从句对过去假设但主句对现在假设）"

    if grammar_id == 1:
        # 学习 A1 (非真实性识别)：刚建立概念
        # 超纲：后续所有具体的时态变形法则、特殊句型全部禁止
        forbidden = [CONCEPT_A2, CONCEPT_A3, CONCEPT_A4, CONCEPT_A5]

    elif grammar_id == 2:
        # 学习 A2 (时态回退逻辑)：掌握了基本的 if 回退
        # 超纲：禁止 A3 的动词原形考法，禁止 A4 的特殊引导词，禁止 A5 的混合时间
        forbidden = [CONCEPT_A3, CONCEPT_A4, CONCEPT_A5]

    elif grammar_id == 3:
        # 学习 A3 (命令语气逻辑)：独立线，逻辑简单直接是动词原形
        # 超纲：为了防止语境干扰，屏蔽复杂的回退规则和特殊句型
        # (通常A3的句式很固定，屏蔽其他虚拟形式能让大模型专注考查 suggest/essential)
        forbidden = [CONCEPT_A2, CONCEPT_A4, CONCEPT_A5]

    elif grammar_id == 4:
        # 学习 A4 (固定句型触发)：进入主干的高级阶段
        # 已经掌握了A1, A2。
        # 超纲：禁止 A5 的混合时间，同时为了聚焦，排除不相关的 A3
        forbidden = [CONCEPT_A3, CONCEPT_A5]

    elif grammar_id == 5:
        # 学习 A5 (主从句时态匹配)：终极 Boss
        # 此时学生已经学完了主干线的所有内容。
        # 超纲：仅排除不相关的独立线 A3（可选），以确保题目纯粹考察时态交叉
        forbidden = [CONCEPT_A3]

    else:
        # 默认兜底：如果超出 1-5 范围，默认不限制（或全限制）
        forbidden = []

    return forbidden
