import math
import numpy as np
from backend.models import TestType, ItemType


def prepare_npcdm_data(all_answers):
    q_matrix, responses, history = {}, {}, []
    n_correct = 0
    for row in all_answers:
        row_dict = row._mapping
        iid = row_dict['item_id']
        skills_vec = np.array(row_dict['grammar_points'])
        q_matrix[iid] = skills_vec
        responses[iid] = 1 if row_dict['correct'] else 0
        n_correct += responses[iid]
        history.append({
            'item_id': iid, 'grammar_points': skills_vec,
            'session_id': row_dict['session_id'], 'test_type': row_dict['test_type'],
            'item_type': row_dict['item_type'], 'n_options': row_dict['n_options']
        })
    return q_matrix, responses, history, n_correct


def get_user_items_weights(user_items, mastered_status, gamma=0.6, min_w=0.3):  # gamma=0.8
    """
    user_items 增加字段: 'item_type' (1: 'multiple', 2: 'blank'), 'option_count' (int)
    test_type: 1 为 placement, 2 为 session
    mastered_status: 由 tracker.get_confirmed_profile() 生成的 0/1 向量
    """
    if not user_items:
        return {}

    # 1. 逻辑时间轴映射 (保持不变)
    all_sessions = sorted(list(set(item['session_id'] for item in user_items)))
    session_rank = {sid: i for i, sid in enumerate(all_sessions)}
    current_rank = len(all_sessions) - 1 if all_sessions else 0

    weights = {}
    for item in user_items:
        iid = item['item_id']

        # --- A. 基础时间/状态权重 ---
        if item['test_type'] == TestType.PRE_TEST.value:
            # is_learned = any(mastered_status.get(a, False) for a in item['grammar_points'])  # 实际就是attributes
            is_learned = np.dot(item['grammar_points'], mastered_status) > 0
            # 如果前测答对就是1，该题这个环境的权重就是1，否则就是0.3，降低之前的权重，看最新的表现
            base_w = 1.0 if not is_learned else min_w
        else:
            logic_age = current_rank - session_rank.get(item['session_id'], 0)
            base_w = max(min_w, math.pow(gamma, logic_age))

        # --- B. 题型与难度修正 (Evidence Quality) ---
        type_w = 1.0
        if item['item_type'] == ItemType.FILL_BLANK.value:
            type_w = 1.2  # 填空题加权
        elif item['item_type'] == ItemType.MULTIPLE_CHOICE.value:
            # 根据选项数量调整：选项越少，权重越低（因为越容易猜）
            # 基础 4 选 1 为 0.8，3 选 1 为 0.6
            # n_options = len(item['options'].split(';'))
            n_options = item.get('n_options', 0)
            if n_options <= 2:
                type_w = 0.4
            elif n_options == 3:
                type_w = 0.6
            else:
                type_w = 0.8

        # --- C. 最终叠加 ---
        # 确保即使是最弱的选择题，在诊断时也能提供一点点参考
        weights[iid] = max(min_w, base_w * type_w)

    return weights


class LearningTracker:
    def __init__(self, n_skills=5, threshold=1):
        # 记录每个属性连续被诊断为“掌握(1)”的次数
        # self.counters = {attr: 0 for attr in ['A1', 'A2', 'A3', 'A4', 'A5']}
        self.counters = np.zeros(n_skills, dtype=int)
        # 最终确认掌握的状态（通关文牒）
        # self.mastered_status = {attr: False for attr in ['A1', 'A2', 'A3', 'A4', 'A5']}
        self.mastered_status = np.zeros(n_skills, dtype=bool)
        # 设定通关阈值：连续 2 个 Session 诊断为 1
        self.threshold = threshold

    def update_and_check(self, current_profile, current_grammar_id=None):
        """
        current_profile: DiagnosticSystem.diagnose() 返回的 numpy 数组 [1, 0, 1, 0, 0]
        tested_indices: 当前 session 实际测试到的知识点索引列表，如 [0] 代表只测了 A1。
        """
        # 1. 更新计数器：如果诊断为 1 则加 1，如果诊断为 0 则清零
        # 逻辑：(counters + 1) * bit
        # self.counters = (self.counters + 1) * current_profile
        # 1. 更新计数器
        if current_grammar_id is not None:
            i = current_grammar_id - 1
            if current_profile[i] == 1:
                self.counters[i] += 1
            else:
                self.counters[i] = 0
            # for i in tested_indices:
            #     if current_profile[i] == 1:
            #         self.counters[i] += 1
            #     else:
            #         self.counters[i] = 0    # 只有考了且没掌握才清零
        else:
            # 如果没传 tested_indices，退化为旧逻辑 (不推荐，容易误伤)
            self.counters = (self.counters + 1) * current_profile

        # 2. 判定哪些属性达到了阈值且之前未通关
        # 只有在还没 mastered 的情况下，达到 threshold 才算 newly_mastered
        mask_reach_threshold = (self.counters >= self.threshold)
        newly_mastered_mask = mask_reach_threshold & (~self.mastered_status)

        # 3. 更新最终掌握状态
        self.mastered_status = self.mastered_status | mask_reach_threshold

        # 返回新增通关的属性索引（方便展示）
        attr_names = ['A1', 'A2', 'A3', 'A4', 'A5']
        new_indices = np.where(newly_mastered_mask)[0]
        return [attr_names[i] for i in new_indices], self.mastered_status

    def get_confirmed_profile(self):
        """返回 0/1 整数向量，直接喂给权重函数和推荐函数"""
        return self.mastered_status.astype(int)


class DiagnosticSystem:
    def __init__(self, q_matrix_dict):
        """
        :param q_matrix_dict: 历史作答题目的题目ID及对应的q_vector, 如：101: [1, 0, 0, 0, 0]
        """
        self.attr_names = ['A1', 'A2', 'A3', 'A4', 'A5']
        self.hierarchy = {
            'A1': [], 'A2': ['A1'], 'A3': [],
            'A4': ['A1', 'A2'], 'A5': ['A1', 'A2']
        }

        # 教学优先级：数值越小，优先级越高 (A1=A3 > A2 > A4 > A5) 改为 (A1 > A2 > A4 > A5, A3)
        # 用这个来生成一个微小的惩罚向量，用于打破平手
        self.priority_scores = np.array([0.01, 0.02, 0.05, 0.03, 0.04])

        self.legal_patterns = np.array(self._generate_legal_patterns())
        self.q_matrix_dict = q_matrix_dict
        # {
        #     101: [1, 0, 0, 0, 0], 102: [1, 1, 0, 0, 0],
        #     103: [0, 0, 1, 0, 0], 104: [1, 1, 0, 1, 0],
        #     105: [1, 1, 0, 0, 1]
        # }  # 这是pretest

    def _generate_legal_patterns(self):
        patterns = []
        for i in range(32):
            p = [int(x) for x in bin(i)[2:].zfill(5)]
            valid = True
            for idx, name in enumerate(self.attr_names):
                if p[idx] == 1:
                    prereqs = [self.attr_names.index(pr) for pr in self.hierarchy[name]]
                    if not all(p[pr_idx] == 1 for pr_idx in prereqs):
                        valid = False
                        break
            if valid: patterns.append(p)
        return patterns

    # zeta = 2.0，kappa = 1.0。这意味着系统极其讨厌“做错”，认为做错很大程度是因为“没掌握”。
    # 优化：将 zeta 降至与 kappa 接近（如 1.2），给偶尔的手抖留出空间。
    def diagnose(self, responses, weights=None, zeta=1.2, kappa=1.0):   # zeta=2.0
        if not responses:
            return np.zeros(5, dtype=int)

        item_ids = list(responses.keys())

        # 强制转换方案：确保每一行都是 array，并强制使用 vstack
        # vstack 会检查所有行长度是否一致，如果不一致，这里会直接报错并告诉原因
        try:
            q_subset = np.vstack([self.q_matrix_dict[iid] for iid in item_ids]).astype(float)
        except ValueError as e:
            # 如果这里报错，说明数据库里的 grammar_points 长度不统一！
            # 如果报错，打印一下到底是哪个 iid 的数据有问题
            for iid in item_ids:
                print(f"ID: {iid}, Vector: {self.q_matrix_dict.get(iid)}")
            raise e
        #################################################################

        scores = np.array([responses[iid] for iid in item_ids])
        # q_subset = np.array([self.q_matrix_dict[iid] for iid in item_ids])
        w = np.array([weights.get(iid, 1.0) if weights else 1.0 for iid in item_ids])

        # 1. 计算理想作答矩阵 (P x I)
        eta = np.all(self.legal_patterns[:, None, :] >= q_subset[None, :, :], axis=-1).astype(int)

        # 2. 计算基础惩罚距离 (P, )
        slips = (eta == 1) & (scores == 0)
        guesses = (eta == 0) & (scores == 1)
        base_distances = ((slips * zeta + guesses * kappa) * w).sum(axis=1)

        # 3. 引入“简约原则”与“教学优先级”作为决胜因子
        # 计算每个 Pattern 的“复杂性得分”：掌握的属性越多，得分越高；属性越靠后，得分越高
        complex_penalty = np.dot(self.legal_patterns, self.priority_scores)

        # 最终得分 = 基础距离 + 微小的复杂性惩罚
        # 这样即使基础距离一样，属性更少、更基础的 Pattern 会胜出
        final_scores = base_distances + complex_penalty

        best_index = np.argmin(final_scores)
        min_distance = final_scores[best_index]
        return self.legal_patterns[best_index], float(min_distance)  # 距离

    def select_next_goal(self, current_profile):
        """
        confirmed_profile: np.array([1, 0, 0, 0, 0])
        基于当前掌握画像 (NumPy array) 推荐下一个最优目标
        """
        # 1. 找出所有未掌握的属性索引 (掌握度为 0 的位置)
        unmastered_indices = np.where(current_profile == 0)[0]

        if len(unmastered_indices) == 0:
            return "Mastery Complete"

        reachable_indices = []

        # 2. 检查哪些未掌握的属性已经满足了层级前驱条件
        for idx in unmastered_indices:
            attr_name = self.attr_names[idx]
            prereqs = self.hierarchy[attr_name]

            # 如果没有前驱，或者前驱在 profile 中全为 1
            prereq_indices = [self.attr_names.index(p) for p in prereqs]
            if not prereqs or all(current_profile[prereq_indices] == 1):
                reachable_indices.append(idx)

        if not reachable_indices:
            # 这种情况通常是由于学习路径断裂，理论上在合法 Pattern 下不会发生
            return "Review Foundations"

        # 3. 从可解锁的属性中，选择优先级分数最低（即最基础/最优先）的那个
        # 我们直接查阅初始化时定义的 priority_scores
        best_idx = reachable_indices[np.argmin(self.priority_scores[reachable_indices])]

        # 直接返回skill id
        return self.attr_names[best_idx]
