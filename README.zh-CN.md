# Smooth-AL 智能自适应学习平台

Smooth-AL 是一个面向英语虚拟语气学习的自适应学习系统原型。系统结合非参数认知诊断模型（NPCDM）和大语言模型智能体，用于诊断学习者知识状态、推荐学习路径、生成个性化练习题，并提供错题反馈和 AI 辅导。

[English README](README.md)

## 演示视频

<video src="assets/smooth-al-demo.mp4" controls width="100%"></video>

如果 GitHub 页面没有直接显示播放器，可以点击打开视频：[assets/smooth-al-demo.mp4](assets/smooth-al-demo.mp4)。

## 项目动机

当前自适应学习系统常见两个实际瓶颈：

- **冷启动问题**：多数参数化认知诊断模型依赖大量作答数据，系统早期很难稳定估计学习者能力。
- **内容工程成本高**：高质量、个性化的学习材料和测试题通常需要教师投入大量时间开发。

本项目用 NPCDM 解决早期数据不足的问题，并用 LLM 智能体降低个性化内容生成和反馈生成的成本。

## 核心学习流程

1. **摸底测试**：学习者完成英语虚拟语气前测。
2. **认知诊断**：NPCDM 根据作答情况估计五个核心技能的掌握状态。
3. **自适应学习**：系统根据薄弱点推荐对应学习材料。
4. **个性化练习**：LLM 智能体围绕当前薄弱技能生成针对性练习。
5. **反馈与辅导**：答错后生成个性化解析，学习或纠错阶段可与 AI Tutor 对话。
6. **后测评估**：学习结束后进行后测，比较学习前后的准确率变化。

## 五个核心技能

| 技能 | 名称 | 定义 |
| --- | --- | --- |
| S1 | 非真实性识别 | 区分事实与假设，识别语境中的虚拟含义。 |
| S2 | 时态回退规则 | 掌握虚拟语气中动词时态后退一格的规则。 |
| S3 | 命令虚拟语气 | 识别 `suggest`、`demand` 等触发词后的 `(should) + 动词原形`。 |
| S4 | 固定句型识别 | 识别 `wish`、`as if`、`if only` 等句型中的虚拟逻辑。 |
| S5 | 主从句一致性 | 在混合条件句中保持主句与从句的时间线和逻辑一致。 |

主学习路径为 `S1 -> S2 -> S4 -> S5`，`S3` 作为相对独立的学习路径处理。

## 系统架构

- **前端**：`frontend/index.html` 中的 Vue 3 静态页面。
- **后端**：`backend/` 中的 FastAPI 服务。
- **诊断引擎**：NPCDM，并加入题型权重和时间衰减权重。
- **LLM 接入**：通过 OpenAI SDK 兼容 DeepSeek API，并用 `instructor` 约束结构化输出。
- **数据库**：MySQL 保存用户、学习状态、题目、作答、知识状态、教材和聊天记录。

## 智能体设计

- **Student Profile Agent**：整合错题记录、聊天记录和 NPCDM 结果，生成学生画像。
- **Item Generation Agent**：根据薄弱知识点和学生画像生成练习题。
- **Feedback Agent**：学生答错后生成个性化错因解析。
- **AI Tutor Agent**：在学习和纠错阶段提供上下文相关的问答辅导。

## 初步测试结果

项目完成后进行了小规模原型测试。测试对象为 MSc AI & EdTech 学生，其中一名因后测使用外部 AI 工具被剔除，最终保留 5 名有效参与者。结果显示，多数学习过的语法点后测准确率提升 **20% 到 60%**。由于样本量较小，该结果只能说明原型具备初步可行性，不能直接作为严格的科学有效性结论。

## 项目结构

```text
.
├── assets/
│   └── smooth-al-demo.mp4
├── backend/
│   ├── agent/
│   ├── api/
│   ├── core/
│   ├── crud/
│   ├── data/
│   ├── evaluator/
│   ├── main.py
│   └── models.py
├── frontend/
│   ├── app.js
│   ├── index.html
│   ├── logo.png
│   └── styles.css
├── final_check.docx
├── README.md
└── README.zh-CN.md
```

## 本地运行

创建虚拟环境并安装依赖：

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

根据 `.env.example` 创建 `.env`，填写 MySQL 和 DeepSeek API 配置：

```bash
copy .env.example .env
```

初始化数据库和测试数据：

```bash
python -m backend.data.seed_data
```

启动后端：

```bash
uvicorn backend.main:app --reload
```

然后用浏览器打开 `frontend/index.html`。前端默认连接 `http://127.0.0.1:8000`。

## GitHub 视频播放建议

仓库中已保留演示视频：`assets/smooth-al-demo.mp4`。如果希望 GitHub 首页像一些项目那样直接显示可播放的视频，最稳定的做法是把 MP4 拖入 GitHub 的 issue、comment 或 README 编辑器，让 GitHub 生成 `https://github.com/.../assets/...` 形式的视频资源链接，再把该链接单独放在 README 中。当前 README 同时保留了仓库内视频链接，确保浏览者至少可以点击播放。

## 后续工作

- 预生成并由专家审核题库，减少实时生成等待时间。
- 扩大样本并开展随机对照实验。
- 通过模拟实验优化 NPCDM 权重和掌握阈值。
- 引入积分、随机事件和剧情化练习等游戏化机制。
