# Copyright (c) 2020, earthians and contributors
# For license information, please see license.txt


import json

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.model.mapper import get_mapped_doc
from frappe.utils import now_datetime

from healthcare.controllers.service_request_controller import (
	CLOSED_APPOINTMENT_STATUSES,
	STOPPED_STATUSES,
	ServiceRequestController,
	set_request_status,
	validate_order_open,
)
from healthcare.healthcare.doctype.insurance_coverage_eligibility.insurance_coverage_eligibility import (
	make_coverage_eligibility,
)
from healthcare.healthcare.doctype.observation.observation import (
	get_order_reference,
	get_order_report,
	lock_report_order,
	new_observation,
)
from healthcare.healthcare.doctype.observation_template.observation_template import (
	get_observation_template_details,
)
from healthcare.healthcare.doctype.sample_collection.sample_collection import (
	create_component_observations,
	set_component_observation_data,
)

# The record that performs an order made from each kind of template.
SERVICE_DOCTYPES = {
	"Lab Test Template": "Lab Test",
	"Clinical Procedure Template": "Clinical Procedure",
	"Therapy Type": "Therapy Session",
	"Observation Template": "Observation",
}


class ServiceRequest(ServiceRequestController):
	def validate(self):
		super().validate()
		self.validate_status_change()
		if self.template_dt and self.template_dn and not self.codification_table:
			template_doc = frappe.get_doc(self.template_dt, self.template_dn)
			for mcode in template_doc.codification_table:
				self.append("codification_table", (frappe.copy_doc(mcode)).as_dict())

	def set_title(self):
		if frappe.flags.in_import and self.title:
			return
		self.title = f"{self.patient_name} - {self.template_dn}"

	def before_insert(self):
		self.status = "draft-Request Status"

		if self.amended_from:
			frappe.db.set_value("Service Request", self.amended_from, "status", "revoked-Request Status")

		if self.template_dt == "Observation Template" and self.template_dn:
			self.sample_collection_required = frappe.db.get_value(
				"Observation Template", self.template_dn, "sample_collection_required"
			)

	def on_submit(self):
		if self.insurance_policy and not self.coverage_eligibility:
			self.make_coverage_eligibility()

	def on_update_after_submit(self):
		if self.billing_status == "Pending" and self.insurance_policy and not self.coverage_eligibility:
			self.make_coverage_eligibility()

	def make_coverage_eligibility(self):
		coverage = make_coverage_eligibility(
			patient=self.patient,
			policy=self.insurance_policy,
			company=self.company,
			template_dt=self.template_dt,
			template_dn=self.template_dn,
			item_code=self.item_code,
			qty=self.quantity,
		)

		if coverage and coverage.get("coverage"):
			self.db_set(
				{
					"coverage_eligibility": coverage.get("coverage"),
					"coverage_status": coverage.get("coverage_status"),
				}
			)

	def before_update_after_submit(self):
		self.validate_status_change()

	def validate_status_change(self):
		if self.has_value_changed("status"):
			self.validate_new_status(self.status)

	def before_cancel(self):
		super().before_cancel()
		self.validate_not_started()

	def validate_new_status(self, status):
		if status in STOPPED_STATUSES:
			self.validate_not_started()

	def validate_not_started(self):
		"""An order that is billed or has work done can't be stopped."""
		self.validate_not_billed()
		started_work = self.get_started_work()
		if started_work:
			frappe.throw(
				_("Service Request {0} has a linked {1}. Cancel or delete it first.").format(
					frappe.bold(self.name), _(started_work)
				),
				title=_("Order Started"),
			)

	def validate_not_billed(self):
		if self.billing_status in ("Partly Invoiced", "Invoiced"):
			frappe.throw(
				_("Service Request {0} is billed. Cancel or return its Sales Invoice first.").format(
					frappe.bold(self.name)
				),
				title=_("Order Billed"),
			)

	def get_started_work(self):
		"""The kind of record that already does this order's work, if any.
		Checks every work type, as a draft order's template can change after work is linked."""
		for service_doctype in SERVICE_DOCTYPES.values():
			if self.has_linked(service_doctype, docstatus=["!=", 2]):
				return service_doctype
		if self.has_linked(
			"Observation Sample Collection", parenttype="Sample Collection", docstatus=["!=", 2]
		):
			return "Sample Collection"
		if self.has_linked("Patient Appointment", status=["not in", CLOSED_APPOINTMENT_STATUSES]):
			return "Patient Appointment"

	def has_linked(self, doctype, **filters):
		return frappe.db.exists(doctype, {"service_request": self.name, **filters})

	def on_cancel(self):
		if self.coverage_eligibility:
			coverage = frappe.get_doc("Insurance Coverage Eligibility", self.coverage_eligibility)
			coverage.cancel()

	def set_order_details(self):
		if not self.template_dt and not self.template_dn:
			frappe.throw(
				_("Order Template Type and Order Template are mandatory to create Service Request"),
				title=_("Missing Mandatory Fields"),
			)

		template = frappe.get_doc(self.template_dt, self.template_dn)
		# set item code
		self.item_code = template.get("item")

		if not self.patient_care_type and template.get("patient_care_type"):
			self.patient_care_type = template.patient_care_type

		if not self.staff_role and template.get("staff_role"):
			self.staff_role = template.staff_role

		if not self.intent:
			self.intent = frappe.db.get_single_value("Healthcare Settings", "default_intent")

		if not self.priority:
			self.priority = frappe.db.get_single_value("Healthcare Settings", "default_priority")

	def update_invoice_details(self, qty):
		"""Bill `qty` more of the order, or take it back when negative."""
		qty_invoiced = self.qty_invoiced + qty
		if qty_invoiced == 0:
			status = "Pending"
		elif qty_invoiced < self.quantity:
			status = "Partly Invoiced"
		else:
			status = "Invoiced"
		self.db_set({"qty_invoiced": qty_invoiced, "billing_status": status})
		self.set_service_invoiced(status == "Invoiced")

	def set_service_invoiced(self, invoiced):
		"""Mark every record that performs the order, not just one of them."""
		service_doctype = SERVICE_DOCTYPES.get(self.template_dt)
		if service_doctype:
			frappe.db.set_value(service_doctype, {"service_request": self.name}, "invoiced", invoiced)


@frappe.whitelist()
def set_service_request_status(service_request: str, status: str) -> None:
	set_request_status("Service Request", service_request, status)


def update_service_request_status(service_request: str, status: str) -> None:
	"""For the submit and cancel hooks of the records that fulfil a request. The
	user may submit a Lab Test without having write access to its request."""
	frappe.db.set_value("Service Request", service_request, "status", status)


@frappe.whitelist()
def make_clinical_procedure(service_request: str, appointment: str | None = None) -> "Document | None":
	if not service_request:
		return

	service_request = frappe.get_cached_doc("Service Request", service_request)

	if (
		frappe.db.get_single_value("Healthcare Settings", "process_service_request_only_if_paid")
		and service_request.billing_status != "Invoiced"
	):
		frappe.throw(
			_("Service Request need to be invoiced before proceeding"),
			title=_("Payment Required"),
		)

	procedure_template = frappe.get_doc("Clinical Procedure Template", service_request.template_dn)

	doc = frappe.new_doc("Clinical Procedure")
	doc.procedure_template = service_request.template_dn
	doc.service_request = service_request.name
	doc.appointment = appointment
	doc.company = service_request.company
	doc.patient = service_request.patient
	doc.patient_name = service_request.patient_name
	doc.patient_sex = service_request.patient_gender
	doc.patient_age = service_request.patient_age_data
	doc.inpatient_record = service_request.inpatient_record
	doc.practitioner = service_request.practitioner
	doc.start_date = service_request.occurrence_date
	doc.start_time = service_request.occurrence_time
	doc.medical_department = service_request.medical_department
	doc.invoiced = 1 if service_request.billing_status == "Invoiced" else 0
	doc.insurance_policy = service_request.insurance_policy
	doc.insurance_payor = service_request.insurance_payor
	doc.coverage_eligibility = service_request.coverage_eligibility
	doc.coverage_status = service_request.coverage_status
	doc.consume_stock = procedure_template.consume_stock
	doc.warehouse = frappe.db.get_value("Company", service_request.company, "default_warehouse")

	if not doc.codification_table and procedure_template.codification_table:
		for code in procedure_template.codification_table:
			doc.append(
				"codification_table",
				(frappe.copy_doc(code)).as_dict(),
			)

	if not doc.items and procedure_template.items:
		for item in procedure_template.items:
			doc.append(
				"items",
				(frappe.copy_doc(item)).as_dict(),
			)

	return doc


@frappe.whitelist()
def make_lab_test(service_request: str) -> "Document | None":
	if not service_request:
		return

	service_request = frappe.get_cached_doc("Service Request", service_request)

	if (
		frappe.db.get_single_value("Healthcare Settings", "process_service_request_only_if_paid")
		and service_request.billing_status != "Invoiced"
	):
		frappe.throw(
			_("Service Request need to be invoiced before proceeding"),
			title=_("Payment Required"),
		)

	doc = frappe.new_doc("Lab Test")
	doc.template = service_request.template_dn
	doc.service_request = service_request.name
	doc.company = service_request.company
	doc.patient = service_request.patient
	doc.patient_name = service_request.patient_name
	doc.patient_sex = service_request.patient_gender
	doc.patient_age = service_request.patient_age_data
	doc.inpatient_record = service_request.inpatient_record
	doc.email = service_request.patient_email
	doc.mobile = service_request.patient_mobile
	doc.practitioner = service_request.practitioner
	doc.requesting_department = service_request.medical_department
	doc.date = service_request.occurrence_date
	doc.time = service_request.occurrence_time
	doc.invoiced = 1 if service_request.billing_status == "Invoiced" else 0
	doc.insurance_policy = service_request.insurance_policy
	doc.insurance_payor = service_request.insurance_payor
	doc.coverage_eligibility = service_request.coverage_eligibility
	doc.coverage_status = service_request.coverage_status

	return doc


@frappe.whitelist()
def make_observation(service_request: str, appointment: str | None = None) -> tuple | None:
	if not service_request:
		return

	service_request = frappe.get_cached_doc("Service Request", service_request)
	lock_report_order(*get_order_reference(service_request))
	validate_order_open(service_request.name, "Observation")

	if (
		frappe.db.get_single_value("Healthcare Settings", "process_service_request_only_if_paid")
		and service_request.billing_status != "Invoiced"
	):
		frappe.throw(
			_("Service Request need to be invoiced before proceeding"),
			title=_("Payment Required"),
		)

	patient = frappe.get_doc("Patient", service_request.patient)
	template = frappe.get_doc("Observation Template", service_request.template_dn)

	sample_collection = ""
	name_ref_in_child = check_observation_sample_exist(service_request)

	if name_ref_in_child:
		return name_ref_in_child[0], name_ref_in_child[1], "New"
	else:
		exist_sample_collection = frappe.db.get_value(
			"Sample Collection",
			{
				"reference_name": service_request.order_group,
				"docstatus": 0,
				"patient": service_request.patient,
			},
			for_update=True,
		)

	if template.has_component:
		# Imported locally - healthcare.utils imports back into this module
		# elsewhere, so a top-level import here would be circular.
		from healthcare.healthcare.utils import (
			create_non_sample_observations,
			has_sample_required_component,
		)

		if exist_sample_collection:
			sample_collection = frappe.get_doc("Sample Collection", exist_sample_collection)
		else:
			sample_collection = create_sample_collection(patient, service_request, appointment)

		# parent
		observation = create_observation(service_request, appointment)

		save_sample_collection = False
		(
			sample_reqd_component_obs,
			non_sample_reqd_component_obs,
		) = get_observation_template_details(service_request.template_dn)
		if len(non_sample_reqd_component_obs) > 0:
			for comp in non_sample_reqd_component_obs:
				comp_has_component = frappe.db.get_value("Observation Template", comp, "has_component")
				if comp_has_component and has_sample_required_component(comp):
					# A mixed sub-panel is chained later, non-sample
					# children included - an Observation here would duplicate it.
					continue
				if comp_has_component:
					# Pure non-sample sub-panel - never chained elsewhere.
					sub_observation = new_observation(
						patient=service_request.patient,
						template=comp,
						company=service_request.company,
						doc="Patient Encounter",
						docname=service_request.order_group,
						parent=observation.name,
						practitioner=service_request.practitioner,
					)
					create_non_sample_observations(
						comp,
						sub_observation,
						{
							"patient": service_request.patient,
							"company": service_request.company,
							"doc": "Patient Encounter",
							"docname": service_request.order_group,
							"practitioner": service_request.practitioner,
						},
					)
				else:
					new_observation(
						patient=service_request.patient,
						template=comp,
						company=service_request.company,
						doc="Patient Encounter",
						docname=service_request.order_group,
						parent=observation.name,
						practitioner=service_request.practitioner,
					)

		# A nested sub-panel with nothing sample-required directly on this
		# level still needs a Sample Collection row for its own descendants.
		if sample_reqd_component_obs or has_sample_required_component(service_request.template_dn):
			save_sample_collection = True
			data = set_component_observation_data(service_request.template_dn)
			# Chain each sub-panel's own Observation, or its leaves would
			# flatten onto this top-level `observation` instead
			# of its real, more specific parent.
			create_component_observations(
				service_request.patient,
				service_request.company,
				service_request.practitioner,
				data,
				observation.name,
				{"doc": "Patient Encounter", "docname": service_request.order_group},
			)
			# append parent template
			sample_collection.append(
				"observation_sample_collection",
				{
					"observation_template": service_request.template_dn,
					"sample": template.sample,
					"sample_type": template.sample_type,
					"container_closure_color": template.container_closure_color,
					"component_observations": json.dumps(data),
					"uom": template.uom,
					"status": "Open",
					"sample_qty": template.sample_qty,
					"component_observation_parent": observation.name,
					"service_request": service_request.name,
					"practitioner": service_request.practitioner,
				},
			)

		if save_sample_collection:
			sample_collection.save(ignore_permissions=True)

	else:
		if template.get("sample_collection_required"):
			if exist_sample_collection:
				sample_collection = frappe.get_doc("Sample Collection", exist_sample_collection)
				sample_collection.append(
					"observation_sample_collection",
					{
						"observation_template": service_request.template_dn,
						"sample": template.sample,
						"sample_type": template.sample_type,
						"container_closure_color": template.container_closure_color,
						"uom": template.uom,
						"status": "Open",
						"sample_qty": template.sample_qty,
						"service_request": service_request.name,
						"practitioner": service_request.practitioner,
					},
				)
				sample_collection.save(ignore_permissions=True)
			else:
				sample_collection = create_sample_collection(patient, service_request, appointment, template)
				sample_collection.save(ignore_permissions=True)
		else:
			observation = create_observation(service_request, appointment)

	diagnostic_report = get_order_report(*get_order_reference(service_request))
	if not diagnostic_report:
		insert_diagnostic_report(service_request, sample_collection.name if sample_collection else None)

	if sample_collection:
		if diagnostic_report and not frappe.db.get_value(
			"Diagnostic Report", diagnostic_report, "sample_collection"
		):
			frappe.db.set_value(
				"Diagnostic Report", diagnostic_report, "sample_collection", sample_collection.name
			)
		return sample_collection.name, "Sample Collection"
	elif observation:
		return observation.name, "Observation"


def create_sample_collection(patient, service_request, appointment=None, template=None):
	sample_collection = frappe.new_doc("Sample Collection")
	sample_collection.patient = patient.name
	sample_collection.patient_age = patient.get_age()
	sample_collection.patient_sex = patient.sex
	sample_collection.appointment = appointment
	sample_collection.company = service_request.company
	sample_collection.referring_practitioner = service_request.practitioner
	sample_collection.reference_doc = service_request.source_doc
	sample_collection.reference_name = service_request.order_group
	if template:
		sample_collection.append(
			"observation_sample_collection",
			{
				"observation_template": service_request.template_dn,
				"sample": template.sample,
				"sample_type": template.sample_type,
				"container_closure_color": template.container_closure_color,
				"uom": template.uom,
				"sample_qty": template.sample_qty,
				"service_request": service_request.name,
				"practitioner": service_request.practitioner,
			},
		)
		sample_collection.save(ignore_permissions=True)
	return sample_collection


def create_observation(service_request, appointment=None):
	doc = frappe.new_doc("Observation")
	doc.posting_datetime = now_datetime()
	doc.patient = service_request.patient
	doc.company = service_request.company
	doc.appointment = appointment
	doc.observation_template = service_request.template_dn
	doc.healthcare_practitioner = service_request.practitioner
	doc.reference_doctype = "Patient Encounter"
	doc.reference_docname = service_request.order_group
	doc.service_request = service_request.name
	# a standalone order has no order_group to mark the Observation as created from it
	doc.flags.created_from_order = True
	doc.insert()
	return doc


def insert_diagnostic_report(doc, sample_collection=None):
	diagnostic_report = frappe.new_doc("Diagnostic Report")
	diagnostic_report.company = doc.company
	diagnostic_report.patient = doc.patient
	diagnostic_report.ref_doctype, diagnostic_report.docname = get_order_reference(doc)
	diagnostic_report.practitioner = doc.practitioner
	diagnostic_report.sample_collection = sample_collection
	diagnostic_report.save(ignore_permissions=True)


def check_observation_sample_exist(service_request):
	"""Locking reads: under REPEATABLE READ a plain read misses work the request
	that held the order lock before this one committed."""
	name_ref_in_child = frappe.db.get_value(
		"Observation Sample Collection",
		{
			"service_request": service_request.name,
			"parenttype": "Sample Collection",
			"docstatus": ["!=", 2],
		},
		"parent",
		for_update=True,
	)
	if name_ref_in_child:
		return name_ref_in_child, "Sample Collection"
	else:
		exist_observation = frappe.db.get_value(
			"Observation",
			{
				"service_request": service_request.name,
				"parent_observation": ["is", "not set"],
				"docstatus": ["!=", 2],
			},
			for_update=True,
		)
		if exist_observation:
			return exist_observation, "Observation"


@frappe.whitelist()
def make_appointment(
	source_name: str, target_doc: "str | Document | None" = None, ignore_permissions: bool = False
) -> "Document":
	def postprocess(source, target):
		set_missing_values(source, target)

	def set_missing_values(source, target):
		if not source.referred_to_practitioner:
			return

		target.department, target.practitioner_name = frappe.db.get_value(
			"Healthcare Practitioner",
			source.referred_to_practitioner,
			["department", "practitioner_name"],
		)

	doc = get_mapped_doc(
		"Service Request",
		source_name,
		{
			"Service Request": {
				"doctype": "Patient Appointment",
				"field_map": {
					"name": "service_request",
					"referred_to_practitioner": "practitioner",
					"template_dn": "appointment_type",
					"source_doc": "reference_doctype",
					"order_group": "reference_docname",
				},
				"field_no_map": ["naming_series", "status", "source"],
			},
		},
		target_doc,
		postprocess,
		ignore_permissions=ignore_permissions,
	)

	return doc


def has_direct_leaf_component(template_name):
	"""Return True if the given template has at least one direct leaf child."""
	sample_reqd_component_obs, non_sample_reqd_component_obs = get_observation_template_details(template_name)
	all_components = sample_reqd_component_obs + non_sample_reqd_component_obs

	for comp in all_components:
		comp_details = frappe.db.get_value(
			"Observation Template",
			comp,
			["has_component", "sample_collection_required"],
			as_dict=True,
		)
		if not comp_details.get("has_component") and comp_details.get("sample_collection_required"):
			return True

	return False
