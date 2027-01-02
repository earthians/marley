# Copyright (c) 2021, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class TreatmentPlanTemplate(Document):
	def before_validate(self):
		self.set_default_drug_details()

	def validate(self):
		self.validate_age()

	def set_default_drug_details(self):
		drugs = self.get("drugs") or []
		if not drugs:
			return

		meds_to_resolve = [row.medication for row in drugs if row.medication and not row.drug_code]
		if meds_to_resolve:
			linked_map = get_linked_items_for_medications(meds_to_resolve)
			for row in drugs:
				if row.medication and not row.drug_code:
					items = linked_map.get(row.medication, [])
					if len(items) == 1:
						row.drug_code = items[0]["item"]
						row.drug_name = items[0]["item_name"]

		codes_needing_name = list(
			dict.fromkeys(row.drug_code for row in drugs if row.drug_code and not row.drug_name)
		)
		if codes_needing_name:
			item_rows = frappe.get_all(
				"Item",
				filters={"name": ["in", codes_needing_name]},
				fields=["name", "item_name"],
			)
			item_name_map = {item.name: item.item_name for item in item_rows}
			for row in drugs:
				if row.drug_code and not row.drug_name and row.drug_code in item_name_map:
					row.drug_name = item_name_map[row.drug_code]

	def validate_age(self):
		if self.patient_age_from and self.patient_age_from < 0:
			frappe.throw(_("Patient Age From cannot be less than 0"))
		if self.patient_age_to and self.patient_age_to < 0:
			frappe.throw(_("Patient Age To cannot be less than 0"))
		if self.patient_age_to and self.patient_age_from and self.patient_age_to < self.patient_age_from:
			frappe.throw(_("Patient Age To cannot be less than Patient Age From"))


def get_linked_items_for_medications(medications: list[str]) -> dict[str, list[dict]]:
	unique_meds = list(dict.fromkeys(m for m in medications if m))
	if not unique_meds:
		return {}

	linked_rows = frappe.get_all(
		"Medication Linked Item",
		filters={
			"parent": ["in", unique_meds],
			"parenttype": "Medication",
		},
		fields=["parent", "item", "item_code"],
		order_by="parent asc, idx asc",
	)
	if not linked_rows:
		return {}

	candidate_codes = list(
		dict.fromkeys(row.item or row.item_code for row in linked_rows if (row.item or row.item_code))
	)
	if not candidate_codes:
		return {}

	active_stock_items = frappe.get_all(
		"Item",
		filters={
			"name": ["in", candidate_codes],
			"disabled": 0,
			"is_stock_item": 1,
		},
		fields=["name", "item_name"],
	)
	item_name_map = {item.name: item.item_name for item in active_stock_items}

	result: dict[str, list[dict]] = {}
	seen_per_med: dict[str, set[str]] = {}
	for row in linked_rows:
		code = row.item or row.item_code
		if not code or code not in item_name_map:
			continue
		seen = seen_per_med.setdefault(row.parent, set())
		if code in seen:
			continue
		seen.add(code)
		result.setdefault(row.parent, []).append(
			{
				"item": code,
				"item_name": item_name_map[code],
			}
		)

	return result


@frappe.whitelist()
def get_medication_linked_items(medication: str) -> list[dict]:
	if not (
		frappe.has_permission("Treatment Plan Template", "read")
		or frappe.has_permission("Medication", "read")
	):
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	if not medication:
		return []

	return get_linked_items_for_medications([medication]).get(medication, [])
