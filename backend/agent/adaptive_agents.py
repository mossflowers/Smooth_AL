import os
import random
import instructor
from openai import OpenAI
from pydantic import BaseModel, Field
from typing import List, Optional

# ==========================================
# 1. 初始化 DeepSeek 客户端与 Instructor
# ==========================================
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY")  # , "your_deepseek_api_key_here"

# DeepSeek 完全兼容 OpenAI SDK，我们用 instructor 包装它以获得强制 JSON 输出能力
client = instructor.from_openai(
    OpenAI(api_key=DEEPSEEK_API_KEY, base_url="https://api.deepseek.com/v1"),
    mode=instructor.Mode.TOOLS  # 使用 Tool Calling 模式强制输出结构化数据
)


# ==========================================
# 2. 定义 Pydantic 数据结构 (强类型约束)
# ==========================================
class StudentProfile(BaseModel):
    """用于存储对学生聊天和错题总结的结构"""
    mastery_assessment: str = Field(description="对学生当前知识点掌握情况的总体评价，50字以内")
    specific_misconceptions: List[str] = Field(description="总结出的学生易错点、混淆点，列表形式，最多3项")
    recommended_focus: str = Field(description="给后续出题系统的建议：重点应该考察什么内容，50字以内")


class CurriculumContext(BaseModel):
    """新增：当前知识点所在的教学大纲上下文"""
    target_skill: str               # 例如: "一般过去时"
    material_summary: str           # 新增：刚刚学过的教材要点/核心例句
    forbidden_concepts: List[str]   # 新增：绝对不能出现的后续高级语法（如："现在完成时", "定语从句", "虚拟语气"）
    # 新增字段：专门用于控制出题的认知层级和题型
    assessment_guideline: str = Field(default="综合考查规则应用", description="该知识点的专门出题指导方针")


class GeneratedItem(BaseModel):
    item_type: int = Field(
        description=(
            "【请优先决定本题题型】 1为单选题，2为单空填空题。\n"
            "绝对禁令：如果题干(content)中出现了两个及以上的空（___），本字段【必须且只能】为 1（单选题）！严禁出多空填空题！"
        )
    )

    content: str = Field(
        description=(
            "题干内容。请根据 Assessment Guideline 的要求灵活调整：\n"
            "1. 【A1级别特赦令】：如果当前要求生成的考点是【A1】，绝对不准出现任何 '___'，必须是一段包含情景和问题的完整阅读理解文本！\n"
            "2. 【禁止括号提示】：绝对禁止在题干中出现括号提示词！严禁出现 '___ (be)' 这种格式，只能写单纯的 '___'！\n"
            "3. 【填空题单空限制】：如果 item_type 是 2，题干中【最多只能出现一个】 '___'！\n"
            "4. 【多空必单选】：如果想在题干中挖两个 '___'，那么 item_type 必须是 1！\n"
            "5. 【词汇限制】：必须使用极其简单、常见的日常基础词汇（CEFR B1级别）。严禁使用复杂生僻词汇。\n"
        )
    )

    hint_word: Optional[str] = Field(
        default=None,
        description="【仅限填空题】空缺处单词的原形，例如：'go', 'be', 'have'。选择题请设为 null"
    )
    # 修正 1: 选项改为可选的字符串形式
    options: Optional[str] = Field(
        default=None,
        description=(
            "如果是单选题，请将四个选项用 '|' 拼接，例如 'is|were|are|be'。如果是填空题，此字段必须为 null。\n"
            "如果题干有两个空，选项内请用逗号隔开，例如：'were, would go|was, will go|had been, would go|is, goes'。\n"
            "填空题此字段必须为 null。"
        )
    )
    # 修正 2: key 为具体的正确文本
    key: str = Field(description="正确答案的精确文本。对于单选必须是 options 中的一个；填空则为正确的单词/词组")

    analysis: str = Field(description="该题的内部解析，说明设置了什么陷阱")


class ItemBatch(BaseModel):
    """批量生成题目的结构"""
    items: List[GeneratedItem]


class JudgeResult(BaseModel):
    """多维度的命题质量评估"""
    thought_process: str = Field(description="综合评估出题质量、干扰项水平以及常识排除可能性的分析过程")
    predicted_key: str = Field(description="裁判独立算出的正确答案文本")
    is_target_aligned: bool = Field(description="是否精准考察了目标知识点，而非其他边缘知识？")    # 轻微瑕疵：可能略微超纲，但能做
    has_good_distractors: bool = Field(description="干扰项/语境是否能有效迷惑有该薄弱点的学生？")  # 轻微瑕疵：干扰项太弱，题目太简单
    is_not_guessable: bool = Field(description="是否【无法】仅凭常识、语感或题干漏洞猜出答案？")    # 轻微瑕疵：可以靠常识猜出来
    is_within_scope: bool = Field(description="题干和选项是否【严格遵守】了词汇限制，且【没有】使用任何被禁止的高级语法？")
    is_fatal_error: bool = Field(description="是否有致命错误：如没有正确答案、有多个正确答案、存在明显语法错误")


# ==========================================
# 3. Agent 1: 学习总结 Agent (Chat Summary)
# ==========================================
def summarize_student_profile(target_skill: str, chat_logs: str, wrong_history: str) -> StudentProfile:
    """
    根据历史对话和错题，总结学生的薄弱点
    """
    system_prompt = "你是一位专业的教研主管，擅长通过学生的历史提问和错题记录，精准诊断出他的认知盲区。"
    user_prompt = f"""
    【当前目标知识点】：{target_skill}
    【学生近期提问记录】：
    {chat_logs if chat_logs else "无提问记录"}
    【学生近期错题记录】：
    {wrong_history if wrong_history else "无错题记录"}

    请严格按照 JSON 格式输出该学生的学情画像（StudentProfile）。
    """

    # 自动返回强类型的 StudentProfile 对象
    profile = client.chat.completions.create(
        model="deepseek-chat",
        response_model=StudentProfile,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ],
        temperature=0.3  # 总结任务温度调低，保证稳定性
    )
    return profile


# ==========================================
# 4. Agent 2: 题目裁判 Agent (Judge Agent)
# ==========================================
def judge_item(item: GeneratedItem, profile: StudentProfile, curriculum: CurriculumContext) -> dict:
    """
    专家级裁判：多维度评审题目效度
    """
    system_prompt = """
    你是一位资深的教育测量学与语言测试命题专家。
    你的任务是严格审核 LLM 生成的练习题是否符合高质量的教学测验标准。
    你的审核极其严苛，拒绝任何“可以通过常理盲猜”、“干扰项太假”、“偏离目标考察点”、“不超纲”的低质题目。
    """

    # 根据题型构建提示语中的题目展示方式
    if item.item_type == 1:
        options_display = f"选项 (以|分隔): {item.options}"
        distractor_rule = "单选标准：必须评估干扰项是否具备足够的混淆性，是否能精准捕捉学生的误解。"
    else:
        options_display = "无选项 (填空题)"
        distractor_rule = "填空标准：必须评估上下文是否提供了且仅提供了唯一的语义和语法线索，不存在多种正确填法的可能。"

    user_prompt = f"""
    【考察目标】：{curriculum.target_skill}
    【目标学生易错点】：{", ".join(profile.specific_misconceptions)}
    
    【严禁超纲要求】：绝对禁止使用的语法/句型：{", ".join(curriculum.forbidden_concepts)}

    【待审题目】：
    题干：{item.content}
    {options_display}

    请首先自己独立做这道题得出正确答案（predicted_key），然后从以下三个维度严格评审：
    1. 目标对齐度：是否纯粹考察了 {curriculum.target_skill}，有没有超纲？
    2. 混淆/线索质量：{distractor_rule}
    3. 防盲猜性：学生是否可以通过一般常识、或者是题干中给的暗示直接猜出，而根本不需要掌握该语法点？
    4. 未超纲性 (is_within_scope)：题干是否过于复杂？是否偷偷用到了被禁止的高级语法？
    """

    try:
        judge_res = client.chat.completions.create(
            model="deepseek-chat",
            response_model=JudgeResult,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            temperature=0.1
        )

        # 核心校验逻辑升级：
        # 1. 裁判计算出的文本答案与出题人一致 (忽略大小写和首尾空格)
        answers_match = judge_res.predicted_key.strip().lower() == item.key.strip().lower()

        # 致命错误：大模型算出的答案跟出题答案不一致，或者裁判判定有致命错误
        if not answers_match or judge_res.is_fatal_error:
            print(f"🚫 [裁判拦截 - 致命错误] 题干: {item.content[:20]}...")
            print(f"   原因: 答案不匹配 (原:{item.key}, 裁:{judge_res.predicted_key}) 或 is_fatal_error=True")
            return {"status": "REJECT"}  # 坚决不能用

        # 完美题目：三个严格标准都达标
        if judge_res.is_target_aligned and judge_res.has_good_distractors and judge_res.is_not_guessable and judge_res.is_within_scope:
            return {"status": "PERFECT"}

        # 瑕疵题目：答案是对的，只是干扰项不好或容易猜
        print(f"⚠️ [裁判降级 - 瑕疵备胎] 题干: {item.content[:20]}...")
        print(f"   原因: 目标对齐={judge_res.is_target_aligned}, 干扰项={judge_res.has_good_distractors}, 防盲猜={judge_res.is_not_guessable}")
        return {"status": "ACCEPTABLE"}

    except Exception as e:
        # 💡 核心修复：捕获裁判 Agent 自身的运行错误
        print(f"❌ [裁判 API 异常] 题目判定失败: {e}")
        # 如果裁判自己都崩溃了，为了安全起见，我们坚决不把这道不明身份的题放进题库
        return {"status": "REJECT"}


# ==========================================
# 5. Agent 3: 批量出题 Agent (精简极速版 - 移除裁判)
# ==========================================
def generate_adaptive_session_items(profile: StudentProfile, curriculum: CurriculumContext, target_count: int = 5):
    """
    极速出题模式：取消裁判校验循环，单次请求直接生成目标数量的题目，大幅降低 503 概率。
    """
    # 1. 注入随机场景，强迫大模型跳出 I were a bird 的思维定式
    scenarios = [
        "日常生活 (Daily Life)", "职场/商务 (Workplace/Business)",
        "科幻/未来 (Sci-Fi/Future)", "历史事件 (Historical)",
        "校园生活 (Campus)", "社交媒体/网络 (Social Media)",
        "旅行/探险 (Travel/Adventure)", "家庭/亲情 (Family)"
    ]
    # 每次出题随机选两个场景混搭
    selected_scenarios = random.sample(scenarios, 2)

    # 2. 严谨的 System Prompt：既定规则又定调性
    system_prompt = f"""
        你是一位极其严谨且富有创造力的英语教育专家。你的任务是严格按照 JSON Schema 生成 {target_count} 道英语练习题。

        【反雷同与场景强制要求】：
        1. 绝对禁止使用常见的课本陈词滥调（例如：If I were a bird, If I had money, If I knew the answer）。
        2. 题干必须原创，请将题目背景设定在以下场景中：{', '.join(selected_scenarios)}。
        3. 词汇限制：必须使用简单、常见的日常基础词汇（初中/CEFR B1级别），严禁使用复杂生僻词汇（如 archaeologist, quantum）！

        【严格的格式与出题规范】：
        1. content (题干): 
           - 挖空必须使用连续下划线 `___`。
           - 绝对禁止在题干中使用括号提示词（严禁出现 `___ (be)` 这种格式）！
        2. item_type (题型):
           - 单选为 1，填空为 2。
           - 致命禁令：只要题干(content)里出现了两个及以上的 `___`，本题【必须且只能】出成单选题（item_type=1）！绝对禁止出两空填空题！
        3. hint_word (提示词):
           - 仅限单空填空题。必须提供空缺处单词的**原形**（如 'be', 'finish', 'go'）。选择题或判断题此字段必须为 null。
        4. options (选项):
           - 仅限单选题。必须严格提供4个选项，使用 `|` 拼接。如果题干有两个空，选项内请用逗号隔开（例如：is, goes|were, would go）。填空题必须为 null。
    
        "【逻辑与常识强制要求】："
        "题目造句必须严格符合人类真实生活的因果逻辑与常识！"
        "❌ 错误示范（语法对但逻辑荒谬）：If I had lost my passport yesterday, I would be at the airport now.（丢了护照怎么可能还能去机场登机？）"
        "✅ 正确示范（逻辑通顺）：If I had not lost my passport yesterday, I would be on the beach right now."
        "在设计动作及其导致的后果时，务必检查前后语义是否自洽！"
    """

    is_a1_stage = "A1" in curriculum.target_skill  # 请根据你的实际变量名调整

    if is_a1_stage:
        item_distribution = f"生成总数：{target_count} 道题。🔥 注意：当前为A1阶段，所有题目【必须全部为单选题 (item_type=1)】，要求0道填空题！"
    else:
        item_distribution = f"生成总数：{target_count} 道题。其中单选题 {target_count // 2} 道，填空题 {target_count - target_count // 2} 道。"

    # 然后将 item_distribution 注入到 user_prompt 中

    # 3. 针对学生的 User Prompt：定位考点与难度
    user_prompt = f"""
        【考察核心知识点】：{curriculum.target_skill}
        【知识点详细说明】：{curriculum.material_summary}
        【学生当前掌握情况】：{profile.mastery_assessment}
        【学生易错点提示】：{', '.join(profile.specific_misconceptions) if profile.specific_misconceptions else '暂无'}
        【极其重要的出题指导方针 (Assessment Guideline)】：{curriculum.assessment_guideline}
        【出题需求】：
        1. 生成总数：{item_distribution} 
        2. 干扰项设计：单选题的错误选项必须针对学生的“易错点”进行设计，具有强迷惑性。
        3. 语法限制：禁止涉及以下未学概念：{", ".join(curriculum.forbidden_concepts) if curriculum.forbidden_concepts else '无'}。
        """

    print(f"🚀 正在基于场景 {selected_scenarios} 生成多样化题目...")

    try:
        # 仅发一次请求，直接要齐所有题目
        batch_result = client.chat.completions.create(
            model="deepseek-chat",
            response_model=ItemBatch,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            temperature=0.7
        )

        # items = batch_result.items[:target_count]
        # 转换字典返回
        result_list = []
        for item in batch_result.items:
            d = item.model_dump() if hasattr(item, "model_dump") else item.dict()

            # 2. 新增的打乱选项逻辑：判断是选择题（item_type == 1）且选项存在
            if d.get("item_type") == 1 and d.get("options"):
                # 按 '|' 切割成列表
                opt_list = d["options"].split("|")
                # 随机打乱列表
                random.shuffle(opt_list)
                # 再用 '|' 拼装回字典中
                d["options"] = "|".join(opt_list)

            result_list.append(d)
        return result_list[:target_count]

    except Exception as e:
        print(f"❌ [出题 API 异常]: {e}")
        # 如果依然报错，返回空列表，让后端逻辑能优雅处理（比如提示用户重试）
        return []

