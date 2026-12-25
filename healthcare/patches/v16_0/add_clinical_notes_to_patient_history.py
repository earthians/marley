import json

import frappe

from healthcare.setup import get_patient_history_config


def execute():
	settings = frappe.get_single("Patient History Settings")
	if not any(row.document_type == "Clinical Note" for row in settings.standard_doctypes):
		date_field, fields = get_patient_history_config()["Clinical Note"]
		settings.append(
			"standard_doctypes",
			{
				"document_type": "Clinical Note",
				"date_fieldname": date_field,
				"selected_fields": json.dumps(fields),
			},
		)
		settings.save()

	for note in frappe.get_docs("Clinical Note", as_iterator=True, for_update=True):
		note.sync_patient_history()
