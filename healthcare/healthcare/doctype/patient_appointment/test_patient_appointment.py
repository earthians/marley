# Copyright (c) 2015, ESS LLP and Contributors
# See license.txt


import datetime
import json
from unittest.mock import patch

import frappe
from frappe.tests.classes.context_managers import freeze_time
from frappe.utils import add_days, add_to_date, flt, get_time, getdate, now_datetime, nowdate, nowtime

from erpnext.accounts.doctype.pos_profile.test_pos_profile import make_pos_profile

from healthcare.healthcare.doctype.patient_appointment.patient_appointment import (
	check_in_appointment,
	check_is_new_patient,
	check_payment_reqd,
	get_availability_data,
	get_events,
	get_procedure_prescribed,
	invoice_appointment,
	make_encounter,
	send_appointment_reminder,
	update_appointment_status,
	update_status,
)
from healthcare.healthcare.doctype.service_request.service_request import make_clinical_procedure
from healthcare.healthcare.utils import (
	get_appointment_billing_item_and_rate,
	get_appointments_to_invoice,
	get_encounters_to_invoice,
)
from healthcare.tests.factories.encounters import create_encounter, create_encounter_from_appointment
from healthcare.tests.utils import TEST_TIME, HealthcareTestSuite


class TestPatientAppointment(HealthcareTestSuite):
	def setUp(self):
		super().setUp()
		frappe.db.delete("Patient Appointment")
		frappe.db.delete("Fee Validity")
		frappe.db.delete("Patient Encounter")
		make_pos_profile()
		frappe.db.delete("Practitioner Availability")

		self.patient = "_Test Patient"
		self.practitioner = "_Test Healthcare Practitioner 2"

	def test_calendar_event_spans_the_appointment(self):
		appointment = create_appointment(self.patient, self.practitioner, appointment_time="10:30:00")
		events = {event.name: event for event in get_events(nowdate(), nowdate())}

		start = datetime.datetime.combine(getdate(), datetime.time(10, 30))
		self.assertEqual(events[appointment.name].start, start)
		self.assertEqual(events[appointment.name].end, start + datetime.timedelta(minutes=15))

	def test_calendar_event_takes_the_appointment_type_color(self):
		appointment = create_appointment(
			self.patient, self.practitioner, appointment_type="_Test Colored Appointment Type"
		)
		events = {event.name: event for event in get_events(nowdate(), nowdate())}
		self.assertEqual(events[appointment.name].color, "#ff0000")

	def test_calendar_applies_list_and_dict_filters(self):
		appointment = create_appointment(self.patient, self.practitioner)
		other_practitioner = [["Patient Appointment", "practitioner", "!=", self.practitioner]]

		def event_names(filters):
			return [event.name for event in get_events(nowdate(), nowdate(), json.dumps(filters))]

		self.assertIn(appointment.name, event_names({"practitioner": self.practitioner}))
		self.assertIn(appointment.name, event_names({"practitioner": ["=", self.practitioner]}))
		self.assertNotIn(appointment.name, event_names(other_practitioner))

	def test_calendar_refuses_users_who_cannot_read_appointments(self):
		with self.set_user("test_user@marleyhealth.io"):
			with self.assertRaises(frappe.PermissionError):
				get_events(nowdate(), nowdate())

	def test_prescribed_procedures_skip_booked_ones(self):
		procedure = "_Test Procedure - Knee Surgery and Rehab"
		encounter = create_encounter(
			self.patient,
			self.practitioner,
			procedure_prescription=[
				{"procedure": procedure},
				{"procedure": procedure, "appointment_booked": 1},
			],
		)
		rows = [row for row in get_procedure_prescribed(self.patient) if row[2] == encounter.name]
		self.assertEqual([(row[1], row[3]) for row in rows], [(procedure, self.practitioner)])

	def test_weekday_availability_has_no_slots_on_a_day_it_skips(self):
		from healthcare.healthcare.doctype.patient_appointment.patient_appointment import (
			get_availability_slots,
		)

		weekdays = {day: 1 for day in ("monday", "tuesday", "wednesday", "thursday", "friday")}
		availability = frappe.get_doc(
			{
				"doctype": "Practitioner Availability",
				"type": "Available",
				"scope_type": "Healthcare Practitioner",
				"scope": self.practitioner,
				"status": "Active",
				"repeat": "Weekly",
				"start_date": "2027-06-14",
				"end_date": "2027-06-27",
				"start_time": "09:00:00",
				"end_time": "10:00:00",
				**weekdays,
			}
		).insert()
		availability.submit()
		practitioner = frappe.get_doc("Healthcare Practitioner", self.practitioner)

		friday = get_availability_slots(practitioner, getdate("2027-06-18"), "_Test Appointment Type")
		saturday = get_availability_slots(practitioner, getdate("2027-06-19"), "_Test Appointment Type")

		self.assertTrue(friday)
		self.assertEqual(saturday, [])

	def test_status(self):
		frappe.db.set_single_value("Healthcare Settings", "show_payment_popup", 0)
		appointment = create_appointment(self.patient, self.practitioner, nowdate())
		self.assertEqual(appointment.status, "Open")
		appointment = create_appointment(self.patient, self.practitioner, add_days(nowdate(), 2))
		self.assertEqual(appointment.status, "Scheduled")
		encounter = create_encounter_from_appointment(appointment)
		self.assertEqual(frappe.db.get_value("Patient Appointment", appointment.name, "status"), "Closed")
		encounter.cancel()
		self.assertEqual(frappe.db.get_value("Patient Appointment", appointment.name, "status"), "Open")

	def test_an_appointment_saves_after_its_type_default_duration_changes(self):
		booked = frappe.db.get_value("Appointment Type", "_Test Appointment Type", "default_duration")
		appointment = create_appointment(self.patient, self.practitioner, nowdate(), duration=booked)
		frappe.db.set_value("Appointment Type", "_Test Appointment Type", "default_duration", 45)

		appointment = frappe.get_doc("Patient Appointment", appointment.name)
		appointment.notes = "Moved to the front desk queue"
		appointment.save()

		self.assertEqual(appointment.duration, booked)

	def appointment_on(self, days_from_today, status, hour):
		"""An appointment moved to a day and status, as the days pass for it.
		Each gets its own hour, so they do not overlap when booked."""
		frappe.db.set_single_value("Healthcare Settings", "show_payment_popup", 0)
		appointment = create_appointment(
			self.patient, self.practitioner, nowdate(), appointment_time=f"{hour:02d}:00:00"
		)
		frappe.db.set_value(
			"Patient Appointment",
			appointment.name,
			{"appointment_date": add_days(nowdate(), days_from_today), "status": status},
		)
		return appointment.name

	def test_daily_status_job_moves_waiting_appointments_on(self):
		with freeze_time(TEST_TIME):
			missed = self.appointment_on(-1, "Scheduled", 9)
			due_today = self.appointment_on(0, "Scheduled", 10)
			ahead = self.appointment_on(3, "Open", 11)
			without_status = self.appointment_on(-1, None, 12)

			update_appointment_status()

		self.assertEqual(frappe.db.get_value("Patient Appointment", missed, "status"), "No Show")
		self.assertEqual(frappe.db.get_value("Patient Appointment", due_today, "status"), "Open")
		self.assertEqual(frappe.db.get_value("Patient Appointment", ahead, "status"), "Scheduled")
		self.assertEqual(frappe.db.get_value("Patient Appointment", without_status, "status"), "No Show")

	def test_daily_status_job_leaves_final_and_current_appointments_alone(self):
		with freeze_time(TEST_TIME):
			untouched = [
				self.appointment_on(-1, "Checked Out", 9),
				self.appointment_on(-1, "No Show", 10),
				self.appointment_on(0, "Open", 11),
				self.appointment_on(3, "Scheduled", 12),
			]
			modified = {
				name: frappe.db.get_value("Patient Appointment", name, "modified") for name in untouched
			}

		# later the same day, so a save would show in modified
		with freeze_time(add_to_date(TEST_TIME, hours=1)):
			update_appointment_status()

		for name in untouched:
			self.assertEqual(frappe.db.get_value("Patient Appointment", name, "modified"), modified[name])

	def test_check_in_appointment(self):
		frappe.db.set_single_value("Healthcare Settings", "show_payment_popup", 0)
		default_duration = frappe.db.get_value(
			"Appointment Type", "_Test Appointment Type", "default_duration"
		)
		appointment = create_appointment(
			self.patient, self.practitioner, nowdate(), duration=default_duration
		)
		self.assertEqual(appointment.status, "Open")

		check_in_appointment(appointment.name, practitioner=self.practitioner)
		appointment.reload()
		self.assertEqual(appointment.status, "Checked In")
		self.assertEqual(appointment.practitioner, self.practitioner)
		self.assertEqual(appointment.position_in_queue, 1)

	def test_check_in_past_no_show_appointment(self):
		frappe.db.set_single_value("Healthcare Settings", "show_payment_popup", 0)
		default_duration = frappe.db.get_value(
			"Appointment Type", "_Test Appointment Type", "default_duration"
		)
		appointment = create_appointment(
			self.patient, self.practitioner, add_days(nowdate(), -2), duration=default_duration
		)
		self.assertEqual(appointment.status, "No Show")

		check_in_appointment(appointment.name)
		appointment.reload()
		self.assertEqual(appointment.status, "Checked In")

	def test_cannot_check_in_cancelled_appointment(self):
		frappe.db.set_single_value("Healthcare Settings", "show_payment_popup", 0)
		appointment = create_appointment(self.patient, self.practitioner, nowdate())
		update_status(appointment.name, "Cancelled")
		self.assertRaises(frappe.ValidationError, check_in_appointment, appointment.name)

	def test_start_encounter(self):
		frappe.db.set_single_value("Healthcare Settings", "show_payment_popup", 1)
		appointment = create_appointment(self.patient, self.practitioner, add_days(nowdate(), 4), invoice=1)
		appointment.reload()
		self.assertEqual(appointment.invoiced, 1)
		encounter = make_encounter(appointment.name)
		self.assertTrue(encounter)
		self.assertEqual(encounter.company, appointment.company)
		self.assertEqual(encounter.practitioner, appointment.practitioner)
		self.assertEqual(encounter.patient, appointment.patient)
		# invoiced flag mapped from appointment
		self.assertEqual(
			encounter.invoiced, frappe.db.get_value("Patient Appointment", appointment.name, "invoiced")
		)

	def test_auto_invoicing(self):
		frappe.db.set_single_value("Healthcare Settings", "enable_free_follow_ups", 0)
		frappe.db.set_single_value("Healthcare Settings", "show_payment_popup", 0)
		appointment = create_appointment(self.patient, self.practitioner, nowdate())
		self.assertEqual(frappe.db.get_value("Patient Appointment", appointment.name, "invoiced"), 0)

		frappe.db.set_single_value("Healthcare Settings", "show_payment_popup", 1)
		appointment = create_appointment(self.patient, self.practitioner, add_days(nowdate(), 2), invoice=1)
		self.assertEqual(frappe.db.get_value("Patient Appointment", appointment.name, "invoiced"), 1)
		sales_invoice_name = frappe.db.get_value(
			"Sales Invoice Item", {"reference_dn": appointment.name}, "parent"
		)
		self.assertTrue(sales_invoice_name)
		self.assertEqual(
			frappe.db.get_value("Sales Invoice", sales_invoice_name, "company"), appointment.company
		)
		self.assertEqual(
			frappe.db.get_value("Sales Invoice", sales_invoice_name, "patient"), appointment.patient
		)
		self.assertEqual(
			frappe.db.get_value("Sales Invoice", sales_invoice_name, "paid_amount"), appointment.paid_amount
		)

	def test_auto_invoicing_with_discount_amount(self):
		frappe.db.set_single_value("Healthcare Settings", "enable_free_follow_ups", 0)
		frappe.db.set_single_value("Healthcare Settings", "show_payment_popup", 1)
		appointment = create_appointment(
			self.patient, self.practitioner, nowdate(), invoice=1, discount_amount=100
		)
		self.assertEqual(frappe.db.get_value("Patient Appointment", appointment.name, "invoiced"), 1)
		sales_invoice_name = frappe.db.get_value(
			"Sales Invoice Item", {"reference_dn": appointment.name}, "parent"
		)
		self.assertTrue(sales_invoice_name)
		self.assertEqual(
			frappe.db.get_value("Sales Invoice", sales_invoice_name, "company"),
			appointment.company,
		)
		self.assertEqual(
			frappe.db.get_value("Sales Invoice", sales_invoice_name, "patient"),
			appointment.patient,
		)
		self.assertEqual(
			frappe.db.get_value("Sales Invoice", sales_invoice_name, "paid_amount"),
			(appointment.paid_amount - 100),
		)

	def test_auto_invoicing_with_discount_percentage(self):
		frappe.db.set_single_value("Healthcare Settings", "enable_free_follow_ups", 0)
		frappe.db.set_single_value("Healthcare Settings", "show_payment_popup", 1)
		appointment = create_appointment(
			self.patient, self.practitioner, nowdate(), invoice=1, discount_percentage=10
		)
		self.assertEqual(frappe.db.get_value("Patient Appointment", appointment.name, "invoiced"), 1)
		sales_invoice_name = frappe.db.get_value(
			"Sales Invoice Item", {"reference_dn": appointment.name}, "parent"
		)
		self.assertTrue(sales_invoice_name)
		self.assertEqual(
			frappe.db.get_value("Sales Invoice", sales_invoice_name, "company"),
			appointment.company,
		)
		self.assertEqual(
			frappe.db.get_value("Sales Invoice", sales_invoice_name, "patient"),
			appointment.patient,
		)
		self.assertEqual(
			frappe.db.get_value("Sales Invoice", sales_invoice_name, "paid_amount"),
			(appointment.paid_amount - (appointment.paid_amount * (10 / 100))),
		)

	def test_auto_invoicing_based_on_practitioner_department(self):
		practitioner = "_Test Healthcare Practitioner 0"
		frappe.db.set_value(
			"Healthcare Practitioner",
			practitioner,
			{
				"department": "_Test Medical Department",
				"op_consulting_charge": 0,
				"inpatient_visit_charge": 0,
				"op_consulting_charge_item": "",
				"inpatient_visit_charge_item": "",
			},
		)
		medical_department = "_Test Medical Department"
		frappe.db.set_single_value("Healthcare Settings", "enable_free_follow_ups", 0)
		frappe.db.set_single_value("Healthcare Settings", "show_payment_popup", 1)

		appointment = create_appointment(
			self.patient,
			practitioner,
			add_days(nowdate(), 2),
			invoice=1,
			appointment_type="_Test Appointment Type with Items",
			department=medical_department,
		)
		appointment.reload()

		self.assertEqual(appointment.invoiced, 1)
		self.assertEqual(appointment.billing_item, "HLC-SI-001")
		self.assertEqual(appointment.paid_amount, 200)

		sales_invoice_name = frappe.db.get_value(
			"Sales Invoice Item", {"reference_dn": appointment.name}, "parent"
		)
		self.assertTrue(sales_invoice_name)
		self.assertEqual(
			frappe.db.get_value("Sales Invoice", sales_invoice_name, "paid_amount"), appointment.paid_amount
		)

	def make_free_appointment(self):
		frappe.db.set_value(
			"Healthcare Practitioner",
			self.practitioner,
			{"op_consulting_charge": 0, "op_consulting_charge_item": ""},
		)
		frappe.db.set_single_value("Healthcare Settings", "enable_free_follow_ups", 0)
		frappe.db.set_single_value("Healthcare Settings", "show_payment_popup", 1)
		return create_appointment(
			self.patient,
			self.practitioner,
			add_days(nowdate(), 2),
			appointment_type="_Test Appointment Type with Free Items",
		)

	def test_zero_charge_is_rejected_unless_zero_rate_billing_is_allowed(self):
		frappe.db.set_single_value("Healthcare Settings", "allow_zero_rate_billing", 0)

		self.assertRaises(frappe.ValidationError, self.make_free_appointment)

	def test_zero_rate_appointment_is_invoiced_at_zero(self):
		frappe.db.set_single_value("Healthcare Settings", "allow_zero_rate_billing", 1)

		appointment = self.make_free_appointment()
		appointment.reload()

		self.assertEqual(appointment.invoiced, 1)
		self.assertEqual(appointment.paid_amount, 0)
		invoice = frappe.get_doc("Sales Invoice", appointment.ref_sales_invoice)
		self.assertEqual(invoice.docstatus, 1)
		self.assertEqual(invoice.grand_total, 0)
		self.assertEqual(invoice.items[0].rate, 0)

	def test_zero_rate_invoice_is_cancelled_with_the_appointment(self):
		frappe.db.set_single_value("Healthcare Settings", "allow_zero_rate_billing", 1)
		appointment = self.make_free_appointment()

		update_status(appointment.name, "Cancelled")

		appointment.reload()
		self.assertEqual(appointment.status, "Cancelled")
		self.assertEqual(frappe.db.get_value("Sales Invoice", appointment.ref_sales_invoice, "docstatus"), 2)

	def test_unconfigured_practitioner_is_not_billed_at_zero(self):
		frappe.db.set_single_value("Healthcare Settings", "allow_zero_rate_billing", 1)
		frappe.db.set_value(
			"Healthcare Practitioner",
			self.practitioner,
			{"op_consulting_charge": 0, "op_consulting_charge_item": ""},
		)

		self.assertRaises(
			frappe.ValidationError,
			get_appointment_billing_item_and_rate,
			{
				"doctype": "Patient Appointment",
				"practitioner": self.practitioner,
				"appointment_type": "_Test Appointment Type",
				"department": "_Test Medical Department",
				"inpatient_record": None,
			},
		)

	def set_free_practitioner(self):
		frappe.db.set_value(
			"Healthcare Practitioner",
			self.practitioner,
			{"op_consulting_charge_item": "HLC-SI-001", "op_consulting_charge": 0},
		)
		frappe.db.set_single_value(
			"Healthcare Settings",
			{"allow_zero_rate_billing": 1, "enable_free_follow_ups": 0, "show_payment_popup": 0},
		)
		frappe.db.set_value("Patient", self.patient, {"inpatient_record": None, "inpatient_status": None})

	def test_invoicing_queue_lists_zero_rate_appointment(self):
		self.set_free_practitioner()
		appointment = create_appointment(self.patient, self.practitioner, add_days(nowdate(), 2))

		rows = get_appointments_to_invoice(frappe.get_doc("Patient", self.patient), "_Test Company")

		row = next(row for row in rows if row["reference_name"] == appointment.name)
		self.assertEqual(row["service"], "HLC-SI-001")
		self.assertEqual(row["rate"], 0)

	def test_invoicing_queue_lists_zero_rate_encounter(self):
		self.set_free_practitioner()
		encounter = create_encounter(self.patient, self.practitioner, submit=True)

		rows = get_encounters_to_invoice(frappe.get_doc("Patient", self.patient), "_Test Company")

		row = next(row for row in rows if row["reference_name"] == encounter.name)
		self.assertEqual(row["service"], "HLC-SI-001")
		self.assertEqual(row["rate"], 0)

	def test_appointment_type_without_inpatient_item_is_not_billed_at_zero(self):
		frappe.db.set_single_value(
			"Healthcare Settings",
			{"allow_zero_rate_billing": 1, "inpatient_visit_charge_item": "HLC-SI-002"},
		)
		frappe.db.set_value(
			"Healthcare Practitioner",
			self.practitioner,
			{"inpatient_visit_charge": 0, "inpatient_visit_charge_item": ""},
		)

		self.assertRaises(
			frappe.ValidationError,
			get_appointment_billing_item_and_rate,
			{
				"doctype": "Patient Appointment",
				"practitioner": self.practitioner,
				"appointment_type": "_Test Appointment Type with Free Items",
				"department": "_Test Medical Department",
				"inpatient_record": "_Test Inpatient Record",
			},
		)

	def test_zero_rate_encounter_is_listed_for_invoicing_at_zero(self):
		frappe.db.set_single_value("Healthcare Settings", "allow_zero_rate_billing", 1)
		details = get_appointment_billing_item_and_rate(
			{
				"doctype": "Patient Encounter",
				"practitioner": None,
				"appointment_type": "_Test Appointment Type with Free Items",
				"medical_department": "_Test Medical Department",
				"inpatient_record": None,
			}
		)

		self.assertEqual(details["service_item"], "HLC-SI-001")
		self.assertEqual(details["practitioner_charge"], 0)

	def test_auto_invoicing_based_on_department(self):
		frappe.db.set_single_value("Healthcare Settings", "enable_free_follow_ups", 1)
		frappe.db.set_single_value("Healthcare Settings", "show_payment_popup", 1)

		appointment = frappe.new_doc("Patient Appointment")
		appointment.patient = self.patient
		appointment.appointment_type = "_Test Appointment Type with Items for Department"
		appointment.department = "_Test Medical Department"
		appointment.appointment_date = add_days(nowdate(), 2)
		appointment.company = "_Test Company"

		appointment.save(ignore_permissions=True)
		if frappe.db.get_single_value("Healthcare Settings", "show_payment_popup"):
			invoice_appointment(appointment.name)
		appointment.reload()

		self.assertEqual(appointment.invoiced, 1)
		self.assertEqual(appointment.billing_item, "HLC-SI-001")
		self.assertEqual(appointment.paid_amount, 1000)

		sales_invoice_name = frappe.db.get_value(
			"Sales Invoice Item", {"reference_dn": appointment.name}, "parent"
		)
		self.assertTrue(sales_invoice_name)

	def test_auto_invoicing_based_on_service_unit(self):
		frappe.db.set_single_value("Healthcare Settings", "enable_free_follow_ups", 0)
		frappe.db.set_single_value("Healthcare Settings", "show_payment_popup", 1)

		service_unit_type = "_Test Service Unit Type - Appointments"
		service_unit = create_service_unit(
			service_unit_type=service_unit_type,
		)
		appointment = frappe.new_doc("Patient Appointment")
		appointment.patient = "_Test Patient"
		appointment.practitioner = "_Test Healthcare Practitioner 2"
		appointment.appointment_type = "_Test Appointment Type with Items for Service Unit"
		appointment.service_unit = service_unit
		appointment.appointment_date = add_days(nowdate(), 3)
		appointment.company = "_Test Company"

		appointment.save(ignore_permissions=True)
		if frappe.db.get_single_value("Healthcare Settings", "show_payment_popup"):
			invoice_appointment(appointment.name)
		appointment.reload()

		self.assertEqual(appointment.invoiced, 1)
		self.assertEqual(appointment.billing_item, "HLC-SI-001")
		self.assertEqual(appointment.paid_amount, 300)

		sales_invoice_name = frappe.db.get_value(
			"Sales Invoice Item", {"reference_dn": appointment.name}, "parent"
		)
		self.assertTrue(sales_invoice_name)

	def test_auto_invoicing_according_to_appointment_type_charge(self):
		frappe.db.set_value(
			"Healthcare Practitioner",
			self.practitioner,
			{
				"op_consulting_charge": 0,
				"inpatient_visit_charge": 0,
				"op_consulting_charge_item": "",
				"inpatient_visit_charge_item": "",
			},
		)
		frappe.db.set_single_value("Healthcare Settings", "enable_free_follow_ups", 0)
		frappe.db.set_single_value("Healthcare Settings", "show_payment_popup", 1)

		appointment = create_appointment(
			self.patient,
			self.practitioner,
			add_days(nowdate(), 2),
			invoice=1,
			appointment_type="_Test Appointment Type with Items",
		)
		appointment.reload()

		self.assertEqual(appointment.invoiced, 1)
		self.assertEqual(appointment.billing_item, "HLC-SI-001")
		self.assertEqual(appointment.paid_amount, 200)

		sales_invoice_name = frappe.db.get_value(
			"Sales Invoice Item", {"reference_dn": appointment.name}, "parent"
		)
		self.assertTrue(sales_invoice_name)

	def test_appointment_cancel(self):
		frappe.db.set_single_value("Healthcare Settings", "enable_free_follow_ups", 1)
		appointment = create_appointment(self.patient, self.practitioner, nowdate())
		fee_validity = frappe.db.get_value(
			"Fee Validity", {"patient": self.patient, "practitioner": self.practitioner}
		)
		# fee validity created
		self.assertTrue(fee_validity)

		# first follow up appointment
		appointment = create_appointment(self.patient, self.practitioner, add_days(nowdate(), 1))
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "visited"), 1)

		update_status(appointment.name, "Cancelled")
		# check fee validity updated
		self.assertEqual(frappe.db.get_value("Fee Validity", fee_validity, "visited"), 0)

		frappe.db.set_single_value("Healthcare Settings", "enable_free_follow_ups", 0)
		frappe.db.set_single_value("Healthcare Settings", "show_payment_popup", 1)
		appointment = create_appointment(self.patient, self.practitioner, add_days(nowdate(), 1), invoice=1)
		update_status(appointment.name, "Cancelled")
		# check invoice cancelled
		sales_invoice_name = frappe.db.get_value(
			"Sales Invoice Item", {"reference_dn": appointment.name}, "parent"
		)
		self.assertEqual(frappe.db.get_value("Sales Invoice", sales_invoice_name, "status"), "Cancelled")

	def test_department_appointment_cancel_with_fee_validity_setting_on(self):
		frappe.db.set_single_value("Healthcare Settings", "enable_free_follow_ups", 1)
		appointment_type = frappe.get_doc(
			"Appointment Type", "_Test Appointment Type with Items for Department"
		)
		appointment = create_appointment(
			patient=self.patient,
			department="_Test Medical Department",
			appointment_for="Department",
			appointment_type=appointment_type.name,
		)

		update_status(appointment.name, "Cancelled")
		appointment.reload()
		self.assertTrue(appointment.status, "Cancelled")

	def test_appointment_booking_for_admission_service_unit(self):
		from healthcare.healthcare.doctype.inpatient_record.inpatient_record import (
			admit_patient,
			discharge_patient,
			schedule_discharge,
		)
		from healthcare.healthcare.doctype.inpatient_record.test_inpatient_record import (
			create_inpatient,
			get_healthcare_service_unit,
		)
		from healthcare.tests.factories.inpatient import mark_invoiced_inpatient_occupancy

		frappe.db.set_single_value("Healthcare Settings", "show_payment_popup", 1)
		frappe.db.delete("Inpatient Record")
		patient = "_Test Patient"
		practitioner = "_Test Healthcare Practitioner 2"
		# Schedule Admission
		ip_record = create_inpatient(patient)
		ip_record.expected_length_of_stay = 0
		ip_record.save(ignore_permissions=True)

		# Admit
		service_unit = get_healthcare_service_unit()
		admit_patient(ip_record, service_unit, now_datetime())

		appointment = create_appointment(
			patient, practitioner, nowdate(), service_unit=service_unit, invoice=1
		)
		self.assertEqual(appointment.service_unit, service_unit)

		# Discharge
		schedule_discharge(frappe.as_json({"patient": patient}))
		ip_record1 = frappe.get_doc("Inpatient Record", ip_record.name)
		mark_invoiced_inpatient_occupancy(ip_record1)
		discharge_patient(ip_record1)

	def test_invalid_healthcare_service_unit_validation(self):
		from healthcare.healthcare.doctype.inpatient_record.inpatient_record import (
			admit_patient,
			discharge_patient,
			schedule_discharge,
		)
		from healthcare.healthcare.doctype.inpatient_record.test_inpatient_record import (
			create_inpatient,
			get_healthcare_service_unit,
		)
		from healthcare.tests.factories.inpatient import mark_invoiced_inpatient_occupancy

		frappe.db.delete("Inpatient Record")
		# Schedule Admission
		ip_record = create_inpatient(self.patient)
		ip_record.expected_length_of_stay = 0
		ip_record.save(ignore_permissions=True)

		# Admit
		service_unit = get_healthcare_service_unit()
		admit_patient(ip_record, service_unit, now_datetime())

		appointment_service_unit = "_Test HSU - Appointments"
		appointment = create_appointment(
			self.patient, self.practitioner, nowdate(), service_unit=appointment_service_unit, save=0
		)
		self.assertRaises(frappe.exceptions.ValidationError, appointment.save)

		# Discharge
		schedule_discharge(frappe.as_json({"patient": self.patient}))
		ip_record1 = frappe.get_doc("Inpatient Record", ip_record.name)
		mark_invoiced_inpatient_occupancy(ip_record1)
		discharge_patient(ip_record1)

	def test_payment_should_be_mandatory_for_new_patient_appointment(self):
		frappe.db.set_single_value("Healthcare Settings", "enable_free_follow_ups", 1)
		frappe.db.set_single_value("Healthcare Settings", "show_payment_popup", 1)
		frappe.db.set_single_value("Healthcare Settings", "max_visits", 3)
		frappe.db.set_single_value("Healthcare Settings", "valid_days", 30)

		patient = frappe.new_doc("Patient")
		patient.first_name = "_Test Patient 99"
		patient.sex = "Female"
		patient.customer_group = "Individual"
		patient.save(ignore_permissions=True)
		assert check_is_new_patient(patient.name)
		payment_required = check_payment_reqd(patient.name)
		assert payment_required is True

	def test_sales_invoice_should_be_generated_for_new_patient_appointment(self):
		frappe.db.set_single_value("Healthcare Settings", "show_payment_popup", 1)
		invoice_count = frappe.db.count("Sales Invoice")

		assert check_is_new_patient(self.patient)
		create_appointment(self.patient, self.practitioner, nowdate())
		new_invoice_count = frappe.db.count("Sales Invoice")

		assert new_invoice_count == invoice_count + 1

	def test_patient_appointment_should_consider_permissions_while_fetching_appointments(self):
		create_appointment(self.patient, self.practitioner, nowdate())

		new_patient = "_Test Patient 0"
		new_practitioner = "_Test Healthcare Practitioner 1"
		create_appointment(new_patient, new_practitioner, nowdate())

		user = frappe.get_doc("User", "gp@marleyhealth.io")
		new_practitioner = frappe.get_doc("Healthcare Practitioner", new_practitioner)
		new_practitioner.user_id = user.email
		new_practitioner.save()

		with self.set_user(user.name):
			appointments = frappe.get_list("Patient Appointment")
		assert len(appointments) == 1

		appointments = frappe.get_list("Patient Appointment")
		assert len(appointments) == 2

	def test_overlap_appointment(self):
		from healthcare.healthcare.doctype.patient_appointment.patient_appointment import OverlapError

		patient_1 = "_Test Patient 0"
		practitioner_1 = "_Test Healthcare Practitioner 1"

		service_unit = create_service_unit(id=0)
		service_unit_1 = create_service_unit(id=1)
		appointment = create_appointment(
			self.patient, self.practitioner, nowdate(), service_unit=service_unit
		)  # valid

		# patient and practitioner cannot have overlapping appointments
		appointment = create_appointment(
			self.patient, self.practitioner, nowdate(), service_unit=service_unit, save=0
		)
		self.assertRaises(OverlapError, appointment.save)
		appointment = create_appointment(
			self.patient, self.practitioner, nowdate(), service_unit=service_unit_1, save=0
		)  # diff service unit
		self.assertRaises(OverlapError, appointment.save)
		appointment = create_appointment(
			self.patient, self.practitioner, nowdate(), save=0
		)  # with no service unit link
		self.assertRaises(OverlapError, appointment.save)

		# patient cannot have overlapping appointments with other practitioners
		appointment = create_appointment(
			self.patient, practitioner_1, nowdate(), service_unit=service_unit, save=0
		)
		self.assertRaises(OverlapError, appointment.save)
		appointment = create_appointment(
			self.patient, practitioner_1, nowdate(), service_unit=service_unit_1, save=0
		)
		self.assertRaises(OverlapError, appointment.save)
		appointment = create_appointment(self.patient, practitioner_1, nowdate(), save=0)
		self.assertRaises(OverlapError, appointment.save)

		# practitioner cannot have overlapping appointments with other patients
		appointment = create_appointment(
			patient_1, self.practitioner, nowdate(), service_unit=service_unit, save=0
		)
		self.assertRaises(OverlapError, appointment.save)
		appointment = create_appointment(
			patient_1, self.practitioner, nowdate(), service_unit=service_unit_1, save=0
		)
		self.assertRaises(OverlapError, appointment.save)
		appointment = create_appointment(patient_1, self.practitioner, nowdate(), save=0)
		self.assertRaises(OverlapError, appointment.save)

	def test_service_unit_capacity(self):
		from healthcare.healthcare.doctype.patient_appointment.patient_appointment import (
			MaximumCapacityError,
			OverlapError,
		)

		patient = "_Test Patient 0"
		practitioner = "_Test Healthcare Practitioner 1"

		capacity = 3
		overlap_service_unit_type = "_Test Service Unit Type - Overlapping Appointments"
		overlap_service_unit = create_service_unit(
			id=100, service_unit_type=overlap_service_unit_type, service_unit_capacity=capacity
		)

		for patient in ["_Test Patient", "_Test Patient 0", "_Test Patient 1"]:
			create_appointment(patient, practitioner, nowdate(), service_unit=overlap_service_unit)  # valid
			appointment = create_appointment(
				patient, practitioner, nowdate(), service_unit=overlap_service_unit, save=0
			)  # overlap
			self.assertRaises(OverlapError, appointment.save)

		patient = "_Test Patient 3"
		appointment = create_appointment(
			patient, practitioner, nowdate(), service_unit=overlap_service_unit, save=0
		)
		self.assertRaises(MaximumCapacityError, appointment.save)

	def test_service_unit_without_overlap_blocks_other_practitioners(self):
		from healthcare.healthcare.doctype.patient_appointment.patient_appointment import OverlapError

		patients = ["_Test Patient", "_Test Patient 0"]
		practitioners = ["_Test Healthcare Practitioner 2", "_Test Healthcare Practitioner 1"]
		service_unit = create_service_unit(id=0)
		create_appointment(patients[0], practitioners[0], nowdate(), service_unit=service_unit)

		appointment = create_appointment(
			patients[1], practitioners[1], nowdate(), service_unit=service_unit, save=0
		)
		self.assertRaises(OverlapError, appointment.save)

	def test_service_unit_capacity_is_per_practitioner(self):
		patients = ["_Test Patient", "_Test Patient 0"]
		practitioners = ["_Test Healthcare Practitioner 2", "_Test Healthcare Practitioner 1"]
		service_unit = create_service_unit(
			id=101,
			service_unit_type="_Test Service Unit Type - Overlapping Appointments",
			service_unit_capacity=1,
		)
		create_appointment(patients[0], practitioners[0], nowdate(), service_unit=service_unit)

		appointment = create_appointment(patients[1], practitioners[1], nowdate(), service_unit=service_unit)
		self.assertTrue(appointment.name)

	def test_tele_consultation(self):
		appointment = create_appointment(self.patient, self.practitioner, nowdate())
		self.assertTrue(appointment.event)
		test_appointment_reschedule(self, appointment)
		test_appointment_cancel(self, appointment)

	def test_appointment_based_on_check_in(self):
		from healthcare.healthcare.doctype.patient_appointment.patient_appointment import OverlapError

		patient = "_Test Patient"
		practitioner = "_Test Healthcare Practitioner 2"

		patient_1 = "_Test Patient 0"
		practitioner_1 = "_Test Healthcare Practitioner 1"

		create_appointment(
			patient,
			practitioner,
			nowdate(),
			appointment_based_on_check_in=True,
			appointment_time="09:00",
		)
		appointment_1 = create_appointment(
			patient,
			practitioner,
			nowdate(),
			save=0,
			appointment_based_on_check_in=True,
			appointment_time="09:00",
		)
		# same patient cannot have multiple appointments for same practitioner
		self.assertRaises(OverlapError, appointment_1.save)

		appointment_1 = create_appointment(
			patient,
			practitioner_1,
			nowdate(),
			save=0,
			appointment_based_on_check_in=True,
			appointment_time="09:00",
		)
		# same patient cannot have multiple appointments for different practitioners
		self.assertRaises(OverlapError, appointment_1.save)

		appointment_2 = create_appointment(
			patient_1,
			practitioner,
			nowdate(),
			appointment_based_on_check_in=True,
			appointment_time="09:00",
		)
		# different practitioner can have multiple same time and date appointments for different patients
		self.assertTrue(appointment_2.name)

		appointment_type = frappe.get_doc(
			"Appointment Type", "_Test Appointment Type with Items for Department"
		)
		medical_department = "_Test Medical Department 0"
		dept_appointment = create_appointment(
			patient,
			None,
			nowdate(),
			appointment_type=appointment_type.name,
			appointment_for="Department",
			department=medical_department,
		)
		self.assertTrue(dept_appointment.appointment_based_on_check_in)
		dept_appointment.status = "Checked In"
		dept_appointment.save()
		self.assertEqual(dept_appointment.position_in_queue, 1)

		dept_appointment_1 = create_appointment(
			patient_1,
			None,
			nowdate(),
			appointment_type=appointment_type.name,
			appointment_for="Department",
			department=medical_department,
		)
		self.assertTrue(dept_appointment_1.appointment_based_on_check_in)
		dept_appointment_1.status = "Checked In"
		dept_appointment_1.save()
		self.assertEqual(dept_appointment_1.position_in_queue, 2)

		# appointment booked for service unit
		service_unit = create_service_unit(id=2)
		appointment_type = frappe.get_doc(
			"Appointment Type", "_Test Appointment Type with Items for Service Unit"
		)
		su_appointment = create_appointment(
			patient,
			None,
			nowdate(),
			appointment_type=appointment_type.name,
			appointment_for="Service Unit",
			service_unit=service_unit,
		)
		self.assertTrue(su_appointment.appointment_based_on_check_in)
		su_appointment.status = "Checked In"
		su_appointment.save()
		self.assertEqual(su_appointment.position_in_queue, 1)

		su_appointment_1 = create_appointment(
			patient_1,
			None,
			nowdate(),
			appointment_type=appointment_type.name,
			appointment_for="Service Unit",
			service_unit=service_unit,
		)
		self.assertTrue(su_appointment_1.appointment_based_on_check_in)
		su_appointment_1.status = "Checked In"
		su_appointment_1.save()
		self.assertEqual(su_appointment_1.position_in_queue, 2)

	def test_appointment_against_an_order(self):
		frappe.db.set_single_value("Healthcare Settings", "show_payment_popup", 0)
		appointment = create_appointment(self.patient, self.practitioner, nowdate())
		procedure_template = frappe.get_doc(
			"Clinical Procedure Template", "_Test Procedure - Knee Surgery and Rehab"
		)
		encounter = create_encounter_from_appointment(appointment, procedure_template=procedure_template)

		service_request = frappe.db.exists(
			"Service Request",
			{
				"order_group": encounter.name,
				"template_dt": "Clinical Procedure Template",
				"template_dn": procedure_template.name,
			},
		)
		self.assertTrue(service_request)

		appointment = create_appointment(
			self.patient,
			self.practitioner,
			nowdate(),
			procedure_template=procedure_template.name,
			service_request=service_request,
		)
		make_clinical_procedure(service_request, appointment.name).save()

		self.assertTrue(
			frappe.db.exists(
				"Clinical Procedure",
				{
					"service_request": service_request,
					"patient": self.patient,
					"docstatus": 0,
				},
			)
		)
		self.assertEqual(frappe.db.get_value("Patient Appointment", appointment.name, "status"), "Closed")

	def test_overlap_with_unavailable_same_scope_is_blocked(self):
		create_practitioner_availability(
			"09:00:00",
			"12:00:00",
			scope=self.practitioner,
			scope_type="Healthcare Practitioner",
			service_unit="Service Unit-A",
		)
		create_practitioner_availability(
			"10:15:00",
			"10:45:00",
			scope=self.practitioner,
			scope_type="Healthcare Practitioner",
			service_unit="Service Unit-A",
			type="Unavailable",
		)
		with self.assertRaises(frappe.ValidationError):
			create_appointment(
				self.patient,
				self.practitioner,
				service_unit="Service Unit-A",
				appointment_date=nowdate(),
				appointment_time="10:30:00",
			)

	def test_touching_unavailable_is_allowed(self):
		create_practitioner_availability(
			"09:00:00",
			"12:00:00",
			scope=self.practitioner,
			scope_type="Healthcare Practitioner",
			service_unit="Service Unit-A",
		)
		create_practitioner_availability(
			"10:00:00",
			"10:30:00",
			scope=self.practitioner,
			scope_type="Healthcare Practitioner",
			type="Unavailable",
		)
		create_appointment(
			self.patient,
			self.practitioner,
			service_unit="Service Unit-A",
			appointment_date=nowdate(),
			appointment_time="10:30:00",
		)

	def test_after_unavailable_is_allowed(self):
		create_practitioner_availability(
			"09:00:00",
			"12:00:00",
			scope=self.practitioner,
			scope_type="Healthcare Practitioner",
			service_unit="Service Unit-A",
		)
		create_practitioner_availability(
			"10:00:00",
			"10:30:00",
			scope=self.practitioner,
			scope_type="Healthcare Practitioner",
			type="Unavailable",
		)
		create_appointment(
			self.patient,
			self.practitioner,
			service_unit="Service Unit-A",
			appointment_date=nowdate(),
			appointment_time="10:31:00",
		)

	def test_different_scope_is_allowed(self):
		create_practitioner_availability("09:00:00", "12:00:00", scope="A")
		create_practitioner_availability("10:00:00", "10:30:00", scope="A", type="Unavailable")
		create_appointment(
			self.patient,
			self.practitioner,
			service_unit="Service Unit-B",
			appointment_date=nowdate(),
			appointment_time="10:15:00",
		)

	def test_cancelled_unavailability_is_ignored(self):
		create_practitioner_availability(
			"09:00:00",
			"12:00:00",
			scope=self.practitioner,
			scope_type="Healthcare Practitioner",
			service_unit="Service Unit-A",
		)
		u = create_practitioner_availability(
			"10:00:00",
			"10:30:00",
			scope=self.practitioner,
			scope_type="Healthcare Practitioner",
			type="Unavailable",
		)
		u.submit().cancel()
		create_appointment(
			self.patient,
			self.practitioner,
			service_unit="Service Unit-A",
			appointment_date=nowdate(),
			appointment_time="10:15:00",
		)

	def test_explicit_datetime_overlap_blocks(self):
		create_practitioner_availability("09:00:00", "12:00:00", scope="Service Unit-A")
		create_practitioner_availability("10:15:00", "10:45:00", scope="Service Unit-A", type="Unavailable")
		doc = frappe.get_doc(
			{
				"doctype": "Patient Appointment",
				"status": "Scheduled",
				"service_unit": "Service Unit-A",
				"appointment_date": "2025-01-01",
				"appointment_time": "10:00:00",
				"duration": 0,
				"appointment_datetime": "2025-01-01 10:30:00",
				"appointment_end_datetime": "2025-01-01 10:40:00",
			}
		)
		with self.assertRaises(frappe.ValidationError):
			doc.insert(ignore_permissions=True, ignore_mandatory=True, ignore_links=True)

	def test_scope_priority_practitioner(self):
		create_practitioner_availability(
			"09:00:00",
			"12:00:00",
			scope_type="Healthcare Practitioner",
			scope=self.practitioner,
			service_unit="Service Unit-A",
		)
		create_practitioner_availability(
			"10:00:00",
			"10:30:00",
			scope_type="Healthcare Practitioner",
			scope=self.practitioner,
			type="Unavailable",
		)
		with self.assertRaises(frappe.ValidationError):
			create_appointment(
				self.patient,
				self.practitioner,
				department="Ortho",
				service_unit="Service Unit-A",
				appointment_date=nowdate(),
				appointment_time="10:05:00",
			)

	def test_scope_priority_department_over_service_unit(self):
		create_practitioner_availability("13:00:00", "14:00:00", scope="Service Unit-A")
		create_practitioner_availability("13:15:00", "13:30:00", scope="Service Unit-A", type="Unavailable")
		with self.assertRaises(frappe.ValidationError):
			create_appointment(
				self.patient,
				department="Ortho",
				service_unit="Service Unit-A",
				appointment_date=nowdate(),
				appointment_time="13:20:00",
			)

	def test_any_scope_field_matching_blocks(self):
		create_practitioner_availability("09:00:00", "11:30:00", scope="Service Unit-A")
		create_practitioner_availability("10:00:00", "10:30:00", scope="Service Unit-A", type="Unavailable")
		with self.assertRaises(frappe.ValidationError):
			create_appointment(
				self.patient,
				self.practitioner,
				department="Ortho",
				service_unit="Service Unit-A",
				appointment_date=nowdate(),
				appointment_time="10:05:00",
			)

	def test_department_match_blocks_even_if_service_unit_differs(self):
		create_practitioner_availability("13:00:00", "14:00:00", scope="Ortho")
		create_practitioner_availability("13:15:00", "13:30:00", scope="Ortho", type="Unavailable")
		# department matches Unavailable scope; service_unit differs -> still blocked
		with self.assertRaises(frappe.ValidationError):
			create_appointment(
				self.patient,
				self.practitioner,
				department="Ortho",
				service_unit="Service Unit-A",
				appointment_date=nowdate(),
				appointment_time="13:20:00",
			)


class TestAppointmentReminder(HealthcareTestSuite):
	def setUp(self):
		super().setUp()
		frappe.db.delete("Patient Appointment")
		frappe.db.set_value("Patient", "_Test Patient", "mobile", "9876543210")
		frappe.db.set_single_value(
			"Healthcare Settings",
			{
				"send_appointment_reminder": 1,
				"remind_before": "02:00:00",
				"appointment_reminder_msg": "Visit {{ doc.name }}",
			},
		)

	def test_reminder_is_sent_once_for_a_visit_in_the_window(self):
		due = self.appointment_in(hours=1)
		self.appointment_in(hours=3)

		self.assertEqual(self.send_reminders(), [f"Visit {due}"])
		self.assertEqual(frappe.db.get_value("Patient Appointment", due, "reminded"), 1)
		self.assertEqual(self.send_reminders(), [])

	def test_no_reminder_for_a_visit_that_is_over(self):
		for status in ("Closed", "No Show", "Cancelled"):
			with self.subTest(status=status):
				frappe.db.set_value("Patient Appointment", self.appointment_in(hours=1), "status", status)
				self.assertEqual(self.send_reminders(), [])
				frappe.db.delete("Patient Appointment")

	def test_no_reminder_without_a_remind_before_time(self):
		frappe.db.set_single_value("Healthcare Settings", "remind_before", None)
		self.appointment_in(hours=1)

		self.assertEqual(self.send_reminders(), [])

	def appointment_in(self, hours):
		start = add_to_date(now_datetime(), hours=hours)
		return create_appointment(
			"_Test Patient",
			"_Test Healthcare Practitioner 2",
			appointment_date=start.date(),
			appointment_time=start.strftime("%H:%M:%S"),
		).name

	def send_reminders(self):
		with patch(
			"healthcare.healthcare.doctype.patient_appointment.patient_appointment.send_sms"
		) as send_sms:
			send_appointment_reminder()
		return [call.args[1] for call in send_sms.call_args_list]


def create_practitioner_availability(
	start, end, scope=None, scope_type=None, date=None, type="Available", service_unit=None
):
	return frappe.get_doc(
		{
			"doctype": "Practitioner Availability",
			"type": type,
			"start_date": date or nowdate(),
			"start_time": start,
			"end_date": date or nowdate(),
			"end_time": end,
			"scope_type": scope_type or "Healthcare Service Unit",
			"scope": scope or "Service Unit-A",
			"status": "Active",
			"service_unit": service_unit,
		}
	).insert(ignore_permissions=True, ignore_links=True, ignore_if_duplicate=True)


def create_practitioner(id=0, medical_department=None):
	practitioner = frappe.new_doc("Healthcare Practitioner")
	practitioner.first_name = f"_Test Healthcare Practitioner {id!s}"
	practitioner.gender = "Female"
	practitioner.department = medical_department or "_Test Medical Department"
	practitioner.op_consulting_charge = 500
	practitioner.inpatient_visit_charge = 500
	practitioner.save(ignore_permissions=True)

	return practitioner.name


def create_appointment(
	patient,
	practitioner=None,
	appointment_date=None,
	invoice=0,
	procedure_template=None,
	service_unit=None,
	appointment_type=None,
	save=1,
	appointment_for=None,
	department=None,
	appointment_based_on_check_in=None,
	appointment_time=None,
	discount_percentage=0,
	discount_amount=0,
	service_request=None,
	duration=15,
):
	item = "HLC-SI-001"
	frappe.db.set_single_value("Healthcare Settings", "inpatient_visit_charge_item", item)
	frappe.db.set_single_value("Healthcare Settings", "op_consulting_charge_item", item)
	appointment = frappe.new_doc("Patient Appointment")
	appointment.patient = patient
	appointment.practitioner = practitioner
	appointment.appointment_for = appointment_for or "Practitioner"
	appointment.department = department or "_Test Medical Department"
	appointment.appointment_date = appointment_date or nowdate()
	appointment.company = "_Test Company"
	appointment.duration = duration
	appointment.appointment_type = appointment_type or "_Test Appointment Type"

	if service_unit:
		appointment.service_unit = service_unit
	if invoice:
		appointment.mode_of_payment = "Cash"
	if procedure_template:
		appointment.template_dt = "Clinical Procedure Template"
		appointment.template_dn = procedure_template
		appointment.service_request = service_request
	if appointment_based_on_check_in:
		appointment.appointment_based_on_check_in = True
	if appointment.appointment_type:
		appointment_for = frappe.get_cached_value(
			"Appointment Type", appointment.appointment_type, "allow_booking_for"
		)
		if appointment_for == "Practitioner":
			appointment.appointment_time = appointment_time if appointment_time else nowtime()
	if save:
		appointment.insert(ignore_permissions=True, ignore_links=True)
		if invoice or frappe.db.get_single_value("Healthcare Settings", "show_payment_popup"):
			invoice_appointment(appointment.name, discount_percentage, discount_amount)

	return appointment


def create_service_unit(id=0, service_unit_type=None, service_unit_capacity=0):
	name = f"_Test Service Unit {id!s} - _TC"
	if frappe.db.exists("Healthcare Service Unit", name):
		return name

	service_unit = frappe.new_doc("Healthcare Service Unit")
	service_unit.is_group = 0
	service_unit.healthcare_service_unit_name = f"_Test Service Unit {id!s}"
	service_unit.service_unit_type = service_unit_type or "_Test Service Unit Type - Appointments"
	service_unit.service_unit_capacity = service_unit_capacity
	service_unit.company = "_Test Company"
	service_unit.save(ignore_permissions=True)

	return service_unit.name


def test_appointment_reschedule(self, appointment):
	appointment_datetime = datetime.datetime.combine(
		getdate(appointment.appointment_date), get_time(appointment.appointment_time)
	)
	new_appointment_datetime = appointment_datetime + datetime.timedelta(minutes=flt(appointment.duration))
	appointment.appointment_time = new_appointment_datetime.time()
	appointment.appointment_date = new_appointment_datetime.date()
	appointment.save()
	self.assertTrue(
		frappe.db.exists("Event", {"name": appointment.event, "starts_on": new_appointment_datetime})
	)


def test_appointment_cancel(self, appointment):
	update_status(appointment.name, "Cancelled")
	self.assertTrue(frappe.db.exists("Event", {"name": appointment.event, "status": "Cancelled"}))


class TestAvailabilityAccess(HealthcareTestSuite):
	def setUp(self):
		super().setUp()
		self.patient = "_Test Patient"
		self.practitioner = "_Test Healthcare Practitioner 2"

	def test_availability_data_requires_read_access_to_the_patient(self):
		"""A crafted appointment naming any patient must not reveal that patient's validity"""
		crafted = frappe.as_json({"doctype": "Patient Appointment", "patient": self.patient, "__islocal": 1})

		with self.set_user("test3@example.com"):
			self.assertRaises(
				frappe.PermissionError, get_availability_data, nowdate(), self.practitioner, crafted
			)

	def test_availability_data_requires_read_access_to_the_appointment(self):
		appointment = create_appointment(self.patient, self.practitioner, nowdate())

		with self.set_user("test3@example.com"):
			self.assertRaises(
				frappe.PermissionError,
				get_availability_data,
				nowdate(),
				self.practitioner,
				frappe.as_json(appointment.as_dict()),
			)

	def test_availability_data_rejects_a_document_that_is_not_an_appointment(self):
		crafted = frappe.as_json({"doctype": "Patient Encounter", "patient": self.patient, "__islocal": 1})

		self.assertRaises(
			frappe.ValidationError, get_availability_data, nowdate(), self.practitioner, crafted
		)
