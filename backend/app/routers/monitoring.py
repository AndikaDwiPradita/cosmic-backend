from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import APIRequestLog, AuditLog, FunctionInvocation, EdgeFunction
from ..security import CurrentUser, require_project_role

router = APIRouter(prefix="/api/projects/{project_id}/monitoring", tags=["Monitoring & Audit"])


def _access(project_id: UUID, user: CurrentUser, db: Session):
    require_project_role(project_id, user, db, {"Owner", "Admin"})


@router.get("/overview")
def monitoring_overview(
    project_id: UUID,
    user: CurrentUser,
    db: Session = Depends(get_db),
    hours: int = Query(24, ge=1, le=720),
):
    _access(project_id, user, db)
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    request_rows = db.execute(
        select(
            func.count(APIRequestLog.id),
            func.sum(func.cast(APIRequestLog.status_code >= 500, type_=__import__("sqlalchemy").Integer)),
            func.avg(APIRequestLog.duration_ms),
        ).where(APIRequestLog.project_id == project_id, APIRequestLog.created_at >= since)
    ).one()
    status_rows = db.execute(
        select(APIRequestLog.status_code, func.count(APIRequestLog.id))
        .where(APIRequestLog.project_id == project_id, APIRequestLog.created_at >= since)
        .group_by(APIRequestLog.status_code).order_by(APIRequestLog.status_code)
    ).all()
    invocation_rows = db.execute(
        select(func.count(FunctionInvocation.id), func.sum(func.cast(FunctionInvocation.status_code >= 500, type_=__import__("sqlalchemy").Integer)), func.avg(FunctionInvocation.duration_ms))
        .join(EdgeFunction, EdgeFunction.id == FunctionInvocation.function_id)
        .where(EdgeFunction.project_id == project_id, FunctionInvocation.created_at >= since)
    ).one()
    return {
        "window_hours": hours,
        "api": {"requests": int(request_rows[0] or 0), "server_errors": int(request_rows[1] or 0), "average_duration_ms": round(float(request_rows[2] or 0), 2), "status_codes": [{"status": row[0], "count": row[1]} for row in status_rows]},
        "functions": {"invocations": int(invocation_rows[0] or 0), "server_errors": int(invocation_rows[1] or 0), "average_duration_ms": round(float(invocation_rows[2] or 0), 2)},
        "generated_at": datetime.now(timezone.utc),
    }


@router.get("/audit")
def audit_events(
    project_id: UUID,
    user: CurrentUser,
    db: Session = Depends(get_db),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    _access(project_id, user, db)
    rows = db.scalars(
        select(AuditLog).where(AuditLog.project_id == project_id)
        .order_by(AuditLog.created_at.desc()).limit(limit).offset(offset)
    ).all()
    return {"events": [{
        "id": str(row.id), "actor_type": row.actor_type,
        "user_id": str(row.user_id) if row.user_id else None,
        "api_key_id": str(row.api_key_id) if row.api_key_id else None,
        "action": row.action, "resource": row.resource, "path": row.path,
        "status_code": row.status_code, "created_at": row.created_at,
    } for row in rows], "limit": limit, "offset": offset}


@router.delete("/logs", status_code=200)
def prune_project_logs(
    project_id: UUID,
    user: CurrentUser,
    db: Session = Depends(get_db),
    retention_days: int = Query(90, ge=30, le=3650),
):
    _access(project_id, user, db)
    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
    api_count = db.query(APIRequestLog).filter(APIRequestLog.project_id == project_id, APIRequestLog.created_at < cutoff).delete(synchronize_session=False)
    audit_count = db.query(AuditLog).filter(AuditLog.project_id == project_id, AuditLog.created_at < cutoff).delete(synchronize_session=False)
    invocation_count = db.query(FunctionInvocation).join(EdgeFunction, EdgeFunction.id == FunctionInvocation.function_id).filter(EdgeFunction.project_id == project_id, FunctionInvocation.created_at < cutoff).delete(synchronize_session=False)
    db.commit()
    return {"deleted": {"api_request_logs": api_count, "audit_logs": audit_count, "function_invocations": invocation_count}, "retention_days": retention_days}
