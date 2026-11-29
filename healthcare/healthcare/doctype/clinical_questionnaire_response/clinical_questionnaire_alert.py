import frappe
from frappe import _
from frappe.desk.form import assign_to
from frappe.utils.user import get_users_with_role


def assign_alert_reviewers(response):
	reviewers = get_alert_reviewers(response)
	if not reviewers:
		frappe.msgprint(
			_(
				"Nobody else was assigned to review this response: link a user to its practitioner, or set a Clinical Questionnaire Alert Role with users in Healthcare Settings."
			),
			indicator="orange",
			alert=True,
		)
		return
	assign_to.add(
		{
			"assign_to": reviewers,
			"doctype": response.doctype,
			"name": response.name,
			"description": _("{0}: answers need clinical review").format(response.clinical_questionnaire),
			"priority": "High",
		}
	)


def get_alert_reviewers(response) -> list[str]:
	role = get_alert_role()
	reviewers = set(get_users_with_role(role)) if role else set()
	if response.practitioner:
		user = frappe.db.get_value("Healthcare Practitioner", response.practitioner, "user_id")
		if user:
			reviewers.add(user)
	reviewers.discard(frappe.session.user)
	return sorted(reviewers)


def get_alert_role() -> str | None:
	return frappe.db.get_single_value("Healthcare Settings", "clinical_questionnaire_alert_role")


def close_alert_assignments(response):
	assign_to.close_all_assignments(response.doctype, response.name, ignore_permissions=True)
