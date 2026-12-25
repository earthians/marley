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
		self.delete_history_records(self.get_history_record_names())

	def before_rename(self, old, new, merge=False):
		if merge:
			# Frappe passes _local to the surviving document after relinking the history rows.
			self._local = getattr(self, "_local", None) or frappe._dict()
			self._local.merged_history_records = self.get_history_record_names()

	def after_rename(self, old, new, merge=False):
		if merge:
			merge_context = getattr(self, "_local", None) or {}
			merged_records = merge_context.get("merged_history_records", ())
			self.sync_patient_history(exclude=merged_records)
			self.delete_history_records(merged_records)

	def get_history_record_names(self):
		return frappe.get_all("Patient Medical Record", filters=self.history_reference(), pluck="name")

	@staticmethod
	def delete_history_records(records):
		for record in records:
			frappe.delete_doc("Patient Medical Record", record, ignore_permissions=True, force=True)

	def history_reference(self):
		return {"reference_doctype": self.doctype, "reference_name": self.name}

	def sync_patient_history(self, *, exclude=()):
		if not self.patient:
			return

		reference = self.history_reference()
		values = {
			"patient": self.patient,
			"communication_date": getdate(self.posting_date or self.creation),
			"reference_owner": self.owner,
		}
		records = [
			row
			for row in frappe.get_all(
				"Patient Medical Record", filters=reference, fields=["name", *values], order_by="creation asc"
			)
			if row.name not in exclude
		]
		if records:
			# Prefer the surviving note's matching entry when repairing an earlier merge.
			record = next(
				(row for row in records if all(row[field] == value for field, value in values.items())),
				records[0],
			)
			if any(record[field] != value for field, value in values.items()):
				frappe.db.set_value("Patient Medical Record", record.name, values)
			self.delete_history_records(row.name for row in records if row.name != record.name)
			return

		# The feed renders note content from the source after applying its read permissions.
		frappe.get_doc(
			{
				"doctype": "Patient Medical Record",
				"status": "Open",
				**reference,
				**values,
			}
		).insert(ignore_permissions=True)
