

def cal_mastery_level(grammar_points_vector):
    num_mastery_grammar = sum(grammar_points_vector)
    n_grammer_points = len(grammar_points_vector)

    mastery_rate = num_mastery_grammar / n_grammer_points
    if mastery_rate == 0:
        mastery_level = 0
    elif mastery_rate <= 0.2:
        mastery_level = 1
    elif mastery_rate <= 0.4:
        mastery_level = 2
    elif mastery_rate <= 0.6:
        mastery_level = 3
    elif mastery_rate <= 0.8:
        mastery_level = 4
    else:
        mastery_level = 5

    return mastery_level


# if __name__ == '__main__':
#     # 简单的单元测试
#     test_data = [(True, "[1, 0, 0, 0, 0]"), (True, "[1, 0, 0, 0, 0]")]
#     print(evaluate_placement_test_optimized(test_data))
    # 预期输出: [1, 0, 0, 0, 0]
