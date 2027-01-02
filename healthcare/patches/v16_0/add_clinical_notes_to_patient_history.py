import json

import frappe

from healthcare.healthcare.page.patient_history.patient_history import DEFAULT_DOCUMENT_TYPE_COLORS
from healthcare.setup import get_patient_history_config


def execute():
	settings = frappe.get_single("Patient History Settings")
	clinical_note = next(
		(row for row in settings.standard_doctypes if row.document_type == "Clinical Note"), None
	)
	if clinical_note is None:
		date_field, fields = get_patient_history_config()["Clinical Note"]
		clinical_note = settings.append(
			"standard_doctypes",
			{
				"document_type": "Clinical Note",
				"date_fieldname": date_field,
				"selected_fields": json.dumps(fields),
			},
		)
	if not clinical_note.color:
		clinical_note.color = DEFAULT_DOCUMENT_TYPE_COLORS["Clinical Note"]
		settings.save()

	for note in frappe.get_docs("Clinical Note", as_iterator=True, for_update=True):
		note.sync_patient_history()
