import json
import random
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from typing import Literal, Optional

from fastapi import FastAPI, Depends, HTTPException, status, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session


from app.database import engine, Base, get_db, SessionLocal
from app.models import User, Project, BoardColumn, Task, Comment, AiMessage
from app.security import (
    hash_password,
    verify_password,
    create_access_token,
    get_current_user,
    seed_rbac_data,
    assign_role_to_user,
    get_user_roles_and_permissions,
    require_permission,
)

from app.ai_service import (
    decompose_with_gigachat,
    estimate_task_with_gigachat,
    analyze_dependencies_with_gigachat,
    recommend_assignee_with_gigachat,
    monitor_risks_with_gigachat,
)




Base.metadata.create_all(bind=engine)

PRIORITY_NORMALIZE = {
    "High": "Высокий",
    "Medium": "Средний",
    "Low": "Низкий",
    "Высокий": "Высокий",
    "Средний": "Средний",
    "Низкий": "Низкий",
}

def _normalize_priority(val: Optional[str]) -> str:
    if not val:
        return "Средний"
    return PRIORITY_NORMALIZE.get(val, val)

def _create_default_project_for_user(db: Session, user: User, name: str = "Agile AI MVP", description: str = "Мой первый проект"):
    auto_key = f"PRJ{user.user_id}{random.randint(10, 99)}"
    project = Project(
        name=name,
        key=auto_key,
        description=description,
        user_id=user.user_id
    )
    db.add(project)
    db.commit()
    db.refresh(project)

    cols = [
        BoardColumn(project_id=project.project_id, name="todo", position=1),
        BoardColumn(project_id=project.project_id, name="inProgress", position=2),
        BoardColumn(project_id=project.project_id, name="review", position=3),
        BoardColumn(project_id=project.project_id, name="done", position=4),
    ]
    db.add_all(cols)
    db.commit()
    return project, cols

def seed_test_data():
    db = SessionLocal()
    try:
        seed_rbac_data(db)

        if db.query(Project).first():
            return

        user = db.query(User).first()
        if not user:
            user = User(
                email="demo@example.com",
                password_hash=hash_password("password123"),
                name="Демо Пользователь",
                role="scrum_master"
            )
            db.add(user)
            db.commit()
            db.refresh(user)

        assign_role_to_user(db, user.user_id, "scrum_master")
        assign_role_to_user(db, user.user_id, "admin")

        project, cols = _create_default_project_for_user(db, user, "Agile AI MVP", "Тестовый проект")
        col_todo, col_progress = cols[0], cols[1]

        t1 = Task(
            project_id=project.project_id,
            sprint_id=1,
            column_id=col_progress.column_id,
            title="Сделать авторизацию",
            description="Реализовать JWT и проверку прав",
            user_id=user.user_id,
            assignee="АК",
            priority="Высокий",
            story_points=5,
            start_date=date(2026, 12, 20),
            due_date=date(2026, 12, 22),
        )
        t2 = Task(
            project_id=project.project_id,
            sprint_id=1,
            column_id=col_todo.column_id,
            title="Сверстать экран таймлайна",
            description="Подключить диаграмму Ганта и Календарь",
            user_id=user.user_id,
            assignee="МС",
            priority="Средний",
            story_points=3,
            start_date=date(2026, 12, 21),
            due_date=date(2026, 12, 24),
        )
        db.add_all([t1, t2])
        db.commit()
    finally:
        db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    seed_test_data()
    print("\nСервер запущен: http://localhost:8000")
    print("Swagger тестирование: http://localhost:8000/docs")
    print("\nДоступные эндпоинты:")
    for route in app.routes:
        if hasattr(route, "methods") and route.path.startswith("/api"):
            methods = ", ".join(route.methods)
            print(f"  [{methods}] http://localhost:8000{route.path}")
    print()
    yield

app = FastAPI(title="Backend", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=6)
    name: str = Field(..., min_length=1)

class LoginRequest(BaseModel):
    email: EmailStr
    password: str

class ProjectCreateRequest(BaseModel):
    name: str = Field(..., min_length=1)
    description: Optional[str] = ""
    key: Optional[str] = None

class ProjectResponse(BaseModel):
    id: int
    project_id: int
    name: str
    key: str
    description: str
    isFavorite: bool
    createdAt: datetime
    taskCount: int
    memberCount: int

class TaskCreateRequest(BaseModel):
    title: str = Field(..., min_length=1)
    description: Optional[str] = ""
    status: Optional[str] = "todo"
    priority: Optional[str] = "Средний"
    story_points: Optional[int] = None
    points: Optional[int] = None
    due_date: Optional[date] = None
    deadline: Optional[date] = None
    start_date: Optional[date] = None
    user_id: Optional[int] = None
    assignee_id: Optional[int] = None
    assignee: Optional[str] = "АК"
    sprint_id: Optional[int] = 1
    project_id: Optional[int] = None
    labels: Optional[str] = None
    position: Optional[int] = None


class TaskUpdateRequest(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    status: Optional[str] = None
    priority: Optional[str] = None
    story_points: Optional[int] = None
    points: Optional[int] = None
    due_date: Optional[date] = None
    deadline: Optional[date] = None
    start_date: Optional[date] = None
    user_id: Optional[int] = None
    assignee_id: Optional[int] = None
    assignee: Optional[str] = None
    sprint_id: Optional[int] = None
    labels: Optional[str] = None
    position: Optional[int] = None


class TaskBulkCreateRequest(BaseModel):
    tasks: list[TaskCreateRequest]
    project_id: Optional[int] = None

class CommentCreateRequest(BaseModel):
    text: str = Field(..., min_length=1)
    author: Optional[str] = None

class CommentResponse(BaseModel):
    id: int
    comment_id: int
    task_id: int
    author: str
    text: str
    date: str

class TaskResponse(BaseModel):
    id: int
    task_id: int
    project_id: int
    title: str
    description: str
    status: str
    priority: str
    story_points: int
    points: int
    start_date: Optional[date] = None
    due_date: Optional[date] = None
    deadline: Optional[date] = None
    user_id: Optional[int] = None
    assignee_id: Optional[int] = None
    assignee: str
    sprint_id: int
    sprintId: int
    comments: list[CommentResponse] = []
    labels: Optional[str] = None
    position: int = 0


class TimelineTaskResponse(BaseModel):
    task_id: int
    title: str
    start_date: date
    end_date: Optional[date] = None
    assignee_id: Optional[int] = None
    status: str

class DecomposeRequest(BaseModel):
    prompt: str = Field(..., min_length=1)
    context_task_id: Optional[int] = None
    project_id: Optional[int] = None

class FeedbackRequest(BaseModel):
    message_id: int
    rating: Literal["useful", "not_useful"]
def _format_project(project: Project, db: Session) -> ProjectResponse:
    tasks_count = db.query(Task).filter(Task.project_id == project.project_id).count()
    return ProjectResponse(
        id=project.project_id,
        project_id=project.project_id,
        name=project.name,
        key=project.key,
        description=project.description or "",
        isFavorite=project.is_favorite,
        createdAt=project.created_at,
        taskCount=tasks_count,
        memberCount=db.query(User).count()

    )

def _format_comment(comment: Comment) -> CommentResponse:
    return CommentResponse(
        id=comment.comment_id,
        comment_id=comment.comment_id,
        task_id=comment.task_id,
        author=comment.author,
        text=comment.text,
        date=comment.created_at.strftime("%d.%m.%Y %H:%M")
    )

def _format_task(task: Task) -> TaskResponse:
    status_name = task.column.name if task.column else "todo"
    sp = task.story_points or 0
    sprint = task.sprint_id or 1
    return TaskResponse(
        id=task.task_id,
        task_id=task.task_id,
        project_id=task.project_id,
        title=task.title,
        description=task.description or "",
        status=status_name,
        priority=_normalize_priority(task.priority),
        story_points=sp,
        points=sp,
        start_date=task.start_date,
        due_date=task.due_date,
        deadline=task.due_date,
        user_id=task.user_id,
        assignee_id=task.user_id,
        assignee=task.assignee or "АК",
        sprint_id=sprint,
        sprintId=sprint,
        comments=[_format_comment(c) for c in task.comments],
        labels=task.labels,
        position=task.position or 0,

    )

def _get_or_create_column(db: Session, project_id: int, status_name: str) -> BoardColumn:
    col = db.query(BoardColumn).filter(
        BoardColumn.project_id == project_id,
        BoardColumn.name == status_name
    ).first()
    if not col:
        col = BoardColumn(project_id=project_id, name=status_name, position=1)
        db.add(col)
        db.commit()
        db.refresh(col)
    return col

def _resolve_project_id(db: Session, user: User, explicit_project_id: Optional[int] = None) -> int:
    if explicit_project_id:
        project = db.query(Project).filter(Project.project_id == explicit_project_id).first()
        if not project:
            raise HTTPException(status_code=404, detail="Проект не найден")
        return project.project_id

    project = db.query(Project).filter(Project.user_id == user.user_id).first()
    if not project:
        project = db.query(Project).first()
    if not project:
        project, _ = _create_default_project_for_user(db, user)
    return project.project_id

def _create_task_in_db(db: Session, project_id: int, data: TaskCreateRequest, default_user_id: int) -> Task:
    col = _get_or_create_column(db, project_id, data.status or "todo")
    sp = data.story_points if data.story_points is not None else (data.points or 0)
    resolved_due = data.due_date if data.due_date is not None else data.deadline
    resolved_user = data.assignee_id if data.assignee_id is not None else (data.user_id if data.user_id is not None else default_user_id)

    task = Task(
        project_id=project_id,
        column_id=col.column_id,
        title=data.title.strip(),
        description=(data.description or "").strip(),
        priority=_normalize_priority(data.priority),
        story_points=sp,
        start_date=data.start_date,
        due_date=resolved_due,
        user_id=resolved_user,
        assignee=data.assignee or "АК",
        sprint_id=data.sprint_id or 1,
        labels=data.labels,
        position=data.position if data.position is not None else 0,

    )
    db.add(task)
    db.commit()
    db.refresh(task)
    return task

# API авторизация
class AssignUserRoleRequest(BaseModel):
    role_name: str
    project_id: Optional[int] = None

@app.post("/api/auth/register", status_code=status.HTTP_201_CREATED, tags=["Auth"])
def register(data: RegisterRequest, db: Session = Depends(get_db)):
    if db.query(User).filter(User.email == data.email).first():
        raise HTTPException(status_code=400, detail="Email уже зарегистрирован")

    user = User(
        email=data.email,
        password_hash=hash_password(data.password),
        name=data.name,
        role="member"
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    _create_default_project_for_user(db, user)
    assign_role_to_user(db, user.user_id, "member")

    return {"user_id": user.user_id, "email": user.email, "name": user.name, "role": user.role}

@app.post("/api/auth/login", tags=["Auth"])
def login(data: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == data.email).first()
    if not user or not verify_password(data.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Неверный email или пароль")

    token = create_access_token(user_id=user.user_id, role=user.role)
    return {"access_token": token, "token_type": "bearer"}

@app.get("/api/users/me", tags=["Users"])
def get_me(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    roles, permissions = get_user_roles_and_permissions(db, current_user)
    return {
        "id": current_user.user_id,
        "user_id": current_user.user_id,
        "email": current_user.email,
        "name": current_user.name,
        "role": current_user.role,
        "roles": roles,
        "permissions": permissions
    }

@app.get("/api/users/me/permissions", tags=["Users"])
def get_my_permissions(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    roles, permissions = get_user_roles_and_permissions(db, current_user)
    return {
        "user_id": current_user.user_id,
        "roles": roles,
        "permissions": permissions
    }

@app.post("/api/users/{user_id}/roles", tags=["Users"])
def assign_role_endpoint(
    user_id: int,
    data: AssignUserRoleRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("roles.manage"))
):
    target_user = db.query(User).filter(User.user_id == user_id).first()
    if not target_user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")

    assign_role_to_user(db, target_user.user_id, data.role_name, data.project_id)
    roles, permissions = get_user_roles_and_permissions(db, target_user)
    return {
        "user_id": target_user.user_id,
        "roles": roles,
        "permissions": permissions
    }


# API проекты
@app.get("/api/projects", response_model=list[ProjectResponse], tags=["Projects"])
def get_projects(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    projects = db.query(Project).filter(Project.user_id == current_user.user_id).all()
    return [_format_project(p, db) for p in projects]

@app.post("/api/projects", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED, tags=["Projects"])
def create_project(
    data: ProjectCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    clean_name = data.name.strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="Введите название проекта")

    project_key = data.key.strip().upper() if data.key else f"PRJ{random.randint(100, 9999)}"
    while db.query(Project).filter(Project.key == project_key).first():
        project_key = f"PRJ{random.randint(100, 99999)}"

    project = Project(
        name=clean_name,
        key=project_key,
        description=(data.description or "").strip(),
        user_id=current_user.user_id
    )
    db.add(project)
    db.commit()
    db.refresh(project)

    default_columns = [
        BoardColumn(project_id=project.project_id, name="todo", position=1),
        BoardColumn(project_id=project.project_id, name="inProgress", position=2),
        BoardColumn(project_id=project.project_id, name="review", position=3),
        BoardColumn(project_id=project.project_id, name="done", position=4),
    ]
    db.add_all(default_columns)
    db.commit()

    return _format_project(project, db)
class ProjectUpdateRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    isFavorite: Optional[bool] = None

@app.patch("/api/projects/{project_id}", response_model=ProjectResponse, tags=["Projects"])
def update_project(
    project_id: int,
    data: ProjectUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    project = db.query(Project).filter(Project.project_id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Проект не найден")

    if data.name is not None:
        clean_name = data.name.strip()
        if not clean_name:
            raise HTTPException(status_code=400, detail="Название проекта не может быть пустым")
        project.name = clean_name
    if data.description is not None:
        project.description = data.description.strip()
    if data.isFavorite is not None:
        project.is_favorite = data.isFavorite

    db.commit()
    db.refresh(project)
    return _format_project(project, db)

@app.get("/api/projects/{project_id}/members", tags=["Projects"])
def get_project_members(
    project_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    project = db.query(Project).filter(Project.project_id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Проект не найден")

    users = db.query(User).all()
    result = []
    for u in users:
        roles, _ = get_user_roles_and_permissions(db, u)
        initials = "".join([part[0].upper() for part in u.name.split()[:2]]) or "АК"
        result.append({
            "id": u.user_id,
            "user_id": u.user_id,
            "name": u.name,
            "email": u.email,
            "role": u.role,
            "roles": roles,
            "initials": initials,
            "avatar_url": u.avatar_url
        })
    return result

# API задачи, комментарии и доска
@app.get("/api/projects/{project_id}/tasks", response_model=list[TaskResponse], tags=["Tasks"])
def get_project_tasks(
    project_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    project = db.query(Project).filter(Project.project_id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Проект не найден")

    tasks = db.query(Task).filter(Task.project_id == project_id).all()
    return [_format_task(t) for t in tasks]

@app.post("/api/projects/{project_id}/tasks", response_model=TaskResponse, status_code=status.HTTP_201_CREATED, tags=["Tasks"])
def create_project_task(
    project_id: int,
    data: TaskCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    pid = _resolve_project_id(db, current_user, project_id)
    task = _create_task_in_db(db, pid, data, current_user.user_id)
    return _format_task(task)

@app.get("/api/tasks", response_model=list[TaskResponse], tags=["Tasks"])
def get_all_user_tasks(
    project_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    pid = _resolve_project_id(db, current_user, project_id)
    tasks = db.query(Task).filter(Task.project_id == pid).all()
    return [_format_task(t) for t in tasks]

@app.post("/api/tasks", response_model=TaskResponse, status_code=status.HTTP_201_CREATED, tags=["Tasks"])
def create_task_direct(
    data: TaskCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    pid = _resolve_project_id(db, current_user, data.project_id)
    task = _create_task_in_db(db, pid, data, current_user.user_id)
    return _format_task(task)

@app.post("/api/tasks/bulk", response_model=list[TaskResponse], status_code=status.HTTP_201_CREATED, tags=["Tasks"])
def create_tasks_bulk(
    data: TaskBulkCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    pid = _resolve_project_id(db, current_user, data.project_id)
    created = [_create_task_in_db(db, pid, item, current_user.user_id) for item in data.tasks]
    return [_format_task(t) for t in created]

@app.patch("/api/tasks/{task_id}", response_model=TaskResponse, tags=["Tasks"])
def update_task(
    task_id: int,
    data: TaskUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    task = db.query(Task).filter(Task.task_id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Задача не найдена")

    if data.title is not None:
        task.title = data.title.strip()
    if data.description is not None:
        task.description = data.description
    if data.status is not None:
        col = _get_or_create_column(db, task.project_id, data.status)
        task.column_id = col.column_id
    if data.priority is not None:
        task.priority = _normalize_priority(data.priority)
    if data.story_points is not None:
        task.story_points = data.story_points
    elif data.points is not None:
        task.story_points = data.points
    if data.due_date is not None:
        task.due_date = data.due_date
    elif data.deadline is not None:
        task.due_date = data.deadline
    if data.start_date is not None:
        task.start_date = data.start_date
    if data.assignee_id is not None:
        task.user_id = data.assignee_id
    elif data.user_id is not None:
        task.user_id = data.user_id
    if data.assignee is not None:
        task.assignee = data.assignee
    if data.sprint_id is not None:
        task.sprint_id = data.sprint_id
    if data.labels is not None:
        task.labels = data.labels
    if data.position is not None:
        task.position = data.position


    db.commit()
    db.refresh(task)
    return _format_task(task)

@app.get("/api/tasks/{task_id}/comments", response_model=list[CommentResponse], tags=["Comments"])
def get_task_comments(
    task_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    task = db.query(Task).filter(Task.task_id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Задача не найдена")
    return [_format_comment(c) for c in task.comments]

@app.post("/api/tasks/{task_id}/comments", response_model=CommentResponse, status_code=status.HTTP_201_CREATED, tags=["Comments"])
def add_task_comment(
    task_id: int,
    data: CommentCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    task = db.query(Task).filter(Task.task_id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Задача не найдена")

    initials = "".join([part[0].upper() for part in current_user.name.split()[:2]]) or "АК"
    comment = Comment(
        task_id=task.task_id,
        user_id=current_user.user_id,
        author=data.author or initials,
        text=data.text.strip()
    )
    db.add(comment)
    db.commit()
    db.refresh(comment)
    return _format_comment(comment)

# API диаграмма Ганта и календарь
@app.get("/api/projects/{project_id}/timeline", response_model=list[TimelineTaskResponse], tags=["Timeline"])
def get_project_timeline(
    project_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    project = db.query(Project).filter(Project.project_id == project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Проект не найден")

    tasks = db.query(Task).filter(Task.project_id == project_id).all()
    result = []
    for task in tasks:
        effective_start = task.start_date if task.start_date else task.created_at.date()
        status_name = task.column.name if task.column else "todo"

        result.append(
            TimelineTaskResponse(
                task_id=task.task_id,
                title=task.title,
                start_date=effective_start,
                end_date=task.due_date,
                assignee_id=task.user_id,
                status=status_name
            )
        )
    return result

# API ИИ-ассистент и фидбек
@app.post("/api/assistant/decompose", tags=["AI Assistant"])
def decompose_task(
    data: DecomposeRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    context_task = None
    if data.context_task_id:
        context_task = db.query(Task).filter(Task.task_id == data.context_task_id).first()

    pid = context_task.project_id if context_task else _resolve_project_id(db, current_user, data.project_id)
    project = db.query(Project).filter(Project.project_id == pid).first()

    project_context = f"Проект: {project.name}. {project.description or ''}" if project else ""
    task_title = context_task.title if context_task else data.prompt.strip()
    task_desc = context_task.description if context_task else data.prompt.strip()

    user_msg = AiMessage(
        user_id=current_user.user_id,
        project_id=pid,
        task_id=context_task.task_id if context_task else None,
        role="user",
        content=data.prompt.strip(),
        action_type="decompose"
    )
    db.add(user_msg)

    try:
        assistant_text, subtasks_list = decompose_with_gigachat(
            project_context=project_context,
            task_title=task_title,
            task_description=task_desc
        )
    except Exception as exc:
        assistant_text = f"Не удалось получить ответ от GigaChat: {exc}"
        subtasks_list = []

    ai_msg = AiMessage(
        user_id=current_user.user_id,
        project_id=pid,
        task_id=context_task.task_id if context_task else None,
        role="assistant",
        content=assistant_text,
        action_type="decompose"
    )
    db.add(ai_msg)
    db.commit()
    db.refresh(ai_msg)

    return {
        "message_id": ai_msg.ai_message_id,
        "message": assistant_text,
        "subtasks": subtasks_list
    }

@app.post("/api/assistant/feedback", tags=["AI Assistant"])
def submit_ai_feedback(
    data: FeedbackRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    message = db.query(AiMessage).filter(AiMessage.ai_message_id == data.message_id).first()
    if not message:
        raise HTTPException(status_code=404, detail="Сообщение ИИ не найдено")

    if message.role != "assistant":
        raise HTTPException(status_code=400, detail="Оценивать можно только ответы ассистента")

    message.feedback = data.rating
    db.commit()
    db.refresh(message)

    return {
        "message_id": message.ai_message_id,
        "feedback": message.feedback,
        "status": "saved"
    }

# API модуль интеграций (базовая заглушка Jira/CSV/JSON)
@app.post("/api/integrations/import", status_code=status.HTTP_200_OK, tags=["Integrations"])
async def import_tasks_stub(
    file: Optional[UploadFile] = File(None),
    project_id: Optional[int] = Form(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    pid = _resolve_project_id(db, current_user, project_id)
    filename = file.filename if file else "jira_export.json"
    return {
        "status": "ok",
        "message": f"Модуль интеграций: файл '{filename}' успешно принят для проекта #{pid}",
        "project_id": pid,
        "imported_count": 0
    }


# API дополнительные алгоритмы ИИ
class DependenciesRequest(BaseModel):
    project_id: int
    sprint_id: int

class AssignRequest(BaseModel):
    task_id: int

class RisksRequest(BaseModel):
    project_id: Optional[int] = None
    sprint_id: Optional[int] = None

@app.post("/api/assistant/dependencies", tags=["AI Assistant"])
def find_task_dependencies(
    data: DependenciesRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    project = db.query(Project).filter(Project.project_id == data.project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Проект не найден")

    sprint_tasks = db.query(Task).filter(
        Task.project_id == data.project_id,
        Task.sprint_id == data.sprint_id
    ).all()

    tasks_payload = [
        {
            "task_id": t.task_id,
            "title": t.title,
            "description": t.description or ""
        }
        for t in sprint_tasks
    ]

    project_context = f"Проект: {project.name}. {project.description or ''}"
    res = analyze_dependencies_with_gigachat(project_context, tasks_payload)

    ai_msg = AiMessage(
        user_id=current_user.user_id,
        project_id=project.project_id,
        role="assistant",
        content=res["message"],
        action_type="dependencies"
    )
    db.add(ai_msg)
    db.commit()
    db.refresh(ai_msg)

    return {"message_id": ai_msg.ai_message_id, **res}

@app.post("/api/assistant/assign", tags=["AI Assistant"])
def recommend_task_assignee(
    data: AssignRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    task = db.query(Task).filter(Task.task_id == data.task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Задача не найдена")

    users = db.query(User).all()
    team_workload = []
    for u in users:
        user_tasks = db.query(Task).filter(
            Task.project_id == task.project_id,
            Task.user_id == u.user_id
        ).all()
        wip_count = sum(1 for t in user_tasks if (t.column and t.column.name in ("todo", "inProgress", "review")))
        team_workload.append({
            "user_id": u.user_id,
            "name": u.name,
            "role": u.role,
            "wip_count": wip_count
        })

    result = recommend_assignee_with_gigachat(
        task_title=task.title,
        task_description=task.description or "",
        team_workload=team_workload
    )
    msg_text = f"Рекомендуемый исполнитель (ID #{result['recommended_user_id']}): {result['reason']}"

    ai_msg = AiMessage(
        user_id=current_user.user_id,
        project_id=task.project_id,
        task_id=task.task_id,
        role="assistant",
        content=msg_text,
        action_type="assignee"
    )
    db.add(ai_msg)
    db.commit()
    db.refresh(ai_msg)

    return {
        "message_id": ai_msg.ai_message_id,
        "task_id": task.task_id,
        "recommended_user_id": result["recommended_user_id"],
        "reason": result["reason"],
        "message": msg_text
    }

@app.post("/api/assistant/risks", tags=["AI Assistant"])
def analyze_sprint_risks(
    data: RisksRequest = RisksRequest(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    pid = _resolve_project_id(db, current_user, data.project_id)
    query = db.query(Task).filter(Task.project_id == pid)
    if data.sprint_id is not None:
        query = query.filter(Task.sprint_id == data.sprint_id)
    tasks = query.all()

    today = date.today()
    overdue_tasks = []
    user_wip_map = {}

    for t in tasks:
        col_name = t.column.name if t.column else "todo"
        if col_name != "done":
            if t.due_date and t.due_date < today:
                overdue_tasks.append({
                    "task_id": t.task_id,
                    "title": t.title,
                    "due_date": str(t.due_date),
                    "status": col_name
                })
            if t.user_id:
                user_wip_map[t.user_id] = user_wip_map.get(t.user_id, 0) + 1

    overloaded_users = []
    for uid, count in user_wip_map.items():
        if count > 3:
            u = db.query(User).filter(User.user_id == uid).first()
            overloaded_users.append({
                "user_id": uid,
                "name": u.name if u else f"User #{uid}",
                "wip_count": count
            })

    metrics = {
        "project_id": pid,
        "sprint_id": data.sprint_id,
        "overdue_tasks": overdue_tasks,
        "overloaded_users": overloaded_users
    }
    res = monitor_risks_with_gigachat(metrics)

    ai_msg = AiMessage(
        user_id=current_user.user_id,
        project_id=pid,
        role="assistant",
        content=res["message"],
        action_type="risk_alert"
    )
    db.add(ai_msg)
    db.commit()
    db.refresh(ai_msg)

    return {"message_id": ai_msg.ai_message_id, **res}

class EstimateRequest(BaseModel):
    task_id: int

@app.post("/api/assistant/estimate", tags=["AI Assistant"])
def estimate_task(
    data: EstimateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    task = db.query(Task).filter(Task.task_id == data.task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Задача не найдена")

    done_tasks = db.query(Task).filter(Task.project_id == task.project_id).all()
    total_done_sp = sum((t.story_points or 0) for t in done_tasks if t.column and t.column.name == "done")
    velocity = max(10, total_done_sp)

    users = db.query(User).all()
    members_str = ", ".join([f"{u.name} ({u.role})" for u in users])

    res = estimate_task_with_gigachat(
        task_title=task.title,
        task_description=task.description or "",
        team_velocity=velocity,
        team_members=members_str
    )

    ai_msg = AiMessage(
        user_id=current_user.user_id,
        project_id=task.project_id,
        task_id=task.task_id,
        role="assistant",
        content=res["message"],
        action_type="estimate"
    )
    db.add(ai_msg)
    db.commit()
    db.refresh(ai_msg)

    return {
        "message_id": ai_msg.ai_message_id,
        "task_id": task.task_id,
        **res
    }
