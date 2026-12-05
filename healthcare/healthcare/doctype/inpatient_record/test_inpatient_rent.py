# Copyright (c) 2026, earthians Health Informatics Pvt. Ltd. and contributors
# For license information, please see license.txt

import frappe
from frappe.tests.classes.context_managers import freeze_time
from frappe.utils import get_datetime

from healthcare.healthcare.doctype.inpatient_occupancy.inpatient_occupancy import get_unbilled_qty
from healthcare.healthcare.doctype.inpatient_record.inpatient_record import (
	discharge_patient,
	get_pending_invoices,
	patient_leave_service_unit,
	schedule_discharge,
	transfer_patient,
)
from healthcare.healthcare.doctype.inpatient_record.test_inpatient_record import (
	admit_inpatient,
	get_healthcare_service_unit,
)
from healthcare.healthcare.utils import get_inpatient_services_to_invoice, set_invoiced
from healthcare.patches.v16_0.set_billed_qty_on_inpatient_occupancy import set_billed_qty
from healthcare.tests.utils import HealthcareTestSuite


class TestInpatientRent(HealthcareTestSuite):
	def test_an_interim_bill_leaves_the_rest_of_the_stay_to_bill(self):
		self.bill_rent_by_pull()
		with freeze_time("2026-11-12 08:00:00"):
			record = admit_at("2026-11-10 08:00:00")
			occupancy = record.inpatient_occupancies[0].name
			self.assertEqual([2], rent_to_bill(record))
			invoice("Inpatient Occupancy", occupancy, 2)

		with freeze_time("2026-11-13 08:00:00"):
			self.assertEqual([1], rent_to_bill(record))

		billed = frappe.db.get_value(
			"Inpatient Occupancy", occupancy, ["billed_qty", "billed_until", "invoiced"]
		)
		self.assertEqual((2, get_datetime("2026-11-12 08:00:00"), 0), billed)

	def test_an_open_bed_bills_its_hours_so_far(self):
		self.bill_rent_by_pull()
		with freeze_time("2026-11-10 20:00:00"):
			self.assertEqual([0.5], rent_to_bill(admit_at("2026-11-10 08:00:00")))

	def test_a_second_bill_for_the_same_days_is_refused(self):
		self.bill_rent_by_pull()
		with freeze_time("2026-11-11 08:00:00"):
			occupancy = admit_at("2026-11-10 08:00:00").inpatient_occupancies[0].name
			invoice("Inpatient Occupancy", occupancy, 1)
			self.assertRaises(frappe.ValidationError, invoice, "Inpatient Occupancy", occupancy, 1)

	def test_a_cancelled_bill_is_billed_again_once(self):
		self.bill_rent_by_push()
		with freeze_time("2026-11-12 08:00:00"):
			record = admit_at("2026-11-10 08:00:00")
			first_row = write_rent_rows(record)[0]
			self.assertEqual(
				(2, record.inpatient_occupancies[0].name), (first_row.quantity, first_row.inpatient_occupancy)
			)
			invoice("Inpatient Record Item", first_row.name, 2)

		with freeze_time("2026-11-13 08:00:00"):
			self.assertEqual([1], uninvoiced_qty(write_rent_rows(record)))
			invoice("Inpatient Record Item", first_row.name, 2, "on_cancel")
			self.assertEqual([3], uninvoiced_qty(write_rent_rows(record)))

	def test_a_form_opened_before_the_bill_cannot_save_older_billed_qty(self):
		self.bill_rent_by_pull()
		with freeze_time("2026-11-11 08:00:00"):
			record = admit_at("2026-11-10 08:00:00")
			stale = frappe.get_doc("Inpatient Record", record.name)

		# A frozen clock would stamp the bill with the form's own modified time.
		invoice("Inpatient Occupancy", record.inpatient_occupancies[0].name, 1)
		self.assertRaises(frappe.TimestampMismatchError, stale.save)

	def test_the_minimum_qty_is_billed_once_for_each_stay(self):
		unit_type = frappe._dict(no_of_hours=24, minimum_billable_qty=1)
		short_stay = frappe._dict(
			check_in="2026-11-10 08:00:00", check_out="2026-11-10 14:00:00", billed_qty=0
		)
		long_stay = frappe._dict(
			check_in="2026-11-10 08:00:00", check_out="2026-11-11 14:00:00", billed_qty=1
		)

		self.assertEqual(1, get_unbilled_qty(short_stay, unit_type))
		self.assertEqual(0.25, get_unbilled_qty(long_stay, unit_type))

	def test_discharge_waits_for_closed_stays_and_a_first_bill_on_the_open_bed(self):
		self.bill_rent_by_pull()
		with freeze_time("2026-11-12 08:00:00"):
			record = admit_in_two_stays()
			first_stay, open_stay = (row.name for row in record.inpatient_occupancies)
			invoice("Inpatient Occupancy", first_stay, 0.5)
			self.assertIn("Inpatient Occupancy", pending_invoices(record))

			invoice("Inpatient Occupancy", first_stay, 0.5)
			self.assertTrue(frappe.db.get_value("Inpatient Occupancy", first_stay, "invoiced"))
			self.assertIn("Inpatient Occupancy", pending_invoices(record))

			invoice("Inpatient Occupancy", open_stay, 0.5)
			self.assertNotIn("Inpatient Occupancy", pending_invoices(record))

	def test_the_discharge_bill_is_the_last_bill_for_the_bed(self):
		self.bill_rent_by_pull()
		with freeze_time("2026-11-12 08:00:00"):
			record = admit_at("2026-11-10 08:00:00")
			schedule_discharge(frappe.as_json({"patient": record.patient}))
			invoice("Inpatient Occupancy", record.inpatient_occupancies[0].name, 2)

		with freeze_time("2026-11-12 10:00:00"):
			discharge_patient(frappe.get_doc("Inpatient Record", record.name))
			self.assertEqual([], rent_to_bill(record))

	def test_the_upgrade_shares_rent_billed_before_it_across_the_stays(self):
		with freeze_time("2026-11-12 08:00:00"):
			record = admit_in_two_stays()
			add_legacy_rent_row(record, 1.5, invoiced=1)
			add_legacy_rent_row(record, 0.5, invoiced=0)

			set_billed_qty(record.name)
			set_billed_qty(record.name)

		first_stay, open_stay = (row.name for row in record.inpatient_occupancies)
		self.assertEqual(
			(1, 1), frappe.db.get_value("Inpatient Occupancy", first_stay, ["billed_qty", "invoiced"])
		)
		self.assertEqual(
			(0.5, 0), frappe.db.get_value("Inpatient Occupancy", open_stay, ["billed_qty", "invoiced"])
		)
		self.assertEqual(1, frappe.db.count("Inpatient Record Item", {"parent": record.name}))

	def test_turning_billables_off_does_not_bill_written_rent_again(self):
		self.bill_rent_by_push()
		with freeze_time("2026-11-12 08:00:00"):
			record = admit_at("2026-11-10 08:00:00")
			rent_row = write_rent_rows(record)[0]
			self.bill_rent_by_pull()
			invoice("Inpatient Record Item", rent_row.name, 2)
			self.assertEqual([], rent_to_bill(record))

	def test_a_rent_row_written_before_billables_were_off_cannot_bill_the_stay_again(self):
		self.bill_rent_by_push()
		with freeze_time("2026-11-12 08:00:00"):
			record = admit_at("2026-11-10 08:00:00")
			rent_row = write_rent_rows(record)[0]
			self.bill_rent_by_pull()
			invoice("Inpatient Occupancy", record.inpatient_occupancies[0].name, 2)
			self.assertRaises(frappe.ValidationError, invoice, "Inpatient Record Item", rent_row.name, 2)

	def test_turning_billables_on_writes_only_rent_not_billed(self):
		self.bill_rent_by_pull()
		with freeze_time("2026-11-11 08:00:00"):
			record = admit_at("2026-11-10 08:00:00")
			invoice("Inpatient Occupancy", record.inpatient_occupancies[0].name, 1)

		with freeze_time("2026-11-12 08:00:00"):
			self.bill_rent_by_push()
			self.assertEqual([1], uninvoiced_qty(write_rent_rows(record)))

	def test_insurance_pays_the_approved_days_and_the_patient_the_rest(self):
		self.bill_rent_by_pull()
		with freeze_time("2026-11-13 08:00:00"):
			record = admit_for_three_days()
			coverage = insure_stay(record, 2)
			self.assertEqual([(2, coverage), (1, None)], rent_lines(record))

			occupancy = record.inpatient_occupancies[0].name
			invoice("Inpatient Occupancy", occupancy, 2)
			invoice("Inpatient Occupancy", occupancy, 1)
			self.assertEqual([], rent_lines(record))
			self.assertTrue(frappe.db.get_value("Inpatient Occupancy", occupancy, "invoiced"))

	def test_insurance_covering_more_than_the_stay_bills_only_the_stay(self):
		self.bill_rent_by_pull()
		with freeze_time("2026-11-13 08:00:00"):
			record = admit_for_three_days()
			coverage = insure_stay(record, 5)
			self.assertEqual([(3, coverage)], rent_lines(record))

	def test_billables_leave_insured_days_to_the_insurance_bill(self):
		self.bill_rent_by_push()
		with freeze_time("2026-11-13 08:00:00"):
			record = admit_for_three_days()
			coverage = insure_stay(record, 2)
			rent_row = write_rent_rows(record)[0]
			self.assertEqual(1, rent_row.quantity)
			self.assertEqual([(2, coverage)], rent_lines(record))

			invoice("Inpatient Record Item", rent_row.name, 1)
			self.assertEqual(["Inpatient Occupancy"], list(pending_invoices(record)))

			invoice("Inpatient Occupancy", record.inpatient_occupancies[0].name, 2)
			self.assertEqual({}, pending_invoices(record))

	def test_billables_list_an_uninsured_stay_once_as_its_rent_row(self):
		self.bill_rent_by_push()
		with freeze_time("2026-11-13 08:00:00"):
			record = admit_for_three_days()
			write_rent_rows(record)
			self.assertEqual(["Items"], list(pending_invoices(record)))

	def bill_rent_by_pull(self):
		self.set_automatic_billables(0)

	def bill_rent_by_push(self):
		self.set_automatic_billables(1)

	def set_automatic_billables(self, value):
		previous = frappe.db.get_single_value("Healthcare Settings", "automatically_generate_billable")
		frappe.db.set_single_value("Healthcare Settings", "automatically_generate_billable", value)
		self.addCleanup(
			frappe.db.set_single_value, "Healthcare Settings", "automatically_generate_billable", previous
		)


def admit_at(check_in):
	frappe.db.delete("Inpatient Record")
	return admit_inpatient(service_unit=get_healthcare_service_unit(), check_in=check_in)


def admit_in_two_stays():
	"""A day in the bed, then a move to it again, still open."""
	record = admit_at("2026-11-10 08:00:00")
	service_unit = record.inpatient_occupancies[0].service_unit
	patient_leave_service_unit(record, "2026-11-11 08:00:00", service_unit)
	transfer_patient(record, service_unit, "2026-11-11 08:00:00")
	record.reload()
	return record


def admit_for_three_days():
	record = admit_at("2026-11-10 08:00:00")
	occupancy = record.inpatient_occupancies[0]
	patient_leave_service_unit(record, "2026-11-13 08:00:00", occupancy.service_unit)
	record.reload()
	return record


def insure_stay(record, qty):
	"""An approved coverage for the first stay; the policy behind it is not needed for rent."""
	coverage = frappe.get_doc(
		{
			"doctype": "Patient Insurance Coverage",
			"name": "_Test Bed Rent Coverage",
			"patient": record.patient,
			"company": record.company,
			"insurance_payor": "_Test Insurance Payor",
			"policy_number": "_Test Bed Rent Policy",
			"item_code": "_Test Service Unit Type - Occupancy",
			"price_list_rate": 3000,
			"coverage": 100,
			"qty": qty,
			"status": "Approved",
			"coverage_validity_end_date": "2026-12-31",
			"docstatus": 1,
		}
	)
	frappe.db.delete("Patient Insurance Coverage", {"name": coverage.name})
	coverage.db_insert()
	frappe.db.set_value(
		"Inpatient Occupancy", record.inpatient_occupancies[0].name, "insurance_coverage", coverage.name
	)
	record.reload()
	return coverage.name


def rent_lines(record):
	services = get_inpatient_services_to_invoice(frappe.get_doc("Patient", record.patient), record.company)
	return [
		(service["qty"], service.get("insurance_coverage"))
		for service in services
		if service["reference_type"] == "Inpatient Occupancy"
	]


def invoice(reference_dt, reference_dn, qty, method="on_submit"):
	item = frappe._dict(reference_dt=reference_dt, reference_dn=reference_dn, qty=qty)
	set_invoiced(item, method)


def rent_to_bill(record):
	services = get_inpatient_services_to_invoice(frappe.get_doc("Patient", record.patient), record.company)
	return [service["qty"] for service in services if service["reference_type"] == "Inpatient Occupancy"]


def pending_invoices(record):
	return get_pending_invoices(frappe.get_doc("Inpatient Record", record.name))


def write_rent_rows(record):
	record.reload()
	record.add_service_unit_rent_to_billable_items()
	record.reload()
	return record.items


def uninvoiced_qty(rows):
	return [row.quantity for row in rows if not row.invoiced]


def add_legacy_rent_row(record, quantity, invoiced):
	row = record.append(
		"items",
		{
			"item_code": "_Test Service Unit Type - Occupancy",
			"uom": "Day",
			"quantity": quantity,
			"invoiced": invoiced,
		},
	)
	row.db_insert()
