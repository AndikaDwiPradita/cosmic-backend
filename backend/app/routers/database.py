import json
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import (
    Boolean, Column, Date, DateTime, Float, Integer, BigInteger, MetaData,
    Numeric, String, Table, Text, Time, select, func, cast, text
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.schema import CreateSchema, CreateTable, DropTable
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Project
from ..security import require_project_access

router = APIRouter(
    prefix="/api/projects/{project_id}/database",
    tags=["Database"],
    dependencies=[Depends(require_project_access)],
)

IDENTIFIER = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,62}$")
TYPE_MAP = {
    "text": Text, "varchar": String, "integer": Integer, "bigint": BigInteger,
    "boolean": Boolean, "date": Date, "timestamp": DateTime, "time": Time,
    "numeric": Numeric, "double precision": Float, "jsonb": JSONB, "uuid": PGUUID,
}

def schema_for(project_id: UUID) -> str:
    return "project_" + project_id.hex

def valid_identifier(value: str, label: str = "Identifier") -> str:
    if not IDENTIFIER.fullmatch(value or ""):
        raise HTTPException(status_code=422, detail=f"{label} must use letters, numbers and underscores, and start with a letter or underscore")
    if value.lower().startswith(("pg_", "sql_")):
        raise HTTPException(status_code=422, detail="Reserved identifier prefix")
    return value

def get_project(db: Session, project_id: UUID) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project

def ensure_schema(db: Session, project_id: UUID) -> str:
    schema = schema_for(project_id)
    db.execute(CreateSchema(schema, if_not_exists=True))
    return schema

def get_table(db: Session, schema: str, table_name: str) -> Table:
    valid_identifier(table_name, "Table name")
    metadata = MetaData()
    try:
        return Table(table_name, metadata, schema=schema, autoload_with=db.connection())
    except SQLAlchemyError:
        raise HTTPException(status_code=404, detail="Table not found")

class ColumnInput(BaseModel):
    name: str = Field(min_length=1, max_length=63)
    type: str = "text"
    nullable: bool = True
    primary_key: bool = False

    @field_validator("name")
    @classmethod
    def check_name(cls, value: str) -> str:
        return valid_identifier(value, "Column name")

    @field_validator("type")
    @classmethod
    def check_type(cls, value: str) -> str:
        value = value.lower().strip()
        if value not in TYPE_MAP:
            raise ValueError("Unsupported column type")
        return value

class CreateTableInput(BaseModel):
    name: str = Field(min_length=1, max_length=63)
    columns: list[ColumnInput] = Field(min_length=1, max_length=50)

    @field_validator("name")
    @classmethod
    def check_name(cls, value: str) -> str:
        return valid_identifier(value, "Table name")

    @field_validator("columns")
    @classmethod
    def unique_columns(cls, value: list[ColumnInput]) -> list[ColumnInput]:
        names = [item.name.lower() for item in value]
        if len(names) != len(set(names)):
            raise ValueError("Column names must be unique")
        if sum(item.primary_key for item in value) > 1:
            raise ValueError("Only one primary key column is supported")
        return value

class AddColumnInput(ColumnInput):
    pass

class AlterColumnInput(BaseModel):
    new_name: str | None = Field(default=None, min_length=1, max_length=63)
    type: str | None = None
    nullable: bool | None = None

    @field_validator("new_name")
    @classmethod
    def check_new_name(cls, value: str | None) -> str | None:
        return valid_identifier(value, "Column name") if value is not None else None

    @field_validator("type")
    @classmethod
    def check_alter_type(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.lower().strip()
        if value not in TYPE_MAP:
            raise ValueError("Unsupported column type")
        return value

class RowInput(BaseModel):
    data: dict[str, Any]

class RowUpdateInput(BaseModel):
    data: dict[str, Any]

def column_type(type_name: str):
    cls = TYPE_MAP[type_name]
    if type_name == "varchar":
        return cls(255)
    if type_name == "numeric":
        return cls(18, 4)
    if type_name == "uuid":
        return cls(as_uuid=True)
    if type_name == "timestamp":
        return cls(timezone=True)
    return cls()

def normalize_data(table: Table, data: dict[str, Any]) -> dict[str, Any]:
    normalized = {}
    for name, value in data.items():
        column = table.c[name]
        try:
            if value is not None and isinstance(column.type, PGUUID):
                value = UUID(str(value))
            elif value is not None and isinstance(column.type, JSONB) and isinstance(value, str):
                value = json.loads(value)
        except (ValueError, TypeError, json.JSONDecodeError):
            raise HTTPException(status_code=422, detail=f"Invalid value for column {name}")
        normalized[name] = value
    return normalized

def parse_row_id(column: Column, value: str):
    try:
        if isinstance(column.type, PGUUID):
            return UUID(value)
        if isinstance(column.type, (Integer, BigInteger)):
            return int(value)
        return value
    except (ValueError, TypeError):
        raise HTTPException(status_code=422, detail="Invalid primary key value")

def json_value(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, dict):
        return {str(k): json_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [json_value(v) for v in value]
    return value

def primary_key(table: Table):
    columns = list(table.primary_key.columns)
    if len(columns) != 1:
        raise HTTPException(status_code=409, detail="This operation requires a table with exactly one primary key column")
    return columns[0]

@router.get("/tables")
def list_tables(project_id: UUID, db: Session = Depends(get_db)):
    get_project(db, project_id)
    schema = ensure_schema(db, project_id)
    rows = db.execute(text("""
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = :schema AND table_type = 'BASE TABLE'
        ORDER BY table_name
    """), {"schema": schema}).scalars().all()
    result = []
    for name in rows:
        table = get_table(db, schema, name)
        primary_keys = {column.name for column in table.primary_key.columns}
        result.append({
            "name": name,
            "columns": [{
                "name": col["name"],
                "type": str(col["type"]),
                "nullable": col["nullable"],
                "primary_key": col["name"] in primary_keys,
                "default": str(col["default"]) if col["default"] is not None else None,
            } for col in __import__("sqlalchemy").inspect(db.connection()).get_columns(name, schema=schema)],
            "primary_key": [col.name for col in table.primary_key.columns],
        })
    db.commit()
    return {"schema": schema, "tables": result}

@router.post("/tables", status_code=status.HTTP_201_CREATED)
def create_table(project_id: UUID, payload: CreateTableInput, db: Session = Depends(get_db)):
    get_project(db, project_id)
    schema = ensure_schema(db, project_id)
    metadata = MetaData()
    columns = [
        Column(item.name, column_type(item.type), nullable=item.nullable and not item.primary_key, primary_key=item.primary_key, server_default=text("gen_random_uuid()") if item.primary_key and item.type == "uuid" else None)
        for item in payload.columns
    ]
    table = Table(payload.name, metadata, *columns, schema=schema)
    try:
        db.execute(CreateTable(table))
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="A table with this name already exists")
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Could not create table")
    return {"name": payload.name, "schema": schema, "columns": [item.model_dump() for item in payload.columns]}

@router.delete("/tables/{table_name}", status_code=status.HTTP_204_NO_CONTENT)
def delete_table(project_id: UUID, table_name: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    schema = schema_for(project_id)
    table = get_table(db, schema, table_name)
    try:
        db.execute(DropTable(table))
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Could not delete table")
    return None

@router.post("/tables/{table_name}/columns", status_code=status.HTTP_201_CREATED)
def add_column(project_id: UUID, table_name: str, payload: AddColumnInput, db: Session = Depends(get_db)):
    get_project(db, project_id)
    schema = schema_for(project_id)
    valid_identifier(table_name, "Table name")
    try:
        db.execute(text(
            f'ALTER TABLE "{schema}"."{table_name}" ADD COLUMN "{payload.name}" {payload.type.upper() if payload.type != "double precision" else "DOUBLE PRECISION"}'
            + ("" if payload.nullable else " NOT NULL")
        ))
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Column already exists or violates a constraint")
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Could not add column")
    return {"name": payload.name, "type": payload.type, "nullable": payload.nullable}

@router.patch("/tables/{table_name}/columns/{column_name}")
def alter_column(project_id: UUID, table_name: str, column_name: str, payload: AlterColumnInput, db: Session = Depends(get_db)):
    get_project(db, project_id)
    schema = schema_for(project_id)
    valid_identifier(table_name, "Table name")
    valid_identifier(column_name, "Column name")
    table = get_table(db, schema, table_name)
    if column_name not in table.c:
        raise HTTPException(status_code=404, detail="Column not found")
    if payload.new_name is None and payload.type is None and payload.nullable is None:
        raise HTTPException(status_code=422, detail="No column changes were supplied")
    try:
        if payload.new_name and payload.new_name != column_name:
            db.execute(text(f'ALTER TABLE "{schema}"."{table_name}" RENAME COLUMN "{column_name}" TO "{payload.new_name}"'))
            column_name = payload.new_name
        if payload.type:
            sql_type = {
                "text": "TEXT", "varchar": "VARCHAR(255)", "integer": "INTEGER",
                "bigint": "BIGINT", "boolean": "BOOLEAN", "date": "DATE",
                "timestamp": "TIMESTAMP WITH TIME ZONE", "time": "TIME",
                "numeric": "NUMERIC(18,4)", "double precision": "DOUBLE PRECISION",
                "jsonb": "JSONB", "uuid": "UUID",
            }[payload.type]
            db.execute(text(f'ALTER TABLE "{schema}"."{table_name}" ALTER COLUMN "{column_name}" TYPE {sql_type} USING "{column_name}"::{sql_type}'))
        if payload.nullable is not None:
            action = "DROP NOT NULL" if payload.nullable else "SET NOT NULL"
            db.execute(text(f'ALTER TABLE "{schema}"."{table_name}" ALTER COLUMN "{column_name}" {action}'))
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Column change violates an existing data constraint")
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Could not alter column")
    return {"name": column_name, "type": payload.type, "nullable": payload.nullable}

@router.delete("/tables/{table_name}/columns/{column_name}", status_code=status.HTTP_204_NO_CONTENT)
def delete_column(project_id: UUID, table_name: str, column_name: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    schema = schema_for(project_id)
    valid_identifier(table_name, "Table name")
    valid_identifier(column_name, "Column name")
    get_table(db, schema, table_name)
    try:
        db.execute(text(f'ALTER TABLE "{schema}"."{table_name}" DROP COLUMN "{column_name}"'))
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Could not delete column")
    return None

@router.get("/tables/{table_name}/rows")
def list_rows(
    project_id: UUID,
    table_name: str,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    search: str | None = Query(None, max_length=200),
    db: Session = Depends(get_db),
):
    get_project(db, project_id)
    table = get_table(db, schema_for(project_id), table_name)
    stmt = select(table)
    if search:
        searchable = [cast(col, String).ilike(f"%{search}%") for col in table.columns if isinstance(col.type, (String, Text))]
        if searchable:
            from sqlalchemy import or_
            stmt = stmt.where(or_(*searchable))
    total_stmt = select(func.count()).select_from(stmt.order_by(None).subquery())
    total = db.execute(total_stmt).scalar_one()
    rows = db.execute(stmt.limit(limit).offset(offset)).mappings().all()
    return {"table": table_name, "columns": [{"name": c.name, "type": str(c.type), "nullable": c.nullable, "primary_key": c.primary_key} for c in table.columns], "rows": [{k: json_value(v) for k, v in row.items()} for row in rows], "total": total, "limit": limit, "offset": offset}

@router.post("/tables/{table_name}/rows", status_code=status.HTTP_201_CREATED)
def insert_row(project_id: UUID, table_name: str, payload: RowInput, db: Session = Depends(get_db)):
    get_project(db, project_id)
    table = get_table(db, schema_for(project_id), table_name)
    allowed = {col.name for col in table.columns}
    if not set(payload.data).issubset(allowed):
        raise HTTPException(status_code=422, detail="Provide values for valid columns")
    try:
        result = db.execute(table.insert().values(**normalize_data(table, payload.data)).returning(*table.columns)).mappings().one()
        db.commit()
        return {"row": {k: json_value(v) for k, v in result.items()}}
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Row violates a database constraint")
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Could not insert row")

@router.patch("/tables/{table_name}/rows/{row_id}")
def update_row(project_id: UUID, table_name: str, row_id: str, payload: RowUpdateInput, db: Session = Depends(get_db)):
    get_project(db, project_id)
    table = get_table(db, schema_for(project_id), table_name)
    key = primary_key(table)
    if not payload.data or not set(payload.data).issubset({col.name for col in table.columns}):
        raise HTTPException(status_code=422, detail="Provide values for valid columns")
    try:
        result = db.execute(table.update().where(key == parse_row_id(key, row_id)).values(**normalize_data(table, payload.data)).returning(*table.columns)).mappings().first()
        if result is None:
            db.rollback()
            raise HTTPException(status_code=404, detail="Row not found")
        db.commit()
        return {"row": {k: json_value(v) for k, v in result.items()}}
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Row violates a database constraint")
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Could not update row")

@router.delete("/tables/{table_name}/rows/{row_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_row(project_id: UUID, table_name: str, row_id: str, db: Session = Depends(get_db)):
    get_project(db, project_id)
    table = get_table(db, schema_for(project_id), table_name)
    key = primary_key(table)
    result = db.execute(table.delete().where(key == parse_row_id(key, row_id)))
    if result.rowcount == 0:
        db.rollback()
        raise HTTPException(status_code=404, detail="Row not found")
    db.commit()
    return None
