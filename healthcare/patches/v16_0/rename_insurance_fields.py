# Copyright (c) 2026, earthians Health Informatics Pvt. Ltd. and contributors
# For license information, please see license.txt

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.model.utils.rename_field import rename_field

from healthcare.setup import data

RENAMED_FIELDS = {
	"Patient Appointment": {"insurance_coverage": "coverage_eligibility"},
	"Patient Encounter": {"insurance_coverage": "coverage_eligibility"},
	"Service Request": {"insurance_coverage": "coverage_eligibility"},
	"Inpatient Record": {"insurance_coverage": "coverage_eligibility"},
	"Inpatient Occupancy": {"insurance_coverage": "coverage_eligibility"},
	"Emergency Occupancy": {"insurance_coverage": "coverage_eligibility"},
	"Insurance Coverage Eligibility": {"item_eligibility": "plan_benefit"},
	"Insurance Claim Item": {
		"insurance_coverage": "coverage_eligibility",
		"insurance_coverage_posting_date": "coverage_eligibility_posting_date",
	},
}

RENAMED_CUSTOM_FIELDS = {
	"Sales Invoice Item": {
		"insurance_coverage": "coverage_eligibility",
		"patient_insurance_policy": "policy_number",
	},
	"Journal Entry": {"insurance_coverage": "coverage_eligibility"},
	"Payment Entry Reference": {"insurance_claim_coverage": "insurance_claim_item"},
}

RENAMED_ONBOARDING_STEPS = (
	"Create Insurance Payor Eligibility Plan",
	"Create Patient Insurance Coverage",
)


def execute():
	create_renamed_custom_fields()
	for doctype, fields in (RENAMED_FIELDS | RENAMED_CUSTOM_FIELDS).items():
		for old, new in fields.items():
			copy_field(doctype, old, new)

	# a table field has no column, which the validation looks for
	rename_field("Insurance Claim", "coverages", "items", validate=False)
	rename_claim_date_option()
	delete_old_records()


def create_renamed_custom_fields():
	custom_fields = {
		doctype: [field for field in data["custom_fields"][doctype] if field["fieldname"] in fields.values()]
		for doctype, fields in RENAMED_CUSTOM_FIELDS.items()
	}
	create_custom_fields(custom_fields)


def copy_field(doctype, old, new):
	# a second run must not overwrite newer values with the ones in the old column
	if frappe.db.has_column(doctype, old) and not frappe.db.exists(doctype, {new: ["is", "set"]}):
		rename_field(doctype, old, new)


def rename_claim_date_option():
	claim = frappe.qb.DocType("Insurance Claim")
	(
		frappe.qb.update(claim)
		.set(claim.posting_date_based_on, "Coverage Eligibility")
		.where(claim.posting_date_based_on == "Insurance Coverage")
	).run()


def delete_old_records():
	for doctype, fields in RENAMED_CUSTOM_FIELDS.items():
		for old in fields:
			frappe.delete_doc("Custom Field", f"{doctype}-{old}", ignore_missing=True, force=True)

	for step in RENAMED_ONBOARDING_STEPS:
		frappe.delete_doc("Onboarding Step", step, ignore_missing=True, force=True)
