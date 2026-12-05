# Copyright (c) 2026, earthians Health Informatics Pvt. Ltd. and contributors
# For license information, please see license.txt

"""Bed rent now counts the billed qty of each stay. Work it out for every admission from the
bills it already has, so a bill from before the upgrade is not billed twice, and cancelling it
gives back only its own days."""

import frappe

from healthcare.healthcare.doctype.inpatient_occupancy.legacy_rent import (
	OPEN_STATUSES,
	get_billable_stays,
	get_rent_items,
	set_billed_qty,
	where_legacy_rent,
)
from healthcare.healthcare.doctype.inpatient_record.inpatient_record import (
	add_billables_for_inpatient_record,
)


def execute():
	for inpatient_record in frappe.get_all("Inpatient Record", fields=["name", "status"]):
		if inpatient_record.status in OPEN_STATUSES:
			set_billed_qty(inpatient_record.name)
			delete_uninvoiced_legacy_rent_rows(inpatient_record.name)
			# Write the rows for each stay now, so a bill raised before the daily job has them.
			add_billables_for_inpatient_record(inpatient_record.name)
		else:
			set_closed_billed_qty(inpatient_record.name)


def set_closed_billed_qty(inpatient_record):
	"""The old flow closed a stay at discharge also when no bill had all its days, so a stay
	marked invoiced stays invoiced."""
	occupancy = frappe.qb.DocType("Inpatient Occupancy")
	invoiced = (
		frappe.qb.from_(occupancy)
		.select(occupancy.name)
		.where(
			(occupancy.parent == inpatient_record)
			& (occupancy.parenttype == "Inpatient Record")
			& (occupancy.invoiced == 1)
		)
	).run(pluck=True)
	set_billed_qty(inpatient_record)
	if invoiced:
		frappe.qb.update(occupancy).set(occupancy.invoiced, 1).where(occupancy.name.isin(invoiced)).run()


def delete_uninvoiced_legacy_rent_rows(inpatient_record):
	"""The daily billables job writes them again, one row for each stay. A row a draft invoice
	bills stays, so the draft can still be submitted; its submit is checked against the stays."""
	stays = get_billable_stays(inpatient_record)
	if not stays:
		return

	row = frappe.qb.DocType("Inpatient Record Item")
	query = frappe.qb.from_(row).where(
		(row.parent == inpatient_record) & (row.parenttype == "Inpatient Record") & (row.invoiced == 0)
	)
	query = where_legacy_rent(row, query, get_rent_items(stays))
	query.where(row.name.notin(get_draft_invoice_rows())).delete().run()


def get_draft_invoice_rows():
	item = frappe.qb.DocType("Sales Invoice Item")
	return (
		frappe.qb.from_(item)
		.select(item.reference_dn)
		.where(
			(item.reference_dt == "Inpatient Record Item")
			& (item.docstatus == 0)
			& item.reference_dn.isnotnull()
		)
	)
