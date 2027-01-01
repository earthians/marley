# Copyright (c) 2026, earthians Health Informatics Pvt. Ltd. and contributors
# See license.txt

import frappe
from frappe.www.printview import validate_print_permission

from healthcare.healthcare.api.patient_portal import get_appointments, get_orders
from healthcare.healthcare.doctype.diagnostic_report.diagnostic_report import diagnostic_report_print
from healthcare.healthcare.doctype.observation.observation import (
	get_observation_details,
	set_observation_status,
)
from healthcare.healthcare.doctype.patient_appointment.test_patient_appointment import create_appointment
from healthcare.patches.v16_0.remove_patient_role_permissions import GRANTED_RIGHTS, execute
from healthcare.tests.factories.billing import invoice_items
from healthcare.tests.utils import HealthcareTestSuite

PATIENT = "_Test Patient 1"
OTHER_PATIENT = "_Test Patient"
PRACTITIONER = "_Test Healthcare Practitioner 2"
PORTAL_USER = "portal_patient@marleyhealth.io"
PRINTED_DOCTYPES = ("Sales Invoice", "Diagnostic Report")


class TestPortalPermissions(HealthcareTestSuite):
	def test_a_patient_prints_their_own_documents(self):
		link_portal_user()
		self.assert_printable(bill_test(PATIENT), PORTAL_USER)

	def test_a_patient_cannot_print_another_patients_documents(self):
		self.use_standard_permissions()
		link_portal_user()
		self.assert_not_printable(bill_test(OTHER_PATIENT), PORTAL_USER)

	def test_a_patient_prints_the_documents_of_their_relations(self):
		link_portal_user()
		patient = frappe.get_doc("Patient", PATIENT)
		patient.append("patient_relation", {"patient": OTHER_PATIENT, "relation": "Family"})
		patient.save()

		self.assert_printable(bill_test(OTHER_PATIENT), PORTAL_USER)

	def test_an_account_without_a_patient_prints_nothing(self):
		self.use_standard_permissions()
		self.assert_not_printable(bill_test(OTHER_PATIENT), PORTAL_USER)

	def test_a_patient_billed_on_another_patients_invoice_prints_only_their_report(self):
		self.use_standard_permissions()
		link_portal_user()
		documents = bill_test(OTHER_PATIENT, tested_patient=PATIENT)

		with self.set_user(PORTAL_USER):
			validate_print_permission(frappe.get_doc("Diagnostic Report", documents["Diagnostic Report"]))
			with self.assertRaises(frappe.PermissionError):
				validate_print_permission(frappe.get_doc("Sales Invoice", documents["Sales Invoice"]))

	def test_an_order_links_only_an_invoice_the_patient_can_print(self):
		link_portal_user()
		frappe.db.set_value("Patient", PATIENT, "dob", "2000-01-01")
		own_invoice = bill_test(PATIENT)["Sales Invoice"]
		shared_invoice = bill_test(OTHER_PATIENT, tested_patient=PATIENT)["Sales Invoice"]
		# The portal links only paid invoices.
		frappe.db.set_value(
			"Sales Invoice", {"name": ["in", [own_invoice, shared_invoice]]}, "status", "Paid"
		)

		with self.set_user(PORTAL_USER):
			links = {order["order_name"]: order["invoice"] for order in get_orders()}

		self.assertEqual(links[own_invoice], [own_invoice])
		self.assertEqual(links[shared_invoice], [])

	def test_an_appointment_links_only_an_invoice_the_patient_can_print(self):
		link_portal_user()
		own_invoice = bill_test(PATIENT)["Sales Invoice"]
		other_invoice = bill_test(OTHER_PATIENT)["Sales Invoice"]
		appointment = create_appointment(PATIENT, PRACTITIONER, appointment_time="09:00:00")

		appointment.db_set("ref_sales_invoice", own_invoice)
		self.assertEqual(self.get_appointment_invoice(appointment.name), own_invoice)
		appointment.db_set("ref_sales_invoice", other_invoice)
		self.assertIsNone(self.get_appointment_invoice(appointment.name))

	def test_a_customer_contact_still_prints_their_invoices(self):
		sales_invoice = frappe.get_doc("Sales Invoice", bill_test(OTHER_PATIENT)["Sales Invoice"])
		self.addCleanup(frappe.clear_cache, user=PORTAL_USER)
		frappe.get_doc("User", PORTAL_USER).add_roles("Customer")
		customer = frappe.get_doc("Customer", sales_invoice.customer)
		customer.append("portal_users", {"user": PORTAL_USER})
		customer.save()

		with self.set_user(PORTAL_USER):
			validate_print_permission(sales_invoice)

	def test_an_invoice_without_a_patient_is_not_printable(self):
		sales_invoice = frappe.new_doc("Sales Invoice", customer="_Test Customer")

		self.assertFalse(frappe.has_website_permission(sales_invoice, user=PORTAL_USER))

	def test_a_patient_cannot_write_their_documents(self):
		link_portal_user()
		documents = bill_test(PATIENT)

		for doctype in PRINTED_DOCTYPES:
			doc = frappe.get_doc(doctype, documents[doctype])
			self.assertFalse(frappe.has_website_permission(doc, "write", user=PORTAL_USER))

	def test_a_patient_prints_the_approved_results_of_their_report(self):
		link_portal_user()
		report = bill_test(PATIENT)["Diagnostic Report"]
		record_result(report, "7391", approve=True)

		with self.set_user(PORTAL_USER):
			self.assertIn("7391", print_report(report))

	def test_a_printed_report_leaves_out_unapproved_results(self):
		link_portal_user()
		report = bill_test(PATIENT)["Diagnostic Report"]
		record_result(report, "7391", approve=False)

		with self.set_user(PORTAL_USER):
			self.assertNotIn("7391", print_report(report))

	def test_a_patient_cannot_read_results_outside_their_printed_report(self):
		link_portal_user()
		own_report = bill_test(PATIENT)["Diagnostic Report"]
		other_report = bill_test(OTHER_PATIENT)["Diagnostic Report"]

		with self.set_user(PORTAL_USER):
			self.assertRaises(frappe.PermissionError, get_observation_details, own_report)
			self.assertRaises(frappe.PermissionError, diagnostic_report_print, other_report)

	def test_the_patch_removes_the_upgrade_rights_of_the_patient_role(self):
		self.add_upgrade_rights()

		execute()

		for doctype in GRANTED_RIGHTS:
			self.assertFalse(frappe.db.exists("Custom DocPerm", upgrade_rule(doctype)))
			with self.set_user(PORTAL_USER):
				self.assertFalse(frappe.has_permission(doctype, "read"))
				self.assertFalse(frappe.has_permission(doctype, "print"))

	def test_the_patch_gives_staff_their_standard_rights_back(self):
		self.add_upgrade_rights()
		self.assertEqual(get_roles_with_rules("Observation"), {"Patient"})

		execute()

		self.assertIn("Physician", get_roles_with_rules("Observation"))
		self.assertIn("Accounts User", get_roles_with_rules("Sales Invoice"))

	def test_the_patch_keeps_other_rights(self):
		self.add_upgrade_rights()
		own_rule = add_rule({"parent": "Sales Invoice", "role": "Patient", "read": 1, "export": 1})
		staff_rule = add_rule({"parent": "Observation", "role": "Physician", "read": 1, "export": 0})

		execute()

		self.assertTrue(frappe.db.exists("Custom DocPerm", own_rule))
		self.assertTrue(frappe.db.exists("Custom DocPerm", staff_rule))

	def test_the_patch_keeps_a_rule_with_a_right_it_never_granted(self):
		self.use_standard_permissions()
		site_rule = add_rule(upgrade_rule("Observation") | {"write": 1})

		execute()

		self.assertTrue(frappe.db.exists("Custom DocPerm", site_rule))

	def add_upgrade_rights(self):
		"""Leave only the rows an upgraded site without custom permissions has."""
		self.use_standard_permissions()
		for doctype in GRANTED_RIGHTS:
			add_rule(upgrade_rule(doctype))

	def use_standard_permissions(self):
		"""Drop the site's custom permissions: another app may open these doctypes to patients."""
		for doctype in GRANTED_RIGHTS:
			self.addCleanup(frappe.clear_cache, doctype=doctype)
			for name in frappe.get_all("Custom DocPerm", {"parent": doctype}, pluck="name"):
				frappe.delete_doc("Custom DocPerm", name)
			frappe.clear_cache(doctype=doctype)

	def get_appointment_invoice(self, appointment):
		with self.set_user(PORTAL_USER):
			return {row.name: row.ref_sales_invoice for row in get_appointments()}[appointment]

	def assert_printable(self, documents, user):
		with self.set_user(user):
			for doctype in PRINTED_DOCTYPES:
				validate_print_permission(frappe.get_doc(doctype, documents[doctype]))

	def assert_not_printable(self, documents, user):
		with self.set_user(user):
			for doctype in PRINTED_DOCTYPES:
				with self.assertRaises(frappe.PermissionError):
					validate_print_permission(frappe.get_doc(doctype, documents[doctype]))


def link_portal_user():
	"""Until this runs, the portal user is like a public sign-up: a Patient role but no patient."""
	frappe.db.set_value("Patient", PATIENT, "user_id", PORTAL_USER)


def upgrade_rule(doctype):
	return {"parent": doctype, "role": "Patient"} | GRANTED_RIGHTS[doctype]


def add_rule(rule):
	return frappe.new_doc("Custom DocPerm", **rule).insert().name


def get_roles_with_rules(doctype):
	return {rule.role for rule in frappe.get_meta(doctype).permissions}


def record_result(report, result, approve):
	[row], _count = get_observation_details(report)
	observation = frappe.get_doc("Observation", row["observation"].name)
	observation.result = result
	observation.save()
	if approve:
		set_observation_status(observation.name, "Approved")


def print_report(report):
	return frappe.get_print("Diagnostic Report", report, "Diagnostic Report")


def bill_test(patient, tested_patient=None):
	"""Bill a test on an invoice of `patient`; returns the name of each document it makes, by doctype."""
	tested_patient = tested_patient or patient
	frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
	row = {"item": "_Test Observation without Sample", "patient": tested_patient}
	sales_invoice = invoice_items(patient, [row])
	report = {"ref_doctype": "Sales Invoice", "docname": sales_invoice.name, "patient": tested_patient}
	return {
		"Sales Invoice": sales_invoice.name,
		"Diagnostic Report": frappe.db.get_value("Diagnostic Report", report),
	}
