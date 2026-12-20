from datetime import datetime, timedelta, timezone
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from passlib.context import CryptContext
from sqlalchemy.orm import Session
import jwt

from app.database import get_db
from app.models import User, Role, Permission, RolePermission, UserRole

SECRET_KEY = "super-secret-agile-ai-key-change-in-prod"
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
bearer_scheme = HTTPBearer()

DEFAULT_PERMISSIONS = [
    ("team.read", "Команда/состав"),
    ("team.manage", "Команда/состав"),
    ("members.read", "Участники"),
    ("members.manage", "Участники"),
    ("roles.manage", "Участники"),
    ("tasks.read", "Задачи"),
    ("tasks.create", "Задачи"),
    ("tasks.update", "Задачи"),
    ("tasks.delete", "Задачи"),
    ("ai.use", "ИИ-функции"),
    ("sprints.read", "Спринты"),
    ("sprints.manage", "Спринты"),
    ("analytics.read", "Аналитика"),
    ("summary.read", "Саммари/рекомендации"),
]

DEFAULT_ROLES = {
    "admin": {
        "description": "Администратор (полный доступ и управление ролями)",
        "permissions": [p[0] for p in DEFAULT_PERMISSIONS],
    },
    "scrum_master": {
        "description": "Скрам-мастер (управление спринтами, задачами, аналитикой и ИИ)",
        "permissions": [
            "team.read", "members.read",
            "tasks.read", "tasks.create", "tasks.update", "tasks.delete",
            "ai.use", "sprints.read", "sprints.manage",
            "analytics.read", "summary.read"
        ],
    },
    "methodologist": {
        "description": "Методолог (аналитика, ИИ-функции, саммари и чтение задач)",
        "permissions": [
            "team.read", "members.read", "tasks.read",
            "ai.use", "sprints.read", "analytics.read", "summary.read"
        ],
    },
    "member": {
        "description": "Участник команды (работа с задачами и просмотр спринтов)",
        "permissions": [
            "team.read", "members.read",
            "tasks.read", "tasks.create", "tasks.update",
            "ai.use", "sprints.read", "summary.read"
        ],
    },
}
def seed_rbac_data(db: Session):
    if db.query(Role).first():
        return

    perm_map = {}
    for code, group_name in DEFAULT_PERMISSIONS:
        perm = Permission(code=code, group_name=group_name)
        db.add(perm)
        db.flush()
        perm_map[code] = perm.permission_id

    for role_name, info in DEFAULT_ROLES.items():
        role = Role(name=role_name, description=info["description"])
        db.add(role)
        db.flush()
        for p_code in info["permissions"]:
            if p_code in perm_map:
                db.add(RolePermission(role_id=role.role_id, permission_id=perm_map[p_code]))

    db.commit()

def assign_role_to_user(db: Session, user_id: int, role_name: str, project_id: int | None = None):
    role = db.query(Role).filter(Role.name == role_name).first()
    if not role:
        raise HTTPException(status_code=404, detail=f"Роль '{role_name}' не найдена")

    exists = db.query(UserRole).filter(
        UserRole.user_id == user_id,
        UserRole.role_id == role.role_id,
        UserRole.project_id == project_id
    ).first()
    if not exists:
        db.add(UserRole(user_id=user_id, role_id=role.role_id, project_id=project_id))
        db.commit()

def get_user_roles_and_permissions(db: Session, user: User) -> tuple[list[str], list[str]]:
    user_role_links = db.query(UserRole).filter(UserRole.user_id == user.user_id).all()
    role_ids = [link.role_id for link in user_role_links]

    roles = db.query(Role).filter(Role.role_id.in_(role_ids)).all() if role_ids else []
    role_names = [r.name for r in roles]

    if not role_names and user.role:
        base_role = db.query(Role).filter(Role.name == user.role).first()
        if base_role:
            role_names = [base_role.name]
            role_ids = [base_role.role_id]

    if not role_ids:
        return [], []

    rp_links = db.query(RolePermission).filter(RolePermission.role_id.in_(role_ids)).all()
    perm_ids = list({link.permission_id for link in rp_links})
    perms = db.query(Permission).filter(Permission.permission_id.in_(perm_ids)).all() if perm_ids else []
    perm_codes = sorted([p.code for p in perms])

    return role_names, perm_codes

def hash_password(password: str) -> str:
    return pwd_context.hash(password)

def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)

def create_access_token(user_id: int, role: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    payload = {"sub": str(user_id), "role": role, "exp": expire}
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)

def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    db: Session = Depends(get_db)
) -> User:
    token = credentials.credentials
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = int(payload.get("sub"))
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Недействительный или истекший токен"
        )

    user = db.query(User).filter(User.user_id == user_id).first()
    if not user:
        raise HTTPException(status_code=401, detail="Пользователь не найден")
    return user

def require_permission(permission_code: str):
    def checker(
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db)
    ) -> User:
        _, permissions = get_user_roles_and_permissions(db, current_user)
        if permission_code not in permissions:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Недостаточно прав: требуется '{permission_code}'"
            )
        return current_user
    return checker
