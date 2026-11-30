# -*- coding: utf-8 -*-
"""调用 DeepSeek（或千问 MaaS）的 OpenAI 兼容接口，用于批量答选择题。"""
import json
import os
import urllib.request

CRED = os.environ.get("DSH_CX_CRED") or os.path.join(os.path.expanduser("~"), ".dsh", ".credentials.yaml")


def _read_key(name):
    try:
        for line in open(CRED, encoding="utf-8-sig"):
            line = line.strip()
            if line.startswith(name + ":"):
                return line.split(":", 1)[1].strip().strip('"').strip("'")
    except FileNotFoundError:
        pass
    return None


def chat(messages, model="deepseek-chat", base="https://api.deepseek.com/v1", key_name="DEEPSEEK_API_KEY",
         timeout=120, temperature=0.2):
    key = _read_key(key_name)
    if not key:
        raise RuntimeError("no api key")
    body = json.dumps({
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": 2000,
    }).encode("utf-8")
    req = urllib.request.Request(base.rstrip("/") + "/chat/completions", data=body, method="POST",
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    return data["choices"][0]["message"]["content"]


SYSTEM = (
    "你是考试答题助手。我给你若干道中国高校安全教育课程的题目（含题干和选项），"
    "请逐题给出答案。只输出 JSON 数组，不要解释，不要代码块标记。"
    "格式：[{\"no\":1,\"ans\":[\"A\",\"C\"]},{\"no\":2,\"ans\":[\"对\"]}]，"
    "判断题答案用 \"对\" 或 \"错\"。多选题可多字母。"
)


def answer_quiz(quiz_text, model="deepseek-chat", base="https://api.deepseek.com/v1", key_name="DEEPSEEK_API_KEY"):
    out = chat([
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": quiz_text},
    ], model=model, base=base, key_name=key_name)
    s = out.strip()
    if s.startswith("```"):
        s = s.strip("`")
        s = s[s.find("["):]
    i, j = s.find("["), s.rfind("]")
    if i >= 0 and j > i:
        s = s[i:j + 1]
    return json.loads(s)
