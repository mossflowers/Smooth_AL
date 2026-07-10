const { createApp, ref, reactive, computed, nextTick, watch } = Vue;

const BACKEND_URL = "http://127.0.0.1:8000";

const app = createApp({
    setup() {
        // ===== Core State =====
        const currentStage = ref('LOGIN');
        const dispatcherAction = ref('');
        const currentData = ref({});
        const userAnswer = ref('');
        const loading = ref(false);
        const loadingText = ref('处理中...');

        // ===== User State =====
        const loginForm = reactive({ username: '', password: '' });
        const user = reactive({ username: '', score: 0, progress: 0, id: null });

        // ===== Exercise State =====
        const showFeedback = ref(false);
        const lastEvalResult = ref(null);
        const lastUserAns = ref('');
        const currentQData = ref(null);
        const sessionId = ref(null);

        // ===== Placement Test State =====
        const placementItems = ref([]);
        const placementAnswers = reactive({});
        const placementCurrentIdx = ref(0);
        const placementSessionId = ref(null);
        const placementTotal = computed(() => placementItems.value.length);

        // ===== AI Tutor State =====
        const aiLocked = ref(true);
        const aiThinking = ref(false); // AI 思考中状态
        const chatHistory = ref([
            { role: 'assistant', content: '您好！我是您的 AI 教师。如果您对内容有疑问，请随时提问。' }
        ]);
        const chatInput = ref('');
        const currentTutorRefId = ref(null);

        // ===== Settlement Feedback State =====
        const settlementFeedback = ref('');

        // ===== Utility =====
        const renderMarkdown = (text) => text ? marked.parse(text) : '';

        const showLoadingOverlay = (text = '处理中...') => {
            loadingText.value = text;
            loading.value = true;
        };
        const hideLoadingOverlay = () => {
            loading.value = false;
        };

        const scrollToBottom = () => {
            nextTick(() => {
                const box = document.getElementById('chat-box');
                if (box) box.scrollTop = box.scrollHeight;
            });
        };

        // ===== Login Error State =====
        const loginError = ref('');

        // ===== API Helpers =====
        const apiPost = async (endpoint, data = null, params = null) => {
            try {
                const opts = { headers: { 'Content-Type': 'application/json' } };
                const url = new URL(`${BACKEND_URL}${endpoint}`);
                if (params) Object.entries(params).forEach(([k, v]) => url.searchParams.set(k, v));
                const res = await fetch(url.toString(), { method: 'POST', body: data ? JSON.stringify(data) : null, ...opts });
                if (!res.ok) {
                    try {
                        const errBody = await res.json();
                        return { ...errBody, _httpError: true, _httpStatus: res.status };
                    } catch {
                        throw new Error(`HTTP ${res.status}`);
                    }
                }
                return await res.json();
            } catch (e) {
                console.error(`API POST ${endpoint} failed:`, e);
                return { _httpError: true, _networkError: true, msg: e.message };
            }
        };

        const apiGet = async (endpoint) => {
            try {
                const res = await fetch(`${BACKEND_URL}${endpoint}`);
                if (!res.ok) throw new Error(`HTTP ${res.status}`);
                return await res.json();
            } catch (e) {
                console.error(`API GET ${endpoint} failed:`, e);
                alert(`后端连接失败: ${e.message}`);
                return null;
            }
        };

        // ===== Fetch User Stats (Score & Progress) =====
        const fetchUserStats = async () => {
            if (!user.id) return;
            try {
                const res = await apiGet(`/api/user/${user.id}/stats`);
                if (res && res.success) {
                    user.score = res.data.score;
                    user.progress = res.data.progress;
                }
            } catch (e) {
                console.error("Failed to fetch user stats:", e);
            }
        };

        // ===== Login =====
        const handleLogin = async () => {
            loginError.value = '';
            if (!loginForm.username || !loginForm.password) {
                loginError.value = '用户名和密码不能为空！';
                return;
            }
            showLoadingOverlay('正在登录...');
            const res = await apiPost('/auth/login', { username: loginForm.username, password: loginForm.password });
            hideLoadingOverlay();
            if (res && res.success) {
                loginError.value = '';
                user.id = res.user_id;
                user.username = loginForm.username;
                currentStage.value = 'CONTENT';
                
                // 登录成功立刻拉取顶部状态
                await fetchUserStats();
                
                fetchNextStep();
            } else if (res) {
                if (res._networkError) {
                    loginError.value = '网络连接失败，请检查后端是否启动。';
                } else if (res._httpError) {
                    loginError.value = '账号或密码错误，请重试。';
                } else {
                    loginError.value = res.msg || '登录失败，请重试。';
                }
            } else {
                loginError.value = '网络连接失败，请检查后端是否启动。';
            }
        };

        // ===== Dispatcher: Fetch Next Step =====
        const fetchNextStep = async () => {
            const res = await apiGet(`/flow/next-step/${user.id}`);
            if (!res) return;

            const action = res.action;
            let data = res.data || {};

            if (action === 'REDIRECT_TO_LEARNING') {
                showLoadingOverlay('正在生成诊断报告...');
                const reportRes = await apiGet(`/flow/placement-report/${user.id}`);
                hideLoadingOverlay();
                if (reportRes && reportRes.success) {
                    data = { ...data, ...reportRes };
                }
            }

            dispatcherAction.value = action;
            currentData.value = { ...data }; 
            sessionId.value = data.session_id || null;

            if (action !== 'CONTINUE_EXERCISE') {
                showFeedback.value = false;
                lastEvalResult.value = null;
                lastUserAns.value = '';
                currentQData.value = null;
            }

            if (currentStage.value !== 'CONTENT') {
                currentStage.value = 'CONTENT';
            }

            updateTutorState(action, data);
        };

        // ===== AI Tutor State Update =====
        const updateTutorState = (action, data) => {
            let allowAi = false;
            let scene = null;
            let refId = null;

            if (action === 'SHOW_MATERIAL') {
                allowAi = true;
                scene = 'LEARNING';
                refId = data.material_id;
            } else if (action === 'CONTINUE_EXERCISE') {
                const itemId = currentQData.value ? currentQData.value.item_id : data.item_id;
                if (showFeedback.value || (lastEvalResult.value !== null)) {
                    allowAi = true;
                    scene = 'EXERCISING';
                    refId = itemId;
                }
            }

            aiLocked.value = !allowAi;

            if (allowAi && refId) {
                if (refId !== currentTutorRefId.value) {
                    chatHistory.value = [
                        { role: 'assistant', content: '您好！我是您的 AI 教师。如果您对内容有疑问，请随时提问。' }
                    ];
                    currentTutorRefId.value = refId;
                }
            }
        };

        const startPlacement = async () => {
            showLoadingOverlay('正在进入测试页面...');
            const res = await apiPost(`/flow/init-placement/${user.id}`);
            hideLoadingOverlay();
            if (res) {
                fetchNextStep();
            }
        };

        const normalizeItemType = (val) => {
            if (val === undefined || val === null) return null;
            return Number(val);
        };

        const placementCurrentItem = computed(() => {
            if (placementItems.value.length === 0) return null;
            return placementItems.value[placementCurrentIdx.value];
        });

        const placementItemType = computed(() => {
            const item = placementCurrentItem.value;
            if (!item) return null;
            return normalizeItemType(item.item_type);
        });

        const placementOptions = computed(() => {
            const item = placementCurrentItem.value;
            if (!item) return [];
            const opts = item.options || item.item_options || '';
            if (!opts) return [];
            return opts.split('|').filter(o => o.trim());
        });

        const placementPrev = () => {
            if (placementCurrentIdx.value > 0) {
                savePlacementAnswer();
                placementCurrentIdx.value--;
            }
        };

        const placementNext = () => {
            if (placementCurrentIdx.value < placementTotal.value - 1) {
                savePlacementAnswer();
                placementCurrentIdx.value++;
            }
        };

        const savePlacementAnswer = () => {
            const item = placementCurrentItem.value;
            if (!item) return;
            if (userAnswer.value && String(userAnswer.value).trim() !== '') {
                placementAnswers[item.id] = userAnswer.value;
            }
        };

        const loadPlacementAnswer = () => {
            const item = placementCurrentItem.value;
            if (!item) return;
            const prev = placementAnswers[item.id];
            userAnswer.value = prev || '';
        };

        const submitPlacementBatch = async () => {
            savePlacementAnswer();

            if (Object.keys(placementAnswers).length < placementTotal.value) {
                alert(`还有题目未完成！（已答 ${Object.keys(placementAnswers).length}/${placementTotal.value}）`);
                return;
            }

            showLoadingOverlay('正在分析你的语法掌握情况... 🧠');
            const saveRes = await apiPost('/api/placement/submit-batch', {
                user_id: user.id,
                session_id: placementSessionId.value,
                answers: { ...placementAnswers }
            });
            if (saveRes && saveRes.success) {
                const evalRes = await apiPost(`/eval/placement/${user.id}`);
                hideLoadingOverlay();
                if (evalRes) {
                    await fetchUserStats();
                    
                    Object.keys(placementAnswers).forEach(k => delete placementAnswers[k]);
                    placementCurrentIdx.value = 0;
                    placementItems.value = [];
                    fetchNextStep();
                }
            } else {
                hideLoadingOverlay();
            }
        };

        watch(dispatcherAction, (newAction) => {
            if (newAction === 'DO_PLACEMENT_TEST_FULL_PAPER') {
                const items = currentData.value.items || [];
                placementItems.value = items;
                placementSessionId.value = currentData.value.session_id;
                placementCurrentIdx.value = 0;
                Object.keys(placementAnswers).forEach(k => delete placementAnswers[k]);
                userAnswer.value = '';
                loadPlacementAnswer();
            }
        });

        watch(placementCurrentIdx, () => {
            loadPlacementAnswer();
        });

        const submitExerciseAnswer = async () => {
            if (!userAnswer.value || !String(userAnswer.value).trim()) {
                alert('请先完成题目！');
                return;
            }

            const qData = currentQData.value || currentData.value;
            const itemId = qData.item_id;
            const itemSessionId = qData.session_id || sessionId.value;
            
            const itemScore = qData.score ? Number(qData.score) : 1;

            showLoadingOverlay('正在评估答案...');
            const res = await apiPost('/api/exercise/submit', {
                item_id: itemId,
                user_answer: String(userAnswer.value).trim(),
                user_id: user.id,
                session_id: itemSessionId
            });
            hideLoadingOverlay();

            if (res && res.success) {
                lastEvalResult.value = res;
                lastUserAns.value = String(userAnswer.value).trim();
                
                if (res.is_correct) {
                    user.score += itemScore;
                }
                
                if (!currentQData.value) {
                    currentQData.value = { ...currentData.value };
                }
                updateTutorState(dispatcherAction.value, currentData.value);
            }
        };

        const requestExplanation = async () => {
            const qData = currentQData.value || currentData.value;
            const itemId = qData.item_id;
            const itemSessionId = qData.session_id || sessionId.value;

            showLoadingOverlay('AI 老师正在分析错因...');
            const res = await apiPost('/api/exercise/explanation', {
                user_id: user.id,
                session_id: itemSessionId,
                item_id: itemId,
                user_answer: lastUserAns.value,
                correct_answer: lastEvalResult.value.correct_answer
            });
            hideLoadingOverlay();

            if (res) {
                currentData.value.explanation = res.explanation;
                showFeedback.value = true;
            }
        };

        const goToNextQuestion = () => {
            showFeedback.value = false;
            lastEvalResult.value = null;
            lastUserAns.value = '';
            currentQData.value = null;
            userAnswer.value = '';
            fetchNextStep();
        };

        const finishMaterial = async () => {
            showLoadingOverlay('正在生成专属练习题...');
            const res = await apiPost(`/flow/init-session-exercise/${user.id}`);
            hideLoadingOverlay();
            if (res && res.success) {
                fetchNextStep();
            } else {
                alert('生成练习题失败，请检查后端报错。');
            }
        };

        const submitSettlement = async () => {
            showLoadingOverlay('正在评估知识状态... 🧠');
            const cdmRes = await apiPost('/eval/npcdm', { user_id: user.id });
            if (cdmRes) {
                const newlyUnlocked = cdmRes.newly_unlocked || [];
                const nextGoal = cdmRes.next_goal;
                const res = await apiPost(`/update/session-status/${user.id}`, {
                    user_id: user.id,
                    state_vector: cdmRes.state_vector,
                    mastery_probs: cdmRes.mastery_probs,
                    distance: cdmRes.distance,
                    n_correct: cdmRes.n_correct,
                    counters: cdmRes.counters,
                    mastered_status: cdmRes.mastered_status,
                    newly_unlocked: newlyUnlocked,
                    next_goal: nextGoal
                });
                hideLoadingOverlay();

                if (res) {
                    await fetchUserStats();
                    
                    if (nextGoal === 'Mastery Complete') {
                        settlementFeedback.value = '🏆 **太神了！** 系统检测到您已通关全部语法点！即将进入结课总结...';
                    } else if (newlyUnlocked.length > 0) {
                        const unlockedStr = newlyUnlocked.join(', ');
                        settlementFeedback.value = `🎉 **恭喜！** 经综合诊断，您已掌握【阶段 ${unlockedStr}】！准备为您生成下一阶段的学习资料...`;
                    } else {
                        settlementFeedback.value = '💪 **巩固提醒：** 诊断显示当前知识点还需要再夯实一下哦！即将为您生成针对性的强化练习题...';
                    }

                    setTimeout(() => {
                        settlementFeedback.value = '';
                        fetchNextStep();
                    }, 2500);
                }
            } else {
                hideLoadingOverlay();
            }
        };

        const userDecision = async (choice) => {
            showLoadingOverlay(choice === 'learning' ? '正在准备复习材料...' : '正在呼叫 AI 老师为您定制专属强化题...');
            const res = await apiPost(`/flow/user-decision/${user.id}`, { choice });
            hideLoadingOverlay();
            if (res !== null) {
                fetchNextStep();
            }
        };

        const startLearning = async () => {
            showLoadingOverlay('正在为您定制学习路径...');
            const res = await apiPost(`/flow/start-learning/${user.id}`);
            hideLoadingOverlay();
            if (res && res.success) {
                fetchNextStep();
            }
        };

        const resetAll = () => {
            currentStage.value = 'LOGIN';
            dispatcherAction.value = '';
            currentData.value = {};
            userAnswer.value = '';
            user.id = null;
            user.username = '';
            user.score = 0;
            user.progress = 0;
            showFeedback.value = false;
            lastEvalResult.value = null;
            lastUserAns.value = '';
            currentQData.value = null;
            sessionId.value = null;
            Object.keys(placementAnswers).forEach(k => delete placementAnswers[k]);
            placementCurrentIdx.value = 0;
            placementItems.value = [];
            placementSessionId.value = null;
            chatHistory.value = [
                { role: 'assistant', content: '您好！我是您的 AI 教师。如果您对内容有疑问，请随时提问。' }
            ];
            currentTutorRefId.value = null;
            aiLocked.value = true;
            aiThinking.value = false;
            settlementFeedback.value = '';
            loginError.value = '';
            loginForm.username = '';
            loginForm.password = '';
        };

        // ===== AI Tutor Chat =====
        const sendChatMessage = async () => {
            if (!chatInput.value.trim() || aiLocked.value || aiThinking.value) return;
            const text = chatInput.value.trim();
            chatHistory.value.push({ role: 'user', content: text });
            chatInput.value = '';
            
            nextTick(() => {
                const ta = document.querySelector('textarea');
                if (ta) ta.style.height = 'auto';
            });
            scrollToBottom();

            // 🚀 核心改动：开启思考动画
            aiThinking.value = true;
            scrollToBottom();

            let scene = null;
            let refId = null;
            if (dispatcherAction.value === 'SHOW_MATERIAL') {
                scene = 'LEARNING';
                refId = currentData.value.material_id;
            } else if (dispatcherAction.value === 'CONTINUE_EXERCISE') {
                scene = 'EXERCISING';
                refId = currentQData.value ? currentQData.value.item_id : currentData.value.item_id;
            }

            const itemSessionId = sessionId.value;

            try {
                const res = await fetch(`${BACKEND_URL}/api/tutor/chat`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        user_id: user.id,
                        session_id: itemSessionId,
                        scene: scene,
                        reference_id: refId,
                        message: text
                    })
                });

                if (!res.ok) throw new Error(`HTTP ${res.status}`);

                const reader = res.body.getReader();
                const decoder = new TextDecoder();
                let fullReply = '';
                
                // 🚀 核心改动：追踪是否是第一个数据块
                let isFirstChunk = true;
                let assistantIdx = -1;

                while (true) {
                    const { done, value } = await reader.read();
                    
                    // 只有当真正拿到第一个 token 时，才关闭思考动画并新建气泡
                    if (isFirstChunk) {
                        aiThinking.value = false;
                        isFirstChunk = false;
                        assistantIdx = chatHistory.value.length;
                        chatHistory.value.push({ role: 'assistant', content: '' });
                        scrollToBottom();
                    }
                    
                    if (done) break;

                    const chunk = decoder.decode(value, { stream: true });
                    fullReply += chunk;
                    
                    // 流式写入当前气泡
                    if (assistantIdx !== -1) {
                        chatHistory.value[assistantIdx].content = fullReply;
                        scrollToBottom();
                    }
                }
                
                // 处理极端情况：如果 API 直接返回 done，没有给任何数据，也要保证把动画关掉
                if (isFirstChunk) {
                    aiThinking.value = false;
                }

            } catch (e) {
                console.error('Tutor chat failed:', e);
                // 发生错误时确保关闭动画
                aiThinking.value = false;
                chatHistory.value.push({ role: 'assistant', content: '抱歉，网络连接出了点小问题。' });
            }
            scrollToBottom();
        };

        const isPlacementLastQuestion = computed(() => {
            return placementCurrentIdx.value === placementTotal.value - 1;
        });

        const placementAnsweredCount = computed(() => {
            return Object.keys(placementAnswers).length;
        });

        const displayQuestionContent = computed(() => {
            if (dispatcherAction.value === 'CONTINUE_EXERCISE') {
                const qData = currentQData.value || currentData.value;
                if (!qData) return '';
                let content = qData.item_content || '';
                const hint = qData.hint_word;
                const itemType = normalizeItemType(qData.item_type);
                if (itemType === 2 && hint) {
                    content = content.replace('___', `___ (${hint})`);
                }
                return content;
            }
            return '';
        });

        const exerciseOptions = computed(() => {
            if (dispatcherAction.value === 'CONTINUE_EXERCISE') {
                const qData = currentQData.value || currentData.value;
                if (!qData) return [];
                const itemType = normalizeItemType(qData.item_type);
                const opts = qData.item_options || qData.options || '';
                if (itemType === 1 && opts) {
                    return opts.split('|').filter(o => o.trim());
                }
            }
            return [];
        });

        const exerciseItemType = computed(() => {
            if (dispatcherAction.value === 'CONTINUE_EXERCISE') {
                const qData = currentQData.value || currentData.value;
                if (!qData) return null;
                return normalizeItemType(qData.item_type); 
            }
            return null;
        });

        return {
            currentStage, dispatcherAction, loginForm, user, currentData, userAnswer,
            aiLocked, aiThinking, chatHistory, chatInput, loading, loadingText, loginError,
            showFeedback, lastEvalResult, lastUserAns, currentQData, sessionId,
            placementItems, placementAnswers, placementCurrentIdx, placementSessionId,
            settlementFeedback, placementItemType, placementOptions,
            placementTotal, placementCurrentItem, isPlacementLastQuestion,
            placementAnsweredCount, displayQuestionContent, exerciseOptions, exerciseItemType,
            handleLogin, fetchNextStep, startPlacement,
            placementPrev, placementNext, savePlacementAnswer, submitPlacementBatch,
            submitExerciseAnswer, requestExplanation, goToNextQuestion,
            finishMaterial, submitSettlement, userDecision, startLearning,
            sendChatMessage, renderMarkdown, resetAll,
            showLoadingOverlay, hideLoadingOverlay
        };
    }
});

app.mount('#app');