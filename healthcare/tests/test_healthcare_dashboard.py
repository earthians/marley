# Copyright (c) 2026, earthians Health Informatics Pvt. Ltd. and contributors
# See license.txt

import json

import frappe
from frappe.desk.doctype.dashboard_chart.dashboard_chart import get as get_chart
from frappe.desk.doctype.number_card.number_card import get_result
from frappe.tests.classes.context_managers import freeze_time
from frappe.utils import add_days, add_to_date, now_datetime, today

from healthcare.healthcare.dashboard_chart_source.admissions_vs_discharges import (
	admissions_vs_discharges as admissions_source,
)
from healthcare.healthcare.doctype.inpatient_record.test_inpatient_record import create_inpatient
from healthcare.healthcare.doctype.patient_appointment.patient_appointment import update_status
from healthcare.healthcare.doctype.patient_appointment.test_patient_appointment import (
	create_appointment,
)
from healthcare.healthcare.doctype.practitioner_availability import practitioner_roster as roster
from healthcare.tests.utils import ROSTER_EMPLOYEE, TEST_TIME, HealthcareTestSuite

CARDS = [
	"Total Patients",
	"New Patients This Month",
	"Appointments Today",
	"Practitioners Available Today",
	"Practitioners On Leave Today",
	"Currently Admitted",
	"Vacant Beds",
	"Pending Sample Collection",
]
SPARE_CARDS = ["Waiting Now", "Consultations Today"]
CHARTS = [
	"New Patient Registrations",
	"Top Diagnoses",
	"Appointments by Status",
	"Consultations by Practitioner",
	"Patient Appointments",
	"Department wise Patient Appointments",
	"Admissions vs Discharges",
	"Inpatient Occupancy",
]
CUSTOM_CHARTS = ["Admissions vs Discharges", "Department wise Patient Appointments"]
COMPANY = "_Test Company"
PATIENT = "_Test Patient"
PRACTITIONER = "_Test Healthcare Practitioner 0"
ROSTERED = "_Test Healthcare Practitioner 2"


class TestHealthcareDashboard(HealthcareTestSuite):
	def test_dashboard_is_the_default(self):
		self.assertEqual(frappe.db.get_value("Dashboard", "Healthcare", "is_default"), 1)

	def test_dashboard_lists_cards_and_charts_in_order(self):
		dashboard = frappe.get_doc("Dashboard", "Healthcare")
		self.assertEqual([row.card for row in dashboard.cards], CARDS)
		self.assertEqual([row.chart for row in dashboard.charts], CHARTS)

	def test_every_card_counts(self):
		with self.set_user("Administrator"):
			for card in CARDS:
				self.assertGreaterEqual(self.card_value(card), 0, card)

	def test_native_charts_load(self):
		with self.set_user("Administrator"):
			for chart in CHARTS:
				if chart not in CUSTOM_CHARTS:
					get_chart(chart_name=chart, refresh=1)

	@freeze_time(TEST_TIME)
	def test_appointments_today_skips_other_days(self):
		before = self.counted("Appointments Today")
		create_appointment(PATIENT, PRACTITIONER, today())
		create_appointment(PATIENT, PRACTITIONER, add_days(today(), 1))
		self.assertEqual(self.counted("Appointments Today"), before + 1)

	@freeze_time(TEST_TIME)
	def test_waiting_now_counts_checked_in_patients(self):
		before = self.counted("Waiting Now")
		appointment = create_appointment(PATIENT, PRACTITIONER, today())
		self.assertEqual(self.counted("Waiting Now"), before)
		with self.set_user("Administrator"):
			update_status(appointment.name, "Checked In")
		self.assertEqual(self.counted("Waiting Now"), before + 1)

	def test_cards_kept_off_the_dashboard_still_count(self):
		with self.set_user("Administrator"):
			for card in SPARE_CARDS:
				self.assertGreaterEqual(self.card_value(card), 0, card)

	@freeze_time(TEST_TIME)
	def test_admissions_vs_discharges_counts_both_series(self):
		before = self.admissions_and_discharges()
		record = create_inpatient(PATIENT)
		record.admitted_datetime = add_to_date(now_datetime(), days=-3)
		record.discharge_datetime = add_to_date(now_datetime(), hours=-1)
		record.insert(ignore_permissions=True)
		self.assertEqual(self.admissions_and_discharges(), [before[0] + 1, before[1] + 1])

	def test_admissions_vs_discharges_needs_inpatient_access(self):
		with self.set_user("test_user@marleyhealth.io"), self.assertRaises(frappe.PermissionError):
			admissions_source.get(chart_name="Admissions vs Discharges", refresh=1)

	@freeze_time(TEST_TIME)
	def test_practitioner_with_availability_today_is_available(self):
		self.assertNotIn(ROSTERED, self.roster("get_available_today"))
		self.add_window("Available", "08:00:00", "12:00:00")
		self.assertIn(ROSTERED, self.roster("get_available_today"))
		self.assertNotIn(ROSTERED, self.roster("get_on_leave_today"))

	@freeze_time(TEST_TIME)
	def test_weekly_window_counts_only_on_its_weekdays(self):
		self.add_window("Available", "08:00:00", "12:00:00", repeat="Weekly", monday=1)
		self.assertNotIn(ROSTERED, self.roster("get_available_today"))

	@freeze_time(TEST_TIME)
	def test_expired_window_is_not_available(self):
		self.add_window("Available", "08:00:00", "12:00:00", status="Expired")
		self.assertNotIn(ROSTERED, self.roster("get_available_today"))

	@freeze_time(TEST_TIME)
	def test_time_off_moves_practitioner_to_on_leave(self):
		self.add_window("Available", "08:00:00", "12:00:00")
		self.add_window("Unavailable", "09:00:00", "10:00:00", reason="Time Off")
		self.assertIn(ROSTERED, self.roster("get_on_leave_today"))
		self.assertNotIn(ROSTERED, self.roster("get_available_today"))

	@freeze_time(TEST_TIME)
	def test_expired_absence_still_blocks_like_booking(self):
		self.add_window("Available", "08:00:00", "12:00:00")
		self.add_window("Unavailable", "09:00:00", "10:00:00", reason="Time Off", status="Expired")
		self.assertIn(ROSTERED, self.roster("get_on_leave_today"))

	@freeze_time(TEST_TIME)
	def test_break_is_not_leave(self):
		self.add_window("Available", "08:00:00", "12:00:00")
		self.add_window("Unavailable", "09:00:00", "09:30:00", reason="Break")
		self.assertNotIn(ROSTERED, self.roster("get_on_leave_today"))
		self.assertIn(ROSTERED, self.roster("get_available_today"))

	@freeze_time(TEST_TIME)
	def test_weekly_absence_is_leave_only_on_its_weekdays(self):
		self.add_window("Available", "08:00:00", "12:00:00")
		self.add_window(
			"Unavailable", "09:00:00", "10:00:00", reason="Time Off", **self.mondays_for_a_month()
		)
		self.assertNotIn(ROSTERED, self.roster("get_on_leave_today"))
		self.assertIn(ROSTERED, self.roster("get_available_today"))

	@freeze_time(TEST_TIME)
	def test_weekly_department_closure_applies_only_on_its_weekdays(self):
		self.add_window("Available", "08:00:00", "12:00:00")
		department = frappe.db.get_value("Healthcare Practitioner", ROSTERED, "department")
		self.add_window(
			"Unavailable",
			"08:00:00",
			"18:00:00",
			scope_type="Medical Department",
			scope=department,
			**self.mondays_for_a_month(),
		)
		self.assertIn(ROSTERED, self.roster("get_available_today"))

	def test_employee_is_found_through_the_practitioner_user(self):
		self.link_rostered_user()
		self.assertEqual(roster.practitioner_employees([ROSTERED]), {ROSTER_EMPLOYEE: ROSTERED})

	@freeze_time(TEST_TIME)
	def test_holiday_is_neither_available_nor_leave(self):
		self.link_rostered_user()
		self.add_window("Available", "08:00:00", "12:00:00")
		self.assertNotIn(ROSTERED, self.roster("get_available_today"))
		self.assertNotIn(ROSTERED, self.roster("get_on_leave_today"))

	@freeze_time(TEST_TIME)
	def test_closed_department_is_neither_available_nor_leave(self):
		self.add_window("Available", "08:00:00", "12:00:00")
		department = frappe.db.get_value("Healthcare Practitioner", ROSTERED, "department")
		self.add_window(
			"Unavailable", "08:00:00", "18:00:00", scope_type="Medical Department", scope=department
		)
		self.assertNotIn(ROSTERED, self.roster("get_available_today"))
		self.assertNotIn(ROSTERED, self.roster("get_on_leave_today"))

	@freeze_time(TEST_TIME)
	def test_admissions_chart_uses_the_requested_dates(self):
		record = create_inpatient(PATIENT)
		record.admitted_datetime = "2027-01-10 09:00:00"
		record.insert(ignore_permissions=True)
		with self.set_user("Administrator"):
			data = admissions_source.get(
				chart_name="Admissions vs Discharges",
				filters={"company": COMPANY},
				from_date="2027-01-01",
				to_date="2027-01-31",
				timespan="Select Date Range",
				time_interval="Monthly",
				no_cache=1,
			)
		self.assertEqual(len(data["labels"]), 1)
		self.assertGreaterEqual(data["datasets"][0]["values"][0], 1)

	def test_practitioner_cards_need_practitioner_access(self):
		with self.set_user("test_user@marleyhealth.io"), self.assertRaises(frappe.PermissionError):
			roster.get_on_leave_today()

	def add_window(self, availability_type: str, start: str, end: str, **extra):
		frappe.get_doc(
			{
				"doctype": "Practitioner Availability",
				"scope_type": "Healthcare Practitioner",
				"scope": ROSTERED,
				"type": availability_type,
				"status": "Active",
				"start_date": today(),
				"start_time": start,
				"end_time": end,
				**extra,
			}
		).insert(ignore_permissions=True).submit()

	def mondays_for_a_month(self) -> dict:
		return {"repeat": "Weekly", "monday": 1, "end_date": add_days(today(), 30)}

	def link_rostered_user(self):
		practitioner = frappe.get_doc("Healthcare Practitioner", ROSTERED)
		practitioner.user_id = "test_user_0@marleyhealth.io"
		practitioner.save(ignore_permissions=True)

	def roster(self, method: str) -> list[str]:
		with self.set_user("Administrator"):
			result = getattr(roster, method)()
		return result.get("route_options", {}).get("name", [None, []])[1]

	def counted(self, card: str) -> int:
		with self.set_user("Administrator"):
			return self.card_value(card)

	def card_value(self, card: str) -> int:
		document = frappe.get_doc("Number Card", card)
		if document.type == "Custom":
			return frappe.get_attr(document.method)()["value"]
		filters = json.loads(document.filters_json or "[]")
		if document.dynamic_filters_json and "company" in document.dynamic_filters_json:
			filters.append([document.document_type, "company", "=", COMPANY])
		return get_result(document, filters)

	def admissions_and_discharges(self) -> list[int]:
		with self.set_user("Administrator"):
			data = admissions_source.get(
				chart_name="Admissions vs Discharges", filters={"company": COMPANY}, no_cache=1
			)
		return [sum(dataset["values"]) for dataset in data["datasets"]]
