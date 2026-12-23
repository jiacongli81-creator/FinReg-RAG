import json
import os
import urllib.request

from ..config import settings


def generate_answer(question: str, sources: list[dict]) -> tuple[str, str]:
    from ..model_control import active
    model = active('llm')
    if model['provider'] != "openai_compatible":
        excerpts = "\n\n".join(f"[{index + 1}] {item['content']}" for index, item in enumerate(sources))
        if not excerpts:
            return "没有检索到足够的制度依据，暂时无法确认答案。", "low"
        return f"根据检索到的制度内容，相关依据如下：\n\n{excerpts}", "medium"

    api_key = os.getenv(model['credential_env']) if model['credential_env'] else ''
    if not model['base_url'] or not api_key or not model['name']:
        raise RuntimeError('问答模型缺少服务地址、名称或凭据环境变量')
    context = "\n\n".join(f"[{index + 1}] {item['content']}" for index, item in enumerate(sources))
    payload = json.dumps(
        {
            "model": model['name'],
            "messages": [
                {"role": "system", "content": "你是金融制度问答助手。只能依据资料回答，不能补充资料之外的事实。直接回答用户问题，不要使用‘根据给定资料’、‘依据给定资料’、‘给定资料显示’等固定开场，也不要复述问题。回答应简洁、自然；需要时在相关句末用[1]、[2]标注资料编号。资料不足时直接说‘现有资料不足以确认’，并简要说明缺少什么信息。"},
                {"role": "user", "content": f"参考资料：\n{context}\n\n用户问题：{question}\n\n请直接给出答案："},
            ],
            "temperature": 0.1,
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        model['base_url'].rstrip("/") + "/chat/completions",
        data=payload,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=settings.llm_timeout_seconds) as response:
        result = json.loads(response.read().decode("utf-8"))
    return result["choices"][0]["message"]["content"], "high"
