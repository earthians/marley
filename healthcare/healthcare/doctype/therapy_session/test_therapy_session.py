# Copyright (c) 2020, Frappe Technologies Pvt. Ltd. and Contributors
# See license.txt


import frappe

from healthcare.healthcare.doctype.therapy_session.therapy_session import invoice_therapy_session
from healthcare.tests.factories.encounters import create_therapy_plan, create_therapy_session
from healthcare.tests.utils import HealthcareTestSuite


class TestTherapySession(HealthcareTestSuite):
	def test_rejects_patient_mismatch_on_save_and_submit(self):
		plan = create_therapy_plan()
		session = create_therapy_session(plan.patient, "Basic Rehab", plan.name)

		for action in ("save", "submit"):
			with self.subTest(action=action):
				draft = frappe.get_doc("Therapy Session", session.name)
				draft.patient = "_Test Patient 1"
				with self.assertRaisesRegex(
					frappe.ValidationError, "must match the patient on the selected Therapy Plan"
				):
					getattr(draft, action)()

	def test_invoice_preserves_default_naming_series(self):
		default_series = frappe.new_doc("Sales Invoice").naming_series
		self.assertTrue(default_series)

		plan = create_therapy_plan()
		session = create_therapy_session(plan.patient, "Basic Rehab", plan.name)
		self.assertNotEqual(session.naming_series, default_series)
		session.submit()

		invoice = invoice_therapy_session(session.name)

		self.assertEqual(invoice.naming_series, default_series)

	def test_invoice_copies_practitioner(self):
		plan = create_therapy_plan()
		session = create_therapy_session(plan.patient, "Basic Rehab", plan.name)
		session.practitioner = plan.practitioner
		session.save()
		session.submit()

		invoice = invoice_therapy_session(session.name)

		self.assertTrue(session.practitioner)
		self.assertEqual(invoice.ref_practitioner, session.practitioner)
		self.assertEqual(invoice.docstatus, 0)
		self.assertTrue(invoice.is_new())

	def test_exercise_set_from_therapy_type(self):
		plan = create_therapy_plan()
		session = create_therapy_session(plan.patient, "Basic Rehab", plan.name)
		if plan.therapy_plan_details:
			therapy_type = frappe.get_doc("Therapy Type", plan.therapy_plan_details[0].therapy_type)
			self.assertEqual(
				session.exercises[0].exercise_type,
				therapy_type.exercises[0].exercise_type,
			)
