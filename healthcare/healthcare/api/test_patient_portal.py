# Copyright (c) 2026, earthians Health Informatics Pvt. Ltd. and contributors
# See license.txt

import frappe

from healthcare.healthcare.api.patient_portal import (
	build_order_map,
	get_data_from_invoices,
	get_payer_email,
)
from healthcare.healthcare.doctype.observation.observation import set_observation_status
from healthcare.tests.factories.billing import invoice_items
from healthcare.tests.utils import HealthcareTestSuite


class TestPatientPortal(HealthcareTestSuite):
	def test_payer_email_is_the_users_email_not_their_id(self):
		with self.set_user("portal-patient-user"):
			self.assertEqual(get_payer_email(), "portal_id_patient@marleyhealth.io")

	def test_invoice_results_show_only_the_patients_own_observations(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		frappe.db.set_single_value("Selling Settings", "allow_multiple_items", 1)
		template = "_Test Observation without Sample"
		rows = [{"item": template}, {"item": template, "patient": "_Test Patient 1"}]
		sales_invoice = invoice_items("_Test Patient", rows)
		other_patient = {"sales_invoice": sales_invoice.name, "patient": "_Test Patient 1"}
		observation = frappe.get_doc("Observation", frappe.db.get_value("Observation", other_patient))
		observation.result = "5"
		observation.save()
		set_observation_status(observation.name, "Approved")

		results = [
			row for row in get_data_from_invoices(["_Test Patient"]) if row.order_name == sales_invoice.name
		]

		self.assertTrue(results)
		self.assertNotIn(observation.name, [row.observation for row in results])

	def test_a_shared_invoice_shows_one_order_per_patient(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		frappe.db.set_single_value("Selling Settings", "allow_multiple_items", 1)
		template = "_Test Observation without Sample"
		rows = [{"item": template}, {"item": template, "patient": "_Test Patient 1"}]
		sales_invoice = invoice_items("_Test Patient", rows)

		patients = ["_Test Patient", "_Test Patient 1"]
		for patient in patients:
			frappe.db.set_value("Patient", patient, "dob", "2000-01-01")
		orders = build_order_map(get_data_from_invoices(patients), from_invoice=True).values()
		invoice_orders = [order for order in orders if order["order_name"] == sales_invoice.name]

		self.assertEqual(sorted(order["patient"] for order in invoice_orders), patients)
		for order in invoice_orders:
			report = {"docname": sales_invoice.name, "patient": order["patient"]}
			self.assertEqual(order["diagnostic_report"], frappe.db.get_value("Diagnostic Report", report))
			self.assertEqual(len(order["tests"]), 1)
