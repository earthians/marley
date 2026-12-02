# Copyright (c) 2026, earthians Health Informatics Pvt. Ltd. and contributors
# For license information, please see license.txt

import calendar

import frappe
from frappe.utils import getdate

from erpnext.setup.doctype.employee.employee import get_holiday_list_for_employee

PRACTITIONER = "Healthcare Practitioner"
DEPARTMENT = "Medical Department"
SHORT_ABSENCES = ("Break",)


@frappe.whitelist(methods=["GET", "POST"])
def get_available_today(filters: str | list | dict | None = None) -> dict:
	frappe.has_permission(PRACTITIONER, "read", throw=True)
	practitioners = active_practitioners()
	day = getdate()
	working = list(scheduled(practitioners, day) - away(practitioners, day))
	return card(set(working) - on_holiday(working, day) - in_closed_department(working, day))


@frappe.whitelist(methods=["GET", "POST"])
def get_on_leave_today(filters: str | list | dict | None = None) -> dict:
	frappe.has_permission(PRACTITIONER, "read", throw=True)
	return card(away(active_practitioners(), getdate()))


def card(practitioners: set) -> dict:
	result = {"value": len(practitioners), "fieldtype": "Int"}
	if practitioners:
		result["route"] = ["List", PRACTITIONER]
		result["route_options"] = {"name": ["in", sorted(practitioners)]}
	return result


def active_practitioners() -> list[str]:
	return frappe.get_list(PRACTITIONER, filters={"status": "Active"}, pluck="name", limit_page_length=0)


def scheduled(practitioners: list[str], day) -> set:
	return weekly_schedule(practitioners, day) | available_windows(practitioners, day)


def away(practitioners: list[str], day) -> set:
	return unavailable_windows(practitioners, day) | on_hr_leave(practitioners, day)


def weekly_schedule(practitioners: list[str], day) -> set:
	if not practitioners:
		return set()
	link = frappe.qb.DocType("Practitioner Service Unit Schedule")
	schedule = frappe.qb.DocType("Practitioner Schedule")
	slot = frappe.qb.DocType("Healthcare Schedule Time Slot")
	rows = (
		frappe.qb.from_(link)
		.join(schedule)
		.on(schedule.name == link.schedule)
		.join(slot)
		.on((slot.parent == schedule.name) & (slot.parenttype == "Practitioner Schedule"))
		.select(link.parent)
		.distinct()
		.where(link.parenttype == PRACTITIONER)
		.where(link.parent.isin(practitioners))
		.where(schedule.disabled == 0)
		.where(slot.day == calendar.day_name[day.weekday()])
	).run(pluck=True)
	return set(rows)


def available_windows(practitioners: list[str], day) -> set:
	if not practitioners:
		return set()
	window = frappe.qb.DocType("Practitioner Availability")
	query = windows_covering(window, PRACTITIONER, practitioners, day, "Available")
	return scopes_repeating_on(query.where(window.status == "Active"), window, day)


def unavailable_windows(practitioners: list[str], day) -> set:
	return blocked_scopes(PRACTITIONER, practitioners, day)


def in_closed_department(practitioners: list[str], day) -> set:
	if not practitioners:
		return set()
	departments = dict(
		frappe.get_all(
			PRACTITIONER, filters={"name": ["in", practitioners]}, fields=["name", "department"], as_list=True
		)
	)
	closed = blocked_scopes(DEPARTMENT, [name for name in set(departments.values()) if name], day)
	return {practitioner for practitioner, department in departments.items() if department in closed}


def blocked_scopes(scope_type: str, scopes: list[str], day) -> set:
	if not scopes:
		return set()
	window = frappe.qb.DocType("Practitioner Availability")
	# No status filter: booking still blocks slots for Expired absences, so the cards must too.
	query = windows_covering(window, scope_type, scopes, day, "Unavailable")
	return scopes_repeating_on(
		query.where(window.reason.isnull() | window.reason.notin(SHORT_ABSENCES)), window, day
	)


def scopes_repeating_on(query, window, day) -> set:
	weekday = calendar.day_name[day.weekday()].lower()
	rows = query.select(
		window.scope, window.repeat, window.start_date, window[weekday].as_("on_weekday")
	).run(as_dict=True)
	return {row.scope for row in rows if repeats_on(row, day)}


def windows_covering(window, scope_type: str, scopes: list[str], day, availability_type: str):
	return (
		frappe.qb.from_(window)
		.where(window.docstatus == 1)
		.where(window.type == availability_type)
		.where(window.scope_type == scope_type)
		.where(window.scope.isin(scopes))
		.where((window.start_date <= day) & (window.end_date >= day))
	)


def repeats_on(row, day) -> bool:
	if row.repeat == "Weekly":
		return bool(row.on_weekday)
	if row.repeat == "Monthly":
		return getdate(row.start_date).day == day.day
	return True


def on_hr_leave(practitioners: list[str], day) -> set:
	if not practitioners or "hrms" not in frappe.get_installed_apps():
		return set()
	employees = practitioner_employees(practitioners)
	if not employees:
		return set()
	leave = frappe.qb.DocType("Leave Application")
	rows = (
		frappe.qb.from_(leave)
		.select(leave.employee)
		.distinct()
		.where(leave.employee.isin(list(employees)))
		.where((leave.docstatus == 1) & (leave.status == "Approved"))
		.where((leave.from_date <= day) & (leave.to_date >= day))
		.where((leave.half_day == 0) | leave.half_day_date.isnull() | (leave.half_day_date != day))
	).run(pluck=True)
	return {employees[employee] for employee in rows}


def on_holiday(practitioners: list[str], day) -> set:
	if not practitioners:
		return set()
	employees = practitioner_employees(practitioners)
	holiday_lists = {
		employee: get_holiday_list_for_employee(employee, raise_exception=False, as_on=day)
		for employee in employees
	}
	lists = {name for name in holiday_lists.values() if name}
	if not lists:
		return set()
	off_today = set(
		frappe.get_all("Holiday", filters={"parent": ["in", lists], "holiday_date": day}, pluck="parent")
	)
	return {employees[employee] for employee, name in holiday_lists.items() if name in off_today}


def practitioner_employees(practitioners: list[str]) -> dict[str, str]:
	rows = frappe.get_all(
		PRACTITIONER, filters={"name": ["in", practitioners]}, fields=["name", "employee", "user_id"]
	)
	employees = {row.employee: row.name for row in rows if row.employee}
	by_user = {row.user_id: row.name for row in rows if not row.employee and row.user_id}
	if by_user:
		linked = frappe.get_all(
			"Employee", filters={"user_id": ["in", list(by_user)]}, fields=["name", "user_id"]
		)
		employees.update({row.name: by_user[row.user_id] for row in linked})
	return employees
