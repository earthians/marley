# Copyright (c) 2026, earthians Health Informatics Pvt. Ltd. and contributors
# For license information, please see license.txt

"""Bed rent now counts the billed qty of each stay. Work it out for open admissions from the
bills they already have, so an admission billed before the upgrade is not billed twice.

Rent rows billed before this patch carry no stay, only the rent item, so their qty is shared
across the stays of that item in check-in order, each up to its own total, the rest to the last."""

import frappe
from frappe.query_builder.functions import IfNull, Sum
from frappe.utils import flt

from healthcare.healthcare.doctype.inpatient_occupancy.inpatient_occupancy import (
	get_billed_until,
	get_qty_precision,
	get_rent_unit_type,
	get_unbilled_qty,
	is_fully_billed,
)


def execute():
	for inpatient_record in frappe.get_all(
		"Inpatient Record", {"status": ("in", ["Admitted", "Discharge Scheduled"])}, pluck="name"
	):
		set_billed_qty(inpatient_record)


def set_billed_qty(inpatient_record):
	stays = get_billable_stays(inpatient_record)
	if not stays:
		return

	billed_qty = get_invoiced_qty([occupancy.name for occupancy, unit_type in stays])
	share_legacy_rent(inpatient_record, stays, billed_qty)
	delete_uninvoiced_legacy_rent_rows(inpatient_record, get_rent_items(stays))
	for occupancy, unit_type in stays:
		save_billed_qty(occupancy, unit_type, flt(billed_qty[occupancy.name], get_qty_precision()))


def get_billable_stays(inpatient_record):
	occupancies = frappe.get_all(
		"Inpatient Occupancy",
		filters={"parent": inpatient_record, "parenttype": "Inpatient Record"},
		fields=["name", "service_unit", "check_in", "check_out"],
		order_by="check_in asc",
	)
	stays = [(occupancy, get_rent_unit_type(occupancy)) for occupancy in occupancies]
	return [(occupancy, unit_type) for occupancy, unit_type in stays if unit_type]


def get_invoiced_qty(occupancy_names):
	billed_qty = dict.fromkeys(occupancy_names, 0)
	for occupancy, qty in invoice_lines(occupancy_names) + linked_rent_rows(occupancy_names):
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


def linked_rent_rows(occupancy_names):
	row = frappe.qb.DocType("Inpatient Record Item")
	return (
		frappe.qb.from_(row)
		.select(row.inpatient_occupancy, Sum(row.quantity))
		.where(row.inpatient_occupancy.isin(occupancy_names) & (row.invoiced == 1))
		.groupby(row.inpatient_occupancy)
	).run()


def share_legacy_rent(inpatient_record, stays, billed_qty):
	for item_code, qty in legacy_rent_rows(inpatient_record, get_rent_items(stays)):
		item_stays = [(occupancy, unit_type) for occupancy, unit_type in stays if unit_type.item == item_code]
		for occupancy, unit_type in item_stays[:-1]:
			share = min(flt(qty), get_unbilled_qty(occupancy, unit_type, billed_qty[occupancy.name]))
			billed_qty[occupancy.name] += share
			qty = flt(qty) - share
		billed_qty[item_stays[-1][0].name] += flt(qty)


def get_rent_items(stays):
	return list({unit_type.item for occupancy, unit_type in stays})


def legacy_rent_query(inpatient_record, item_codes, invoiced):
	row = frappe.qb.DocType("Inpatient Record Item")
	return row, (
		frappe.qb.from_(row).where(
			(row.parent == inpatient_record)
			& (row.parenttype == "Inpatient Record")
			& row.item_code.isin(item_codes)
			& (row.invoiced == invoiced)
			& (IfNull(row.stock_entry, "") == "")
			& (IfNull(row.inpatient_occupancy, "") == "")
		)
	)


def legacy_rent_rows(inpatient_record, item_codes):
	row, query = legacy_rent_query(inpatient_record, item_codes, invoiced=1)
	return query.select(row.item_code, Sum(row.quantity)).groupby(row.item_code).run()


def delete_uninvoiced_legacy_rent_rows(inpatient_record, item_codes):
	"""The daily billables job writes them again, one row for each stay."""
	_row, query = legacy_rent_query(inpatient_record, item_codes, invoiced=0)
	query.delete().run()


def save_billed_qty(occupancy, unit_type, billed_qty):
	frappe.db.set_value(
		"Inpatient Occupancy",
		occupancy.name,
		{
			"billed_qty": billed_qty,
			"billed_until": get_billed_until(occupancy, unit_type, billed_qty),
			"invoiced": is_fully_billed(occupancy, unit_type, billed_qty),
		},
		update_modified=False,
	)
