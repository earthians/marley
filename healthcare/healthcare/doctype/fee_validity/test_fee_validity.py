# Copyright (c) 2015, ESS LLP and Contributors
# See license.txt


import frappe
from frappe.tests.classes.context_managers import freeze_time
from frappe.utils import add_days, date_diff, getdate, now_datetime, nowdate

from erpnext.accounts.doctype.pos_profile.test_pos_profile import make_pos_profile

from healthcare.healthcare.doctype.fee_validity.fee_validity import (
	calculate_valid_till,
	check_fee_validity,
	create_fee_validity,
	get_fee_validity,
	manage_fee_validity,
	update_validity_status,
)
from healthcare.healthcare.doctype.healthcare_settings.healthcare_settings import (
	get_income_account,
	get_receivable_account,
)
from healthcare.healthcare.doctype.inpatient_record.inpatient_record import admit_patient
from healthcare.healthcare.doctype.inpatient_record.test_inpatient_record import (
	create_inpatient,
	get_healthcare_service_unit,
)
from healthcare.healthcare.doctype.patient_appointment.test_patient_appointment import (
	create_appointment,
	update_status,
)
from healthcare.healthcare.utils import get_encounters_to_invoice
from healthcare.patches.v16_0 import set_used_up_fee_validity_completed
from healthcare.tests.factories.encounters import create_encounter
from healthcare.tests.utils import ROSTER_EMPLOYEE, ROSTER_HOLIDAYS, TEST_TIME, HealthcareTestSuite


class TestFeeValidity(HealthcareTestSuite):
	def setUp(self):
		super().setUp()
		frappe.db.delete("Patient Appointment")
		frappe.db.delete("Patient Encounter")
		frappe.db.delete("Fee Validity")
		make_pos_profile()

	def test_fee_validity(self):
		patient = "_Test Patient"
		practitioner = "_Test Healthcare Practitioner 2"
		item = "HLC-SI-001"

		frappe.db.set_single_value(
			"Healthcare Settings",
			{
				"enable_free_follow_ups": 1,
				"max_visits": 1,
				"valid_days": 7,
				"show_payment_popup": 1,
				"op_consulting_charge_item": item,
			},
		)

		# For first appointment, invoice is generated. First appointment not considered in fee validity
		appointment = create_appointment(patient, practitioner, nowdate())
		fee_validity = frappe.db.exists(
			"Fee Validity",
			{
				"patient": patient,
				"practitioner": practitioner,
				"reference_dt": "Patient Appointment",
				"reference_dn": appointment.name,
			},
		)
		invoiced = frappe.db.get_value("Patient Appointment", appointment.name, "invoiced")
		self.assertEqual(invoiced, 1)
		self.assertTrue(fee_validity)
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "status"), "Active")

		# appointment should not be invoiced as it is within fee validity
		appointment = create_appointment(patient, practitioner, add_days(nowdate(), 4))
		invoiced = frappe.db.get_value("Patient Appointment", appointment.name, "invoiced")
		self.assertEqual(invoiced, 0)

		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "visited"), 1)
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "status"), "Completed")

		# appointment should be invoiced as it is within fee validity but the max_visits are exceeded, should insert new fee validity
		appointment = create_appointment(patient, practitioner, add_days(nowdate(), 5), invoice=1)
		invoiced = frappe.db.get_value("Patient Appointment", appointment.name, "invoiced")
		self.assertEqual(invoiced, 1)

		fee_validity = frappe.db.exists(
			"Fee Validity",
			{
				"patient": patient,
				"practitioner": practitioner,
				"reference_dt": "Patient Appointment",
				"reference_dn": appointment.name,
			},
		)
		self.assertTrue(fee_validity)
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "status"), "Active")

		# appointment should be invoiced as it is not within fee validity and insert new fee validity
		appointment = create_appointment(patient, practitioner, add_days(nowdate(), 13), invoice=1)
		invoiced = frappe.db.get_value("Patient Appointment", appointment.name, "invoiced")
		self.assertEqual(invoiced, 1)

		fee_validity = frappe.db.exists(
			"Fee Validity",
			{
				"patient": patient,
				"practitioner": practitioner,
				"reference_dt": "Patient Appointment",
				"reference_dn": appointment.name,
			},
		)
		self.assertTrue(fee_validity)
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "status"), "Active")

		# For first appointment cancel should cancel fee validity
		update_status(appointment.name, "Cancelled")
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "status"), "Cancelled")

	def test_practitioner_fee_validity(self):
		patient = "_Test Patient"
		practitioner = "_Test Healthcare Practitioner 2"
		item = "HLC-SI-001"

		frappe.db.set_single_value(
			"Healthcare Settings",
			{
				"enable_free_follow_ups": 1,
				"max_visits": 1,
				"valid_days": 7,
				"show_payment_popup": 1,
				"op_consulting_charge_item": item,
			},
		)

		frappe.db.set_value(
			"Healthcare Practitioner",
			practitioner,
			{"enable_free_follow_ups": 1, "max_visits": 2, "valid_days": 5},
		)

		# For first appointment, invoice is generated. First appointment not considered in fee validity
		appointment = create_appointment(patient, practitioner, nowdate())
		fee_validity = frappe.db.exists(
			"Fee Validity",
			{
				"patient": patient,
				"practitioner": practitioner,
				"reference_dt": "Patient Appointment",
				"reference_dn": appointment.name,
			},
		)
		invoiced = frappe.db.get_value("Patient Appointment", appointment.name, "invoiced")
		self.assertEqual(invoiced, 1)
		self.assertTrue(fee_validity)
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "status"), "Active")
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "max_visits"), 2)

		start_date, valid_till = frappe.db.get_value(
			"Fee Validity", fee_validity, ["start_date", "valid_till"]
		)
		self.assertEqual(date_diff(valid_till, start_date), 5)

	def test_encounter_billed_when_setting_disabled(self):
		"""Free follow ups must not apply to encounters until explicitly opted in"""
		patient, practitioner = self.enable_free_follow_ups(apply_on_encounters=0)

		first = create_encounter(patient, practitioner, submit=True)
		second = create_encounter(patient, practitioner, submit=True)

		self.assertFalse(
			frappe.db.exists("Fee Validity", {"reference_dt": "Patient Encounter"}),
			"Fee Validity created for an encounter while the setting is disabled",
		)
		for encounter in (first, second):
			self.assertIn(encounter.name, self.encounters_to_invoice(patient))

	def test_fee_validity_for_encounter(self):
		patient, practitioner = self.enable_free_follow_ups()

		# first encounter is billed and starts the validity
		first = create_encounter(patient, practitioner, submit=True)
		fee_validity = frappe.db.exists(
			"Fee Validity", {"reference_dt": "Patient Encounter", "reference_dn": first.name}
		)
		self.assertTrue(fee_validity)
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "status"), "Active")
		self.assertIn(first.name, self.encounters_to_invoice(patient))

		# second encounter is a free follow up, so it is not billed
		second = create_encounter(patient, practitioner, submit=True)
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "visited"), 1)
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "status"), "Completed")
		self.assertNotIn(second.name, self.encounters_to_invoice(patient))

		# max visits are used up, so the third encounter is billed and starts a new validity
		third = create_encounter(patient, practitioner, submit=True)
		self.assertIn(third.name, self.encounters_to_invoice(patient))
		self.assertTrue(
			frappe.db.exists(
				"Fee Validity", {"reference_dt": "Patient Encounter", "reference_dn": third.name}
			)
		)

	def test_fee_validity_shared_between_appointment_and_encounter(self):
		patient, practitioner = self.enable_free_follow_ups()

		appointment = create_appointment(patient, practitioner, nowdate())
		fee_validity = frappe.db.exists(
			"Fee Validity", {"reference_dt": "Patient Appointment", "reference_dn": appointment.name}
		)
		self.assertTrue(fee_validity)

		# the walk in encounter consumes the visit the appointment paid for
		encounter = create_encounter(patient, practitioner, submit=True)
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "visited"), 1)
		self.assertNotIn(encounter.name, self.encounters_to_invoice(patient))

	def test_encounter_with_appointment_ignored(self):
		"""An encounter booked through an appointment is counted on the appointment only"""
		patient, practitioner = self.enable_free_follow_ups()

		create_appointment(patient, practitioner, nowdate())
		appointment = create_appointment(patient, practitioner, add_days(nowdate(), 1))
		fee_validity = frappe.db.get_value(
			"Fee Validity", {"patient": patient, "practitioner": practitioner}, "name"
		)
		visited = frappe.db.get_value("Fee Validity", fee_validity, "visited")

		create_encounter(patient, practitioner, submit=True, appointment=appointment.name)

		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "visited"), visited)

	def test_cancel_encounter_restores_visit(self):
		patient, practitioner = self.enable_free_follow_ups()

		create_encounter(patient, practitioner, submit=True)
		encounter = create_encounter(patient, practitioner, submit=True)
		fee_validity = frappe.db.get_value(
			"Fee Validity", {"patient": patient, "practitioner": practitioner}, "name"
		)
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "visited"), 1)

		encounter.cancel()

		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "visited"), 0)
		self.assertFalse(
			frappe.db.exists(
				"Fee Validity Reference",
				{"reference_dt": "Patient Encounter", "reference_dn": encounter.name},
			)
		)

	def enable_free_follow_ups(self, apply_on_encounters=1, max_visits=1, valid_days=7):
		patient = "_Test Patient"
		practitioner = "_Test Healthcare Practitioner 2"

		# another suite may have left this shared patient flagged as admitted
		frappe.db.set_value("Patient", patient, {"inpatient_record": None, "inpatient_status": None})

		# set directly: saving the document reruns validate, whose set_default calls clear every cache
		frappe.db.set_single_value(
			"Healthcare Settings",
			{
				"enable_free_follow_ups": 1,
				"apply_free_follow_ups_on_encounters": apply_on_encounters,
				"max_visits": max_visits,
				"valid_days": valid_days,
				"show_payment_popup": 1,
				"op_consulting_charge_item": "HLC-SI-001",
			},
		)

		return patient, practitioner

	def encounters_to_invoice(self, patient):
		patient = frappe.get_doc("Patient", patient)
		return [
			item["reference_name"]
			for item in get_encounters_to_invoice(patient, "_Test Company")
			if item["reference_type"] == "Patient Encounter"
		]

	def test_expired_validity_status_is_updated(self):
		patient, practitioner = self.enable_free_follow_ups()
		encounter = create_encounter(patient, practitioner, submit=True)
		fee_validity = self.get_fee_validity(patient, practitioner)

		frappe.db.set_value("Fee Validity", fee_validity, "valid_till", add_days(nowdate(), -1))
		update_validity_status()

		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "status"), "Expired")
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "reference_dn"), encounter.name)

	def test_daily_job_leaves_a_validity_still_in_date_alone(self):
		patient, practitioner = self.enable_free_follow_ups()
		create_encounter(patient, practitioner, submit=True)
		fee_validity = self.get_fee_validity(patient, practitioner)
		modified = frappe.db.get_value("Fee Validity", fee_validity, "modified")

		update_validity_status()

		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "status"), "Active")
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "modified"), modified)

	def test_create_fee_validity_skipped_when_one_is_active(self):
		patient, practitioner = self.enable_free_follow_ups()
		encounter = create_encounter(patient, practitioner, submit=True)

		self.assertIsNone(create_fee_validity(encounter))

	def test_check_fee_validity_accepts_serialized_visit(self):
		patient, practitioner = self.enable_free_follow_ups()
		encounter = create_encounter(patient, practitioner, submit=True)

		fee_validity = check_fee_validity(frappe.as_json(encounter.as_dict()))

		self.assertEqual(fee_validity.reference_dn, encounter.name)

	def test_check_fee_validity_when_free_follow_ups_disabled(self):
		patient, practitioner = self.enable_free_follow_ups(apply_on_encounters=0)
		encounter = create_encounter(patient, practitioner, submit=True)

		self.assertIsNone(check_fee_validity(encounter))

	def test_check_fee_validity_for_unsaved_visit(self):
		patient, practitioner = self.enable_free_follow_ups()

		encounter = frappe.new_doc("Patient Encounter")
		encounter.patient = patient
		encounter.practitioner = practitioner
		encounter.encounter_date = nowdate()

		self.assertIsNone(check_fee_validity(encounter))

	def test_reschedule_invoiced_visit_shifts_validity(self):
		patient, practitioner = self.enable_free_follow_ups()
		appointment = create_appointment(patient, practitioner, nowdate(), invoice=1)
		fee_validity = self.get_fee_validity(patient, practitioner)

		new_date = add_days(nowdate(), 2)
		appointment.db_set("appointment_date", new_date)
		appointment.reload()
		manage_fee_validity(appointment)

		start_date, valid_till = frappe.db.get_value(
			"Fee Validity", fee_validity, ["start_date", "valid_till"]
		)
		self.assertEqual(start_date, getdate(new_date))
		self.assertEqual(date_diff(valid_till, start_date), 7)

	def test_holidays_do_not_use_up_the_valid_days(self):
		if "hrms" not in frappe.get_installed_apps():
			self.skipTest("HRMS is not installed")

		_patient, practitioner = self.enable_free_follow_ups()
		frappe.db.set_value("Healthcare Practitioner", practitioner, "employee", ROSTER_EMPLOYEE)
		valid_days = frappe.db.get_single_value("Healthcare Settings", "valid_days")
		frappe.db.set_single_value("Healthcare Settings", "exclude_holidays_from_validity", 1)

		start_date = add_days(TEST_TIME, -1)  # the day before the roster test holiday
		self.assertEqual(
			calculate_valid_till(getdate(start_date), valid_days, practitioner),
			getdate(add_days(start_date, valid_days + 1)),
		)

		frappe.db.set_single_value("Healthcare Settings", "exclude_holidays_from_validity", 0)
		self.assertEqual(
			calculate_valid_till(getdate(start_date), valid_days, practitioner),
			getdate(add_days(start_date, valid_days)),
		)

	def test_holidays_found_through_the_practitioner_user(self):
		if "hrms" not in frappe.get_installed_apps():
			self.skipTest("HRMS is not installed")

		_patient, practitioner = self.enable_free_follow_ups()
		user_id = frappe.db.get_value("Employee", ROSTER_EMPLOYEE, "user_id")
		frappe.db.set_value("Healthcare Practitioner", practitioner, {"employee": None, "user_id": user_id})
		frappe.db.set_single_value("Healthcare Settings", "exclude_holidays_from_validity", 1)

		start_date = getdate(add_days(TEST_TIME, -1))
		self.assertEqual(calculate_valid_till(start_date, 7, practitioner), add_days(start_date, 8))

	def test_company_holiday_list_replaces_the_employee_list(self):
		if "hrms" not in frappe.get_installed_apps():
			self.skipTest("HRMS is not installed")

		_patient, practitioner = self.enable_free_follow_ups()
		frappe.db.set_value("Healthcare Practitioner", practitioner, "employee", ROSTER_EMPLOYEE)
		frappe.db.set_single_value(
			"Healthcare Settings", {"exclude_holidays_from_validity": 1, "use_company_holiday_list": 1}
		)
		start_date = getdate(add_days(TEST_TIME, -1))

		frappe.db.set_value("Company", "_Test Company", "default_holiday_list", None)
		self.assertEqual(calculate_valid_till(start_date, 7, practitioner), add_days(start_date, 7))

		frappe.db.set_value("Company", "_Test Company", "default_holiday_list", ROSTER_HOLIDAYS)
		self.assertEqual(calculate_valid_till(start_date, 7, practitioner), add_days(start_date, 8))

	def test_reschedule_uses_practitioner_valid_days(self):
		patient, practitioner = self.enable_free_follow_ups()
		frappe.db.set_value(
			"Healthcare Practitioner",
			practitioner,
			{"enable_free_follow_ups": 1, "max_visits": 2, "valid_days": 5},
		)
		appointment = create_appointment(patient, practitioner, nowdate(), invoice=1)
		fee_validity = self.get_fee_validity(patient, practitioner)

		new_date = add_days(nowdate(), 2)
		appointment.db_set("appointment_date", new_date)
		appointment.reload()
		manage_fee_validity(appointment)

		start_date, valid_till = frappe.db.get_value(
			"Fee Validity", fee_validity, ["start_date", "valid_till"]
		)
		self.assertEqual(start_date, getdate(new_date))
		self.assertEqual(date_diff(valid_till, start_date), 5)

	def test_visit_not_counted_again_when_validity_is_completed(self):
		patient, practitioner = self.enable_free_follow_ups()
		create_appointment(patient, practitioner, nowdate())
		follow_up = create_appointment(patient, practitioner, add_days(nowdate(), 1))
		fee_validity = self.get_fee_validity(patient, practitioner)

		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "status"), "Completed")

		self.assertIsNone(manage_fee_validity(follow_up))
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "visited"), 1)

	def test_reschedule_outside_validity_releases_visit(self):
		patient, practitioner = self.enable_free_follow_ups(max_visits=2)
		create_appointment(patient, practitioner, nowdate())
		follow_up = create_appointment(patient, practitioner, add_days(nowdate(), 1))
		fee_validity = self.get_fee_validity(patient, practitioner)
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "visited"), 1)

		follow_up.db_set("appointment_date", add_days(nowdate(), 30))
		follow_up.reload()
		manage_fee_validity(follow_up)

		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "visited"), 0)
		self.assertFalse(
			frappe.db.exists(
				"Fee Validity Reference",
				{"reference_dt": "Patient Appointment", "reference_dn": follow_up.name},
			)
		)

	def test_get_fee_validity_returns_none_for_unknown_visit(self):
		self.assertIsNone(get_fee_validity(None, nowdate()))
		self.assertIsNone(get_fee_validity("HLC-ENC-MISSING", nowdate(), reference_dt="Patient Encounter"))

	def get_fee_validity(self, patient, practitioner):
		return frappe.db.get_value("Fee Validity", {"patient": patient, "practitioner": practitioner}, "name")

	def test_invoiced_visit_keeps_validity_dates_when_not_rescheduled(self):
		patient, practitioner = self.enable_free_follow_ups()
		appointment = create_appointment(patient, practitioner, nowdate(), invoice=1)
		fee_validity = self.get_fee_validity(patient, practitioner)
		dates = frappe.db.get_value("Fee Validity", fee_validity, ["start_date", "valid_till"])

		appointment.reload()
		manage_fee_validity(appointment)

		self.assertEqual(
			frappe.db.get_value("Fee Validity", fee_validity, ["start_date", "valid_till"]), dates
		)

	def test_released_visit_does_not_drive_the_counter_negative(self):
		patient, practitioner = self.enable_free_follow_ups(max_visits=2)
		create_appointment(patient, practitioner, nowdate())
		follow_up = create_appointment(patient, practitioner, add_days(nowdate(), 1))
		fee_validity = self.get_fee_validity(patient, practitioner)

		# the reference row is left behind with a counter that is already spent
		frappe.db.set_value("Fee Validity", fee_validity, "visited", 0)

		follow_up.db_set("appointment_date", add_days(nowdate(), 30))
		follow_up.reload()
		manage_fee_validity(follow_up)

		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "visited"), 0)
		self.assertFalse(
			frappe.db.exists(
				"Fee Validity Reference",
				{"reference_dt": "Patient Appointment", "reference_dn": follow_up.name},
			)
		)

	def test_encounter_validity_is_consumed_by_appointment(self):
		"""A validity started by a walk in encounter must cover a later appointment"""
		patient, practitioner = self.enable_free_follow_ups()
		encounter = create_encounter(patient, practitioner, submit=True)
		fee_validity = self.get_fee_validity(patient, practitioner)
		self.assertEqual(
			frappe.db.get_value("Fee Validity", fee_validity, "reference_dt"), "Patient Encounter"
		)

		appointment = create_appointment(patient, practitioner, add_days(nowdate(), 1))

		self.assertEqual(frappe.db.get_value("Patient Appointment", appointment.name, "invoiced"), 0)
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "visited"), 1)
		self.assertTrue(
			frappe.db.exists(
				"Fee Validity Reference",
				{
					"parent": fee_validity,
					"reference_dt": "Patient Appointment",
					"reference_dn": appointment.name,
				},
			)
		)
		self.assertIn(encounter.name, self.encounters_to_invoice(patient))

	def test_visits_share_one_pool_across_doctypes(self):
		"""Appointments and encounters draw from the same max_visits budget"""
		patient, practitioner = self.enable_free_follow_ups(max_visits=2)
		create_encounter(patient, practitioner, submit=True)
		fee_validity = self.get_fee_validity(patient, practitioner)

		appointment = create_appointment(patient, practitioner, add_days(nowdate(), 1))
		self.assertEqual(frappe.db.get_value("Patient Appointment", appointment.name, "invoiced"), 0)
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "visited"), 1)

		free_encounter = create_encounter(patient, practitioner, submit=True)
		self.assertNotIn(free_encounter.name, self.encounters_to_invoice(patient))
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "visited"), 2)
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "status"), "Completed")

		# the budget is spent, so the next visit of either kind is billed again
		billed = create_appointment(patient, practitioner, add_days(nowdate(), 2), invoice=1)
		self.assertEqual(frappe.db.get_value("Patient Appointment", billed.name, "invoiced"), 1)

	def test_only_one_active_validity_per_patient_and_practitioner(self):
		"""A visit before an active validity must not open a second, overlapping one"""
		patient, practitioner = self.enable_free_follow_ups(max_visits=4, valid_days=30)

		# the appointment is booked for tomorrow, so its validity starts tomorrow
		appointment = create_appointment(patient, practitioner, add_days(nowdate(), 1))
		fee_validity = self.get_fee_validity(patient, practitioner)
		self.assertEqual(
			frappe.db.get_value("Fee Validity", fee_validity, "start_date"), getdate(add_days(nowdate(), 1))
		)

		# an encounter recorded today falls before that start date
		encounter = create_encounter(patient, practitioner, submit=True)

		validities = frappe.get_all(
			"Fee Validity", {"patient": patient, "practitioner": practitioner, "status": "Active"}
		)
		self.assertEqual(len(validities), 1)
		self.assertEqual(validities[0].name, fee_validity)
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "reference_dn"), appointment.name)

		# it consumes the one validity rather than being billed for nothing
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "visited"), 1)
		self.assertNotIn(encounter.name, self.encounters_to_invoice(patient))

		# and the window stretches back to cover it
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "start_date"), getdate(nowdate()))

	def test_inpatient_encounter_is_left_out_of_fee_validity(self):
		patient, practitioner = self.enable_free_follow_ups()
		inpatient_record = self.admit(patient)

		create_encounter(patient, practitioner, submit=True, inpatient_record=inpatient_record)

		self.assertFalse(frappe.db.exists("Fee Validity", {"patient": patient, "practitioner": practitioner}))

	def test_inpatient_appointment_is_left_out_of_fee_validity(self):
		patient, practitioner = self.enable_free_follow_ups()
		self.admit(patient)

		create_appointment(patient, practitioner, nowdate())

		self.assertFalse(frappe.db.exists("Fee Validity", {"patient": patient, "practitioner": practitioner}))

	def test_inpatient_encounter_does_not_consume_an_active_validity(self):
		patient, practitioner = self.enable_free_follow_ups(max_visits=4)
		create_encounter(patient, practitioner, submit=True)
		fee_validity = self.get_fee_validity(patient, practitioner)

		inpatient_record = self.admit(patient)
		inpatient_encounter = create_encounter(
			patient, practitioner, submit=True, inpatient_record=inpatient_record
		)

		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "visited"), 0)
		self.assertFalse(
			frappe.db.exists(
				"Fee Validity Reference",
				{"reference_dt": "Patient Encounter", "reference_dn": inpatient_encounter.name},
			)
		)

	def admit(self, patient):
		inpatient_record = create_inpatient(patient)
		inpatient_record.expected_length_of_stay = 0
		inpatient_record.save(ignore_permissions=True)
		admit_patient(inpatient_record, get_healthcare_service_unit(), now_datetime())
		self.addCleanup(
			frappe.db.set_value,
			"Patient",
			patient,
			{"inpatient_record": None, "inpatient_status": None},
		)
		return inpatient_record.name

	def test_cancel_source_encounter_cancels_its_validity(self):
		patient, practitioner = self.enable_free_follow_ups()
		encounter = create_encounter(patient, practitioner, submit=True)
		fee_validity = self.get_fee_validity(patient, practitioner)
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "status"), "Active")

		encounter.cancel()

		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "status"), "Cancelled")

		# the cancelled validity must not block the next one
		create_encounter(patient, practitioner, submit=True)
		active = frappe.get_all(
			"Fee Validity", {"patient": patient, "practitioner": practitioner, "status": "Active"}
		)
		self.assertEqual(len(active), 1)
		self.assertNotEqual(active[0].name, fee_validity)

	def test_cannot_cancel_a_visit_whose_free_visits_were_taken(self):
		patient, practitioner = self.enable_free_follow_ups(max_visits=4)
		source = create_encounter(patient, practitioner, submit=True)
		follow_up = create_encounter(patient, practitioner, submit=True)
		fee_validity = self.get_fee_validity(patient, practitioner)
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "visited"), 1)

		self.assertRaises(frappe.ValidationError, source.cancel)
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "status"), "Active")
		self.assertEqual(frappe.db.get_value("Patient Encounter", source.name, "docstatus"), 1)

		# giving the free visit back releases the source
		follow_up.reload()
		follow_up.cancel()
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "visited"), 0)

		source.reload()
		source.cancel()
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "status"), "Cancelled")

	def test_encounter_validity_period_and_expiry(self):
		patient, practitioner = self.enable_free_follow_ups(max_visits=4, valid_days=7)
		create_encounter(patient, practitioner, submit=True, encounter_date=nowdate())
		fee_validity = self.get_fee_validity(patient, practitioner)

		start_date, valid_till = frappe.db.get_value(
			"Fee Validity", fee_validity, ["start_date", "valid_till"]
		)
		self.assertEqual(start_date, getdate(nowdate()))
		self.assertEqual(date_diff(valid_till, start_date), 7)

		# inside the window the encounter is free
		inside = create_encounter(patient, practitioner, submit=True, encounter_date=add_days(nowdate(), 4))
		self.assertNotIn(inside.name, self.encounters_to_invoice(patient))
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "visited"), 1)

		# past valid_till it is billed and opens its own validity
		outside = create_encounter(patient, practitioner, submit=True, encounter_date=add_days(nowdate(), 10))
		self.assertIn(outside.name, self.encounters_to_invoice(patient))
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "visited"), 1)
		self.assertTrue(
			frappe.db.exists(
				"Fee Validity", {"reference_dt": "Patient Encounter", "reference_dn": outside.name}
			)
		)

	def test_a_visit_on_the_last_valid_day_is_free_and_the_next_day_is_billed(self):
		patient, practitioner = self.enable_free_follow_ups(max_visits=4, valid_days=7)
		create_encounter(patient, practitioner, submit=True, encounter_date=nowdate())

		last_day = create_encounter(patient, practitioner, submit=True, encounter_date=add_days(nowdate(), 7))
		day_after = create_encounter(
			patient, practitioner, submit=True, encounter_date=add_days(nowdate(), 8)
		)

		self.assertNotIn(last_day.name, self.encounters_to_invoice(patient))
		self.assertIn(day_after.name, self.encounters_to_invoice(patient))

	def test_a_validity_stays_active_through_its_last_day(self):
		patient, practitioner = self.enable_free_follow_ups(max_visits=4, valid_days=7)
		create_encounter(patient, practitioner, submit=True)
		fee_validity = frappe.get_doc("Fee Validity", self.get_fee_validity(patient, practitioner))

		with freeze_time(f"{fee_validity.valid_till} 23:59:00"):
			fee_validity.update_status()
			self.assertEqual(fee_validity.status, "Active")
		with freeze_time(f"{add_days(fee_validity.valid_till, 1)} 00:01:00"):
			fee_validity.update_status()
			self.assertEqual(fee_validity.status, "Expired")

	def used_up_validity(self):
		patient, practitioner = self.enable_free_follow_ups(max_visits=1, valid_days=7)
		create_encounter(patient, practitioner, submit=True)
		follow_up = create_encounter(patient, practitioner, submit=True)
		fee_validity = frappe.get_doc("Fee Validity", self.get_fee_validity(patient, practitioner))
		self.assertEqual(fee_validity.status, "Completed")
		return fee_validity, follow_up

	def test_a_used_up_validity_stays_completed_after_its_last_day(self):
		fee_validity, _follow_up = self.used_up_validity()

		with freeze_time(f"{add_days(fee_validity.valid_till, 1)} 00:01:00"):
			fee_validity.update_status()
			self.assertEqual(fee_validity.status, "Completed")

	def test_daily_job_leaves_a_used_up_validity_alone(self):
		fee_validity, _follow_up = self.used_up_validity()
		frappe.db.set_value("Fee Validity", fee_validity.name, "valid_till", add_days(nowdate(), -1))
		modified = frappe.db.get_value("Fee Validity", fee_validity.name, "modified")

		update_validity_status()

		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity.name, "status"), "Completed")
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity.name, "modified"), modified)

	def test_cancelling_the_follow_up_reopens_a_used_up_validity(self):
		fee_validity, follow_up = self.used_up_validity()

		follow_up.cancel()
		fee_validity.reload()
		self.assertEqual(fee_validity.status, "Active")

		with freeze_time(f"{add_days(fee_validity.valid_till, 1)} 00:01:00"):
			fee_validity.update_status()
			self.assertEqual(fee_validity.status, "Expired")

	def test_a_validity_with_no_visits_set_is_not_used_up(self):
		patient, practitioner = self.enable_free_follow_ups(max_visits=4, valid_days=7)
		create_encounter(patient, practitioner, submit=True)
		fee_validity = frappe.get_doc("Fee Validity", self.get_fee_validity(patient, practitioner))
		fee_validity.max_visits = 0

		fee_validity.update_status()
		self.assertEqual(fee_validity.status, "Active")

	def expired_copy(self, fee_validity, visited, max_visits):
		copy = frappe.copy_doc(fee_validity)
		copy.insert()
		frappe.db.set_value(
			"Fee Validity", copy.name, {"status": "Expired", "visited": visited, "max_visits": max_visits}
		)
		return copy.name

	def test_patch_relabels_only_used_up_expired_validities(self):
		fee_validity, _follow_up = self.used_up_validity()
		used_up = self.expired_copy(fee_validity, visited=1, max_visits=1)
		visits_left = self.expired_copy(fee_validity, visited=0, max_visits=1)
		no_visits_set = self.expired_copy(fee_validity, visited=0, max_visits=0)

		set_used_up_fee_validity_completed.execute()
		set_used_up_fee_validity_completed.execute()

		self.assertEqual(frappe.db.get_value("Fee Validity", used_up, "status"), "Completed")
		self.assertEqual(frappe.db.get_value("Fee Validity", visits_left, "status"), "Expired")
		self.assertEqual(frappe.db.get_value("Fee Validity", no_visits_set, "status"), "Expired")

	def test_encounter_uses_practitioner_validity_period(self):
		patient, practitioner = self.enable_free_follow_ups(max_visits=1, valid_days=7)
		frappe.db.set_value(
			"Healthcare Practitioner",
			practitioner,
			{"enable_free_follow_ups": 1, "max_visits": 3, "valid_days": 5},
		)

		create_encounter(patient, practitioner, submit=True)
		fee_validity = self.get_fee_validity(patient, practitioner)

		start_date, valid_till, max_visits = frappe.db.get_value(
			"Fee Validity", fee_validity, ["start_date", "valid_till", "max_visits"]
		)
		self.assertEqual(max_visits, 3)
		self.assertEqual(date_diff(valid_till, start_date), 5)

	def test_backdated_visit_opens_its_own_validity(self):
		"""A validity must not stretch back to a visit made before it existed"""
		patient, practitioner = self.enable_free_follow_ups(max_visits=4, valid_days=30)
		create_encounter(patient, practitioner, submit=True)
		fee_validity = self.get_fee_validity(patient, practitioner)

		backdated = create_encounter(
			patient, practitioner, submit=True, encounter_date=add_days(nowdate(), -60)
		)

		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "visited"), 0)
		self.assertTrue(
			frappe.db.exists(
				"Fee Validity", {"reference_dt": "Patient Encounter", "reference_dn": backdated.name}
			)
		)

	def test_amended_encounter_opens_a_new_validity(self):
		patient, practitioner = self.enable_free_follow_ups()
		encounter = create_encounter(patient, practitioner, submit=True)
		fee_validity = self.get_fee_validity(patient, practitioner)

		encounter.cancel()
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "status"), "Cancelled")

		amended = frappe.copy_doc(encounter)
		amended.amended_from = encounter.name
		amended.docstatus = 0
		amended.save()
		amended.submit()

		active = frappe.get_all(
			"Fee Validity", {"patient": patient, "practitioner": practitioner, "status": "Active"}
		)
		self.assertEqual(len(active), 1)
		self.assertNotEqual(active[0].name, fee_validity)
		self.assertEqual(frappe.db.get_value("Fee Validity", active[0].name, "reference_dn"), amended.name)

	def test_encounter_validity_records_its_sales_invoice(self):
		patient, practitioner = self.enable_free_follow_ups()
		encounter = create_encounter(patient, practitioner, submit=True)
		fee_validity = self.get_fee_validity(patient, practitioner)

		# the encounter is invoiced after it is submitted, so the validity starts without one
		self.assertFalse(frappe.db.get_value("Fee Validity", fee_validity, "sales_invoice_ref"))

		sales_invoice = self.invoice_encounter(encounter)
		self.assertEqual(
			frappe.db.get_value("Fee Validity", fee_validity, "sales_invoice_ref"), sales_invoice.name
		)

		sales_invoice.cancel()
		self.assertFalse(frappe.db.get_value("Fee Validity", fee_validity, "sales_invoice_ref"))

	def invoice_encounter(self, encounter):
		sales_invoice = frappe.new_doc("Sales Invoice")
		sales_invoice.patient = encounter.patient
		sales_invoice.customer = frappe.db.get_value("Patient", encounter.patient, "customer")
		sales_invoice.due_date = getdate()
		sales_invoice.company = "_Test Company"
		sales_invoice.debit_to = get_receivable_account("_Test Company")
		sales_invoice.append(
			"items",
			{
				"item_code": "HLC-SI-001",
				"qty": 1,
				"uom": "Nos",
				"conversion_factor": 1,
				"income_account": get_income_account(None, "_Test Company"),
				"rate": 300,
				"amount": 300,
				"reference_dt": "Patient Encounter",
				"reference_dn": encounter.name,
			},
		)
		sales_invoice.set_missing_values()
		sales_invoice.submit()
		return sales_invoice

	def test_invoicing_an_encounter_never_opens_a_validity(self):
		"""The invoice only stamps a validity that already exists, it never creates one"""
		patient, practitioner = self.enable_free_follow_ups(apply_on_encounters=0)
		encounter = create_encounter(patient, practitioner, submit=True)
		reference = {"reference_dt": "Patient Encounter", "reference_dn": encounter.name}
		self.assertFalse(frappe.db.exists("Fee Validity", reference))

		self.invoice_encounter(encounter)

		self.assertFalse(frappe.db.exists("Fee Validity", reference))

	def test_validity_records_the_department_of_the_visit_that_opened_it(self):
		"""Exports and consumers read medical_department, so both doctypes must fill it"""
		patient, practitioner = self.enable_free_follow_ups(max_visits=1, valid_days=7)

		appointment = create_appointment(patient, practitioner, nowdate())
		self.assertTrue(appointment.department)
		self.assertEqual(self.validity_department(patient, practitioner), appointment.department)

		frappe.db.delete("Fee Validity")
		encounter = create_encounter(patient, practitioner, submit=True)
		self.assertTrue(encounter.medical_department)
		self.assertEqual(self.validity_department(patient, practitioner), encounter.medical_department)

	def validity_department(self, patient, practitioner):
		return frappe.db.get_value(
			"Fee Validity", self.get_fee_validity(patient, practitioner), "medical_department"
		)

	def test_get_fee_validity_rejects_a_doctype_that_is_not_a_visit(self):
		self.assertRaises(
			frappe.ValidationError, get_fee_validity, "Administrator", nowdate(), reference_dt="User"
		)

	def test_get_fee_validity_requires_read_access_to_the_visit(self):
		"""Knowing an inaccessible visit's name must not reveal its validity"""
		patient, practitioner = self.enable_free_follow_ups()
		appointment = create_appointment(patient, practitioner, nowdate())

		with self.set_user("test3@example.com"):
			self.assertRaises(
				frappe.PermissionError, get_fee_validity, appointment.name, appointment.appointment_date
			)

	def test_check_fee_validity_requires_read_access_to_the_patient(self):
		"""A crafted unsaved visit naming any patient must not reveal that patient's validity"""
		patient, practitioner = self.enable_free_follow_ups()
		create_encounter(patient, practitioner, submit=True)
		crafted = frappe.as_json(
			{"doctype": "Patient Encounter", "patient": patient, "practitioner": practitioner, "__islocal": 1}
		)

		with self.set_user("test3@example.com"):
			self.assertRaises(frappe.PermissionError, check_fee_validity, crafted)
