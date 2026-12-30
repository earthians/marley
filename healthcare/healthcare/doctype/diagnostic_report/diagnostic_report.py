# Copyright (c) 2023, healthcare and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.model.workflow import get_workflow_name, get_workflow_state_field

from healthcare.healthcare.api.patient_portal import can_print_for_patient
from healthcare.healthcare.doctype.observation.observation import get_report_observations
from healthcare.healthcare.doctype.observation.observation_consumables import replace_consumables


class DiagnosticReport(Document):
	def validate(self):
		self.set_reference_details()
		self.set_age()
		self.set_title()
		# set_diagnostic_status(self)

	def before_insert(self):
		if self.ref_doctype == "Sales Invoice" and self.docname:
			self.practitioner = frappe.db.get_value(self.ref_doctype, self.docname, "ref_practitioner")

	def set_age(self):
		if not self.age:
			patient_doc = frappe.get_doc("Patient", self.patient)
			if patient_doc.dob:
				self.age = patient_doc.calculate_age(self.reference_posting_date).get("age_in_string")

	def set_title(self):
		self.title = f"{self.patient_name} - {self.age or ''} {self.gender}"

	def set_reference_details(self):
		if self.ref_doctype == "Sales Invoice" and self.docname:
			self.reference_posting_date = frappe.db.get_value("Sales Invoice", self.docname, "posting_date")

	@property
	def sales_invoice_status(self):
		return frappe.db.get_value(self.ref_doctype, self.docname, "status")


def diagnostic_report_print(diagnostic_report):
	report = frappe.get_doc("Diagnostic Report", diagnostic_report)
	# Patients have no rights on Observation: access to their own report covers its results.
	return get_report_observations(report.name, ignore_permissions=frappe.has_website_permission(report))


def validate_observations_has_result(doc):
	if doc.ref_doctype == "Sales Invoice":
		submittable = True
		observations = frappe.db.get_all(
			"Observation",
			{
				"sales_invoice": doc.docname,
				"patient": doc.patient,
				"docstatus": ["!=", 2],
				"has_component": False,
				"status": ["!=", "Cancelled"],
			},
			pluck="name",
		)
		for obs in observations:
			if not frappe.get_doc("Observation", obs).has_result():
				submittable = False
		return submittable


def set_diagnostic_status(doc):
	if doc.get("__islocal"):
		return
	observations = frappe.db.get_all(
		"Observation",
		{
			"sales_invoice": doc.docname,
			"patient": doc.patient,
			"docstatus": 0,
			"status": ["!=", "Approved"],
			"has_component": 0,
		},
	)
	workflow_name = get_workflow_name("Diagnostic Report")
	workflow_state_field = get_workflow_state_field(workflow_name)
	if observations and len(observations) > 0:
		set_status = "Partially Approved"
	else:
		set_status = "Approved"
	doc.status = set_status
	doc.set(workflow_state_field, set_status)


@frappe.whitelist()
def set_observation_status(docname: str) -> None:
	doc = frappe.get_doc("Diagnostic Report", docname)
	if doc.ref_doctype == "Sales Invoice":
		observations = frappe.db.get_all(
			"Observation",
			{
				"sales_invoice": doc.docname,
				"patient": doc.patient,
				"docstatus": ["!=", 2],
				"has_component": False,
				"status": ["not in", ["Cancelled", "Approved", "Rejected"]],
			},
			pluck="name",
		)
		if observations:
			for obs in observations:
				if doc.status in ["Approved", "Rejected"]:
					observation_doc = frappe.get_doc("Observation", obs)
					if observation_doc.has_result():
						if doc.status == "Approved" and observation_doc.status not in [
							"Approved",
							"Rejected",
						]:
							observation_doc.status = doc.status
							observation_doc.submit()
						if doc.status == "Rejected" and observation_doc.status == "Approved":
							new_doc = frappe.copy_doc(observation_doc)
							new_doc.status = ""
							# A workflow action cannot ask whether the test is repeated,
							# so the replacement is treated as a correction.
							replace_consumables(new_doc, observation_doc, repeat_test=False)
							new_doc.insert()
							observation_doc.cancel()


def has_website_permission(doc: Document, ptype: str, user: str, verbose: bool = False) -> bool:
	return can_print_for_patient(doc.patient, ptype, user)
