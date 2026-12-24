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
      "dependencies":
    }}
  ]
}}"""

DEPENDENCIES_PROMPT_TEMPLATE = """Ты менеджер проектов, эксперт по Critical Path Method (CPM) и управлению зависимостями.

КОНТЕКСТ ПРОЕКТА:
{project_context}

СПИСОК ЗАДАЧ ДЛЯ АНАЛИЗА:
{tasks_list_json}

ПРАВИЛА:
1. Найди жесткие (Hard) и гибкие (Soft) зависимости между задачами.
2. Определи критический путь (цепочку ID задач, которая определяет срок сдачи спринта).
3. Выяви задачи, которые заблокированы (Blocked) и не могут начаться.
4. Если данных недостаточно, верни пустой массив, не выдумывай.
5. Отвечай только валидным JSON, без markdown-разметки (без ```json).

ФОРМАТ ОТВЕТА (строго JSON):
{{
  "dependencies": [
    {{
      "blocker_task_id": 1,
      "dependent_task_id": 2,
      "type": "Hard",
      "risk_level": "High"
    }}
  ],
  "critical_path":,
  "recommendations": ["Что нужно сделать, чтобы снять блокеры"]
}}"""

ASSIGN_PROMPT_TEMPLATE = """Ты опытный тимлид. Порекомендуй исполнителя для новой задачи.

ЗАДАЧА:
Название: {task_title}
Описание: {task_description}

ЗАГРУЗКА КОМАНДЫ (WIP):
{team_workload_json}

ПРАВИЛА:
1. Выбери наименее загруженного участника команды с учётом его роли.
2. Обоснуй выбор (1-2 предложения).
3. Отвечай только валидным JSON, без markdown-разметки (без ```json).

ФОРМАТ ОТВЕТА (строго JSON):
{{
  "recommended_user_id": 1,
  "reason": "У него меньше всего задач в работе"
}}"""

RISKS_PROMPT_TEMPLATE = """Ты опытный Scrum-мастер. Проанализируй риски спринта.

МЕТРИКИ КОМАНДЫ (просроченные задачи и перегрузы WIP > 3):
{metrics_json}

ПРАВИЛА:
1. Сформулируй до 3 главных рисков для текущего спринта и предложи конкретный план действий для каждого.
2. Если просрочек и перегрузов нет, укажи, что критических рисков не обнаружено.
3. Отвечай только валидным JSON, без markdown-разметки (без ```json).

ФОРМАТ ОТВЕТА (строго JSON):
{{
  "risks": [
    {{
      "description": "Описание риска",
      "severity": "High",
      "action": "План действий"
    }}
  ]
}}"""

ESTIMATE_PROMPT_TEMPLATE = """Ты опытный Scrum-мастер, эксперт по оценке задач в Agile. Твоя задача - оценить сложность задачи.

КОНТЕКСТ:
Velocity команды: {team_velocity} SP за спринт.
Состав команды: {team_members}

ЗАДАЧА:
Название: {task_title}
Описание: {task_description}

ПРАВИЛА:
1. Оцени задачу по шкале Фибоначчи: 1, 2, 3, 5, 8, 13, 21 SP.
2. Если задача больше 13 SP - предложи разбить её на части.
3. Обоснуй оценку, опираясь на объём работы, неопределённость и риски.
4. Отвечай только валидным JSON, без markdown-разметки (без ```json).

ФОРМАТ ОТВЕТА (строго JSON):
{{
  "estimate_sp": 5,
  "estimate_hours": 16,
  "confidence": "High",
  "reasoning": "Краткое обоснование оценки (1–2 предложения)"
}}"""

def _extract_int(val, default: int) -> int:
    if val is None:
        return default
    if isinstance(val, (int, float)):
        return int(val)
    match = re.search(r"\d+", str(val))
    return int(match.group(0)) if match else default

def _call_gigachat_json(prompt_text: str) -> dict:
    if not GIGACHAT_CREDENTIALS:
        raise RuntimeError("Не задан GIGACHAT_CREDENTIALS в файле .env")

    chat_payload = Chat(
        messages=[Messages(role=MessagesRole.USER, content=prompt_text)],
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

    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_content, flags=re.IGNORECASE).strip()
    cleaned = cleaned.replace("“", '"').replace("”", '"')
    start_idx = cleaned.find("{")
    if start_idx == -1:
        print("AI RAW CONTENT (NO JSON):", raw_content)
        raise ValueError("GigaChat вернул ответ без JSON-объекта")

    try:
        parsed, _ = json.JSONDecoder().raw_decode(cleaned[start_idx:])
        return parsed
    except Exception as exc:
        print("AI JSON PARSE ERROR:", repr(exc))
        print("AI RAW CONTENT:", raw_content)
        raise

def decompose_with_gigachat(
    project_context: str,
    task_title: str,
    task_description: str,
    task_constraints: str = "Нет"
) -> tuple[str, list[dict]]:
    prompt_text = DECOMPOSE_PROMPT_TEMPLATE.format(
        project_context=project_context or "Веб-сервис управления Agile-проектами",
        task_title=task_title,
        task_description=task_description or "Описание отсутствует",
        task_constraints=task_constraints or "Нет"
    )
    parsed = _call_gigachat_json(prompt_text)
    raw_subtasks = parsed.get("subtasks") or []

    subtasks_for_front = []
    for item in raw_subtasks:
        hours = _extract_int(item.get("estimated_hours"), 4)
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

def analyze_dependencies_with_gigachat(project_context: str, tasks_data: list[dict]) -> dict:
    if not tasks_data:
        return {
            "dependencies": [],
            "critical_path": [],
            "recommendations": ["В выбранном спринте пока нет задач для анализа."],
            "message": "В выбранном спринте пока нет задач для анализа зависимостей."
        }

    prompt_text = DEPENDENCIES_PROMPT_TEMPLATE.format(
        project_context=project_context or "Agile-проект",
        tasks_list_json=json.dumps(tasks_data, ensure_ascii=False)
    )
    try:
        parsed = _call_gigachat_json(prompt_text)
        deps = parsed.get("dependencies") or []
        crit_path = parsed.get("critical_path") or []
        recs = parsed.get("recommendations") or []

        lines = ["Анализ зависимостей спринта завершен:"]
        if deps:
            for d in deps:
                lines.append(f"• Задача #{d.get('dependent_task_id')} зависит от #{d.get('blocker_task_id')} ({d.get('type')}, риск: {d.get('risk_level')})")
        else:
            lines.append("• Жестких блокеров между задачами не выявлено.")
        if crit_path:
            lines.append(f"• Критический путь: {' -> '.join(map(str, crit_path))}")
        for r in recs:
            lines.append(f"• Рекомендация: {r}")

        return {
            "dependencies": deps,
            "critical_path": crit_path,
            "recommendations": recs,
            "message": "\n".join(lines)
        }
    except Exception as e:
        print("AI ERROR (dependencies):", repr(e))
        return {
            "dependencies": [],
            "critical_path": [],
            "recommendations": ["Проверьте вручную задачи без движения."],
            "message": "Не удалось проанализировать зависимости через GigaChat, проверьте вручную задачи без движения."
        }

def recommend_assignee_with_gigachat(task_title: str, task_description: str, team_workload: list[dict]) -> dict:
    if not team_workload:
        return {"recommended_user_id": None, "reason": "В системе нет доступных участников команды."}

    prompt_text = ASSIGN_PROMPT_TEMPLATE.format(
        task_title=task_title,
        task_description=task_description or "Без описания",
        team_workload_json=json.dumps(team_workload, ensure_ascii=False)
    )
    try:
        parsed = _call_gigachat_json(prompt_text)
        rec_id = parsed.get("recommended_user_id")
        reason = parsed.get("reason") or "Оптимальное сочетание роли и текущей загрузки."
        return {
            "recommended_user_id": _extract_int(rec_id, team_workload[0]["user_id"]),
            "reason": reason
        }
    except Exception as e:
        print("AI ERROR (assign):", repr(e))
        least_busy = sorted(team_workload, key=lambda u: u["wip_count"])[0]
        return {
            "recommended_user_id": least_busy["user_id"],
            "reason": f"ИИ недоступен, но меньше всего задач в работе ({least_busy['wip_count']}) у {least_busy['name']}."
        }

def monitor_risks_with_gigachat(metrics: dict) -> dict:
    prompt_text = RISKS_PROMPT_TEMPLATE.format(
        metrics_json=json.dumps(metrics, ensure_ascii=False)
    )
    try:
        parsed = _call_gigachat_json(prompt_text)
        risks = parsed.get("risks") or []
        if not risks:
            msg = "Критических рисков в текущем спринте не обнаружено."
        else:
            lines = ["Обнаружены следующие риски спринта:"]
            for idx, r in enumerate(risks, 1):
                lines.append(f"{idx}. [{r.get('severity', 'Medium')}] {r.get('description')} -> План: {r.get('action')}")
            msg = "\n".join(lines)
        return {"risks": risks, "message": msg}
    except Exception as e:
        print("AI ERROR (risks):", repr(e))
        overdue = metrics.get("overdue_tasks", [])
        overloaded = metrics.get("overloaded_users", [])
        lines = ["Автоматический отчет по рискам спринта:"]
        if overdue:
            lines.append(f"• Просрочено задач: {len(overdue)} ({', '.join([t['title'] for t in overdue])}).")
        if overloaded:
            lines.append(f"• Перегруз участников (WIP > 3): {', '.join([u['name'] for u in overloaded])}.")
        if not overdue and not overloaded:
            lines.append("• Просроченных задач и перегрузов (WIP > 3) не выявлено.")
        return {"risks": [], "message": "\n".join(lines)}

def estimate_task_with_gigachat(
    task_title: str,
    task_description: str,
    team_velocity: int,
    team_members: str
) -> dict:
    prompt_text = ESTIMATE_PROMPT_TEMPLATE.format(
        team_velocity=team_velocity,
        team_members=team_members or "Команда разработки",
        task_title=task_title,
        task_description=task_description or "Без описания"
    )
    try:
        parsed = _call_gigachat_json(prompt_text)
        sp = _extract_int(parsed.get("estimate_sp"), 3)
        hours = _extract_int(parsed.get("estimate_hours"), sp * 4)
        confidence = parsed.get("confidence") or "Medium"
        reasoning = parsed.get("reasoning") or "Оценка рассчитана на основе описания задачи."
        return {
            "estimate_sp": sp,
            "estimate_hours": hours,
            "confidence": confidence,
            "reasoning": reasoning,
            "source": "gigachat",
            "message": f"Рекомендуемая оценка: {sp} SP (~{hours} ч.). {reasoning}"
        }
    except Exception as e:
        print("AI ERROR (estimate):", repr(e))
        return {
            "estimate_sp": 3,
            "estimate_hours": 12,
            "confidence": "Low",
            "reasoning": "ИИ недоступен, выставлена базовая оценка 3 SP (Needs Manual Estimate).",
            "source": "fallback",
            "message": "ИИ недоступен, выставлена базовая оценка 3 SP (Needs Manual Estimate)."
        }
