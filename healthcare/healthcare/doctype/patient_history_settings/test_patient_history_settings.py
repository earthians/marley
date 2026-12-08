# Copyright (c) 2020, Frappe Technologies Pvt. Ltd. and Contributors
# See license.txt


import json

import frappe
from frappe.utils import getdate, strip_html

from healthcare.healthcare.doctype.patient_history_settings.patient_history_settings import (
	set_subject_field,
)
from healthcare.tests.utils import HealthcareTestSuite


class TestPatientHistorySettings(HealthcareTestSuite):
	def setUp(self):
		super().setUp()
		settings = frappe.get_single("Patient History Settings")
		settings.append(
			"custom_doctypes",
			{
				"document_type": "Test Patient Feedback",
				"date_fieldname": "date",
				"selected_fields": json.dumps(
					[
						{"label": "Date", "fieldname": "date", "fieldtype": "Date"},
						{"label": "Rating", "fieldname": "rating", "fieldtype": "Rating"},
						{"label": "Feedback", "fieldname": "feedback", "fieldtype": "Small Text"},
					]
				),
			},
		)
		settings.save()

	def test_custom_doctype_medical_record(self):
		# tests for medical record creation of standard doctypes in test_patient_medical_record.py
		patient = "_Test Patient"
		doc = create_doc(patient)
		# check for medical record
		medical_rec = frappe.db.exists(
			"Patient Medical Record", {"status": "Open", "reference_name": doc.name}
		)
		self.assertTrue(medical_rec)

		medical_rec = frappe.get_doc("Patient Medical Record", medical_rec)
		expected_subject = (
			f"Date:{frappe.utils.format_date(getdate())}Rating:0.3Feedback:Test Patient History Settings"
		)
		self.assertEqual(strip_html(medical_rec.subject), expected_subject)
		self.assertEqual(medical_rec.patient, patient)
		self.assertEqual(medical_rec.communication_date, getdate())

	def test_subject_uses_doctype_fieldtype_not_stored_fieldtype(self):
		# sites installed before #1471 store lab_test_comment as "Table"; it is a Text field
		set_lab_test_history_fields(
			[{"label": "Comments", "fieldname": "lab_test_comment", "fieldtype": "Table"}]
		)
		lab_test = frappe.new_doc("Lab Test")
		lab_test.lab_test_comment = "Sample haemolysed"

		subject = set_subject_field(lab_test)

		self.assertEqual(strip_html(subject), "Comments:Sample haemolysed")

	def test_subject_renders_table_field_as_table(self):
		set_lab_test_history_fields(
			[{"label": "Normal Test Result", "fieldname": "normal_test_items", "fieldtype": "Table"}]
		)
		lab_test = frappe.new_doc("Lab Test")
		lab_test.append("normal_test_items", {"lab_test_name": "Haemoglobin", "result_value": "13.5"})

		subject = set_subject_field(lab_test)

		self.assertIn("<table", subject)
		self.assertIn("Haemoglobin", subject)


def set_lab_test_history_fields(fields):
	row = frappe.db.exists("Patient History Standard Document Type", {"document_type": "Lab Test"})
	if not row:
		raise AssertionError("Patient History Settings has no Lab Test row")
	frappe.db.set_value("Patient History Standard Document Type", row, "selected_fields", json.dumps(fields))


def create_doc(patient):
	doc = frappe.get_doc(
		{
			"doctype": "Test Patient Feedback",
			"patient": patient,
			"date": getdate(),
			"rating": 0.3,
			"feedback": "Test Patient History Settings",
		}
	).insert()
	doc.submit()

	return doc
