import random
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from typing import Literal, Optional

from fastapi import FastAPI, Depends, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from app.database import engine, Base, get_db, SessionLocal
from app.models import User, Project, BoardColumn, Task, AiMessage
from app.security import hash_password, verify_password, create_access_token, get_current_user

Base.metadata.create_all(bind=engine)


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

        project, cols = _create_default_project_for_user(db, user, "Agile AI MVP", "Тестовый проект")
        col_todo, col_progress = cols[0], cols[1]

        t1 = Task(
            project_id=project.project_id,
            column_id=col_progress.column_id,
            title="Сделать авторизацию",
            user_id=user.user_id,
            start_date=date.today(),
            due_date=date.today() + timedelta(days=5),
        )
        t2 = Task(
            project_id=project.project_id,
            column_id=col_todo.column_id,
            title="Сверстать экран таймлайна",
            user_id=user.user_id,
            start_date=None,
            due_date=date.today() + timedelta(days=10),
        )
        db.add_all([t1, t2])

        ai_msg = AiMessage(
            user_id=user.user_id,
            project_id=project.project_id,
            role="assistant",
            content="Предлагаю разбить задачу на 3 подзадачи...",
            action_type="decompose"
        )
        db.add(ai_msg)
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


class TimelineTaskResponse(BaseModel):
    task_id: int
    title: str
    start_date: date
    end_date: Optional[date] = None
    assignee_id: Optional[int] = None
    status: str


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
        memberCount=1
    )


# API авторизация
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

    return {"user_id": user.user_id, "email": user.email, "name": user.name, "role": user.role}


@app.post("/api/auth/login", tags=["Auth"])
def login(data: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == data.email).first()
    if not user or not verify_password(data.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Неверный email или пароль")

    token = create_access_token(user_id=user.user_id, role=user.role)
    return {"access_token": token, "token_type": "bearer"}


@app.get("/api/users/me", tags=["Users"])
def get_me(current_user: User = Depends(get_current_user)):
    return {
        "user_id": current_user.user_id,
        "email": current_user.email,
        "name": current_user.name,
        "role": current_user.role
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


# API фидбек ИИ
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
