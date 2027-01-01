# Copyright (c) 2018, Frappe Technologies Pvt. Ltd. and Contributors
# See license.txt


import frappe

from healthcare.healthcare.doctype.patient_encounter.patient_encounter import (
	PatientEncounter,
	get_medications_query,
	get_permitted_patient,
	get_prescription_dates,
)
from healthcare.tests.utils import HealthcareTestSuite


class TestPatientEncounter(HealthcareTestSuite):
	def setUp(self):
		super().setUp()
		gender_m = frappe.get_doc({"doctype": "Gender", "gender": "Male"})
		gender_f = frappe.get_doc({"doctype": "Gender", "gender": "Female"})

		self.patient_male = frappe.get_doc(
			{
				"doctype": "Patient",
				"first_name": "John",
				"sex": gender_m.gender,
				"customer_group": "Individual",
			}
		).insert()
		self.patient_female = frappe.get_doc(
			{
				"doctype": "Patient",
				"first_name": "Curie",
				"sex": gender_f.gender,
				"customer_group": "Individual",
			}
		).insert()
		self.practitioner = frappe.get_doc(
			{
				"doctype": "Healthcare Practitioner",
				"first_name": "Doc",
				"sex": "Male",
			}
		).insert()
		try:
			self.care_plan_male = frappe.get_doc(
				{
					"doctype": "Treatment Plan Template",
					"template_name": "test plan - m",
					"gender": gender_m.gender,
				}
			).insert()
			self.care_plan_female = frappe.get_doc(
				{
					"doctype": "Treatment Plan Template",
					"template_name": "test plan - f",
					"gender": gender_f.gender,
				}
			).insert()
		except frappe.exceptions.DuplicateEntryError:
			self.care_plan_male = frappe.get_doc(
				{
					"doctype": "Treatment Plan Template",
					"template_name": "test plan - m",
					"gender": gender_m.gender,
				}
			)
			self.care_plan_female = frappe.get_doc(
				{
					"doctype": "Treatment Plan Template",
					"template_name": "test plan - f",
					"gender": gender_f.gender,
				}
			)

	def test_treatment_plan_template_filter(self):
		encounter = frappe.get_doc(
			{
				"doctype": "Patient Encounter",
				"patient": self.patient_male.name,
				"practitioner": self.practitioner.name,
				"appointment_type": "_Test Appointment Type",
			}
		).insert()
		plans = PatientEncounter.get_applicable_treatment_plans(encounter.as_dict())
		self.assertEqual(plans[0]["name"], self.care_plan_male.template_name)

		encounter = frappe.get_doc(
			{
				"doctype": "Patient Encounter",
				"patient": self.patient_female.name,
				"practitioner": self.practitioner.name,
				"appointment_type": "_Test Appointment Type",
			}
		).insert()
		plans = PatientEncounter.get_applicable_treatment_plans(encounter.as_dict())
		self.assertEqual(plans[0]["name"], self.care_plan_female.template_name)

	def test_get_medications_query(self):
		medication = frappe.db.get_value("Medication", {"generic_name": "Paracetamol"})
		item = frappe.db.get_value("Medication Linked Item", {"parent": medication}, "item")

		results = get_medications_query("Item", None, "name", 0, 20, {"medication": medication})
		self.assertIn(item, [row[0] for row in results])

	def test_get_medications_query_filters_by_search_text(self):
		medication = frappe.db.get_value("Medication", {"generic_name": "Paracetamol"})
		filters = {"medication": medication}

		self.assertTrue(get_medications_query("Item", "Paracetamol", "name", 0, 20, filters))
		self.assertFalse(get_medications_query("Item", "no such item", "name", 0, 20, filters))

	def test_get_medications_query_shows_stock_in_company_warehouse(self):
		medication = frappe.db.get_value("Medication", {"generic_name": "Paracetamol"})
		results = get_medications_query(
			"Item", None, "name", 0, 20, {"medication": medication, "company": "_Test Company"}
		)
		self.assertTrue(any("Actual Qty" in str(column) for column in results[0]))


class TestAllergyAnnotationPermission(HealthcareTestSuite):
	"""The drug search takes the patient from its filters, so it must not annotate one the
	caller has no right to read"""

	def test_a_readable_patient_is_annotated(self):
		self.assertEqual(get_permitted_patient({"patient": "_Test Patient"}), "_Test Patient")

	def test_a_patient_the_caller_cannot_read_is_not_annotated(self):
		with self.set_user("Guest"):
			self.assertIsNone(get_permitted_patient({"patient": "_Test Patient"}))

	def test_no_patient_filter_annotates_nothing(self):
		self.assertIsNone(get_permitted_patient({}))


class TestPrescriptionDates(HealthcareTestSuite):
	"""The calendar a course of medication is spread over."""

	def test_a_week_runs_across_a_leap_day_and_a_month_end(self):
		dates = [str(date) for date in get_prescription_dates("1 Week", "2028-02-27")]

		self.assertEqual(
			dates,
			[
				"2028-02-27",
				"2028-02-28",
				"2028-02-29",
				"2028-03-01",
				"2028-03-02",
				"2028-03-03",
				"2028-03-04",
			],
		)

	def test_a_month_is_thirty_days_not_a_calendar_month(self):
		dates = get_prescription_dates("1 Month", "2028-02-27")

		self.assertEqual((len(dates), str(dates[-1])), (30, "2028-03-27"))


class TestPatientEncounterPrint(HealthcareTestSuite):
	PHYSICIAN = "gp@marleyhealth.io"
	PRINT_FORMAT = "Encounter Print"

	def _encounter(self):
		from frappe.utils import getdate, nowtime

		encounter = frappe.new_doc("Patient Encounter")
		encounter.appointment_type = "_Test Appointment Type"
		encounter.patient = "_Test Patient"
		encounter.practitioner = "_Test Healthcare Practitioner 2"
		encounter.encounter_date = getdate()
		encounter.encounter_time = nowtime()
		encounter.company = "_Test Company"
		return encounter

	def test_encounter_print_escapes_the_encounter_comment(self):
		payload = "<script>ENCOUNTER_COMMENT</script>"
		frappe.set_user(self.PHYSICIAN)
		try:
			encounter = self._encounter()
			encounter.encounter_comment = payload
			encounter.insert()
		finally:
			frappe.set_user("Administrator")

		printed = frappe.get_print("Patient Encounter", encounter.name, self.PRINT_FORMAT)
		self.assertNotIn(
			payload,
			printed,
			msg="a physician's encounter comment must be HTML-escaped in the Encounter Print format, not emitted as raw markup",
		)
		self.assertIn("&lt;script&gt;ENCOUNTER_COMMENT", printed)

	def test_encounter_print_escapes_a_lab_prescription_comment(self):
		payload = "<script>LAB_PRESCRIPTION_COMMENT</script>"
		template = frappe.get_doc("Lab Test Template", "_Test Lab Test - with Sample")
		frappe.set_user(self.PHYSICIAN)
		try:
			encounter = self._encounter()
			encounter.append(
				"lab_test_prescription",
				{
					"lab_test_code": template.item,
					"lab_test_name": template.lab_test_name,
					"lab_test_comment": payload,
				},
			)
			encounter.insert()
		finally:
			frappe.set_user("Administrator")

		printed = frappe.get_print("Patient Encounter", encounter.name, self.PRINT_FORMAT)
		self.assertNotIn(
			payload,
			printed,
			msg="a lab prescription comment must be HTML-escaped in the Encounter Print format, not emitted as raw markup",
		)
		self.assertIn("&lt;script&gt;LAB_PRESCRIPTION_COMMENT", printed)
