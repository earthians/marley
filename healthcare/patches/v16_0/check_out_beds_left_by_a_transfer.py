# Copyright (c) 2026, earthians Health Informatics Pvt. Ltd. and contributors
# For license information, please see license.txt

# Old transfers marked the bed left behind as left without a check out, so it billed rent until
# now and stayed occupied. Check it out when the next bed checked in.

import frappe
from frappe.query_builder.functions import IfNull

from healthcare.healthcare.doctype.inpatient_occupancy.legacy_rent import OPEN_STATUSES, set_billed_qty
from healthcare.healthcare.doctype.inpatient_record.inpatient_record import (
	add_billables_for_inpatient_record,
)


def execute():
	beds, inpatient_records = set(), set()
	for stay, next_stay in get_stays_with_next(get_records_left_open()):
		if stay.left and not stay.check_out:
			frappe.db.set_value("Inpatient Occupancy", stay.name, "check_out", next_stay.check_in)
			beds.add(stay.service_unit)
			inpatient_records.add(stay.parent)

	for inpatient_record in inpatient_records:
		# An old bill was shared while the stay looked open; share it again.
		set_billed_qty(inpatient_record)
	for bed in beds:
		free_unused_bed(bed)
	for inpatient_record in get_open_records(inpatient_records):
		add_billables_for_inpatient_record(inpatient_record)


def get_records_left_open():
	stay = frappe.qb.DocType("Inpatient Occupancy")
	return (
		frappe.qb.from_(stay)
		.select(stay.parent)
		.distinct()
		.where(bed_stays(stay) & (stay.left == 1) & stay.check_out.isnull())
	).run(pluck=True)


def get_stays_with_next(inpatient_records):
	if not inpatient_records:
		return []
	occupancy = frappe.qb.DocType("Inpatient Occupancy")
	stays = (
		frappe.qb.from_(occupancy)
		.select(
			occupancy.name,
			occupancy.parent,
			occupancy.service_unit,
			occupancy.left,
			occupancy.check_in,
			occupancy.check_out,
		)
		.where(bed_stays(occupancy) & occupancy.parent.isin(inpatient_records))
		.orderby(occupancy.parent)
		.orderby(occupancy.idx)
	).run(as_dict=True)
	return [
		(stays[index], stays[index + 1])
		for index in range(len(stays) - 1)
		if stays[index].parent == stays[index + 1].parent
	]


def bed_stays(stay):
	return (stay.parenttype == "Inpatient Record") & (IfNull(stay.transferred_for_procedure, 0) == 0)


def free_unused_bed(bed):
	if has_open_stay("Inpatient Occupancy", bed) or has_open_stay("Emergency Occupancy", bed):
		return
	unit = frappe.qb.DocType("Healthcare Service Unit")
	(
		frappe.qb.update(unit)
		.set(unit.occupancy_status, "Vacant")
		.where((unit.name == bed) & (unit.occupancy_status == "Occupied"))
	).run()


def has_open_stay(doctype, bed):
	stay = frappe.qb.DocType(doctype)
	return bool(
		(
			frappe.qb.from_(stay)
			.select(stay.name)
			.where((stay.service_unit == bed) & (IfNull(stay.left, 0) == 0))
			.limit(1)
		).run()
	)


def get_open_records(inpatient_records):
	if not inpatient_records:
		return []
	return frappe.get_all(
		"Inpatient Record",
		filters={"name": ["in", list(inpatient_records)], "status": ["in", OPEN_STATUSES]},
		pluck="name",
	)
