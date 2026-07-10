import os
from openai import OpenAI

DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY")  # , "your_deepseek_api_key_here"

raw_client = OpenAI(
    api_key=DEEPSEEK_API_KEY,
    base_url="https://api.deepseek.com/v1"
)


def check_intent_is_english_study(user_query: str, history_chat: str = "") -> bool:
    """
    极简的意图判断：只返回 'YES' 或 'NO'，速度极快。
    增加了 history_chat 传参，让分类器知道上下文，防止“只防守不接球”。
    """
    try:
        # 组装带上下文的用户输入
        if history_chat.strip():
            user_content = f"【最近的对话上下文】：\n{history_chat}\n\n【用户最新回复】：{user_query}\n请根据上下文判断用户的回复是否相关？"
        else:
            user_content = f"【用户输入】：{user_query}"

        # 使用非流式调用，且限定只能输出几个 token，成本极低
        response = raw_client.chat.completions.create(
            model="deepseek-chat", # 或者用更便宜的小模型
            messages=[
                {
                    "role": "system",
                    "content": (
                        "你是一个极其精准的意图分类器。判断用户的最新输入是否与‘英语学习’或‘当前的教学对话’有关。\n"
                        "【必须输出 YES 的情况（只要满足其一）】：\n"
                        "1. 询问词汇、短语、句子的意思，或要求翻译（即使包含科技/游戏等专有名词）。\n"
                        "2. 讨论、询问或【回答】题目相关内容（如：'这题不懂'、'为什么选A'、'我选B'）。\n"
                        "3. 用户的输入中包含了【英语语法概念或术语】（如：'是陈述语气'、'虚拟语气'、'过去完成时'、'主语'等）。\n"
                        "4. 用户在【回答】AI老师提出的教学问题（即使是很短的陈述，如：'是对的'、'不会'、'不知道'）。\n"
                        "5. 表达学习状态的正常互动（如：'听懂了'、'原来如此'、'继续'、'再出一题'）。\n"
                        "【必须输出 NO 的情况】：\n"
                        "要求写代码（如Python/Java）、问与学习毫不相关的时事八卦、与教学上下文完全无关的纯闲聊（如'今天天气真好'、'你多大了'）。\n"
                        "请严格只输出'YES'或'NO'，严禁输出任何其他字符。"
                    )
                },
                {"role": "user", "content": user_content}
            ],
            max_tokens=5,
            temperature=0
        )
        result = response.choices[0].message.content.strip().upper()
        return "YES" in result
    except Exception as e:
        print(f"意图分类器异常，默认放行: {e}")
        return True  # 如果判断失败，默认放行，保证可用性


def chat_with_ai_tutor(
        user_query: str,
        scene: str,  # "LEARNING" 或 "EXERCISING"
        history_chat: str = "",  # 之前的对话记录
        # ==== 学习场景专属入参 ====
        material_content: str = "",
        # ==== 练习场景专属入参 ====
        item_info: str = "",
        item_feedback: str = "",
        student_profile: str = ""
) -> dict:
    """
    具备场景感知的 AI Tutor，一边接收大模型结果，一边 yield 给外层
    """
    # ==========================================
    # 第一步：快速拦截（解决了“回复一串才拒绝”的问题，并修复了上下文截断 Bug）
    # ==========================================
    # 将 history_chat 传给意图分类器！
    if not check_intent_is_english_study(user_query, history_chat):
        yield "抱歉，我是您的英语辅导老师，只能回答与英语学习相关的问题哦。咱们还是聊聊语法或题目吧！😊"
        return  # 直接结束，不再调用大模型生成逻辑

    # 基础人设（贯穿始终）
    base_system = (
        "你是一位极其专业、有耐心且幽默的英语辅导老师。\n"
        "【核心护栏】：如果学生聊游戏、闲聊或提出与英语学习毫无关系的问题，请礼貌地把话题拉回英语学习。\n"
        "【语言风格】：使用亲切、口语化的中文，核心术语带上英文。尽量精简排版，使用表情符号。\n"
    )

    # 动态构建系统 Prompt 和 用户 Prompt
    if scene == "LEARNING":
        system_prompt = base_system + (
            "【当前场景】：学生正在阅读教材。\n"
            "【教学策略】：\n"
            "1. 当学生表示不懂某个概念时，**严禁使用反问句**，必须立刻用大白话进行清晰、直接的解释。\n"
            "2. 多用生活中的类比来解释抽象的语法。\n"
            "3. 解释清楚后，可以举一个全新的、极其简单的例句，问学生是否理解。\n"
            f"【学生正在阅读的教材内容参考】：\n{material_content}"
        )
        context_prompt = "学生正处于阅读教材阶段。"

    elif scene == "EXERCISING":
        system_prompt = base_system + (
            "【当前场景】：学生刚做错了一道题，或者看完了系统的错题解析，仍有疑问。\n"
            "【教学策略】：\n"
            "1. 绝不能直接把最终答案喂给学生。\n"
            "2. 采用温和的引导法：如果学生问‘这题为什么错’，请引导他关注题干中的关键词。\n"
            "3. 如果学生明确表示完全不懂或极度困惑，请停止引导，直接为他拆解这句话的语法结构。\n"
            f"【学生易错画像参考】：{student_profile}\n"
        )
        context_prompt = (
            f"【当前题目信息】：\n{item_info}\n"
            f"【系统刚刚给学生的解析】：\n{item_feedback}\n"
        )
    else:
        raise ValueError("未知的场景参数")

    user_prompt = f"""
    {context_prompt}

    【近期对话历史】：
    {history_chat}

    【学生最新发言】：{user_query}
    """

    try:
        response = raw_client.chat.completions.create(
            model="deepseek-chat",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            temperature=0.4,  # 对话可以稍微灵活一点
            stream=True
        )

        for chunk in response:
            # 提取每一个小块的文本
            content = chunk.choices[0].delta.content
            if content:
                yield content

    except Exception as e:
        print(f"AI Tutor 异常: {e}")
        yield "抱歉，老师刚刚开了个小差，你能把问题换个说法再问一次吗？"
