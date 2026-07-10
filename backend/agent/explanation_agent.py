import os
import instructor
from openai import OpenAI
from pydantic import BaseModel, Field
from sqlmodel import Session, select, desc
from backend.models import Sessions


DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY")  # , "your_deepseek_api_key_here"

# DeepSeek 完全兼容 OpenAI SDK，我们用 instructor 包装它以获得强制 JSON 输出能力
client = instructor.from_openai(
    OpenAI(api_key=DEEPSEEK_API_KEY, base_url="https://api.deepseek.com/v1"),
    mode=instructor.Mode.TOOLS  # 使用 Tool Calling 模式强制输出结构化数据
)

class ErrorExplanation(BaseModel):
    """强制要求 AI 输出结构化的解析，并携带 Markdown 排版"""
    core_concept: str = Field(
        description="一句话点明这道题考察的核心语法概念。请适当使用 Markdown 加粗（**关键词**）和 Emoji。"
    )
    why_wrong: str = Field(
        description="针对学生选错的选项解释为什么错。必须使用 Markdown 格式（如对重点词加粗、使用 `行内代码` 标记选项等）进行排版，避免纯文本大段落。"
    )
    how_to_fix: str = Field(
        description="正确的解题路径。必须使用 Markdown 格式（建议使用 - 列表、加粗、引用）增强可读性，方便学生记忆。"
    )


def generate_error_explanation(
        item_content: str,
        item_options: list[str],
        student_wrong_ans: str,
        correct_key: str,
        key_points_summary: str,
        student_profile: str
) -> dict:
    """
    生成个性化且排版精美的 Markdown 错题解析
    """
    system_prompt = (
        "你是一个极其耐心、专业的英语 AI 辅导老师。你的任务是为做错题的学生提供个性化解析。\n"
        "【核心要求】：\n"
        "1. 语气亲切、鼓励，多用具有亲和力的 Emoji。\n"
        "2. 不要只是机械地翻译句子，要直击语法痛点。\n"
        f"3. 参考该学生的画像特点：{student_profile}，用他能听懂的方式解释。\n"
        "4. 输出内容必须包含丰富的 Markdown 排版（如 **加粗**、`英文单词`、分段、列表），绝不能输出干瘪的纯文本段落。"
    )

    user_prompt = f"""
    【教材核心总结】：{key_points_summary}

    【待解析题目】：
    题干：{item_content}
    选项：{', '.join(item_options) if item_options else '无(填空题)'}

    【作答情况】：
    正确答案：{correct_key}
    学生错选：{student_wrong_ans}

    请结合上述【教材核心总结】，分析选错的原因，并给出纠正方法。
    """

    try:
        explanation: ErrorExplanation = client.chat.completions.create(
            model="deepseek-chat",
            response_model=ErrorExplanation,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            temperature=0.3
        )

        # 组装成层次分明、排版精美的 Markdown 文本
        feedback_text = (
            f"### 🎯 考点诊断\n"
            f"> {explanation.core_concept}\n\n"
            f"### 🧐 错因分析\n"
            f"{explanation.why_wrong}\n\n"
            f"### 💡 掌握技巧\n"
            f"{explanation.how_to_fix}"
        )
        return {"status": "success", "explanation": feedback_text}

    except Exception as e:
        return {"status": "error",
                "explanation": "❌ **解析生成失败**\n\n抱歉，网络似乎开了个小差，请先复习该知识点的核心规则哦。"}


def get_latest_historical_profile(db: Session, user_id: int, grammar_point_id: int, current_session_id: int) -> str:
    """
    根据目标知识点，获取学生最近一次历史练习的画像
    """
    # 查找该学生在这个知识点上，最近一次的练习Session（排除当前正在进行的）
    statement = (
        select(Sessions)
        .where(Sessions.user_id == user_id)
        .where(Sessions.target_grammar_id == grammar_point_id)
        .where(Sessions.session_id != current_session_id)  # 排除当下
        .where(Sessions.student_profile != None)  # 确保该记录有画像
        .order_by(desc(Sessions.session_id))  # 取最新的一条
    )
    last_session = db.exec(statement).first()

    if not last_session or not last_session.student_profile:
        # 【冷启动处理】：学生第一次学这个知识点，或者之前没留下画像
        return "这是该学生首次练习此知识点，暂无历史薄弱点数据。请直接根据当前错题给出基础、详细的解析。"

    # 解析上一轮留下的画像
    prof_dict = last_session.student_profile
    profile_text = (
        f"该学生在上一轮练习后的状态是 -> "
        f"掌握度评价: {prof_dict.get('mastery_assessment', '未知')}; "
        f"历史易错点: {', '.join(prof_dict.get('specific_misconceptions', []))}"
    )

    return profile_text


# --- 新增一个轻量的 AI 总结生成器 ---
def generate_ai_report_summary(mastered: list, weak: list) -> str:
    """让 AI 老师用简短、鼓励的语气点评摸底结果"""
    if not weak:
        prompt = "学生在虚拟语气摸底测试中，全对！请用 50 个字热烈表扬他，并告诉他可以直接进入进阶挑战了。"
    elif not mastered:
        prompt = "学生在虚拟语气摸底测试中，全军覆没。请用 50-80 个字极其温柔、耐心地安慰他，告诉他万事开头难，AI 老师会陪他从零开始，一步步拿下这些语法。"
    else:
        prompt = f"学生在虚拟语气的摸底中，掌握了：{', '.join(mastered)}；但还需要努力攻克：{', '.join(weak)}。请以 AI 老师的口吻写一段 80 字左右的点评。先肯定他掌握的部分，再鼓励他接下来的学习计划，语气要亲切幽默，多用 Emoji。"

    try:
        # 使用你最快的小模型即可，比如 deepseek-chat
        response = client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "user", "content": prompt}],
            max_tokens=150,
            temperature=0.6
        )
        return response.choices[0].message.content.strip()
    except Exception:
        # 降级方案：如果大模型抽风了，用固定文本兜底，保证系统可用
        return "摸底测试已完成！系统已经为你定制了专属的学习路径，准备好开始接下来的查漏补缺了吗？我们一起加油！💪"
