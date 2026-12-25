# Copyright (c) 2023, healthcare and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import getdate


class ClinicalNote(Document):
	def on_update(self):
		if not (frappe.flags.in_patch or frappe.flags.in_install or frappe.flags.in_setup_wizard):
			self.sync_patient_history()

	def on_trash(self):
		for record in frappe.get_all(
			"Patient Medical Record", filters=self.history_reference(), pluck="name"
		):
			frappe.delete_doc("Patient Medical Record", record, ignore_permissions=True, force=True)

	def history_reference(self):
		return {"reference_doctype": self.doctype, "reference_name": self.name}

	def sync_patient_history(self):
		if not self.patient:
			return

		reference = self.history_reference()
		values = {"patient": self.patient, "communication_date": getdate(self.posting_date or self.creation)}
		record = frappe.db.get_value("Patient Medical Record", reference, ["name", *values], as_dict=True)
		if record:
			if any(record[field] != value for field, value in values.items()):
				frappe.db.set_value("Patient Medical Record", record.name, values)
			return

		# The feed renders note content from the source after applying its read permissions.
		frappe.get_doc(
			{
				"doctype": "Patient Medical Record",
				"status": "Open",
				"reference_owner": self.owner,
				**reference,
				**values,
			}
		).insert(ignore_permissions=True)
