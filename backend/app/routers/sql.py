import re
from typing import Any
from uuid import UUID

import sqlglot
from sqlglot import exp
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Project
from ..security import CurrentUser, require_project_access, require_project_role
from ..models import ProjectMember
from .database import schema_for, get_project

router = APIRouter(
    prefix="/api/projects/{project_id}/sql",
    tags=["SQL Editor"],
    dependencies=[Depends(require_project_access)],
)

ALLOWED_STATEMENTS = (exp.Select, exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Drop, exp.TruncateTable)
BLOCKED_FUNCTIONS = {
    "PG_READ_FILE", "PG_READ_BINARY_FILE", "PG_LS_DIR", "PG_STAT_FILE",
    "PG_SLEEP", "SET_CONFIG", "PG_TERMINATE_BACKEND", "PG_CANCEL_BACKEND",
    "LO_IMPORT", "LO_EXPORT", "DBLINK", "DBLINK_EXEC",
    "PG_ADVISORY_LOCK", "PG_ADVISORY_XACT_LOCK", "NEXTVAL", "SETVAL", "CURRVAL",
    "CURRENT_SETTING", "PG_NOTIFY", "PG_IMPORT_SNAPSHOT", "PG_EXPORT_SNAPSHOT",
}

class SQLQueryInput(BaseModel):
    query: str = Field(min_length=1, max_length=20000)

def validate_query(query: str, schema: str) -> exp.Expression:
    try:
        statements = [node for node in sqlglot.parse(query, read="postgres") if node is not None]
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"SQL syntax error: {str(exc)[:300]}")
    if len(statements) != 1:
        raise HTTPException(status_code=422, detail="Run one SQL statement at a time")
    statement = statements[0]
    if not isinstance(statement, ALLOWED_STATEMENTS):
        raise HTTPException(status_code=403, detail="This SQL statement type is not allowed")
    if isinstance(statement, exp.Create):
        kind = str(statement.args.get("kind", "")).upper()
        if kind != "TABLE":
            raise HTTPException(status_code=403, detail="Only CREATE TABLE is allowed")
    if isinstance(statement, exp.Drop):
        kind = str(statement.args.get("kind", "")).upper()
        if kind not in {"TABLE", "INDEX"}:
            raise HTTPException(status_code=403, detail="Only DROP TABLE is allowed")
    if isinstance(statement, exp.Select) and statement.args.get("into") is not None:
        raise HTTPException(status_code=403, detail="SELECT INTO is not allowed")
    if re.match(r"^\\s*CREATE\\s+(TEMP|TEMPORARY|UNLOGGED)\\b", query, re.IGNORECASE):
        raise HTTPException(status_code=403, detail="Temporary and unlogged tables are not allowed")
    if isinstance(statement, exp.TruncateTable) and not statement.this:
        raise HTTPException(status_code=422, detail="Invalid TRUNCATE statement")
    for table in statement.find_all(exp.Table):
        db_name = table.db
        catalog = table.catalog
        if catalog:
            raise HTTPException(status_code=403, detail="Cross-database references are not allowed")
        if db_name and db_name.lower() != schema.lower():
            raise HTTPException(status_code=403, detail="SQL can only access the selected project's schema")
        if table.name.lower().startswith(("pg_", "sql_")):
            raise HTTPException(status_code=403, detail="System tables are not accessible")
    for dot in statement.find_all(exp.Dot):
        if isinstance(dot.expression, exp.Func):
            raise HTTPException(status_code=403, detail="Schema-qualified function calls are not allowed")
    for function in statement.find_all(exp.Func):
        name = (function.name or function.sql_name() or "").upper()
        if name in BLOCKED_FUNCTIONS or name.startswith("PG_READ_") or name.startswith("PG_ADVISORY_") or name.startswith("LO_") or name.startswith("PG_LS_") or name.startswith("PG_LOG_"):
            raise HTTPException(status_code=403, detail=f"Function {name} is not allowed")
    raw = query.strip()
    if re.search(r"(--|/\*|\*/)", raw):
        # Comments are rejected to avoid hiding a second operation from the parser.
        raise HTTPException(status_code=422, detail="SQL comments are not supported in the editor")
    return statement

def encode_value(value: Any):
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    if isinstance(value, dict):
        return {str(k): encode_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [encode_value(v) for v in value]
    return value

@router.post("/query")
def run_query(project_id: UUID, payload: SQLQueryInput, user: CurrentUser, db: Session = Depends(get_db)):
    project = require_project_role(project_id, user, db)
    role = 'Owner' if project.owner_id == user.id else db.scalar(__import__('sqlalchemy').select(ProjectMember.role).where(ProjectMember.project_id == project_id, ProjectMember.user_id == user.id))
    if role == 'Viewer' and not payload.query.lstrip().upper().startswith('SELECT'):
        raise HTTPException(status_code=403, detail='Viewer role is read-only')
    schema = schema_for(project.id)
    validate_query(payload.query, schema)
    try:
        db.execute(text(f'SET LOCAL search_path TO "{schema}", pg_catalog'))
        db.execute(text("SET LOCAL statement_timeout = '10000ms'"))
        db.execute(text("SET LOCAL lock_timeout = '3000ms'"))
        result = db.connection().exec_driver_sql(payload.query)
        columns = list(result.keys()) if result.returns_rows else []
        rows = []
        if result.returns_rows:
            for row in result.fetchmany(501):
                rows.append([encode_value(value) for value in row])
            truncated = len(rows) > 500
            rows = rows[:500]
        affected = result.rowcount if result.rowcount is not None and result.rowcount >= 0 else None
        db.commit()
        return {
            "success": True,
            "schema": schema,
            "columns": columns,
            "rows": rows,
            "row_count": len(rows),
            "affected_rows": affected,
            "truncated": truncated if result.returns_rows else False,
            "message": "Query executed successfully",
        }
    except SQLAlchemyError as exc:
        db.rollback()
        message = str(getattr(exc, "orig", exc)).splitlines()[0][:500]
        raise HTTPException(status_code=400, detail=message)
