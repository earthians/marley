# Copyright (c) 2026, earthians Health Informatics Pvt. Ltd. and contributors
# For license information, please see license.txt

"""The bed rent lines of a Sales Invoice are checked together before any of them is recorded,
so a stay's insurance line does not use up the days its patient line bills on the same invoice."""

import frappe
from frappe.utils import flt

from healthcare.healthcare.doctype.inpatient_occupancy.inpatient_occupancy import (
	validate_occupancy_invoice,
)
from healthcare.healthcare.doctype.inpatient_occupancy.legacy_rent import (
	get_legacy_rows,
	update_legacy_rent,
	validate_legacy_rent,
)


def validate_rent_invoice(invoice):
	stay_qty = get_stay_qty(invoice)
	for occupancy_name, (qty, patient_qty) in sorted(stay_qty.items()):
		validate_occupancy_invoice(occupancy_name, qty, patient_qty)
	validate_legacy_rent(get_legacy_rows(get_rent_row_names(invoice)), get_lines(invoice), stay_qty)


def update_rent_invoice(invoice):
	"""Run after every line is recorded, on submit and on cancel."""
	update_legacy_rent(get_legacy_rows(get_rent_row_names(invoice)))


def get_stay_qty(invoice):
	"""The qty each stay is billed on the invoice, and the part of it the patient pays."""
	row_occupancies = get_row_occupancies(invoice)
	stay_qty = {}
	for item in get_lines(invoice):
		occupancy_name = get_line_occupancy(item, row_occupancies)
		if not occupancy_name:
			continue
		qty, patient_qty = stay_qty.get(occupancy_name, (0, 0))
		patient_line_qty = 0 if item.get("coverage_eligibility") else flt(item.qty)
		stay_qty[occupancy_name] = (qty + flt(item.qty), patient_qty + patient_line_qty)
	return stay_qty


def get_line_occupancy(item, row_occupancies):
	if item.reference_dt == "Inpatient Occupancy":
		return item.reference_dn
	if item.reference_dt == "Inpatient Record Item":
		return row_occupancies.get(item.reference_dn)
	return None


def get_row_occupancies(invoice):
	row_names = get_rent_row_names(invoice)
	if not row_names:
		return {}
	rows = frappe.get_all(
		"Inpatient Record Item",
		filters={"name": ("in", row_names), "inpatient_occupancy": ("is", "set")},
		fields=["name", "inpatient_occupancy"],
	)
	return {row.name: row.inpatient_occupancy for row in rows}


def get_rent_row_names(invoice):
	return [
		item.reference_dn
		for item in get_lines(invoice)
		if item.reference_dt == "Inpatient Record Item" and item.reference_dn
	]


def get_lines(invoice):
	return invoice.get("items") or []
