import json
import os
import re
from dotenv import load_dotenv
from gigachat import GigaChat
from gigachat.models import Chat, Messages, MessagesRole

load_dotenv()

GIGACHAT_CREDENTIALS = os.getenv("GIGACHAT_CREDENTIALS", "").strip()
GIGACHAT_SCOPE = os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS").strip()
GIGACHAT_MODEL = os.getenv("GIGACHAT_MODEL", "GigaChat-2").strip()

DECOMPOSE_PROMPT_TEMPLATE = """Ты опытный технический лидер и Agile-коуч. Твоя задача - декомпозировать крупную задачу на более мелкие подзадачи.

КОНТЕКСТ ПРОЕКТА:
{project_context}

ЗАДАЧА ДЛЯ ДЕКОМПОЗИЦИИ:
Название: {task_title}
Описание: {task_description}
Ограничения: {task_constraints}

ПРАВИЛА:
1. Разбей задачу на 3-7 подзадач. Каждая подзадача должна быть выполнима за 1–2 дня (максимум 16 часов).
2. Формулируй подзадачи как конкретные действия (глагол + объект).
3. Не выдумывай технологии, которых нет в контексте проекта.
4. Если данных недостаточно, верни пустой массив или null, не выдумывай.
5. Отвечай только валидным JSON, без markdown-разметки (без ```json).

ФОРМАТ ОТВЕТА (строго JSON):
{{
  "subtasks": [
    {{
      "title": "Название подзадачи",
      "description": "Краткое описание, что нужно сделать",
      "estimated_hours": 4,
      "dependencies": []
    }}
  ]
}}"""

def decompose_with_gigachat(
    project_context: str,
    task_title: str,
    task_description: str,
    task_constraints: str = "Нет"
) -> tuple[str, list[dict]]:
    if not GIGACHAT_CREDENTIALS:
        raise RuntimeError("Не задан GIGACHAT_CREDENTIALS в файле .env")

    prompt_text = DECOMPOSE_PROMPT_TEMPLATE.format(
        project_context=project_context or "Веб-сервис управления Agile-проектами",
        task_title=task_title,
        task_description=task_description or "Описание отсутствует",
        task_constraints=task_constraints or "Нет"
    )

    chat_payload = Chat(
        messages=[
            Messages(role=MessagesRole.USER, content=prompt_text)
        ],
        model=GIGACHAT_MODEL,
        temperature=0.1,
    )

    with GigaChat(
        credentials=GIGACHAT_CREDENTIALS,
        scope=GIGACHAT_SCOPE,
        verify_ssl_certs=False
    ) as giga:
        response = giga.chat(chat_payload)
        raw_content = response.choices[0].message.content.strip()

    cleaned_json_str = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_content, flags=re.IGNORECASE).strip()
    json_match = re.search(r"\{.*\}", cleaned_json_str, re.DOTALL)
    if not json_match:
        raise ValueError(f"GigaChat вернул невалидный JSON: {raw_content}")

    parsed = json.loads(json_match.group(0))
    raw_subtasks = parsed.get("subtasks") or []

    subtasks_for_front = []
    for item in raw_subtasks:
        hours = int(item.get("estimated_hours") or 4)
        sp = max(1, round(hours / 4))
        subtasks_for_front.append({
            "title": str(item.get("title", "Подзадача")),
            "description": str(item.get("description", "")),
            "estimated_hours": hours,
            "dependencies": item.get("dependencies") or [],
            "status": "todo",
            "priority": "Средний",
            "story_points": sp
        })

    if not subtasks_for_front:
        message = "Данных недостаточно для декомпозиции задачи. Уточните описание."
    else:
        message = f"GigaChat разбил задачу «{task_title}» на {len(subtasks_for_front)} подзадач. Выберите нужные и нажмите «Применить»:"

    return message, subtasks_for_front
