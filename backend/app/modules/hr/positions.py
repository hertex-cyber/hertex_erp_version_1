from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.modules.hr import attendance as attendance_service
from app.modules.hr.models import (
    Department,
    Employee,
    EmployeeMovement,
    Position,
)
from app.modules.hr.schemas import EmployeeAssignmentRequest
from app.modules.identity.models import User


def _employee_name(employee: Employee | None) -> str | None:
    if employee is None:
        return None
    return " ".join(part for part in (employee.first_name, employee.last_name) if part).strip()


def _employee_summary(employee: Employee) -> dict[str, Any]:
    return {
        "id": str(employee.id),
        "employee_code": employee.employee_code,
        "name": _employee_name(employee),
        "designation": employee.designation,
        "department_id": str(employee.department_id) if employee.department_id else None,
        "position_code": employee.position_code,
        "reporting_manager_id": (
            str(employee.reporting_manager_id) if employee.reporting_manager_id else None
        ),
        "status": employee.status,
    }


def _position_payload(position: Position) -> dict[str, Any]:
    return {
        "id": str(position.id),
        "code": position.code,
        "title": position.title,
        "description": position.description,
        "department_id": str(position.department_id) if position.department_id else None,
        "reports_to_position_id": (
            str(position.reports_to_position_id) if position.reports_to_position_id else None
        ),
        "grade": position.grade,
        "job_family": position.job_family,
        "employment_category": position.employment_category,
        "work_location": position.work_location,
        "legal_entity": position.legal_entity,
        "min_salary": str(position.min_salary) if position.min_salary is not None else None,
        "max_salary": str(position.max_salary) if position.max_salary is not None else None,
        "version": position.version,
        "is_active": position.is_active,
    }


async def _tenant_department(
    db: AsyncSession, tenant_id: UUID | None, department_id: UUID | None
) -> Department | None:
    if department_id is None:
        return None
    department = await db.scalar(
        select(Department).where(
            Department.id == department_id,
            Department.tenant_id == tenant_id,
        )
    )
    if department is None:
        raise ValidationError("Department not found in this tenant")
    return department


async def _tenant_position(
    db: AsyncSession, tenant_id: UUID | None, position_id: UUID | None
) -> Position | None:
    if position_id is None:
        return None
    position = await db.scalar(
        select(Position).where(
            Position.id == position_id,
            Position.tenant_id == tenant_id,
        )
    )
    if position is None:
        raise ValidationError("Position not found in this tenant")
    return position


async def _assert_position_cycle(
    db: AsyncSession,
    tenant_id: UUID | None,
    position_id: UUID | None,
    reports_to_position_id: UUID | None,
) -> None:
    if reports_to_position_id is None:
        return
    if position_id is not None and reports_to_position_id == position_id:
        raise ValidationError("A position cannot report to itself")
    seen: set[UUID] = {position_id} if position_id is not None else set()
    current: UUID | None = reports_to_position_id
    while current is not None:
        if current in seen:
            raise ValidationError("Position reporting line would create a cycle")
        seen.add(current)
        parent = await _tenant_position(db, tenant_id, current)
        current = parent.reports_to_position_id if parent is not None else None


async def create_position(db: AsyncSession, user: User, payload: Any) -> Position:
    data = payload.model_dump()
    code = str(data.get("code", "")).strip()
    if not code:
        raise ValidationError("Position code is required")
    existing = await db.scalar(
        select(Position).where(Position.tenant_id == user.tenant_id, Position.code == code)
    )
    if existing is not None:
        raise ConflictError("Position code already exists")
    min_salary = data.get("min_salary")
    max_salary = data.get("max_salary")
    if min_salary is not None and max_salary is not None and min_salary > max_salary:
        raise ValidationError("min_salary cannot exceed max_salary")
    await _tenant_department(db, user.tenant_id, data.get("department_id"))
    await _assert_position_cycle(db, user.tenant_id, None, data.get("reports_to_position_id"))
    data["code"] = code
    position = Position(tenant_id=user.tenant_id, created_by_id=user.id, **data)
    db.add(position)
    await db.flush()
    return position


async def update_position(
    db: AsyncSession, user: User, position: Position, payload: Any
) -> Position:
    data = payload.model_dump(exclude_unset=True)
    if "department_id" in data:
        await _tenant_department(db, position.tenant_id, data.get("department_id"))
    if "reports_to_position_id" in data:
        reports_to = data.get("reports_to_position_id")
        await _assert_position_cycle(db, position.tenant_id, position.id, reports_to)
        await _tenant_position(db, position.tenant_id, reports_to)
    min_salary = data.get("min_salary", position.min_salary)
    max_salary = data.get("max_salary", position.max_salary)
    if min_salary is not None and max_salary is not None and min_salary > max_salary:
        raise ValidationError("min_salary cannot exceed max_salary")
    for field, value in data.items():
        setattr(position, field, value)
    position.version += 1
    await db.flush()
    return position


async def get_position_by_code(
    db: AsyncSession, tenant_id: UUID | None, code: str
) -> Position | None:
    return await db.scalar(
        select(Position).where(Position.tenant_id == tenant_id, Position.code == code)
    )


async def _assert_manager_cycle(
    db: AsyncSession,
    tenant_id: UUID | None,
    employee_id: UUID,
    manager_id: UUID,
) -> Employee:
    if manager_id == employee_id:
        raise ValidationError("An employee cannot report to themselves")
    seen: set[UUID] = {employee_id}
    current_id: UUID | None = manager_id
    first: Employee | None = None
    while current_id is not None:
        if current_id in seen:
            raise ValidationError("Reporting manager assignment would create a cycle")
        seen.add(current_id)
        manager = await db.scalar(
            select(Employee).where(
                Employee.id == current_id,
                Employee.tenant_id == tenant_id,
            )
        )
        if manager is None:
            raise ValidationError("Reporting manager not found in this tenant")
        if first is None:
            first = manager
        current_id = manager.reporting_manager_id
    if first is None:
        raise ValidationError("Reporting manager not found in this tenant")
    return first


async def assign_employee(
    db: AsyncSession,
    user: User,
    employee: Employee,
    payload: EmployeeAssignmentRequest,
) -> tuple[Employee, EmployeeMovement | None]:
    effective_date: date = payload.effective_date or date.today()
    await attendance_service.assert_period_open(db, employee.tenant_id, effective_date)
    provided = payload.model_fields_set
    before = {
        "department_id": employee.department_id,
        "designation": employee.designation,
        "grade": employee.grade,
        "position_code": employee.position_code,
        "reporting_manager_id": employee.reporting_manager_id,
        "work_location": employee.work_location,
        "legal_entity": employee.legal_entity,
        "cost_center_code": employee.cost_center_code,
    }
    changes: dict[str, Any] = {}
    position: Position | None = None
    department: Department | None = None
    if "position_code" in provided and payload.position_code:
        position = await get_position_by_code(db, employee.tenant_id, payload.position_code.strip())
        if position is None:
            raise ValidationError("Position not found in this tenant")
        changes["position_code"] = position.code
    elif "position_code" in provided and payload.position_code is None:
        changes["position_code"] = None
    if "department_id" in provided:
        department_id = payload.department_id
        if department_id is None and position is not None:
            department_id = position.department_id
        department = await _tenant_department(db, employee.tenant_id, department_id)
        if (
            position is not None
            and position.department_id is not None
            and department is not None
            and position.department_id != department.id
        ):
            raise ValidationError("Position does not belong to the selected department")
        changes["department_id"] = department.id if department is not None else None
    elif position is not None and position.department_id is not None:
        department = await _tenant_department(db, employee.tenant_id, position.department_id)
        changes["department_id"] = position.department_id
    if "designation" in provided and payload.designation is not None:
        changes["designation"] = payload.designation.strip()
    elif position is not None:
        changes["designation"] = position.title
    if "grade" in provided and payload.grade is not None:
        changes["grade"] = payload.grade.strip()
    elif position is not None and position.grade is not None:
        changes["grade"] = position.grade
    if "work_location" in provided and payload.work_location is not None:
        changes["work_location"] = payload.work_location.strip()
    elif position is not None and position.work_location is not None:
        changes["work_location"] = position.work_location
    if "legal_entity" in provided and payload.legal_entity is not None:
        changes["legal_entity"] = payload.legal_entity.strip()
    elif position is not None and position.legal_entity is not None:
        changes["legal_entity"] = position.legal_entity
    if "cost_center_code" in provided and payload.cost_center_code is not None:
        changes["cost_center_code"] = payload.cost_center_code.strip()
    elif department is not None and department.cost_center_code:
        changes["cost_center_code"] = department.cost_center_code
    if "reporting_manager_id" in provided:
        new_manager_id = payload.reporting_manager_id
        if new_manager_id is not None:
            await _assert_manager_cycle(db, employee.tenant_id, employee.id, new_manager_id)
        changes["reporting_manager_id"] = new_manager_id

    actual_changes = {
        field: value for field, value in changes.items() if before.get(field) != value
    }
    if not actual_changes:
        raise ValidationError("No assignment changes were provided")

    movement: EmployeeMovement | None = None
    if payload.record_movement:
        if before["department_id"] != actual_changes.get("department_id", before["department_id"]):
            movement_type = "transfer"
        elif before["position_code"] != actual_changes.get("position_code", before["position_code"]) or before["grade"] != actual_changes.get("grade", before["grade"]):
            movement_type = "position_change"
        elif before["designation"] != actual_changes.get("designation", before["designation"]):
            movement_type = "designation_change"
        elif before["reporting_manager_id"] != actual_changes.get("reporting_manager_id", before["reporting_manager_id"]):
            movement_type = "manager_change"
        else:
            movement_type = "assignment"
        movement = EmployeeMovement(
            tenant_id=employee.tenant_id,
            created_by_id=user.id,
            employee_id=employee.id,
            movement_type=movement_type,
            effective_date=effective_date,
            from_department_id=before["department_id"],
            to_department_id=actual_changes.get("department_id", before["department_id"]),
            from_designation=before["designation"],
            to_designation=actual_changes.get("designation", before["designation"]),
            from_grade=before["grade"],
            to_grade=actual_changes.get("grade", before["grade"]),
            from_manager_id=before["reporting_manager_id"],
            to_manager_id=actual_changes.get("reporting_manager_id", before["reporting_manager_id"]),
            reason=payload.reason or "Employee assignment",
            notes=payload.notes,
            status="approved",
            approved_by_id=user.id,
        )
        db.add(movement)
    for field, value in actual_changes.items():
        setattr(employee, field, value)
    employee.version += 1
    await db.flush()
    return employee, movement


async def org_chart(db: AsyncSession, user: User) -> dict[str, Any]:
    departments = list(
        (
            await db.scalars(
                select(Department)
                .where(Department.tenant_id == user.tenant_id)
                .order_by(Department.name)
            )
        ).all()
    )
    positions = list(
        (
            await db.scalars(
                select(Position)
                .where(Position.tenant_id == user.tenant_id)
                .order_by(Position.title)
            )
        ).all()
    )
    employees = list(
        (
            await db.scalars(
                select(Employee)
                .where(Employee.tenant_id == user.tenant_id)
                .order_by(Employee.first_name, Employee.last_name, Employee.employee_code)
            )
        ).all()
    )
    employee_by_id = {employee.id: employee for employee in employees}
    department_by_id = {department.id: department for department in departments}
    position_by_code = {position.code: position for position in positions}
    employee_counts: dict[UUID, int] = {}
    for employee in employees:
        if employee.department_id in department_by_id:
            employee_counts[employee.department_id] = employee_counts.get(employee.department_id, 0) + 1
    assigned_by_code: dict[str, list[str]] = {}
    for employee in employees:
        if employee.position_code:
            assigned_by_code.setdefault(employee.position_code, []).append(str(employee.id))
    position_counts: dict[UUID, int] = {}
    for position in positions:
        if position.department_id in department_by_id:
            position_counts[position.department_id] = position_counts.get(position.department_id, 0) + 1

    department_rows: list[dict[str, Any]] = []
    children_map: dict[UUID | None, list[UUID]] = {}
    for department in departments:
        manager = employee_by_id.get(department.manager_employee_id) if department.manager_employee_id else None
        parent_id = department.parent_department_id if department.parent_department_id in department_by_id else None
        department_rows.append(
            {
                "id": str(department.id),
                "name": department.name,
                "code": department.code,
                "parent_department_id": str(parent_id) if parent_id else None,
                "manager_employee_id": str(department.manager_employee_id) if department.manager_employee_id else None,
                "manager_name": _employee_name(manager),
                "employee_count": employee_counts.get(department.id, 0),
                "position_count": position_counts.get(department.id, 0),
            }
        )
        children_map.setdefault(parent_id, []).append(department.id)

    visited: set[UUID] = set()
    cycles: list[list[str]] = []

    def build_node(department_id: UUID, path: list[UUID]) -> dict[str, Any]:
        if department_id in path:
            cycle_ids = path[path.index(department_id):] + [department_id]
            cycles.append([str(item) for item in cycle_ids])
            return {"id": str(department_id), "name": department_by_id[department_id].name, "children": []}
        visited.add(department_id)
        department = department_by_id[department_id]
        manager = employee_by_id.get(department.manager_employee_id) if department.manager_employee_id else None
        node = {
            "id": str(department.id),
            "name": department.name,
            "code": department.code,
            "parent_department_id": str(department.parent_department_id) if department.parent_department_id in department_by_id else None,
            "manager_employee_id": str(department.manager_employee_id) if department.manager_employee_id else None,
            "manager_name": _employee_name(manager),
            "employee_count": employee_counts.get(department.id, 0),
            "position_count": position_counts.get(department.id, 0),
            "children": [],
        }
        for child_id in children_map.get(department_id, []):
            if child_id in path:
                cycles.append([str(item) for item in path[path.index(child_id):]] + [str(child_id)])
                continue
            node["children"].append(build_node(child_id, path + [department_id]))
        return node

    department_tree = []
    for root_id in children_map.get(None, []):
        if root_id not in visited:
            department_tree.append(build_node(root_id, []))
    for department_id in department_by_id:
        if department_id not in visited:
            department_tree.append(build_node(department_id, []))

    reporting_lines: list[dict[str, Any]] = []
    unassigned_employees: list[dict[str, Any]] = []
    for employee in employees:
        if employee.status == "exited":
            continue
        manager = employee_by_id.get(employee.reporting_manager_id) if employee.reporting_manager_id else None
        line = _employee_summary(employee)
        line.update(
            {
                "reporting_manager_name": _employee_name(manager),
                "department_name": department_by_id[employee.department_id].name
                if employee.department_id in department_by_id
                else None,
            }
        )
        reporting_lines.append(line)
        missing_department = employee.department_id not in department_by_id
        missing_position = bool(employee.position_code) and employee.position_code not in position_by_code
        if missing_department or not employee.department_id or not employee.position_code or missing_position:
            reasons = []
            if not employee.department_id:
                reasons.append("no_department")
            elif missing_department:
                reasons.append("unknown_department")
            if not employee.position_code:
                reasons.append("no_position")
            elif missing_position:
                reasons.append("unknown_position")
            item = _employee_summary(employee)
            item["reasons"] = reasons
            unassigned_employees.append(item)

    position_rows: list[dict[str, Any]] = []
    for position in positions:
        item = _position_payload(position)
        item["assigned_employee_ids"] = assigned_by_code.get(position.code, [])
        position_rows.append(item)

    return {
        "departments": department_rows,
        "department_tree": department_tree,
        "positions": position_rows,
        "reporting_lines": reporting_lines,
        "unassigned_employees": unassigned_employees,
        "cycles": cycles,
    }
