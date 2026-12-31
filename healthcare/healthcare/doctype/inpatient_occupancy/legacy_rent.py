# Copyright (c) 2026, earthians Health Informatics Pvt. Ltd. and contributors
# For license information, please see license.txt

"""Rent rows written before billed_qty carry no stay, only the rent item. Their qty is shared
across the stays of that item in check-in order, each up to its own total, the rest to the last.
billed_qty is worked out again from all bills, so cancelling such a row gives its days back to
the stays it was shared across."""

import frappe
from frappe import _
from frappe.query_builder.functions import IfNull, Sum
from frappe.utils import flt

from healthcare.healthcare.doctype.inpatient_occupancy.inpatient_occupancy import (
	get_billed_until,
	get_patient_qty,
	get_qty_precision,
	get_rent_unit_type,
	get_unbilled_qty,
	get_valid_coverage,
	get_waived_qty,
	is_fully_billed,
	touch_inpatient_record,
)

# Admissions whose stays still get rent rows written, so an old rent row's days are carried by them.
OPEN_STATUSES = ("Admitted", "Discharge Scheduled")


def set_billed_qty(inpatient_record):
	stays = get_billable_stays(inpatient_record)
	if not stays:
		return

	billed_qty = get_invoiced_qty(inpatient_record, [occupancy.name for occupancy, unit_type in stays])
	share_legacy_rent(inpatient_record, stays, billed_qty)
	discharged = frappe.db.get_value("Inpatient Record", inpatient_record, "status") not in OPEN_STATUSES
	for occupancy, unit_type in stays:
		qty = flt(billed_qty[occupancy.name], get_qty_precision())
		save_billed_qty(occupancy, unit_type, qty, discharged)


def update_legacy_rent(legacy_rows):
	"""After an invoice with legacy rent rows is submitted or cancelled."""
	for inpatient_record in {row.parent for row in legacy_rows}:
		set_billed_qty(inpatient_record)
		touch_inpatient_record(inpatient_record)


def validate_legacy_rent(legacy_rows, invoice_items, stay_qty):
	"""A legacy row may bill only the days its stays still have unbilled, less what the same
	invoice bills on those stays directly. It is the patient's, so it may not bill the days
	insurance approved either. stay_qty maps a stay to its (qty, patient qty)."""
	for (inpatient_record, item_code), legacy_qty in get_legacy_qty(legacy_rows, invoice_items).items():
		stays = get_item_stays(inpatient_record, item_code)
		lines = [stay_qty.get(occupancy.name, (0, 0)) for occupancy, unit_type in stays]
		unbilled_qty = sum(get_unbilled_qty(occupancy, unit_type) for occupancy, unit_type in stays)
		lines_qty = sum(qty for qty, patient_qty in lines)
		throw_if_legacy_over(inpatient_record, item_code, legacy_qty + lines_qty, unbilled_qty)
		lines_patient_qty = sum(patient_qty for qty, patient_qty in lines)
		patient_qty = get_stays_patient_qty(inpatient_record, stays)
		throw_if_legacy_over(inpatient_record, item_code, legacy_qty + lines_patient_qty, patient_qty)


def get_legacy_qty(legacy_rows, invoice_items):
	"""The qty the invoice bills on legacy rows, by record and rent item."""
	qty_by_row = {item.reference_dn: flt(item.qty) for item in invoice_items}
	billed = {}
	for row in legacy_rows:
		key = (row.parent, row.item_code)
		billed[key] = billed.get(key, 0) + qty_by_row.get(row.name, 0)
	return billed


def get_stays_patient_qty(inpatient_record, stays):
	company = frappe.db.get_value("Inpatient Record", inpatient_record, "company")
	return sum(
		get_patient_qty(occupancy, unit_type, get_valid_coverage(occupancy, company, for_update=True))
		for occupancy, unit_type in stays
	)


def throw_if_legacy_over(inpatient_record, item_code, qty, allowed_qty):
	qty = flt(qty, get_qty_precision())
	allowed_qty = flt(allowed_qty, get_qty_precision())
	if qty > allowed_qty:
		frappe.throw(
			_("Inpatient Record {0} has {1} of {2} left to bill, but the invoice bills {3}").format(
				inpatient_record, allowed_qty, item_code, qty
			),
			title=_("Bed Rent Already Billed"),
		)


def get_item_stays(inpatient_record, item_code):
	"""The row lock holds a second submit until the first has added its qty."""
	lock_stays(inpatient_record)
	return [
		(occupancy, unit_type)
		for occupancy, unit_type in get_billable_stays(inpatient_record)
		if unit_type.item == item_code
	]


def lock_stays(inpatient_record):
	occupancy = frappe.qb.DocType("Inpatient Occupancy")
	(
		frappe.qb.from_(occupancy)
		.select(occupancy.name)
		.where((occupancy.parent == inpatient_record) & (occupancy.parenttype == "Inpatient Record"))
		.for_update()
	).run()


def get_legacy_rows(row_names):
	"""The rows among these that are legacy rent: no stay, no stock entry, a rent item."""
	if not row_names:
		return []
	rows = frappe.get_all(
		"Inpatient Record Item",
		filters={
			"name": ("in", row_names),
			"parenttype": "Inpatient Record",
			"inpatient_occupancy": ("is", "not set"),
			"stock_entry": ("is", "not set"),
		},
		fields=["name", "parent", "item_code"],
	)
	rent_items = {
		parent: get_rent_items(get_billable_stays(parent)) for parent in {row.parent for row in rows}
	}
	return [row for row in rows if row.item_code in rent_items[row.parent]]


def get_billable_stays(inpatient_record):
	occupancies = frappe.get_all(
		"Inpatient Occupancy",
		filters={"parent": inpatient_record, "parenttype": "Inpatient Record"},
		fields=[
			"name",
			"service_unit",
			"check_in",
			"check_out",
			"billed_qty",
			"invoiced",
			"coverage_eligibility",
		],
		order_by="check_in asc",
	)
	stays = [(occupancy, get_rent_unit_type(occupancy)) for occupancy in occupancies]
	return [(occupancy, unit_type) for occupancy, unit_type in stays if unit_type]


def get_invoiced_qty(inpatient_record, occupancy_names):
	billed_qty = dict.fromkeys(occupancy_names, 0)
	for occupancy, qty in invoice_lines(occupancy_names) + linked_rent_rows(
		inpatient_record, occupancy_names
	):
		billed_qty[occupancy] += flt(qty)
	return billed_qty


def invoice_lines(occupancy_names):
	item = frappe.qb.DocType("Sales Invoice Item")
	return (
		frappe.qb.from_(item)
		.select(item.reference_dn, Sum(item.qty))
		.where(
			(item.reference_dt == "Inpatient Occupancy")
			& item.reference_dn.isin(occupancy_names)
			& (item.docstatus == 1)
		)
		.groupby(item.reference_dn)
	).run()


def linked_rent_rows(inpatient_record, occupancy_names):
	row, query = rent_row_invoice_query(inpatient_record)
	item = frappe.qb.DocType("Sales Invoice Item")
	return (
		query.select(row.inpatient_occupancy, Sum(item.qty))
		.where(row.inpatient_occupancy.isin(occupancy_names))
		.groupby(row.inpatient_occupancy)
	).run()


def rent_row_invoice_query(inpatient_record):
	"""The record's rows joined to their submitted invoice lines: the qty billed is the
	invoice's, which a draft may have changed from the row's."""
	row = frappe.qb.DocType("Inpatient Record Item")
	item = frappe.qb.DocType("Sales Invoice Item")
	return row, (
		frappe.qb.from_(row)
		.join(item)
		.on((item.reference_dt == "Inpatient Record Item") & (item.reference_dn == row.name))
		.where(
			(row.parent == inpatient_record) & (row.parenttype == "Inpatient Record") & (item.docstatus == 1)
		)
	)


def share_legacy_rent(inpatient_record, stays, billed_qty):
	"""A legacy row is the patient's, so it goes to the patient's days first, as
	validate_legacy_rent allows. What is left was billed before the upgrade and goes to any
	unbilled day, the rest to the last stay."""
	company = frappe.db.get_value("Inpatient Record", inpatient_record, "company")
	coverages = {occupancy.name: get_valid_coverage(occupancy, company) for occupancy, unit_type in stays}
	for item_code, qty in legacy_rent_rows(inpatient_record, get_rent_items(stays)):
		item_stays = [(occupancy, unit_type) for occupancy, unit_type in stays if unit_type.item == item_code]
		qty = share_rent(item_stays, billed_qty, flt(qty), coverages)
		qty = share_rent(item_stays, billed_qty, qty, {})
		billed_qty[item_stays[-1][0].name] += qty


def share_rent(item_stays, billed_qty, qty, coverages):
	"""Adds qty to the stays' billed qty, each up to its days not left to its coverage, and
	returns what is left."""
	for occupancy, unit_type in item_stays:
		coverage = coverages.get(occupancy.name)
		share = min(qty, get_patient_qty(occupancy, unit_type, coverage, billed_qty[occupancy.name]))
		billed_qty[occupancy.name] += share
		qty -= share
	return qty


def get_rent_items(stays):
	return list({unit_type.item for occupancy, unit_type in stays})


def where_legacy_rent(row, query, item_codes):
	return query.where(
		row.item_code.isin(item_codes)
		& (IfNull(row.stock_entry, "") == "")
		& (IfNull(row.inpatient_occupancy, "") == "")
	)


def legacy_rent_rows(inpatient_record, item_codes):
	row, query = rent_row_invoice_query(inpatient_record)
	item = frappe.qb.DocType("Sales Invoice Item")
	query = where_legacy_rent(row, query, item_codes)
	return query.select(row.item_code, Sum(item.qty)).groupby(row.item_code).run()


def save_billed_qty(occupancy, unit_type, billed_qty, discharged):
	invoiced = is_fully_billed(occupancy, unit_type, billed_qty) or (
		discharged and keeps_waiver(occupancy, billed_qty)
	)
	frappe.db.set_value(
		"Inpatient Occupancy",
		occupancy.name,
		{
			"billed_qty": billed_qty,
			"billed_until": get_billed_until(occupancy, unit_type, billed_qty),
			"invoiced": invoiced,
			"waived_qty": get_waived_qty(occupancy, unit_type, billed_qty, invoiced),
		},
		update_modified=False,
	)


def keeps_waiver(occupancy, billed_qty):
	"""A stay closed at discharge, also before waived_qty existed, stays closed when a bill is
	submitted; a cancelled one reopens it."""
	return bool(occupancy.invoiced) and billed_qty >= flt(occupancy.billed_qty)
