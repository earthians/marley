import frappe

from healthcare.healthcare.page.patient_history.patient_history import DEFAULT_DOCUMENT_TYPE_COLORS


def execute():
	for doctype in ("Patient History Standard Document Type", "Patient History Custom Document Type"):
		for document_type, color in DEFAULT_DOCUMENT_TYPE_COLORS.items():
			frappe.db.set_value(
				doctype,
				{
					"parent": "Patient History Settings",
					"document_type": document_type,
					"color": ["is", "not set"],
				},
				"color",
				color,
				update_modified=False,
			)
