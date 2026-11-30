# -*- coding: utf-8 -*-
"""调用 OpenAI 兼容接口（默认 DeepSeek），用于批量答选择题。

配置优先级：显式参数 > 环境变量（GUI 会注入 DSH_CX_LLM_KEY/BASE/MODEL） > 默认值。
环境变量没给 Key 时，回退读取 ~/.dsh/.credentials.yaml（可选）。
"""
import json
import os
import urllib.request

CRED = os.environ.get("DSH_CX_CRED") or os.path.join(os.path.expanduser("~"), ".dsh", ".credentials.yaml")
DEFAULT_BASE = "https://api.deepseek.com/v1"
DEFAULT_MODEL = "deepseek-chat"


def _env_key():
    return (os.environ.get("DSH_CX_LLM_KEY") or "").strip()


def _read_key(name):
    try:
        for line in open(CRED, encoding="utf-8-sig"):
            line = line.strip()
            if line.startswith(name + ":"):
                return line.split(":", 1)[1].strip().strip('"').strip("'")
    except FileNotFoundError:
        pass
    return None


def chat(messages, model=None, base=None, key_name="DEEPSEEK_API_KEY",
         timeout=120, temperature=0.2):
    key = _env_key() or _read_key(key_name)
    if not key:
        raise RuntimeError("no api key：请在应用「设置」页填写 LLM Key")
    model = (model or os.environ.get("DSH_CX_LLM_MODEL") or DEFAULT_MODEL).strip()
    base = (base or os.environ.get("DSH_CX_LLM_BASE") or DEFAULT_BASE).strip()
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


def answer_quiz(quiz_text, model=None, base=None, key_name="DEEPSEEK_API_KEY"):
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
