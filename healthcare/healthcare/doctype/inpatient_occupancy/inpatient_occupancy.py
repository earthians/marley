# Copyright (c) 2018, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

"""Bed rent of a stay. billed_qty is the source of truth: the qty of every submitted Sales
Invoice line for the stay, so an interim bill, a cancelled bill and the final bill add up."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.query_builder.functions import IfNull
from frappe.utils import add_to_date, flt, get_datetime, getdate, now_datetime, time_diff_in_hours


class InpatientOccupancy(Document):
	pass


def get_occupancy(occupancy_name, for_update=False):
	return frappe.db.get_value(
		"Inpatient Occupancy",
		occupancy_name,
		["name", "parent", "service_unit", "check_in", "check_out", "billed_qty", "invoiced"],
		as_dict=True,
		for_update=for_update,
	)


def get_rent_unit_type(occupancy):
	"""The billable Service Unit Type of the stay's bed, or None."""
	from healthcare.healthcare.doctype.emergency_record.emergency_record import (
		get_billable_service_unit_type,
	)

	return get_billable_service_unit_type(occupancy.service_unit)


def get_hours_per_unit(unit_type):
	return flt(unit_type.no_of_hours) or 1


def get_total_qty(occupancy, unit_type):
	check_out = get_datetime(occupancy.check_out) if occupancy.check_out else now_datetime()
	hours = max(time_diff_in_hours(check_out, occupancy.check_in), 0)
	return max(hours / get_hours_per_unit(unit_type), flt(unit_type.minimum_billable_qty))


def get_unbilled_qty(occupancy, unit_type, billed_qty=None):
	if billed_qty is None:
		billed_qty = occupancy.billed_qty
	return max(flt(get_total_qty(occupancy, unit_type) - flt(billed_qty), get_qty_precision()), 0)


def is_fully_billed(occupancy, unit_type, billed_qty):
	return bool(occupancy.check_out) and not get_unbilled_qty(occupancy, unit_type, billed_qty)


def is_rent_pending(occupancy):
	"""An open bed is checked out by the discharge itself, so it only needs a bill so far."""
	unit_type = None if occupancy.invoiced else get_rent_unit_type(occupancy)
	if not unit_type:
		return False
	if occupancy.check_out:
		return bool(get_unbilled_qty(occupancy, unit_type))
	return not flt(occupancy.billed_qty)


def get_valid_coverage(occupancy, company):
	"""The stay's insurance approval, while it can still be billed."""
	if not occupancy.insurance_coverage:
		return None
	coverage = frappe.db.get_value(
		"Patient Insurance Coverage",
		occupancy.insurance_coverage,
		[
			"name",
			"status",
			"coverage",
			"discount",
			"price_list_rate",
			"item_code",
			"qty",
			"qty_invoiced",
			"policy_number",
			"coverage_validity_end_date",
			"company",
			"insurance_payor",
		],
		as_dict=True,
	)
	if (
		coverage
		and coverage.status in ("Approved", "Partly Invoiced")
		and coverage.company == company
		and getdate() <= getdate(coverage.coverage_validity_end_date)
	):
		return coverage
	return None


def get_covered_qty(occupancy, unit_type, coverage):
	if not coverage:
		return 0
	approved_qty = max(flt(coverage.qty) - flt(coverage.qty_invoiced), 0)
	return flt(min(approved_qty, get_unbilled_qty(occupancy, unit_type)), get_qty_precision())


def has_insured_rent_pending(occupancy, company):
	"""With automatic billables the patient's days wait as rent rows, so only the insured
	days wait on the stay itself."""
	unit_type = None if occupancy.invoiced else get_rent_unit_type(occupancy)
	if not unit_type:
		return False
	return bool(get_covered_qty(occupancy, unit_type, get_valid_coverage(occupancy, company)))


def get_patient_qty(occupancy, unit_type, coverage):
	"""Days above the insurance approval are the patient's, at the normal rate."""
	covered_qty = get_covered_qty(occupancy, unit_type, coverage)
	return flt(get_unbilled_qty(occupancy, unit_type) - covered_qty, get_qty_precision())


def get_coverage_rent_line(occupancy, unit_type, coverage):
	qty = get_covered_qty(occupancy, unit_type, coverage)
	if not qty:
		return None
	return {
		"reference_type": "Inpatient Occupancy",
		"reference_name": occupancy.name,
		"insurance_coverage": coverage.name,
		"patient_insurance_policy": coverage.policy_number,
		"insurance_payor": coverage.insurance_payor,
		"service": coverage.item_code,
		"rate": coverage.price_list_rate,
		"coverage_percentage": coverage.coverage,
		"discount_percentage": coverage.discount,
		"coverage_rate": coverage.price_list_rate,
		"coverage_qty": coverage.qty,
		"qty": qty,
	}


def get_patient_rent_line(occupancy, unit_type, coverage):
	qty = get_patient_qty(occupancy, unit_type, coverage)
	if not qty:
		return None
	return {
		"reference_type": "Inpatient Occupancy",
		"reference_name": occupancy.name,
		"service": unit_type.item,
		"qty": qty,
	}


def get_billed_until(occupancy, unit_type, billed_qty):
	if not flt(billed_qty):
		return None
	billed_until = add_to_date(
		get_datetime(occupancy.check_in), hours=billed_qty * get_hours_per_unit(unit_type)
	)
	if occupancy.check_out:
		return min(billed_until, get_datetime(occupancy.check_out))
	return billed_until


def get_qty_precision():
	return frappe.get_precision("Inpatient Occupancy", "billed_qty") or 3


def record_occupancy_invoice(occupancy_name, qty):
	"""Add a Sales Invoice line's qty to the stay; a cancelled line passes a negative qty."""
	if not occupancy_name:
		return

	add_billed_qty(occupancy_name, qty)
	occupancy = get_occupancy(occupancy_name)
	if not occupancy:
		return

	unit_type = get_rent_unit_type(occupancy)
	billed_qty = flt(occupancy.billed_qty)
	frappe.db.set_value(
		"Inpatient Occupancy",
		occupancy_name,
		{
			"billed_until": get_billed_until(occupancy, unit_type, billed_qty) if unit_type else None,
			"invoiced": bool(unit_type and is_fully_billed(occupancy, unit_type, billed_qty)),
		},
	)
	touch_inpatient_record(occupancy.parent)


def validate_occupancy_invoice(occupancy_name, qty):
	"""Two bills drafted for the same stay must not both charge the same days, also when one
	was drafted before the billables setting changed. The row lock holds a second submit until
	the first has added its qty."""
	if not occupancy_name:
		return

	occupancy = get_occupancy(occupancy_name, for_update=True)
	unit_type = get_rent_unit_type(occupancy) if occupancy else None
	if not unit_type:
		return

	unbilled_qty = get_unbilled_qty(occupancy, unit_type)
	if flt(qty, get_qty_precision()) > unbilled_qty:
		frappe.throw(
			_("Inpatient Occupancy {0} has {1} left to bill, but the invoice bills {2}").format(
				occupancy_name, unbilled_qty, flt(qty, get_qty_precision())
			),
			title=_("Bed Rent Already Billed"),
		)


def add_billed_qty(occupancy_name, qty):
	occupancy = frappe.qb.DocType("Inpatient Occupancy")
	(
		frappe.qb.update(occupancy)
		.set(occupancy.billed_qty, IfNull(occupancy.billed_qty, 0) + flt(qty))
		.where(occupancy.name == occupancy_name)
	).run()


def touch_inpatient_record(inpatient_record):
	"""Billing writes to the child row directly, so an Inpatient Record form opened before
	the invoice must not save its older billed qty back."""
	record = frappe.qb.DocType("Inpatient Record")
	(
		frappe.qb.update(record)
		.set(record.modified, now_datetime())
		.set(record.modified_by, frappe.session.user)
		.where(record.name == inpatient_record)
	).run()
