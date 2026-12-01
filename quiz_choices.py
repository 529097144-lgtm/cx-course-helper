"""本地答题使用原版的选项顺序，按需生成候选。"""
from itertools import combinations


def choice_candidates(options, *, multiple, all_first=False):
    if not multiple:
        yield from combinations(options, 1)
        return
    full = tuple(options)
    if all_first:
        yield full
    for size in range(len(full) - 1, 0, -1):
        yield from combinations(full, size)
    if not all_first:
        yield full
