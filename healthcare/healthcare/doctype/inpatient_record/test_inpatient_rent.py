# Copyright (c) 2026, earthians Health Informatics Pvt. Ltd. and contributors
# For license information, please see license.txt

import frappe
from frappe.tests.classes.context_managers import freeze_time
from frappe.utils import add_to_date, get_datetime, getdate

from healthcare.healthcare.doctype.inpatient_occupancy.inpatient_occupancy import get_unbilled_qty
from healthcare.healthcare.doctype.inpatient_occupancy.legacy_rent import set_billed_qty
from healthcare.healthcare.doctype.inpatient_occupancy.rent_invoice import (
	update_rent_invoice,
	validate_rent_invoice,
)
from healthcare.healthcare.doctype.inpatient_record.inpatient_record import (
	discharge_patient,
	get_claim_qty,
	get_pending_invoices,
	patient_leave_service_unit,
	schedule_discharge,
	schedule_inpatient,
	set_ip_order_cancelled,
	transfer_patient,
)
from healthcare.healthcare.doctype.inpatient_record.test_inpatient_record import (
	admit_inpatient,
	create_inpatient,
	get_healthcare_service_unit,
	setup_inpatient_settings,
)
from healthcare.healthcare.doctype.treatment_counselling.test_treatment_counselling import (
	create_patient_encounter,
)
from healthcare.healthcare.utils import get_inpatient_services_to_invoice, set_invoiced
from healthcare.patches.v16_0 import (
	check_out_beds_left_by_a_transfer,
	set_billed_qty_on_inpatient_occupancy,
)
from healthcare.patches.v16_0.set_billed_qty_on_inpatient_occupancy import (
	delete_uninvoiced_legacy_rent_rows,
)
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

	def test_a_transfer_checks_the_patient_out_of_the_bed_left_behind(self):
		self.bill_rent_by_pull()
		other_unit = "_Test HSU - OT - _TC"
		frappe.db.set_value("Healthcare Service Unit", other_unit, "occupancy_status", "Vacant")
		with freeze_time("2026-11-13 08:00:00"):
			record = admit_at("2026-11-10 08:00:00")
			bed = record.inpatient_occupancies[0].service_unit
			transfer_patient(record, other_unit, "2026-11-11 08:00:00")
			self.assertEqual([1], rent_to_bill(record))

		self.assertEqual(
			(1, get_datetime("2026-11-11 08:00:00")),
			frappe.db.get_value(
				"Inpatient Occupancy", record.inpatient_occupancies[0].name, ["left", "check_out"]
			),
		)
		self.assertEqual("Vacant", frappe.db.get_value("Healthcare Service Unit", bed, "occupancy_status"))

	def test_the_upgrade_checks_out_a_bed_an_old_transfer_left_open(self):
		self.bill_rent_by_pull()
		other_unit = "_Test HSU - OT - _TC"
		frappe.db.set_value("Healthcare Service Unit", other_unit, "occupancy_status", "Vacant")
		with freeze_time("2026-11-13 08:00:00"):
			record = admit_at("2026-11-10 08:00:00")
			stay = record.inpatient_occupancies[0]
			transfer_patient(record, other_unit, "2026-11-11 08:00:00")
			# An old transfer left the stay without a check out and the bed occupied.
			frappe.db.set_value("Inpatient Occupancy", stay.name, "check_out", None)
			frappe.db.set_value("Healthcare Service Unit", stay.service_unit, "occupancy_status", "Occupied")
			self.assertEqual([3], rent_to_bill(record))

			check_out_beds_left_by_a_transfer.execute()
			self.assertEqual([1], rent_to_bill(record))

		self.assertEqual(
			get_datetime("2026-11-11 08:00:00"),
			frappe.db.get_value("Inpatient Occupancy", stay.name, "check_out"),
		)
		self.assertEqual(
			"Vacant", frappe.db.get_value("Healthcare Service Unit", stay.service_unit, "occupancy_status")
		)

	def test_the_upgrade_keeps_the_current_bed_open_on_a_return_to_an_old_bed(self):
		self.bill_rent_by_pull()
		other_unit = "_Test HSU - OT - _TC"
		frappe.db.set_value("Healthcare Service Unit", other_unit, "occupancy_status", "Vacant")
		with freeze_time("2026-11-13 08:00:00"):
			record = admit_at("2026-11-10 08:00:00")
			bed = record.inpatient_occupancies[0].service_unit
			transfer_patient(record, other_unit, "2026-11-11 08:00:00")
			transfer_patient(record, bed, "2026-11-12 08:00:00")
			# An old transfer marked only the beds left behind as left, without a check out.
			first_stay, second_stay, current_stay = (row.name for row in record.inpatient_occupancies)
			for stay in (first_stay, second_stay):
				frappe.db.set_value("Inpatient Occupancy", stay, "check_out", None)
			frappe.db.set_value("Healthcare Service Unit", other_unit, "occupancy_status", "Occupied")

			check_out_beds_left_by_a_transfer.execute()

		self.assertEqual(
			(0, None), frappe.db.get_value("Inpatient Occupancy", current_stay, ["left", "check_out"])
		)
		self.assertEqual("Occupied", frappe.db.get_value("Healthcare Service Unit", bed, "occupancy_status"))
		self.assertEqual(
			"Vacant", frappe.db.get_value("Healthcare Service Unit", other_unit, "occupancy_status")
		)
		self.assertEqual(
			get_datetime("2026-11-11 08:00:00"),
			frappe.db.get_value("Inpatient Occupancy", first_stay, "check_out"),
		)

	def test_the_upgrade_shares_an_old_bill_again_across_the_stays_it_checks_out(self):
		self.bill_rent_by_pull()
		with freeze_time("2026-11-13 08:00:00"):
			record = admit_in_two_stays()
			# An old transfer left the first stay without a check out.
			frappe.db.set_value(
				"Inpatient Occupancy", record.inpatient_occupancies[0].name, "check_out", None
			)
			add_legacy_rent_row(record, 2, invoiced=1)
			set_billed_qty_on_inpatient_occupancy.execute()

			check_out_beds_left_by_a_transfer.execute()
			self.assertEqual([1], rent_to_bill(record))

	def test_an_insurance_claim_covers_the_stay_rounded_up_to_the_increment(self):
		stays = [stay_of(hours) for hours in (0, 6, 12, 30, 36, 40, 48)]
		half_units = frappe._dict(no_of_hours=24, billable_qty_increment="0.5")
		exact = frappe._dict(no_of_hours=24, billable_qty_increment="")

		self.assertEqual([0.5, 0.5, 0.5, 1.5, 1.5, 2, 2], [get_claim_qty(s, half_units) for s in stays])
		self.assertEqual([0, 0.25, 0.5, 1.25, 1.5], [get_claim_qty(s, exact) for s in stays[:5]])

	def test_the_bill_rounds_the_stay_up_to_the_increment(self):
		stay = frappe._dict(check_in="2026-11-10 08:00:00", check_out="2026-11-11 14:00:00", billed_qty=0)
		qtys = [
			get_unbilled_qty(stay, frappe._dict(no_of_hours=24, billable_qty_increment=increment))
			for increment in ("", "0.5", "1")
		]

		self.assertEqual([1.25, 1.5, 2], qtys)

	def test_a_second_past_a_step_bills_and_claims_the_next_step(self):
		whole_days = frappe._dict(no_of_hours=24, billable_qty_increment="1")
		stays = [stay_of(1 / 3600), stay_of(24), stay_of(24 + 1 / 3600)]

		self.assertEqual([1, 1, 2], [get_unbilled_qty(stay, whole_days) for stay in stays])
		self.assertEqual([1, 1, 2], [get_claim_qty(stay, whole_days) for stay in stays])

	def test_the_claim_covers_the_minimum_qty_the_bill_charges(self):
		unit_type = frappe._dict(no_of_hours=24, minimum_billable_qty=1, billable_qty_increment="")
		stay = stay_of(18)

		self.assertEqual(1, get_unbilled_qty(stay, unit_type))
		self.assertEqual(1, get_claim_qty(stay, unit_type))

	def test_generated_rent_rounds_the_stay_up_to_the_increment(self):
		self.bill_rent_by_push()
		unit_type = frappe.db.get_value(
			"Healthcare Service Unit", get_healthcare_service_unit(), "service_unit_type"
		)
		frappe.db.set_value("Healthcare Service Unit Type", unit_type, "billable_qty_increment", "1")
		self.addCleanup(frappe.clear_document_cache, "Healthcare Service Unit Type", unit_type)
		with freeze_time("2026-11-11 14:00:00"):
			record = admit_at("2026-11-10 08:00:00")
			self.assertEqual([2], uninvoiced_qty(write_rent_rows(record)))

	def test_the_minimum_qty_wins_over_a_smaller_rounded_stay(self):
		unit_type = frappe._dict(no_of_hours=24, minimum_billable_qty=1, billable_qty_increment="0.5")
		stay = frappe._dict(check_in="2026-11-10 08:00:00", check_out="2026-11-10 14:00:00", billed_qty=0)

		self.assertEqual(1, get_unbilled_qty(stay, unit_type))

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

	def test_an_interim_bill_is_not_taken_for_the_discharge_bill(self):
		self.bill_rent_by_pull()
		with freeze_time("2026-11-11 08:00:00"):
			record = admit_at("2026-11-10 08:00:00")
			occupancy = record.inpatient_occupancies[0].name
			invoice("Inpatient Occupancy", occupancy, 1)

		with freeze_time("2026-11-15 08:00:00"):
			self.assertIn("Inpatient Occupancy", pending_invoices(record))
			invoice("Inpatient Occupancy", occupancy, 3.5)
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

	def test_the_discharge_bill_is_the_last_bill_also_when_discharge_does_not_wait_for_it(self):
		self.bill_rent_by_pull()
		setup_inpatient_settings("allow_discharge_despite_unbilled_services", 1)
		with freeze_time("2026-11-12 08:00:00"):
			record = admit_at("2026-11-10 08:00:00")
			invoice("Inpatient Occupancy", record.inpatient_occupancies[0].name, 2)

		with freeze_time("2026-11-12 14:00:00"):
			discharge_patient(frappe.get_doc("Inpatient Record", record.name))
			self.assertEqual([], rent_to_bill(record))
			self.assertEqual([(1, 0.25)], closed_and_waived(record))

	def test_a_bed_discharged_without_its_final_bill_stays_billable(self):
		self.bill_rent_by_pull()
		setup_inpatient_settings("allow_discharge_despite_unbilled_services", 1)
		with freeze_time("2026-11-11 08:00:00"):
			record = admit_at("2026-11-10 08:00:00")
			invoice("Inpatient Occupancy", record.inpatient_occupancies[0].name, 1)

		with freeze_time("2026-11-12 14:00:00"):
			discharge_patient(frappe.get_doc("Inpatient Record", record.name))
			self.assertEqual([1.25], rent_to_bill(record))
			self.assertEqual([(0, 0)], closed_and_waived(record))

	def test_a_bill_drafted_before_discharge_is_submitted_after_it(self):
		self.bill_rent_by_pull()
		setup_inpatient_settings("allow_discharge_despite_unbilled_services", 1)
		with freeze_time("2026-11-11 08:00:00"):
			record = admit_at("2026-11-10 08:00:00")
			occupancy = record.inpatient_occupancies[0].name
			invoice("Inpatient Occupancy", occupancy, 1)

		with freeze_time("2026-11-11 20:00:00"):
			discharge_patient(frappe.get_doc("Inpatient Record", record.name))
			self.assertEqual([(1, 0.5)], closed_and_waived(record))

		with freeze_time("2026-11-11 21:00:00"):
			invoice("Inpatient Occupancy", occupancy, 0.25)
			self.assertEqual([], rent_to_bill(record))
			self.assertEqual([(1, 0.25)], closed_and_waived(record))

	def test_an_old_rent_bill_submitted_after_discharge_keeps_the_waiver(self):
		self.bill_rent_by_pull()
		setup_inpatient_settings("allow_discharge_despite_unbilled_services", 1)
		with freeze_time("2026-11-11 08:00:00"):
			record = admit_at("2026-11-10 08:00:00")
			legacy_row = add_legacy_rent_row(record, 0.25, invoiced=0)
			invoice("Inpatient Occupancy", record.inpatient_occupancies[0].name, 1)

		with freeze_time("2026-11-11 20:00:00"):
			discharge_patient(frappe.get_doc("Inpatient Record", record.name))

		with freeze_time("2026-11-11 21:00:00"):
			invoice("Inpatient Record Item", legacy_row.name, 0.25)
			self.assertEqual([], rent_to_bill(record))
			self.assertEqual([(1, 0.25)], closed_and_waived(record))

			invoice("Inpatient Record Item", legacy_row.name, 0.25, "on_cancel")
			self.assertEqual([(0, 0)], closed_and_waived(record))

	def test_a_stay_closed_before_the_waiver_stays_closed_when_an_old_rent_bill_is_submitted(self):
		self.bill_rent_by_pull()
		setup_inpatient_settings("allow_discharge_despite_unbilled_services", 1)
		with freeze_time("2026-11-11 08:00:00"):
			record = admit_at("2026-11-10 08:00:00")
			legacy_row = add_legacy_rent_row(record, 0.25, invoiced=0)
			invoice("Inpatient Occupancy", record.inpatient_occupancies[0].name, 1)

		with freeze_time("2026-11-11 20:00:00"):
			discharge_patient(frappe.get_doc("Inpatient Record", record.name))
			frappe.db.set_value("Inpatient Occupancy", record.inpatient_occupancies[0].name, "waived_qty", 0)

		with freeze_time("2026-11-11 21:00:00"):
			invoice("Inpatient Record Item", legacy_row.name, 0.25)
			self.assertEqual([], rent_to_bill(record))
			self.assertEqual([(1, 0.25)], closed_and_waived(record))

	def test_discharge_keeps_when_it_was_ordered_and_when_it_happened(self):
		setup_inpatient_settings("allow_discharge_despite_unbilled_services", 1)
		with freeze_time("2026-11-12 08:00:00"):
			record = admit_at("2026-11-10 08:00:00")
			order = {
				"patient": record.patient,
				"discharge_ordered_date": "2026-11-01",
				"discharge_ordered_datetime": "2026-11-01 08:00:00",
				"discharge_datetime": "2026-11-01 09:00:00",
			}
			schedule_discharge(frappe.as_json(order))
			fields = ["discharge_ordered_date", "discharge_ordered_datetime", "discharge_datetime"]
			self.assertEqual(
				(getdate("2026-11-12"), get_datetime("2026-11-12 08:00:00"), None),
				frappe.db.get_value("Inpatient Record", record.name, fields),
			)

		with freeze_time("2026-11-12 14:00:00"):
			discharge_patient(frappe.get_doc("Inpatient Record", record.name))
			self.assertEqual(
				get_datetime("2026-11-12 14:00:00"),
				frappe.db.get_value("Inpatient Record", record.name, "discharge_datetime"),
			)

	def test_an_admission_cannot_be_ordered_for_a_past_date(self):
		with freeze_time("2026-11-12 08:00:00"):
			encounter = create_patient_encounter("_Test Bed Rent Patient")
			order = {
				"patient": "_Test Bed Rent Patient",
				"admission_encounter": encounter.name,
				"company": encounter.company,
				"admission_ordered_for": "2026-11-11",
			}
			with self.assertRaises(frappe.ValidationError):
				schedule_inpatient(order)

			schedule_inpatient({**order, "admission_ordered_for": "2026-11-12"})
			self.assertEqual(
				getdate("2026-11-12"),
				frappe.db.get_value(
					"Inpatient Record", {"admission_encounter": encounter.name}, "admission_ordered_for"
				),
			)

	def test_cancelling_an_admission_frees_every_encounter_of_the_stay(self):
		with freeze_time("2026-11-12 08:00:00"):
			ordering = create_patient_encounter("_Test Bed Rent Patient")
			schedule_inpatient(
				{
					"patient": "_Test Bed Rent Patient",
					"admission_encounter": ordering.name,
					"company": ordering.company,
				}
			)
			record = frappe.db.get_value("Inpatient Record", {"admission_encounter": ordering.name})
			unrelated = create_patient_encounter("_Test Bed Rent Patient")
			with self.assertRaises(frappe.ValidationError):
				set_ip_order_cancelled(record, "Patient chose another hospital", unrelated.name)

			follow_up = create_patient_encounter("_Test Bed Rent Patient")
			follow_up.db_set({"inpatient_record": record, "inpatient_status": "Admission Scheduled"})
			set_ip_order_cancelled(record, "Patient chose another hospital", follow_up.name)

		self.assertEqual(
			(
				"Cancelled",
				"Patient chose another hospital",
				follow_up.name,
				get_datetime("2026-11-12 08:00:00"),
			),
			frappe.db.get_value(
				"Inpatient Record",
				record,
				["status", "reason_for_cancellation", "cancellation_encounter", "cancellation_datetime"],
			),
		)
		for encounter in (ordering.name, follow_up.name):
			self.assertEqual(
				(None, None),
				frappe.db.get_value("Patient Encounter", encounter, ["inpatient_record", "inpatient_status"]),
			)

	def test_a_patient_cannot_be_admitted_or_moved_later_than_now(self):
		service_unit = get_healthcare_service_unit()
		with freeze_time("2026-11-12 08:00:00"):
			record = create_inpatient("_Test Bed Rent Patient")
			record.expected_length_of_stay = 0
			record.save(ignore_permissions=True)
			with self.assertRaises(frappe.ValidationError):
				record.admit(service_unit, "2026-11-12 08:01:00")

			record.admit(service_unit, "2026-11-12 07:00:00")
			with self.assertRaises(frappe.ValidationError):
				record.transfer(None, "2026-11-12 08:01:00", leave_from=service_unit)
			with self.assertRaises(frappe.ValidationError):
				record.transfer(service_unit, "2026-11-12 08:01:00")

		self.assertEqual(
			get_datetime("2026-11-12 07:00:00"),
			frappe.db.get_value("Inpatient Record", record.name, "admitted_datetime"),
		)

	def test_each_step_of_a_stay_needs_the_status_before_it(self):
		setup_inpatient_settings("allow_discharge_despite_unbilled_services", 1)
		service_unit = get_healthcare_service_unit()
		discharge_order = frappe.as_json({"patient": "_Test Bed Rent Patient"})
		with freeze_time("2026-11-12 08:00:00"):
			record = create_inpatient("_Test Bed Rent Patient")
			record.expected_length_of_stay = 0
			record.save(ignore_permissions=True)
			with self.assertRaises(frappe.ValidationError):
				schedule_discharge(discharge_order)
			with self.assertRaises(frappe.ValidationError):
				record.discharge()

			record.admit(service_unit, "2026-11-12 07:00:00")
			with self.assertRaises(frappe.ValidationError):
				record.admit(service_unit, "2026-11-12 07:30:00")
			with self.assertRaises(frappe.ValidationError):
				set_ip_order_cancelled(record.name, "Patient chose another hospital")

			schedule_discharge(discharge_order)
			with self.assertRaises(frappe.ValidationError):
				create_inpatient("_Test Bed Rent Patient").insert(ignore_permissions=True)

		occupancies = frappe.get_all(
			"Inpatient Occupancy", {"parent": record.name}, ["check_in"], order_by="idx"
		)
		self.assertEqual([get_datetime("2026-11-12 07:00:00")], [row.check_in for row in occupancies])
		self.assertEqual(
			"Discharge Scheduled", frappe.db.get_value("Inpatient Record", record.name, "status")
		)

	def test_editing_closed_stays_keeps_the_current_admission(self):
		self.bill_rent_by_pull()
		setup_inpatient_settings("allow_discharge_despite_unbilled_services", 1)
		patient = "_Test Bed Rent Patient"
		discharge_order = frappe.as_json({"patient": patient})

		with freeze_time("2026-11-11 08:00:00"):
			cancelled = create_inpatient(patient)
			cancelled.expected_length_of_stay = 0
			cancelled.insert()
			set_ip_order_cancelled(cancelled.name, "Admission cancelled")

			discharged = admit_at("2026-11-10 08:00:00")
			schedule_discharge(discharge_order)
			discharged.reload().discharge()

		with freeze_time("2026-11-12 08:00:00"):
			current = admit_at("2026-11-12 07:00:00")
			schedule_discharge(discharge_order)

			for record, status in ((discharged, "Discharged"), (cancelled, "Cancelled")):
				with self.subTest(status=status):
					record.reload()
					record.discharge_note = "Updated note"
					record.save()
					record.reload()
					self.assertEqual((status, "Updated note"), (record.status, record.discharge_note))
					self.assertEqual(
						(current.name, "Discharge Scheduled"),
						frappe.db.get_value("Patient", patient, ["inpatient_record", "inpatient_status"]),
					)

					record.status = "Admission Scheduled"
					with self.assertRaisesRegex(frappe.ValidationError, current.name):
						record.save()
					self.assertEqual(status, record.reload().status)

	def test_the_open_stay_is_named_only_to_a_user_who_can_read_it(self):
		with freeze_time("2026-11-12 08:00:00"):
			record = admit_at("2026-11-12 07:00:00")
			with self.assertRaises(frappe.ValidationError) as reader:
				create_inpatient("_Test Bed Rent Patient").insert(ignore_permissions=True)
			with self.set_user("Guest"), self.assertRaises(frappe.ValidationError) as stranger:
				create_inpatient("_Test Bed Rent Patient").insert(ignore_permissions=True)

		self.assertIn(record.name, str(reader.exception))
		self.assertNotIn(record.name, str(stranger.exception))

	def test_the_upgrade_shares_rent_billed_before_it_across_the_stays(self):
		with freeze_time("2026-11-12 08:00:00"):
			record = admit_in_two_stays()
			add_legacy_rent_row(record, 1.5, invoiced=1)
			add_legacy_rent_row(record, 0.5, invoiced=0)

			for _run in range(2):
				set_billed_qty(record.name)
				delete_uninvoiced_legacy_rent_rows(record.name)

		first_stay, open_stay = (row.name for row in record.inpatient_occupancies)
		self.assertEqual(
			(1, 1), frappe.db.get_value("Inpatient Occupancy", first_stay, ["billed_qty", "invoiced"])
		)
		self.assertEqual(
			(0.5, 0), frappe.db.get_value("Inpatient Occupancy", open_stay, ["billed_qty", "invoiced"])
		)
		self.assertEqual(1, frappe.db.count("Inpatient Record Item", {"parent": record.name}))

	def test_billing_from_the_stay_writes_no_rent_rows(self):
		self.bill_rent_by_pull()
		with freeze_time("2026-11-12 08:00:00"):
			record = admit_at("2026-11-10 08:00:00")
			self.assertEqual([], write_rent_rows(record))
			record.run_method("onload")
			self.assertFalse(record.get_onload().automatic_billables)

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

			# Both lines on one bill: the insurance line must not use up the patient's day.
			occupancy = record.inpatient_occupancies[0].name
			bill(
				[
					rent_line("Inpatient Occupancy", occupancy, 2, coverage),
					rent_line("Inpatient Occupancy", occupancy, 1),
				]
			)
			self.assertEqual([], rent_lines(record))
			self.assertTrue(frappe.db.get_value("Inpatient Occupancy", occupancy, "invoiced"))

	def test_insurance_covering_more_than_the_stay_bills_only_the_stay(self):
		self.bill_rent_by_pull()
		with freeze_time("2026-11-13 08:00:00"):
			record = admit_for_three_days()
			coverage = insure_stay(record, 5)
			self.assertEqual([(3, coverage)], rent_lines(record))

	def test_insurance_cannot_bill_more_days_than_it_approved(self):
		self.bill_rent_by_pull()
		with freeze_time("2026-11-12 08:00:00"):
			record = admit_at("2026-11-10 08:00:00")
			coverage = insure_stay(record, 2)
			occupancy = record.inpatient_occupancies[0].name
			bill([rent_line("Inpatient Occupancy", occupancy, 2, coverage)])

		with freeze_time("2026-11-13 08:00:00"):
			self.assertEqual([(1, None)], rent_lines(record))
			self.assertRaises(
				frappe.ValidationError, bill, [rent_line("Inpatient Occupancy", occupancy, 1, coverage)]
			)
			invoice("Inpatient Occupancy", occupancy, 1)

	def test_discharge_allows_the_minutes_after_the_last_insurance_bill(self):
		self.bill_rent_by_push()
		with freeze_time("2026-11-13 08:00:00"):
			record = admit_at("2026-11-10 08:00:00")
			coverage = insure_stay(record, 5)
			bill([rent_line("Inpatient Occupancy", record.inpatient_occupancies[0].name, 3, coverage)])

		with freeze_time("2026-11-13 08:30:00"):
			self.assertNotIn("Inpatient Occupancy", pending_invoices(record))

	def test_the_upgrade_writes_the_rent_rows_of_an_open_admission(self):
		self.bill_rent_by_push()
		with freeze_time("2026-11-12 08:00:00"):
			record = admit_in_two_stays()
			add_legacy_rent_row(record, 2, invoiced=0)
			set_billed_qty_on_inpatient_occupancy.execute()
			self.assertEqual([1, 1], rent_row_lines(record))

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

			bill([rent_line("Inpatient Occupancy", record.inpatient_occupancies[0].name, 2, coverage)])
			self.assertEqual({}, pending_invoices(record))

	def test_billables_list_an_uninsured_stay_once_as_its_rent_row(self):
		self.bill_rent_by_push()
		with freeze_time("2026-11-13 08:00:00"):
			record = admit_for_three_days()
			write_rent_rows(record)
			self.assertEqual(["Items"], list(pending_invoices(record)))

	def test_a_patient_rent_row_written_before_the_approval_bills_only_the_patient_days(self):
		self.bill_rent_by_push()
		with freeze_time("2026-11-13 08:00:00"):
			record = admit_for_three_days()
			rent_row = write_rent_rows(record)[0]
			coverage = insure_stay(record, 2)
			self.assertEqual([(2, coverage)], rent_lines(record))
			self.assertEqual([1], rent_row_lines(record))
			self.assertRaises(frappe.ValidationError, invoice, "Inpatient Record Item", rent_row.name, 3)

			bill(
				[
					rent_line("Inpatient Occupancy", record.inpatient_occupancies[0].name, 2, coverage),
					rent_line("Inpatient Record Item", rent_row.name, 1),
				]
			)
			self.assertEqual({}, pending_invoices(record))

	def test_discharge_does_not_wait_on_a_rent_row_insurance_now_pays(self):
		self.bill_rent_by_push()
		with freeze_time("2026-11-13 08:00:00"):
			record = admit_for_three_days()
			write_rent_rows(record)
			coverage = insure_stay(record, 3)
			self.assertEqual([], rent_row_lines(record))

			bill([rent_line("Inpatient Occupancy", record.inpatient_occupancies[0].name, 3, coverage)])
			self.assertEqual({}, pending_invoices(record))

	def test_discharge_writes_the_rent_of_an_expired_coverage_to_the_patient(self):
		self.bill_rent_by_push()
		with freeze_time("2026-11-13 08:00:00"):
			record = admit_for_three_days()
			coverage = insure_stay(record, 3)
			self.assertEqual([], write_rent_rows(record))

			frappe.db.set_value(
				"Insurance Coverage Eligibility", coverage, "coverage_validity_end_date", "2026-11-12"
			)
			schedule_discharge(frappe.as_json({"patient": record.patient}))
			self.assertRaises(
				frappe.ValidationError, discharge_patient, frappe.get_doc("Inpatient Record", record.name)
			)
			self.assertEqual([3], rent_row_lines(record))

	def test_discharge_allows_the_minutes_after_the_last_rent_bill(self):
		self.bill_rent_by_push()
		record = self.bill_two_days_and_schedule_discharge()
		with freeze_time("2026-11-12 08:30:00"):
			discharge_patient(frappe.get_doc("Inpatient Record", record.name))
			self.assertEqual([], rent_row_lines(record))

	def test_discharge_waits_on_a_day_after_the_last_rent_bill(self):
		self.bill_rent_by_push()
		record = self.bill_two_days_and_schedule_discharge()
		with freeze_time("2026-11-13 09:00:00"):
			self.assertRaises(
				frappe.ValidationError, discharge_patient, frappe.get_doc("Inpatient Record", record.name)
			)

	def test_billables_leave_an_old_rent_row_to_its_draft_invoice(self):
		self.bill_rent_by_push()
		with freeze_time("2026-11-12 08:00:00"):
			record = admit_in_two_stays()
			drafted_row = add_legacy_rent_row(record, 1.5, invoiced=0)
			add_invoice_line(rent_line("Inpatient Record Item", drafted_row.name, 1.5), docstatus=0)
			write_rent_rows(record)
			self.assertEqual([1, 1], rent_row_lines(record))

			invoice("Inpatient Record Item", drafted_row.name, 1.5)
			self.assertEqual([0.5], rent_row_lines(record))

	def test_discharge_does_not_wait_on_an_old_rent_row_of_an_abandoned_draft(self):
		self.bill_rent_by_push()
		with freeze_time("2026-11-12 08:00:00"):
			record = admit_in_two_stays()
			drafted_row = add_legacy_rent_row(record, 1.5, invoiced=0)
			add_invoice_line(rent_line("Inpatient Record Item", drafted_row.name, 1.5), docstatus=0)
			stay_rows = [row for row in write_rent_rows(record) if row.inpatient_occupancy]
			bill([rent_line("Inpatient Record Item", row.name, row.quantity) for row in stay_rows])
			self.assertEqual({}, pending_invoices(record))

	def test_billables_keep_a_rent_row_a_draft_invoice_bills(self):
		self.bill_rent_by_push()
		with freeze_time("2026-11-13 08:00:00"):
			record = admit_for_three_days()
			rent_row = write_rent_rows(record)[0]
			add_invoice_line(rent_line("Inpatient Record Item", rent_row.name, 3), docstatus=0)
			insure_stay(record, 3)
			self.assertEqual([rent_row.name], [row.name for row in write_rent_rows(record)])
			self.assertEqual([], rent_row_lines(record))

	def test_an_unpaid_old_rent_row_of_a_discharged_admission_stays_billable(self):
		self.bill_rent_by_push()
		with freeze_time("2026-11-13 08:00:00"):
			occupancy = discharge_billed_before_the_upgrade(billed_qty=0)
			record = frappe.get_doc(
				"Inpatient Record", frappe.db.get_value("Inpatient Occupancy", occupancy, "parent")
			)
			legacy_row = add_legacy_rent_row(record, 3, invoiced=0)
			set_billed_qty_on_inpatient_occupancy.execute()
			self.assertEqual([3], rent_row_lines(record))

			invoice("Inpatient Record Item", legacy_row.name, 3)
			self.assertEqual([], rent_row_lines(record))

	def test_an_old_rent_row_cannot_bill_the_days_insurance_approved(self):
		with freeze_time("2026-11-13 08:00:00"):
			record = admit_for_three_days()
			legacy_row = add_legacy_rent_row(record, 3, invoiced=0)
			insure_stay(record, 2)
			self.assertRaises(frappe.ValidationError, invoice, "Inpatient Record Item", legacy_row.name, 3)
			invoice("Inpatient Record Item", legacy_row.name, 1)

	def test_an_old_rent_row_bills_the_patient_days_and_leaves_the_insured_days(self):
		self.bill_rent_by_pull()
		with freeze_time("2026-11-12 08:00:00"):
			record = admit_in_two_stays()
			coverage = insure_stay(record, 1)
			legacy_row = add_legacy_rent_row(record, 1, invoiced=0)
			invoice("Inpatient Record Item", legacy_row.name, 1)
			self.assertEqual([0, 1], billed_qty(record))
			self.assertEqual([(1, coverage)], rent_lines(record))

	def test_an_old_rent_row_counts_the_qty_its_invoice_billed_until_cancelled(self):
		with freeze_time("2026-11-12 08:00:00"):
			record = admit_in_two_stays()
			legacy_row = add_legacy_rent_row(record, 1.5, invoiced=0)
			# A draft kept by the upgrade, edited to bill one day of the row's one and a half.
			invoice("Inpatient Record Item", legacy_row.name, 1)
			self.assertEqual([1, 0], billed_qty(record))

			invoice("Inpatient Record Item", legacy_row.name, 1, "on_cancel")
			self.assertEqual([0, 0], billed_qty(record))

	def test_an_old_rent_row_cannot_bill_more_than_its_stays_have_left(self):
		with freeze_time("2026-11-12 08:00:00"):
			record = admit_in_two_stays()
			add_legacy_rent_row(record, 1, invoiced=1)
			set_billed_qty(record.name)
			legacy_row = add_legacy_rent_row(record, 1.5, invoiced=0)
			self.assertRaises(frappe.ValidationError, invoice, "Inpatient Record Item", legacy_row.name, 1.5)

	def test_an_old_rent_row_and_a_stay_line_on_one_invoice_cannot_bill_the_same_days(self):
		self.bill_rent_by_pull()
		with freeze_time("2026-11-12 08:00:00"):
			record = admit_in_two_stays()
			legacy_row = add_legacy_rent_row(record, 1.5, invoiced=0)
			open_stay = record.inpatient_occupancies[1].name
			lines = [
				rent_line("Inpatient Record Item", legacy_row.name, 1.5),
				rent_line("Inpatient Occupancy", open_stay, 1),
			]
			self.assertRaises(frappe.ValidationError, bill, lines)

	def test_the_upgrade_keeps_an_old_rent_row_a_draft_invoice_bills(self):
		with freeze_time("2026-11-12 08:00:00"):
			record = admit_in_two_stays()
			drafted_row = add_legacy_rent_row(record, 1, invoiced=0)
			add_legacy_rent_row(record, 0.5, invoiced=0)
			add_invoice_line(rent_line("Inpatient Record Item", drafted_row.name, 1), docstatus=0)

			delete_uninvoiced_legacy_rent_rows(record.name)
			self.assertEqual(
				[drafted_row.name],
				frappe.get_all("Inpatient Record Item", {"parent": record.name}, pluck="name"),
			)

	def test_cancelling_a_bill_of_a_discharged_admission_gives_back_only_its_days(self):
		with freeze_time("2026-11-13 08:00:00"):
			occupancy = discharge_billed_before_the_upgrade()
			set_billed_qty_on_inpatient_occupancy.execute()
			self.assertEqual(
				(3, 1), frappe.db.get_value("Inpatient Occupancy", occupancy, ["billed_qty", "invoiced"])
			)

			invoice("Inpatient Occupancy", occupancy, 3, "on_cancel")
			self.assertEqual(
				(0, 0), frappe.db.get_value("Inpatient Occupancy", occupancy, ["billed_qty", "invoiced"])
			)

	def test_the_upgrade_keeps_a_discharged_stay_closed_without_a_bill(self):
		with freeze_time("2026-11-13 08:00:00"):
			occupancy = discharge_billed_before_the_upgrade(billed_qty=0)
			set_billed_qty_on_inpatient_occupancy.execute()
			self.assertEqual(
				(0, 1), frappe.db.get_value("Inpatient Occupancy", occupancy, ["billed_qty", "invoiced"])
			)

	def bill_two_days_and_schedule_discharge(self):
		with freeze_time("2026-11-12 08:00:00"):
			record = admit_at("2026-11-10 08:00:00")
			invoice("Inpatient Record Item", write_rent_rows(record)[0].name, 2)
			schedule_discharge(frappe.as_json({"patient": record.patient}))
		return record

	def bill_rent_by_pull(self):
		setup_inpatient_settings("automatically_generate_billable", 0)

	def bill_rent_by_push(self):
		setup_inpatient_settings("automatically_generate_billable", 1)


def stay_of(hours):
	check_in = get_datetime("2026-11-10 08:00:00")
	return frappe._dict(check_in=check_in, check_out=add_to_date(check_in, hours=hours), billed_qty=0)


def admit_at(check_in):
	"""Other suites admit the shared test patients; no other suite admits this one."""
	return admit_inpatient(
		patient="_Test Bed Rent Patient", service_unit=get_healthcare_service_unit(), check_in=check_in
	)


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


def discharge_billed_before_the_upgrade(billed_qty=3):
	"""A three-day stay the old flow closed at discharge, with no billed qty yet."""
	record = admit_for_three_days()
	occupancy = record.inpatient_occupancies[0].name
	if billed_qty:
		add_invoice_line(rent_line("Inpatient Occupancy", occupancy, billed_qty), docstatus=1)
	frappe.db.set_value("Inpatient Occupancy", occupancy, {"invoiced": 1, "billed_qty": 0})
	frappe.db.set_value("Inpatient Record", record.name, "status", "Discharged")
	return occupancy


def insure_stay(record, qty):
	"""An approved coverage for the first stay; the policy behind it is not needed for rent."""
	coverage = frappe.get_doc(
		{
			"doctype": "Insurance Coverage Eligibility",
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
	coverage.db_insert()
	frappe.db.set_value(
		"Inpatient Occupancy", record.inpatient_occupancies[0].name, "coverage_eligibility", coverage.name
	)
	record.reload()
	return coverage.name


def rent_lines(record):
	services = get_inpatient_services_to_invoice(frappe.get_doc("Patient", record.patient), record.company)
	return [
		(service["qty"], service.get("coverage_eligibility"))
		for service in services
		if service["reference_type"] == "Inpatient Occupancy"
	]


def rent_row_lines(record):
	services = get_inpatient_services_to_invoice(frappe.get_doc("Patient", record.patient), record.company)
	return [service["qty"] for service in services if service["reference_type"] == "Inpatient Record Item"]


def invoice(reference_dt, reference_dn, qty, method="on_submit"):
	bill([rent_line(reference_dt, reference_dn, qty)], method)


def rent_line(reference_dt, reference_dn, qty, coverage_eligibility=None):
	return frappe._dict(
		reference_dt=reference_dt,
		reference_dn=reference_dn,
		qty=qty,
		coverage_eligibility=coverage_eligibility,
	)


def bill(items, method="on_submit"):
	"""What the Sales Invoice hook does with its bed rent lines and their coverages."""
	sales_invoice = frappe._dict(items=items)
	for item in items:
		save_invoice_line(item, method)
	if method == "on_submit":
		validate_rent_invoice(sales_invoice)
	for item in items:
		set_invoiced(item, method)
	update_rent_invoice(sales_invoice)
	sign = 1 if method == "on_submit" else -1
	for item in items:
		if item.coverage_eligibility:
			coverage = frappe.get_doc("Insurance Coverage Eligibility", item.coverage_eligibility)
			coverage.update_invoice_details(sign * item.qty, 0)


def billed_qty(record):
	return [row.billed_qty for row in stays(record, ["billed_qty"])]


def closed_and_waived(record):
	return [(row.invoiced, row.waived_qty) for row in stays(record, ["invoiced", "waived_qty"])]


def stays(record, fields):
	return frappe.get_all(
		"Inpatient Occupancy",
		filters={"parent": record.name, "parenttype": "Inpatient Record"},
		fields=fields,
		order_by="idx asc",
	)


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
	if invoiced:
		add_invoice_line(rent_line("Inpatient Record Item", row.name, quantity), docstatus=1)
	return row


def save_invoice_line(item, method):
	"""The invoice's lines are saved as submitted or cancelled before its hooks run."""
	if method == "on_submit":
		add_invoice_line(item, docstatus=1)
		return
	submitted = frappe.get_all(
		"Sales Invoice Item",
		filters={"reference_dt": item.reference_dt, "reference_dn": item.reference_dn, "docstatus": 1},
		pluck="name",
		limit=1,
	)
	frappe.db.set_value("Sales Invoice Item", submitted[0], "docstatus", 2)


def add_invoice_line(item, docstatus):
	frappe.get_doc(
		{
			"doctype": "Sales Invoice Item",
			"parent": "_Test Rent Invoice",
			"parenttype": "Sales Invoice",
			"parentfield": "items",
			"item_code": "_Test Service Unit Type - Occupancy",
			"qty": item.qty,
			"reference_dt": item.reference_dt,
			"reference_dn": item.reference_dn,
			"docstatus": docstatus,
		}
	).db_insert()
