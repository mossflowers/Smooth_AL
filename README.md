# Smooth-AL

Smooth-AL is a prototype adaptive learning system for English subjunctive mood learning. It combines a Non-Parametric Cognitive Diagnosis Model (NPCDM) with LLM-powered agents to diagnose learners' knowledge states, recommend learning paths, generate practice items, and provide personalized feedback.

[中文说明](README.zh-CN.md)

## Demo

<video src="assets/smooth-al-demo.mp4" controls width="100%"></video>

If the video player does not render on your GitHub page, open the demo here: [assets/smooth-al-demo.mp4](assets/smooth-al-demo.mp4).

## Why This Project

Adaptive learning systems often face two practical bottlenecks:

- **Cold start**: parametric cognitive diagnosis models need large-scale response data before they can estimate learners' latent skills reliably.
- **Content engineering cost**: high-quality personalized materials and questions are expensive to create manually.

Smooth-AL addresses these issues by using NPCDM for diagnosis without pre-trained item parameters, and LLM agents for personalized material support, item generation, feedback, and tutoring.

## Core Workflow

1. **Pre-test**: learners complete a baseline test on English subjunctive mood.
2. **Cognitive diagnosis**: NPCDM estimates mastery over five core skills.
3. **Adaptive learning**: the system recommends learning materials based on the diagnosed weak points.
4. **Personalized practice**: LLM agents generate targeted exercises for the current skill.
5. **Feedback and tutoring**: learners receive error explanations and can chat with an AI tutor during learning or remediation.
6. **Post-test**: learners complete a focused post-test to compare learning gains.

## Cognitive Skill Map

| Skill | Name | Description |
| --- | --- | --- |
| S1 | Sense of Unreality | Distinguish facts from assumptions and detect subjunctive meaning in context. |
| S2 | Backshifting Rule | Apply the rule of moving verb tense one step back in subjunctive structures. |
| S3 | Mandative Subjunctive | Recognize `(should) + base verb` after triggers such as `suggest` and `demand`. |
| S4 | Fixed Patterns Recognition | Identify subjunctive logic in patterns such as `wish`, `as if`, and `if only`. |
| S5 | Main-Clause Consistency | Maintain tense and logic consistency in mixed conditional sentences. |

The main learning path is `S1 -> S2 -> S4 -> S5`, while `S3` is treated as an independent path.

## System Architecture

- **Frontend**: static Vue 3 interface loaded from `frontend/index.html`.
- **Backend**: FastAPI application in `backend/`.
- **Diagnosis engine**: NPCDM with item-type weighting and time-decay weighting.
- **LLM integration**: DeepSeek-compatible OpenAI API calls through `openai` and `instructor`.
- **Database**: MySQL stores users, sessions, items, answers, knowledge states, learning materials, and chat logs.

## LLM Agents

- **Student Profile Agent**: summarizes wrong-answer history, chat logs, and NPCDM results into a learner profile.
- **Item Generation Agent**: creates targeted practice questions for the learner's weak skill.
- **Feedback Agent**: generates personalized explanations after wrong answers.
- **AI Tutor Agent**: supports contextual Q&A during learning and remediation.

## Preliminary Test Result

A small preliminary test was conducted with MSc AI & EdTech students. After excluding one participant who used external AI assistance during the post-test, five valid participants remained. The observed post-test accuracy improved for most learned grammar points, commonly by **20% to 60%**. Because the sample size was small, the result should be read as prototype evidence rather than a scientific efficacy claim.

## Project Structure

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

## Setup

Create a virtual environment and install dependencies:

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Create a `.env` file from `.env.example` and fill in your MySQL and DeepSeek API settings:

```bash
copy .env.example .env
```

Initialize the database with seed data:

```bash
python -m backend.data.seed_data
```

Start the backend:

```bash
uvicorn backend.main:app --reload
```

Open `frontend/index.html` in a browser. The frontend expects the backend at `http://127.0.0.1:8000`.

## Notes for GitHub Video Playback

The repository includes the demo video at `assets/smooth-al-demo.mp4`. GitHub usually provides the most reliable inline playback when the video is uploaded as a GitHub asset, for example by dragging the MP4 into a GitHub issue/comment/README editor and using the generated `https://github.com/.../assets/...` URL on its own line. A repository-relative MP4 link is kept here as a fallback so visitors can still click and play the demo.

## Future Work

- Pre-generate and expert-review a larger item bank instead of generating all items in real time.
- Run controlled experiments with larger participant groups.
- Tune NPCDM thresholds and weighting parameters through simulation.
- Add gamification mechanics such as dynamic scoring, randomized review events, and narrative-driven practice.
