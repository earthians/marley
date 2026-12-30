# Copyright (c) 2018, earthians and contributors
# For license information, please see license.txt


import base64
import json

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.query_builder import DocType, Field
from frappe.query_builder.functions import IfNull
from frappe.utils import cint, cstr, flt, get_link_to_form, getdate, time_diff_in_hours
from frappe.utils.formatters import format_value

from erpnext.setup.utils import insert_record

from healthcare.healthcare.doctype.fee_validity.fee_validity import (
	is_free_follow_up_enabled,
	manage_fee_validity,
	query_fee_validity,
	set_sales_invoice_reference,
)
from healthcare.healthcare.doctype.healthcare_settings.healthcare_settings import (
	get_income_account,
)
from healthcare.healthcare.doctype.inpatient_occupancy.inpatient_occupancy import (
	get_coverage_rent_line,
	get_patient_rent_line,
	get_rent_row_qty,
	get_rent_unit_type,
	get_valid_coverage,
	record_occupancy_invoice,
)
from healthcare.healthcare.doctype.inpatient_occupancy.legacy_rent import (
	OPEN_STATUSES,
	get_legacy_rows,
)
from healthcare.healthcare.doctype.inpatient_occupancy.rent_invoice import (
	update_rent_invoice,
	validate_rent_invoice,
)
from healthcare.healthcare.doctype.lab_test.lab_test import create_multiple
from healthcare.healthcare.doctype.observation.observation import new_observation
from healthcare.healthcare.doctype.observation_template.observation_template import (
	get_observation_template_details,
)
from healthcare.healthcare.rebilled_orders import (
	bill_existing_observation,
	move_rebilled_invoice_records,
	move_rebilled_order_work,
	rebill_returned_observation,
	set_results_invoiced,
)


@frappe.whitelist()
def get_healthcare_services_to_invoice(
	patient: str, customer: str, company: str, link_customer: bool | int | float | str = False
) -> list[dict]:
	link_customer = bool(cint(link_customer))
	frappe.has_permission("Sales Invoice", "create", throw=True)
	frappe.has_permission("Patient", "read", patient, throw=True)
	if link_customer:
		frappe.has_permission("Patient", "write", patient, throw=True)
	patient = frappe.get_doc("Patient", patient)
	items_to_invoice = []
	if patient:
		# Customer validated, build a list of billable services
		items_to_invoice += get_appointments_to_invoice(patient, company)
		items_to_invoice += get_encounters_to_invoice(patient, company)
		items_to_invoice += get_lab_tests_to_invoice(patient, company)
		items_to_invoice += get_clinical_procedures_to_invoice(patient, company)
		items_to_invoice += get_inpatient_services_to_invoice(patient, company)
		items_to_invoice += get_emergency_services_to_invoice(patient, company)
		items_to_invoice += get_therapy_plans_to_invoice(patient, company)
		items_to_invoice += get_therapy_sessions_to_invoice(patient, company)
		items_to_invoice += get_service_requests_to_invoice(patient, company)
		items_to_invoice += get_observations_to_invoice(patient, company)
		validate_customer_created(patient, customer, link_customer)
		return items_to_invoice


def validate_customer_created(patient, customer, link_customer):
	message = ""
	if link_customer and customer:
		frappe.db.set_value("Patient", patient.name, "customer", customer)
		message = _("Customer {0} has been linked to Patient").format(customer)
	elif not frappe.db.get_value("Patient", patient.name, "customer"):
		message = _(
			"Patient <b>{0}</b> is not linked to a Customer <b><a href='/app/Form/Patient/{1}'>{1}</a></b>"
		).format(patient.patient_name, patient.name)

	if message:
		frappe.msgprint(message, alert=True)


def get_appointments_to_invoice(patient, company):
	appointments_to_invoice = []
	patient_appointments = frappe.get_list(
		"Patient Appointment",
		pluck="name",
		filters={
			"patient": patient.name,
			"company": company,
			"invoiced": 0,
			"status": ["!=", "Cancelled"],
		},
		order_by="appointment_date",
	)

	for appointment in patient_appointments:
		# Appointments against Service Requests
		# TODO: insurance? do we need this?
		appointment = frappe.get_doc("Patient Appointment", appointment)
		if (
			appointment.template_dt
			and appointment.template_dn
			and appointment.template_dt != "Appointment Type"
		):
			if frappe.db.get_value(appointment.template_dt, appointment.template_dn, "is_billable"):
				appointments_to_invoice.append(
					{
						"reference_type": "Patient Appointment",
						"reference_name": appointment.name,
						"service": frappe.db.get_value(
							appointment.template_dt, appointment.template_dn, "item"
						),
					}
				)
		# Consultation Appointments, should check fee validity
		else:
			if is_free_follow_up_enabled(appointment.practitioner):
				if query_fee_validity(appointment.name, appointment.appointment_date, ignore_status=True):
					continue  # Skip invoicing, fee validity exists

			practitioner_charge = 0
			income_account = None
			service_item = None
			if appointment.practitioner:
				details = get_appointment_billing_item_and_rate(appointment)
				service_item = details.get("service_item")
				practitioner_charge = details.get("practitioner_charge")
				income_account = get_income_account(appointment.practitioner, appointment.company)

			# insurance
			coverage_details = None
			if appointment.insurance_coverage:
				coverage_details = frappe.get_cached_value(
					"Patient Insurance Coverage",
					appointment.insurance_coverage,
					[
						"status",
						"coverage",
						"discount",
						"price_list_rate",
						"item_code",
						"qty",
						"policy_number",
						"coverage_validity_end_date",
						"company",
						"insurance_payor",
					],
					as_dict=True,
				)

			if (
				coverage_details
				and coverage_details.status in ["Approved", "Partly Invoiced"]
				and getdate() <= coverage_details.coverage_validity_end_date
				and company == coverage_details.company
			):
				appointments_to_invoice.append(
					{
						"reference_type": "Patient Appointment",
						"reference_name": appointment.name,
						"income_account": income_account,  # TODO: can be None?
						"insurance_coverage": appointment.insurance_coverage,
						"patient_insurance_policy": coverage_details.policy_number,
						"insurance_payor": coverage_details.insurance_payor,
						"service": coverage_details.item_code,
						"rate": coverage_details.price_list_rate,
						"coverage_percentage": coverage_details.coverage,
						"discount_percentage": coverage_details.discount,
						"coverage_rate": coverage_details.price_list_rate,
						"coverage_qty": coverage_details.qty,
					}
				)
			# insurance
			else:
				# no insurance
				practitioner_charge = 0
				service_item = None
				details = get_appointment_billing_item_and_rate(appointment)
				service_item = details.get("service_item")
				practitioner_charge = details.get("practitioner_charge")
				appointments_to_invoice.append(
					{
						"reference_type": "Patient Appointment",
						"reference_name": appointment.name,
						"service": service_item,
						"rate": practitioner_charge,
						"income_account": income_account,  # TODO: can be None?
					}
				)
				# no insurance

	return appointments_to_invoice


def get_encounters_to_invoice(patient, company):
	if not isinstance(patient, str):
		patient = patient.name
	encounters_to_invoice = []
	encounters = frappe.get_list(
		"Patient Encounter",
		pluck="name",
		filters={"patient": patient, "company": company, "invoiced": False, "docstatus": 1},
	)
	if encounters:
		for encounter in encounters:
			encounter = frappe.get_doc("Patient Encounter", encounter)
			if not encounter.appointment:  # TODO: make if not
				if is_free_follow_up_enabled(encounter.practitioner, "Patient Encounter"):
					if query_fee_validity(
						encounter.name,
						encounter.encounter_date,
						ignore_status=True,
						reference_dt="Patient Encounter",
					):
						continue  # Skip invoicing, fee validity exists

				practitioner_charge = 0
				income_account = None
				service_item = None
				if encounter.practitioner:  # TODO:???
					if encounter.inpatient_record and frappe.db.get_single_value(
						"Healthcare Settings",
						"do_not_bill_inpatient_encounters",  # TODO: move this check before the loop?
					):
						continue

					income_account = get_income_account(encounter.practitioner, encounter.company)
				# insurance
				coverage_details = None
				if encounter.insurance_coverage:
					coverage_details = frappe.get_cached_value(
						"Patient Insurance Coverage",
						encounter.insurance_coverage,
						[
							"status",
							"coverage",
							"discount",
							"price_list_rate",
							"item_code",
							"qty",
							"policy_number",
							"coverage_validity_end_date",
							"company",
							"insurance_payor",
						],
						as_dict=True,
					)

				if (
					coverage_details
					and coverage_details.status in ["Approved", "Partly Invoiced"]
					and getdate() <= coverage_details.coverage_validity_end_date
					and company == coverage_details.company
				):
					encounters_to_invoice.append(
						{
							"reference_type": "Patient Encounter",
							"reference_name": encounter.name,
							"income_account": income_account,
							"insurance_coverage": encounter.insurance_coverage,
							"patient_insurance_policy": coverage_details.policy_number,
							"insurance_payor": coverage_details.insurance_payor,
							"service": coverage_details.item_code,
							"rate": coverage_details.price_list_rate,
							"coverage_percentage": coverage_details.coverage,
							"discount_percentage": coverage_details.discount,
							"coverage_rate": coverage_details.price_list_rate,
							"coverage_qty": coverage_details.qty,
						}
					)
				# insurance
				else:
					# no insurance
					practitioner_charge = 0
					service_item = None
					details = get_appointment_billing_item_and_rate(encounter)
					service_item = details.get("service_item")
					practitioner_charge = details.get("practitioner_charge")

					encounters_to_invoice.append(
						{
							"reference_type": "Patient Encounter",
							"reference_name": encounter.name,
							"service": service_item,
							"rate": practitioner_charge,
							"income_account": income_account,
						}
					)

	return encounters_to_invoice


def get_lab_tests_to_invoice(patient, company):
	lab_tests_to_invoice = []
	lab_tests = frappe.get_list(
		"Lab Test",
		fields=["name", "template"],
		filters={
			"patient": patient.name,
			"company": company,
			"invoiced": False,
			"docstatus": 1,
			"service_request": "",
		},
	)

	# TODO: income_account?
	for lab_test in lab_tests:
		item, is_billable = frappe.get_cached_value(
			"Lab Test Template", lab_test.template, ["item", "is_billable"]
		)
		if is_billable:
			coverage_details = None
			if lab_test.insurance_coverage:
				coverage_details = frappe.get_cached_value(
					"Patient Insurance Coverage",
					lab_test.insurance_coverage,
					[
						"status",
						"coverage",
						"discount",
						"price_list_rate",
						"item_code",
						"qty",
						"policy_number",
						"coverage_validity_end_date",
						"company",
						"insurance_payor",
					],
					as_dict=True,
				)

			if (
				coverage_details
				and coverage_details.status in ["Approved", "Partly Invoiced"]
				and getdate() <= coverage_details.coverage_validity_end_date
				and company == coverage_details.company
			):
				lab_tests_to_invoice.append(
					{
						"reference_type": "Lab Test",
						"reference_name": lab_test.name,
						"insurance_coverage": lab_test.insurance_coverage,
						"patient_insurance_policy": coverage_details.policy_number,
						"insurance_payor": coverage_details.insurance_payor,
						"service": coverage_details.item_code,
						"rate": coverage_details.price_list_rate,
						"coverage_percentage": coverage_details.coverage,
						"discount_percentage": coverage_details.discount,
						"coverage_rate": coverage_details.price_list_rate,
						"coverage_qty": coverage_details.qty,
					}
				)
			else:
				lab_tests_to_invoice.append(
					{"reference_type": "Lab Test", "reference_name": lab_test.name, "service": item}
				)

	return lab_tests_to_invoice


def get_clinical_procedures_to_invoice(patient, company):
	clinical_procedures_to_invoice = []
	procedures = frappe.get_list(
		"Clinical Procedure",
		fields="*",
		filters={
			"patient": patient.name,
			"company": company,
			"invoiced": False,
			"docstatus": 1,
			"service_request": "",
		},
	)
	for procedure in procedures:
		if procedure.appointment:
			continue

		item, is_billable = frappe.get_cached_value(
			"Clinical Procedure Template", procedure.procedure_template, ["item", "is_billable"]
		)
		if procedure.procedure_template and is_billable:
			coverage_details = None
			if procedure.insurance_coverage:
				coverage_details = frappe.get_cached_value(
					"Patient Insurance Coverage",
					procedure.insurance_coverage,
					[
						"status",
						"coverage",
						"discount",
						"price_list_rate",
						"item_code",
						"qty",
						"policy_number",
						"coverage_validity_end_date",
						"company",
						"insurance_payor",
					],
					as_dict=True,
				)

			if (
				coverage_details
				and coverage_details.status in ["Approved", "Partly Invoiced"]
				and getdate() <= coverage_details.coverage_validity_end_date
				and company == coverage_details.company
			):
				clinical_procedures_to_invoice.append(
					{
						"reference_type": "Clinical Procedure",
						"reference_name": procedure.name,
						"insurance_coverage": procedure.insurance_coverage,
						"patient_insurance_policy": coverage_details.policy_number,
						"insurance_payor": coverage_details.insurance_payor,
						"service": coverage_details.item_code,
						"rate": coverage_details.price_list_rate,
						"coverage_percentage": coverage_details.coverage,
						"discount_percentage": coverage_details.discount,
						"coverage_rate": coverage_details.price_list_rate,
						"coverage_qty": coverage_details.qty,
					}
				)
			else:
				clinical_procedures_to_invoice.append(
					{
						"reference_type": "Clinical Procedure",
						"reference_name": procedure.name,
						"service": item,
					}
				)

		# consumables
		# TODO: apply insurance coverage
		if (
			procedure.invoice_separately_as_consumables
			and procedure.consume_stock
			and procedure.status == "Completed"
			and not procedure.consumption_invoiced
		):
			service_item = frappe.db.get_single_value(
				"Healthcare Settings", "clinical_procedure_consumable_item"
			)
			if not service_item:
				msg = _("Please Configure Clinical Procedure Consumable Item in {0}").format(
					get_link_to_form("Healthcare Settings", "Healthcare Settings")
				)

				frappe.throw(msg, title=_("Missing Configuration"))

			clinical_procedures_to_invoice.append(
				{
					"reference_type": "Clinical Procedure",
					"reference_name": procedure.name,
					"service": service_item,
					"rate": procedure.consumable_total_amount,
					"description": procedure.consumption_details,
				}
			)
	return clinical_procedures_to_invoice


def get_observations_to_invoice(patient, company):
	observations_to_invoice = []
	recorded = {"docstatus": 1, "sales_invoice": None}
	# Work an invoice made without an order is billable again once that invoice is cancelled or returned.
	given_back = {"docstatus": ["!=", 2], "sales_invoice": ["is", "set"]}
	# Unfinished work a later invoice billed and gave back again has no invoice link left.
	unbilled_draft = {"docstatus": 0, "sales_invoice": None, "sales_invoice_item": ["is", "set"]}
	observations = []
	for filters in (recorded, given_back, unbilled_draft):
		observations += get_unbilled_observations(patient, company, filters)
	for observation in observations:
		item, is_billable = frappe.get_cached_value(
			"Observation Template", observation.observation_template, ["item", "is_billable"]
		)
		if is_billable:
			observations_to_invoice.append(
				{"reference_type": "Observation", "reference_name": observation.name, "service": item}
			)

	return observations_to_invoice


def get_unbilled_observations(patient, company, filters):
	return frappe.get_list(
		"Observation",
		fields=["name", "observation_template"],
		filters={
			"patient": patient.name,
			"company": company,
			"invoiced": False,
			"service_request": "",
			"parent_observation": None,
			**filters,
		},
	)


def get_inpatient_services_to_invoice(patient, company):
	automatic = frappe.db.get_single_value("Healthcare Settings", "automatically_generate_billable")
	services_to_invoice = get_rent_to_invoice(patient, company, insured_only=automatic)
	return services_to_invoice + get_inpatient_record_items_to_invoice(
		patient, company, issued_stock_only=not automatic
	)


def get_rent_to_invoice(patient, company, insured_only):
	"""Insurance pays the approved days and the patient the rest. With automatic billables,
	the patient's days are already rent rows on the Inpatient Record."""
	services_to_invoice = []
	for occupancy in get_uninvoiced_occupancies(patient, company):
		unit_type = get_rent_unit_type(occupancy)
		if not unit_type:
			continue
		coverage = get_valid_coverage(occupancy, company)
		lines = [get_coverage_rent_line(occupancy, unit_type, coverage)]
		if not insured_only:
			lines.append(get_patient_rent_line(occupancy, unit_type, coverage))
		services_to_invoice += [line for line in lines if line]
	return services_to_invoice


def get_uninvoiced_occupancies(patient, company):
	ip_record = DocType("Inpatient Record")
	ip_occupancy = DocType("Inpatient Occupancy")
	return (
		frappe.qb.from_(ip_occupancy)
		.join(ip_record)
		.on(ip_occupancy.parent == ip_record.name)
		.select(ip_occupancy.star)
		.where(
			(ip_record.patient == patient.name)
			& (ip_record.company == company)
			& (ip_occupancy.invoiced == 0)
		)
		.run(as_dict=True)
	)


def get_inpatient_record_items_to_invoice(patient, company, issued_stock_only=False):
	inpatient_record = frappe.qb.DocType("Inpatient Record")
	record_item = frappe.qb.DocType("Inpatient Record Item")

	query = (
		frappe.qb.from_(record_item)
		.join(inpatient_record)
		.on(record_item.parent == inpatient_record.name)
		.select(
			record_item.name,
			record_item.item_code,
			record_item.quantity,
			record_item.inpatient_occupancy,
			inpatient_record.status,
		)
		.where(
			(inpatient_record.patient == patient.name)
			& (inpatient_record.company == company)
			& (record_item.invoiced == 0)
		)
	)
	if issued_stock_only:
		query = query.where(IfNull(record_item.stock_entry, "") != "")

	rows = query.run(as_dict=True)
	# In an open admission the stays carry an old rent row's days, and the row is kept only for
	# its draft invoice. A discharged admission has only the old row to bill.
	legacy_rows = {
		row.name
		for row in get_legacy_rows(
			[row.name for row in rows if not row.inpatient_occupancy and row.status in OPEN_STATUSES]
		)
	}
	services_to_invoice = []
	for item in rows:
		if item.name in legacy_rows:
			continue
		qty = get_rent_row_qty(item, company) if item.inpatient_occupancy else item.quantity
		if qty:
			services_to_invoice.append(
				{
					"reference_type": "Inpatient Record Item",
					"reference_name": item.name,
					"service": item.item_code,
					"qty": qty,
				}
			)
	return services_to_invoice


def get_emergency_services_to_invoice(patient, company):
	from healthcare.healthcare.doctype.emergency_record.emergency_record import (
		get_billable_service_unit_type,
	)

	services_to_invoice = []
	er = frappe.qb.DocType("Emergency Record")
	eo = frappe.qb.DocType("Emergency Occupancy")

	records = (
		frappe.qb.from_(er)
		.select(er.name, er.consultation_item, er.consultation_charge, er.attending_practitioner)
		.where((er.patient == patient.name) & (er.company == company) & (er.invoiced == 0))
	).run(as_dict=True)
	for record in records:
		if record.consultation_item:
			services_to_invoice.append(
				{
					"reference_type": "Emergency Record",
					"reference_name": record.name,
					"service": record.consultation_item,
					"rate": record.consultation_charge,
					"practitioner": record.attending_practitioner,
					"qty": 1,
				}
			)

	occupancies = (
		frappe.qb.from_(eo)
		.join(er)
		.on(eo.parent == er.name)
		.select(eo.star)
		.where((er.patient == patient.name) & (er.company == company) & (eo.invoiced == 0))
	).run(as_dict=True)
	for occupancy in occupancies:
		unit_type = get_billable_service_unit_type(occupancy.service_unit)
		if not unit_type:
			continue
		coverage_line = get_emergency_coverage_line(occupancy, company)
		if coverage_line:
			services_to_invoice.append(coverage_line)
		else:
			services_to_invoice.append(
				{
					"reference_type": "Emergency Occupancy",
					"reference_name": occupancy.name,
					"service": unit_type.item,
					"qty": get_emergency_occupancy_qty(occupancy, unit_type),
				}
			)

	return services_to_invoice


def get_emergency_occupancy_qty(occupancy, unit_type):
	# Reuse the single source of truth so the Sales Invoice pull path bills the same
	# quantity as the Emergency Record push path (create_sales_invoice / coverage).
	from healthcare.healthcare.doctype.emergency_record.emergency_record import occupancy_qty

	check_out = occupancy.check_out or frappe.utils.now_datetime()
	hours = flt(time_diff_in_hours(check_out, occupancy.check_in))
	return occupancy_qty(hours, unit_type.no_of_hours, unit_type.minimum_billable_qty)


def get_emergency_coverage_line(occupancy, company):
	if not occupancy.insurance_coverage:
		return None
	coverage = frappe.get_cached_value(
		"Patient Insurance Coverage",
		occupancy.insurance_coverage,
		[
			"status",
			"coverage",
			"discount",
			"price_list_rate",
			"item_code",
			"qty",
			"policy_number",
			"coverage_validity_end_date",
			"company",
			"insurance_payor",
		],
		as_dict=True,
	)
	if (
		not coverage
		or coverage.status not in ["Approved", "Partly Invoiced"]
		or getdate() > coverage.coverage_validity_end_date
		or company != coverage.company
	):
		return None
	return {
		"reference_type": "Emergency Occupancy",
		"reference_name": occupancy.name,
		"insurance_coverage": occupancy.insurance_coverage,
		"patient_insurance_policy": coverage.policy_number,
		"insurance_payor": coverage.insurance_payor,
		"service": coverage.item_code,
		"rate": coverage.price_list_rate,
		"coverage_percentage": coverage.coverage,
		"discount_percentage": coverage.discount,
		"coverage_rate": coverage.price_list_rate,
		"coverage_qty": coverage.qty,
		"qty": coverage.qty,
	}


def get_therapy_plans_to_invoice(patient, company):
	therapy_plans_to_invoice = []
	therapy_plans = frappe.get_list(
		"Therapy Plan",
		fields=["therapy_plan_template", "name"],
		filters={
			"patient": patient.name,
			"invoiced": 0,
			"company": company,
			"therapy_plan_template": ("!=", ""),
			"docstatus": 1,
		},
	)
	for plan in therapy_plans:
		therapy_plans_to_invoice.append(
			{
				"reference_type": "Therapy Plan",
				"reference_name": plan.name,
				"service": frappe.db.get_value(
					"Therapy Plan Template", plan.therapy_plan_template, "linked_item"
				),
			}
		)

	return therapy_plans_to_invoice


def get_therapy_sessions_to_invoice(patient, company):
	therapy_sessions_to_invoice = []
	therapy_plans = frappe.db.get_all("Therapy Plan", {"therapy_plan_template": ("!=", "")})
	therapy_plans_created_from_template = []
	for entry in therapy_plans:
		therapy_plans_created_from_template.append(entry.name)

	therapy_sessions = frappe.get_list(
		"Therapy Session",
		fields="*",
		filters={
			"patient": patient.name,
			"invoiced": 0,
			"company": company,
			"therapy_plan": ("not in", therapy_plans_created_from_template),
			"docstatus": 1,
			"service_request": "",
		},
	)
	for therapy in therapy_sessions:
		if not therapy.appointment:
			if therapy.therapy_type and frappe.db.get_value(
				"Therapy Type", therapy.therapy_type, "is_billable"
			):
				# insurance
				coverage_details = None
				if therapy.insurance_coverage:
					coverage_details = frappe.get_cached_value(
						"Patient Insurance Coverage",
						therapy.insurance_coverage,
						[
							"status",
							"coverage",
							"discount",
							"price_list_rate",
							"item_code",
							"qty",
							"policy_number",
							"coverage_validity_end_date",
							"company",
							"insurance_payor",
						],
						as_dict=True,
					)

					if (
						coverage_details
						and coverage_details.status in ["Approved", "Partly Invoiced"]
						and getdate() <= coverage_details.coverage_validity_end_date
						and company == coverage_details.company
					):
						therapy_sessions_to_invoice.append(
							{
								"reference_type": "Therapy Session",
								"reference_name": therapy.name,
								"patient_insurance_policy": coverage_details.policy_number,
								"insurance_coverage": therapy.insurance_coverage,
								"insurance_payor": therapy.insurance_payor,
								"service": coverage_details.item_code,
								"rate": coverage_details.price_list_rate,
								"coverage_percentage": coverage_details.coverage,
								"discount_percentage": coverage_details.discount,
								"coverage_rate": coverage_details.price_list_rate,
								"coverage_qty": coverage_details.qty,
							}
						)
				else:
					therapy_sessions_to_invoice.append(
						{
							"reference_type": "Therapy Session",
							"reference_name": therapy.name,
							"service": frappe.db.get_value("Therapy Type", therapy.therapy_type, "item"),
						}
					)

	return therapy_sessions_to_invoice


def get_service_requests_to_invoice(patient, company):
	orders_to_invoice = []
	service_requests = frappe.get_list(
		"Service Request",
		fields=["*"],
		filters={
			"patient": patient.name,
			"company": company,
			"billing_status": ["!=", "Invoiced"],
			"docstatus": 1,
		},
	)
	for service_request in service_requests:
		item, is_billable = frappe.get_cached_value(
			service_request.template_dt, service_request.template_dn, ["item", "is_billable"]
		)
		# price_list, price_list_currency = frappe.db.get_values(
		# 	"Price List", {"selling": 1}, ["name", "currency"]
		# )[0]
		# args = {
		# 	"doctype": "Sales Invoice",
		# 	"item_code": item,
		# 	"company": service_request.get("company"),
		# 	"customer": frappe.db.get_value("Patient", service_request.get("patient"), "customer"),
		# 	"plc_conversion_rate": 1.0,
		# 	"conversion_rate": 1.0,
		# }
		if is_billable:
			billable_order_qty = (service_request.quantity or 1) - flt(service_request.qty_invoiced)

			coverage_details = None
			if service_request.insurance_coverage:
				coverage_details = frappe.get_cached_value(
					"Patient Insurance Coverage",
					service_request.insurance_coverage,
					[
						"status",
						"coverage",
						"discount",
						"price_list_rate",
						"item_code",
						"qty",
						"qty_invoiced",
						"policy_number",
						"coverage_validity_end_date",
					],
					as_dict=True,
				)

			if (
				coverage_details
				and coverage_details.status in ["Approved", "Partly Invoiced"]
				and getdate() <= coverage_details.coverage_validity_end_date
			):
				# billable qty from insurance coverage
				billable_coverage_qty = flt(coverage_details.qty) - flt(coverage_details.qty_invoiced)
				covered_qty = min(billable_coverage_qty, billable_order_qty)

				if covered_qty > 0:
					orders_to_invoice.append(
						{
							"reference_type": "Service Request",
							"reference_name": service_request.name,
							"patient_insurance_policy": coverage_details.policy_number,
							"insurance_coverage": service_request.insurance_coverage,
							"insurance_payor": service_request.insurance_payor,
							"service": coverage_details.item_code,
							"rate": coverage_details.price_list_rate,
							"coverage_percentage": coverage_details.coverage,
							"discount_percentage": coverage_details.discount,
							"qty": covered_qty,
							"coverage_rate": coverage_details.price_list_rate,
							"coverage_qty": coverage_details.qty,
						}
					)
					billable_order_qty -= covered_qty

			# bill the qty insurance does not cover as a line without insurance
			if billable_order_qty > 0:
				orders_to_invoice.append(
					{
						"reference_type": "Service Request",
						"reference_name": service_request.name,
						"service": item,
						"qty": billable_order_qty,
					}
				)
	return orders_to_invoice


@frappe.whitelist()
def get_appointment_billing_item_and_rate(doc: str | dict | Document):
	if isinstance(doc, str):
		doc = json.loads(doc)
		doc = frappe.get_doc(doc)
	elif isinstance(doc, dict):
		doc = frappe._dict(doc)  # type validation turns a frappe._dict into a plain dict

	service_item = None
	practitioner_charge = None
	department = doc.medical_department if doc.doctype == "Patient Encounter" else doc.department
	service_unit = doc.service_unit if doc.doctype == "Patient Appointment" else None

	is_inpatient = doc.inpatient_record

	if doc.get("practitioner"):
		service_item, practitioner_charge = get_practitioner_billing_details(doc.practitioner, is_inpatient)
		practitioner_charge = discard_blank_charge(service_item, practitioner_charge)

	if not service_item and doc.get("appointment_type"):
		service_item, appointment_charge = get_appointment_type_billing_details(
			doc.appointment_type, department if department else service_unit, is_inpatient
		)
		if not practitioner_charge:
			practitioner_charge = appointment_charge

	if not service_item:
		service_item = get_healthcare_service_item(is_inpatient)

	if not service_item:
		throw_config_service_item(is_inpatient)

	if not is_charge_configured(practitioner_charge) and doc.get("practitioner"):
		throw_config_practitioner_charge(is_inpatient, doc.practitioner)

	if not is_charge_configured(practitioner_charge) and not doc.get("practitioner"):
		throw_config_appointment_type_charge(is_inpatient, doc.appointment_type)

	return {"service_item": service_item, "practitioner_charge": practitioner_charge}


def is_zero_rate_billing_allowed() -> bool:
	return bool(frappe.db.get_single_value("Healthcare Settings", "allow_zero_rate_billing"))


def is_charge_configured(charge: float | None) -> bool:
	if charge is None:
		return False
	return flt(charge) > 0 or is_zero_rate_billing_allowed()


def discard_blank_charge(service_item: str | None, charge: float | None) -> float | None:
	return charge if service_item else (charge or None)


def get_appointment_type_billing_details(appointment_type, dep_su, is_inpatient):
	from healthcare.healthcare.doctype.appointment_type.appointment_type import get_billing_details

	if not dep_su:
		return None, None

	item_list = get_billing_details(appointment_type, dep_su)
	service_item = None
	practitioner_charge = None

	if item_list:
		if is_inpatient:
			service_item = item_list.get("inpatient_visit_charge_item")
			practitioner_charge = item_list.get("inpatient_visit_charge")
		else:
			service_item = item_list.get("op_consulting_charge_item")
			practitioner_charge = item_list.get("op_consulting_charge")

	return service_item, discard_blank_charge(service_item, practitioner_charge)


def throw_config_service_item(is_inpatient):
	service_item_label = (
		_("Inpatient Visit Charge Item") if is_inpatient else _("Out Patient Consulting Charge Item")
	)

	msg = _(
		(f"Please Configure {service_item_label} in ")
		+ """<b><a href='/app/Form/Healthcare Settings'>Healthcare Settings</a></b>"""
	)
	frappe.throw(msg, title=_("Missing Configuration"))


def throw_config_practitioner_charge(is_inpatient, practitioner):
	charge_name = _("Inpatient Visit Charge") if is_inpatient else _("OP Consulting Charge")

	msg = _(
		(f"Please Configure {charge_name} for Healthcare Practitioner")
		+ f""" <b><a href='/app/Form/Healthcare Practitioner/{practitioner}'>{practitioner}</a></b>"""
	)
	frappe.throw(msg, title=_("Missing Configuration"))


def throw_config_appointment_type_charge(is_inpatient, appointment_type):
	charge_name = _("Inpatient Visit Charge") if is_inpatient else _("OP Consulting Charge")

	msg = _(
		(f"Please Configure {charge_name} for Appointment Type")
		+ f""" <b><a href='/app/Form/Appointment type/{appointment_type}'>{appointment_type}</a></b>"""
	)
	frappe.throw(msg, title=_("Missing Configuration"))


def get_practitioner_billing_details(practitioner, is_inpatient):
	service_item = None
	practitioner_charge = None

	if is_inpatient:
		fields = ["inpatient_visit_charge_item", "inpatient_visit_charge"]
	else:
		fields = ["op_consulting_charge_item", "op_consulting_charge"]

	if practitioner:
		service_item, practitioner_charge = frappe.db.get_value(
			"Healthcare Practitioner", practitioner, fields
		)

	return service_item, practitioner_charge


def get_healthcare_service_item(is_inpatient):
	service_item = None

	if is_inpatient:
		service_item = frappe.db.get_single_value("Healthcare Settings", "inpatient_visit_charge_item")
	else:
		service_item = frappe.db.get_single_value("Healthcare Settings", "op_consulting_charge_item")

	return service_item


def get_default_selling_price_list() -> str | None:
	return frappe.db.get_single_value("Selling Settings", "selling_price_list") or frappe.db.get_value(
		"Price List", {"selling": 1}
	)


def manage_invoice_validate(doc, method):
	previous_invoice = doc.get_doc_before_save()
	previous_patient = previous_invoice.patient if previous_invoice else None
	for item in doc.items:
		item.service_unit = item.service_unit or doc.service_unit
		# a row that only inherited the invoice patient follows it when the patient changes
		if not item.patient or item.patient == previous_patient:
			item.patient = doc.patient
	validate_reference_owner(doc)
	validate_shared_observation_items(doc)


def validate_reference_owner(invoice):
	"""An invoice item bills only an order or a result of its own patient and company."""
	for doctype in ("Service Request", "Observation"):
		items = get_reference_items(invoice, doctype)
		records = get_item_references(doctype, items)
		for item in items:
			record = records.get(item.reference_dn)
			if record and (record.patient != item.patient or record.company != invoice.company):
				message, title = get_owner_error(doctype)
				frappe.throw(
					message.format(item.idx, frappe.bold(record.name), frappe.bold(invoice.company)),
					title=title,
				)


def get_owner_error(doctype):
	if doctype == "Observation":
		return (
			_("Row #{0}: Observation {1} is not a result of this patient in company {2}"),
			_("Observation of Another Patient"),
		)
	return (
		_("Row #{0}: Service Request {1} is not an order of this patient in company {2}"),
		_("Service Request of Another Patient"),
	)


def get_reference_items(invoice, doctype):
	return [
		item
		for item in invoice.items
		if item.get("reference_dt") == doctype and item.get("reference_dn") and item.patient
	]


def get_item_references(doctype, items):
	if not items:
		return {}
	names = list({item.reference_dn for item in items})
	records = frappe.get_all(doctype, {"name": ["in", names]}, ["name", "patient", "company"])
	return {record.name: record for record in records}


def manage_invoice_submit_cancel(doc, method):
	if not doc.patient:
		return

	if method == "on_submit":
		validate_rent_invoice(doc)

	billing_method = get_billing_method(doc, method)
	billed_invoice = doc.get("return_against") or doc.name
	if doc.items:
		for item in doc.items:
			if item.get("reference_dt") and item.get("reference_dn"):
				# TODO check
				# if frappe.get_meta(item.reference_dt).has_field("invoiced"):
				set_invoiced(item, billing_method, billed_invoice)
				if item.reference_dt == "Observation":
					rebill_returned_observation(doc, billing_method, item.reference_dn)

				# update Fee validity with Sales Invoice Reference if exists
				if item.reference_dt == "Patient Appointment":
					manage_fee_validity(frappe.get_doc("Patient Appointment", item.reference_dn))
				elif item.reference_dt == "Patient Encounter":
					# an encounter manages its fee validity on submit, and only then, so the
					# invoice is only stamped on a validity that already exists
					set_sales_invoice_reference(
						item.reference_dt,
						item.reference_dn,
						billed_invoice if billing_method == "on_submit" else None,
					)

				# set patient as active if registration invoice
				if item.get("reference_dt") == "Patient":
					registration_item = (
						frappe.db.get_single_value("Healthcare Settings", "registration_item") or None
					)
					if registration_item:
						is_registration = item.item_code == registration_item
					else:
						is_registration = item.item_name == "Registration Fee"

					if is_registration:
						status = "Active" if method == "on_submit" else "Disabled"
						frappe.db.set_value("Patient", item.reference_dn, "status", status)

		if (
			method == "on_submit"
			and not doc.get("is_return")
			and not doc.get("return_against")
			and frappe.db.get_single_value("Healthcare Settings", "create_observation_on_si_submit")
		):
			create_sample_collection_and_observation(doc)
		if doc.get("is_return") or method == "on_cancel":
			set_results_invoiced(doc, billing_method == "on_submit")

	update_rent_invoice(doc)

	if method == "on_submit":
		if frappe.db.get_single_value("Healthcare Settings", "create_lab_test_on_si_submit"):
			create_multiple("Sales Invoice", doc.name)

		# handle insurance
		post_transfer_journal_entry_and_update_coverage(doc)
		doc.reload()

	elif method == "on_cancel":
		if doc.items and (doc.additional_discount_percentage or doc.discount_amount):
			for item in doc.items:
				if (
					item.get("reference_dt")
					and item.get("reference_dn")
					and item.get("reference_dt") == "Patient Appointment"
				):
					frappe.db.set_value(
						item.get("reference_dt"),
						item.get("reference_dn"),
						{
							"paid_amount": item.amount,
							"ref_sales_invoice": None,
						},
					)
		# handle insurance
		update_insurance_coverage(doc)


def update_insurance_coverage(sales_invoice):
	"""
	Updates Insurance coverage invoice details
	NOTE: Journal entries should be cancelled by now via Cancel All
	"""
	for item in sales_invoice.items:
		if item.insurance_coverage:
			coverage = frappe.get_doc("Patient Insurance Coverage", item.insurance_coverage)
			coverage.update_invoice_details(item.qty * -1, item.insurance_coverage_amount * -1)


def post_transfer_journal_entry_and_update_coverage(sales_invoice):
	"""
	1 - Post Journal Entry to Transfer Patient balance for each coverage
	2 - Update Insurance Coverage
	TODO: Posting Journal Entries based on Insurance Payor will reduce number of journal entries,
	but won't be able allow coverage cancel after invoicing. Fix based on feedback
	"""
	for item in sales_invoice.items:
		if not item.insurance_coverage:
			continue

		from healthcare.healthcare.doctype.insurance_payor.insurance_payor import (
			get_insurance_payor_details,
		)

		insurance_payor_details = get_insurance_payor_details(item.insurance_payor, sales_invoice.company)

		if (
			not insurance_payor_details
			or not insurance_payor_details.get("receivable_account")
			or not insurance_payor_details.get("party")
		):
			frappe.throw(
				_("Receivable Account not configured for Insurance Payor").format(item.insurance_payor)
			)

		jv_accounts = []

		jv_accounts.append(
			{
				"account": insurance_payor_details.get("receivable_account"),
				"debit_in_account_currency": item.insurance_coverage_amount,
				"party_type": "Customer",
				"party": insurance_payor_details.get("party"),
				"cost_center": item.cost_center,
			}
		)

		# Post Journal Entry
		jv_accounts.append(
			{
				"account": sales_invoice.debit_to,
				"credit_in_account_currency": item.insurance_coverage_amount,
				"party_type": "Customer",
				"party": sales_invoice.customer,
				"reference_type": "Sales Invoice",
				"reference_name": sales_invoice.name,
				"reference_detail_no": item.name,
				"cost_center": item.cost_center,
			}
		)

		journal_entry = frappe.new_doc("Journal Entry")

		jv_naming_series = frappe.db.get_single_value(
			"Healthcare Settings", "naming_series_for_journal_entry"
		)
		if jv_naming_series:
			journal_entry.naming_series = jv_naming_series

		journal_entry.company = sales_invoice.company
		journal_entry.posting_date = sales_invoice.posting_date
		journal_entry.insurance_coverage = item.insurance_coverage

		for account in jv_accounts:
			journal_entry.append("accounts", account)

		journal_entry.flags.ignore_permissions = True
		journal_entry.submit()

		# Update Insurance Coverage
		coverage = frappe.get_doc("Patient Insurance Coverage", item.insurance_coverage)
		coverage.update_invoice_details(item.qty, item.insurance_coverage_amount)


def get_billing_method(invoice, method):
	"""A credit note undoes its invoice: submitting it unbills, cancelling it bills again."""
	if not invoice.get("is_return"):
		return method
	return "on_cancel" if method == "on_submit" else "on_submit"


def set_invoiced(item, method, ref_invoice=None):
	invoiced = False
	if method == "on_submit":
		validate_invoiced_on_submit(item)
		invoiced = True

	if item.reference_dt == "Clinical Procedure":
		service_item = frappe.db.get_single_value("Healthcare Settings", "clinical_procedure_consumable_item")
		if service_item == item.item_code:
			frappe.db.set_value(item.reference_dt, item.reference_dn, "consumption_invoiced", invoiced)
		else:
			frappe.db.set_value(item.reference_dt, item.reference_dn, "invoiced", invoiced)
	elif item.reference_dt == "Inpatient Occupancy":
		record_occupancy_invoice(item.reference_dn, signed_qty(item, invoiced))
	else:
		if item.reference_dt not in ["Service Request", "Medication Request", "Patient"]:
			frappe.db.set_value(item.reference_dt, item.reference_dn, "invoiced", invoiced)

	if item.reference_dt == "Inpatient Record Item":
		record_occupancy_invoice(get_rent_row_occupancy(item.reference_dn), signed_qty(item, invoiced))

	if item.reference_dt == "Patient Appointment":
		if frappe.db.get_value("Patient Appointment", item.reference_dn, "procedure_template"):
			dt_from_appointment = "Clinical Procedure"
		else:
			dt_from_appointment = "Patient Encounter"
		manage_doc_for_appointment(dt_from_appointment, item.reference_dn, invoiced)
		frappe.db.set_value("Patient Appointment", item.reference_dn, "ref_sales_invoice", ref_invoice)

	elif item.reference_dt == "Lab Prescription":
		manage_prescriptions(invoiced, item.reference_dt, item.reference_dn, "Lab Test", "lab_test_created")

	elif item.reference_dt == "Procedure Prescription":
		manage_prescriptions(
			invoiced, item.reference_dt, item.reference_dn, "Clinical Procedure", "procedure_created"
		)
	elif item.reference_dt in ["Service Request", "Medication Request"]:
		# if order is invoiced, set both order and service transaction as invoiced
		hso = frappe.get_doc(item.reference_dt, item.reference_dn)
		hso.update_invoice_details(signed_qty(item, invoiced))


def signed_qty(item, invoiced):
	"""A cancelled Sales Invoice line takes its qty back. A credit note line has a negative qty."""
	return abs(flt(item.qty)) if invoiced else -abs(flt(item.qty))


def get_rent_row_occupancy(inpatient_record_item):
	"""The stay a rent row bills; None for any other Inpatient Record Item."""
	return frappe.db.get_value("Inpatient Record Item", inpatient_record_item, "inpatient_occupancy")


def validate_invoiced_on_submit(item):
	is_invoiced = False
	if (
		item.reference_dt == "Clinical Procedure"
		and frappe.db.get_single_value("Healthcare Settings", "clinical_procedure_consumable_item")
		== item.item_code
	):
		is_invoiced = frappe.db.get_value(item.reference_dt, item.reference_dn, "consumption_invoiced")

	elif item.reference_dt in ["Service Request", "Medication Request"]:
		billing_status = frappe.db.get_value(item.reference_dt, item.reference_dn, "billing_status")
		is_invoiced = True if billing_status == "Invoiced" else False

	elif item.reference_dt == "Inpatient Occupancy":
		# validate_rent_invoice checks the qty left.
		is_invoiced = False

	elif item.reference_dt == "Patient":
		if frappe.db.get_single_value("Healthcare Settings", "collect_registration_fee"):
			is_invoiced = frappe.db.exists(
				"Sales Invoice Item",
				{
					"name": ["!=", item.name],
					"reference_dn": item.reference_dn,
					"item_name": "Registration Fee",
					"docstatus": 1,
				},
			)

	else:
		is_invoiced = frappe.db.get_value(item.reference_dt, item.reference_dn, "invoiced")

	if is_invoiced:
		frappe.throw(
			_("The item referenced by {0} - {1} is already invoiced").format(
				item.reference_dt, item.reference_dn
			)
		)


def manage_prescriptions(invoiced, ref_dt, ref_dn, dt, created_check_field):
	created = frappe.db.get_value(ref_dt, ref_dn, created_check_field)
	if created:
		# Fetch the doc created for the prescription
		doc_created = frappe.db.get_value(dt, {"prescription": ref_dn})
		frappe.db.set_value(dt, doc_created, "invoiced", invoiced)


def manage_doc_for_appointment(dt_from_appointment, appointment, invoiced):
	dn_from_appointment = frappe.db.get_value(dt_from_appointment, filters={"appointment": appointment})
	if dn_from_appointment:
		frappe.db.set_value(dt_from_appointment, dn_from_appointment, "invoiced", invoiced)


@frappe.whitelist(methods=["POST"])
def get_drugs_to_invoice(
	patient: str,
	company: str,
	customer: str | None = None,
	link_customer: bool = False,
	encounter: str | None = None,
) -> list[dict]:
	frappe.has_permission("Sales Invoice", "create", throw=True)
	frappe.has_permission("Patient", "read", patient, throw=True)
	if link_customer:
		frappe.has_permission("Patient", "write", patient, throw=True)
	validate_customer_created(frappe.get_doc("Patient", patient), customer, link_customer)
	medication_requests = get_medication_requests_to_invoice(patient, company, encounter)
	billable = get_billable_medication_requests(medication_requests)
	return [get_drug_invoice_row(request) for request in medication_requests if request.name in billable]


def get_medication_requests_to_invoice(patient, company, encounter=None):
	"""Submitted, unbilled requests of the patient; the encounter (draft or not) only narrows them."""
	filters = {
		"patient": patient,
		"company": company,
		"billing_status": ["in", ["Pending", "Partly Invoiced"]],
		"docstatus": 1,
	}
	if encounter:
		filters["order_group"] = encounter
	return frappe.get_list(
		"Medication Request",
		fields=[
			"name",
			"medication",
			"medication_item",
			"dosage",
			"period",
			"quantity",
			"qty_invoiced",
			"number_of_repeats_allowed",
			"total_dispensable_quantity",
		],
		filters=filters,
	)


def get_billable_medication_requests(medication_requests):
	"""A request bills when its item is a billable linked item of its Medication, or, without one, an enabled Item."""
	medications = [request.medication for request in medication_requests if request.medication]
	items = [request.medication_item for request in medication_requests if not request.medication]
	billable_links = get_billable_linked_items(medications)
	enabled_items = get_enabled_items(items)
	return {
		request.name
		for request in medication_requests
		if is_billable_medication_request(request, billable_links, enabled_items)
	}


def get_billable_linked_items(medications):
	if not medications:
		return set()
	rows = frappe.get_all(
		"Medication Linked Item",
		filters={"parenttype": "Medication", "parent": ["in", medications], "is_billable": 1},
		fields=["parent", "item"],
	)
	return {(row.parent, row.item) for row in rows}


def get_enabled_items(items):
	if not items:
		return set()
	return set(frappe.get_all("Item", {"name": ["in", items], "disabled": 0}, pluck="name"))


def is_billable_medication_request(request, billable_links, enabled_items):
	if not request.medication_item:
		return False
	if request.medication:
		return (request.medication, request.medication_item) in billable_links
	return request.medication_item in enabled_items


def get_drug_invoice_row(medication_request):
	description = ""
	if medication_request.dosage and medication_request.period:
		description = _("{0} for {1}").format(medication_request.dosage, medication_request.period)
	return {
		"reference_type": "Medication Request",
		"reference_name": medication_request.name,
		"drug_code": medication_request.medication_item,
		"quantity": get_billable_drug_qty(medication_request),
		"description": description,
	}


def get_billable_drug_qty(medication_request):
	quantity = flt(medication_request.quantity)
	qty_invoiced = flt(medication_request.qty_invoiced)
	if not medication_request.number_of_repeats_allowed:
		return quantity - qty_invoiced
	if medication_request.total_dispensable_quantity >= quantity + qty_invoiced:
		return quantity
	return medication_request.total_dispensable_quantity - qty_invoiced


@frappe.whitelist()
def get_children(
	doctype: str,
	parent: str | None = None,
	company: str | None = None,
	is_root: bool = False,
	include_disabled: bool | str = False,
):
	if isinstance(include_disabled, str):
		include_disabled = json.loads(include_disabled)

	parent_fieldname = "parent_" + doctype.lower().replace(" ", "_")
	fields = ["name as value", "is_group as expandable"]

	filters = [["docstatus", "<", 2]]

	if frappe.db.has_column(doctype, "disabled") and not include_disabled:
		filters.append(["disabled", "=", False])

	if is_root:
		filters.append(IfNull(Field(parent_fieldname), "") == "")
		filters.append(["company", "=", company])
		fields += ["service_unit_type"] if doctype == "Healthcare Service Unit" else []
	else:
		filters.append([parent_fieldname, "=", parent])
		fields += (
			["service_unit_type", "allow_appointments", "inpatient_occupancy", "occupancy_status"]
			if doctype == "Healthcare Service Unit"
			else []
		)
		fields += [parent_fieldname + " as parent"]

	service_units = frappe.get_list(doctype, fields=fields, filters=filters)
	for each in service_units:
		if each["expandable"] != 1 or each["value"].startswith("All Healthcare Service Units"):
			continue

		available_count = frappe.db.count(
			"Healthcare Service Unit",
			filters={"parent_healthcare_service_unit": each["value"], "inpatient_occupancy": 1},
		)

		if available_count > 0:
			occupied_count = frappe.db.count(
				"Healthcare Service Unit",
				filters={
					"parent_healthcare_service_unit": each["value"],
					"inpatient_occupancy": 1,
					"occupancy_status": "Occupied",
				},
			)
			# set occupancy status of group node
			each["occupied_of_available"] = f"{occupied_count!s} Occupied of {available_count!s}"

	return service_units


@frappe.whitelist()
def get_patient_vitals(
	patient: str, from_date: str | None = None, to_date: str | None = None
) -> list | bool | None:
	if not patient:
		return

	frappe.has_permission("Patient", "read", patient, throw=True)
	vitals = frappe.get_list(
		"Vital Signs",
		filters={"docstatus": 1, "patient": patient},
		order_by="signs_date, signs_time",
		fields=["*"],
	)

	if len(vitals):
		return vitals
	return False


@frappe.whitelist()
def render_docs_as_html(docs: str | list):
	# docs key value pair {doctype: docname}
	docs = frappe.parse_json(docs)
	docs_html = "<div class='col-md-12 col-sm-12 text-muted'>"
	for doc in docs:
		docs_html += render_doc_as_html(doc["doctype"], doc["docname"])["html"] + "<br/>"
		return {"html": docs_html}


@frappe.whitelist()
def render_doc_as_html(doctype: str, docname: str, exclude_fields: str | list | None = None) -> dict:
	"""
	Render document as HTML
	"""
	frappe.has_permission(doctype, "read", docname, throw=True)
	exclude_fields = exclude_fields or []
	doc = frappe.get_doc(doctype, docname)
	meta = frappe.get_meta(doctype)
	doc_html = section_html = section_label = html = ""
	sec_on = has_data = False
	col_on = 0

	for df in meta.fields:
		# on section break append previous section and html to doc html
		if df.fieldtype == "Section Break":
			if has_data and col_on and sec_on:
				doc_html += section_html + html + "</div>"

			elif has_data and not col_on and sec_on:
				doc_html += f"""
					<br>
					<div class='row'>
						<div class='col-md-12 col-sm-12'>
							<b>{section_label}</b>
						</div>
					</div>
					<div class='row'>
						<div class='col-md-12 col-sm-12'>
							{section_html} {html}
						</div>
					</div>
				"""

			# close divs for columns
			while col_on:
				doc_html += "</div>"
				col_on -= 1

			sec_on = True
			has_data = False
			col_on = 0
			section_html = html = ""

			if df.label:
				section_label = df.label
			continue

		# on column break append html to section html or doc html
		if df.fieldtype == "Column Break":
			if sec_on and not col_on and has_data:
				section_html += f"""
					<br>
					<div class='row'>
						<div class='col-md-12 col-sm-12'>
							<b>{section_label}</b>
						</div>
					</div>
					<div class='row'>
						<div class='col-md-4 col-sm-4'>
							{html}
						</div>
				"""
			elif col_on == 1 and has_data:
				section_html += "<div class='col-md-4 col-sm-4'>" + html + "</div>"
			elif col_on > 1 and has_data:
				doc_html += "<div class='col-md-4 col-sm-4'>" + html + "</div>"
			else:
				doc_html += f"""
					<div class='row'>
						<div class='col-md-12 col-sm-12'>
							{html}
						</div>
					</div>
				"""

			html = ""
			col_on += 1

			if df.label:
				html += "<br>" + df.label
			continue

		# on table iterate through items and create table
		# based on the in_list_view property
		# append to section html or doc html
		if df.fieldtype == "Table":
			items = doc.get(df.fieldname)
			if not items:
				continue
			child_meta = frappe.get_meta(df.options)

			if not has_data:
				has_data = True
			table_head = table_row = ""
			create_head = True

			for item in items:
				table_row += "<tr>"
				for cdf in child_meta.fields:
					if cdf.in_list_view:
						if create_head:
							table_head += "<th class='text-muted'>" + cdf.label + "</th>"
						if item.get(cdf.fieldname):
							table_row += "<td>" + cstr(item.get(cdf.fieldname)) + "</td>"
						else:
							table_row += "<td></td>"

				create_head = False
				table_row += "</tr>"

			if sec_on:
				section_html += f"""
					<table class='table table-condensed bordered'>
						{table_head} {table_row}
					</table>
				"""
			else:
				html += f"""
					<table class='table table-condensed table-bordered'>
						{table_head} {table_row}
					</table>
				"""
			continue

		# on any other field type add label and value to html
		if (
			not df.hidden
			and not df.print_hide
			and doc.get(df.fieldname)
			and df.fieldname not in exclude_fields
		):
			formatted_value = format_value(doc.get(df.fieldname), meta.get_field(df.fieldname), doc)
			html += f"<br>{df.label or df.fieldname} : {formatted_value}"

			if not has_data:
				has_data = True

	if sec_on and col_on and has_data:
		doc_html += section_html + html + "</div></div>"
	elif sec_on and not col_on and has_data:
		doc_html += f"""
			<div class='col-md-12 col-sm-12'>
				<div class='col-md-12 col-sm-12'>
					{section_html} {html}
				</div>
			</div>
		"""
	return {"html": doc_html}


def create_healthcare_service_unit_tree_root(doc, method=None):
	record = [
		{
			"doctype": "Healthcare Service Unit",
			"healthcare_service_unit_name": "All Healthcare Service Units",
			"is_group": 1,
			"company": doc.name,
		}
	]
	insert_record(record)


def validate_sessions(doc, table, label=None):
	"""Validate that each row in a child table has at least one session."""
	for row in doc.get(table) or []:
		if cint(row.no_of_sessions) < 1:
			if label:
				message = _("Row #{0} ({1}): Number of Sessions should be at least 1").format(row.idx, label)
			else:
				message = _("Row #{0}: Number of Sessions should be at least 1").format(row.idx)
			frappe.throw(message)


def validate_nursing_tasks(document):
	if not frappe.db.get_single_value("Healthcare Settings", "validate_nursing_checklists"):
		return True

	filters = {
		"reference_name": document.name,
		"mandatory": 1,
		"status": ["not in", ["Completed", "Cancelled"]],
	}
	tasks = frappe.get_all("Nursing Task", filters=filters)
	if not tasks:
		return True

	frappe.throw(
		_("Please complete linked Nursing Tasks before submission: {}").format(
			", ".join(get_link_to_form("Nursing Task", task.name) for task in tasks)
		)
	)


@frappe.whitelist()
def get_medical_codes(template_dt: str, template_dn: str, code_standard: str | None = None):
	"""returns codification table from templates"""
	filters = {"parent": template_dn, "parenttype": template_dt}

	if code_standard:
		filters["code_system"] = code_standard

	return frappe.db.get_all(
		"Codification Table",
		filters=filters,
		fields=[
			"code_value",
			"code",
			"system",
			"display",
			"definition",
			"code_system",
		],
	)


def company_on_trash(doc, method):
	for su in frappe.get_all("Healthcare Service Unit", {"company": doc.name}):
		service_unit_doc = frappe.get_doc("Healthcare Service Unit", su.get("name"))
		service_unit_doc.flags.on_trash_company = True
		service_unit_doc.delete()


def create_sample_collection_and_observation(doc):
	templates_by_patient = {}
	previous_invoices = set()
	new_orders = set()
	for item in doc.items:
		if bills_existing_result(item):
			continue
		if has_service_request_orders(item):
			previous_invoices |= move_rebilled_order_work(doc, item.reference_dn, item.patient)
			continue
		order = get_ordered_service_request(item)
		if order in new_orders:
			continue  # billed on two lines, one of them insured; its work is made once
		if order:
			new_orders.add(order)
		template = get_invoiced_observation_template(item)
		if template:
			templates_by_patient.setdefault(item.patient, []).append(template)

	for patient, templates in templates_by_patient.items():
		create_patient_observations(doc, patient, templates)
	previous_invoices |= bill_existing_results(doc)
	move_rebilled_invoice_records(doc, previous_invoices)


def bills_existing_result(item):
	return item.get("reference_dt") == "Observation" and bool(item.get("reference_dn"))


def bill_existing_results(doc):
	"""Results the invoice bills go on its report after its new work, so the report status sees both."""
	previous_invoices = set()
	for item in doc.items:
		if bills_existing_result(item):
			previous_invoices |= bill_existing_observation(doc, item.reference_dn)
	return previous_invoices


def has_service_request_orders(item):
	if item.get("reference_dt") != "Service Request" or not item.get("reference_dn"):
		return False
	return any(
		frappe.db.exists(doctype, {"service_request": item.reference_dn})
		for doctype in ("Observation Sample Collection", "Sample Collection", "Observation")
	)


def get_invoiced_observation_template(item):
	template_name = get_billed_observation_template(item)
	if not template_name:
		return None
	template = frappe.get_value(
		"Observation Template",
		template_name,
		[
			"sample_type",
			"sample",
			"medical_department",
			"container_closure_color",
			"name",
			"sample_qty",
			"has_component",
			"sample_collection_required",
		],
		as_dict=True,
	)
	template["child"] = item.name
	template["service_request"] = get_ordered_service_request(item)
	return template


def create_patient_observations(doc, patient, templates):
	sample_collection = create_sample_collection(doc, patient)
	diagnostic_report_required = False
	for template in templates:
		sample_collection, report_required = insert_observation_and_sample_collection(
			doc, patient, template, sample_collection, template.child
		)
		diagnostic_report_required = diagnostic_report_required or report_required

	if sample_collection.get("observation_sample_collection"):
		sample_collection.save(ignore_permissions=True)

	if diagnostic_report_required:
		insert_diagnostic_report(doc, patient, sample_collection.name)


def create_sample_collection(doc, patient):
	patient = frappe.get_doc("Patient", patient)
	sample_collection = frappe.new_doc("Sample Collection")
	sample_collection.patient = patient.name
	sample_collection.patient_age = patient.get_age()
	sample_collection.patient_sex = patient.sex
	sample_collection.company = doc.company
	sample_collection.referring_practitioner = doc.ref_practitioner
	sample_collection.reference_doc = doc.doctype
	sample_collection.reference_name = doc.name
	return sample_collection


def insert_diagnostic_report(doc, patient, sample_collection=None):
	if not frappe.db.exists("Diagnostic Report", {"docname": doc.name, "patient": patient}):
		diagnostic_report = frappe.new_doc("Diagnostic Report")
		diagnostic_report.company = doc.company
		diagnostic_report.patient = patient
		diagnostic_report.ref_doctype = doc.doctype
		diagnostic_report.docname = doc.name
		diagnostic_report.practitioner = doc.ref_practitioner
		diagnostic_report.sample_collection = sample_collection
		diagnostic_report.save(ignore_permissions=True)


def insert_observation_and_sample_collection(
	doc, patient, grp, sample_collection, child=None, parent_observation=None
):
	diag_report_required = False
	if grp.get("has_component"):
		diag_report_required = True

		sample_reqd_component_obs, non_sample_reqd_component_obs = get_observation_template_details(
			grp.get("name")
		)

		# A sub-panel only needs its own Observation here if it has
		# non-sample children to parent - its sample side is chained later.
		current_parent_observation = None
		if parent_observation is None or non_sample_reqd_component_obs:
			current_parent_observation = new_observation(
				patient=patient,
				template=grp.get("name"),
				company=doc.company,
				practitioner=doc.ref_practitioner,
				invoice=doc.name,
				child=child if child else "",
				parent=parent_observation,
				service_request=grp.get("service_request"),
			)

		add_to_sample_collection = has_sample_required_component(grp.get("name"))
		# Only the top-level template gets its own Sample Collection row.
		if add_to_sample_collection and parent_observation is None:
			sample_collection.append(
				"observation_sample_collection",
				{
					"observation_template": grp.get("name"),
					"container_closure_color": grp.get("container_closure_color"),
					"sample": grp.get("sample"),
					"sample_type": grp.get("sample_type"),
					"component_observation_parent": current_parent_observation,
					"reference_child": child if child else "",
					"service_request": grp.get("service_request"),
				},
			)

		# create observation for non sample_collection_reqd grouped templates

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
						patient=patient,
						template=comp,
						company=doc.company,
						practitioner=doc.ref_practitioner,
						parent=current_parent_observation,
						invoice=doc.name,
						child=child if child else "",
					)
					create_non_sample_observations(
						comp,
						sub_observation,
						{
							"patient": patient,
							"company": doc.company,
							"practitioner": doc.ref_practitioner,
							"invoice": doc.name,
							"child": child if child else "",
						},
					)
				else:
					new_observation(
						patient=patient,
						template=comp,
						company=doc.company,
						practitioner=doc.ref_practitioner,
						parent=current_parent_observation,
						invoice=doc.name,
						child=child if child else "",
					)
		# create sample_collection child row for sample_collection_reqd grouped templates
		if len(sample_reqd_component_obs) > 0:
			for comp in sample_reqd_component_obs:
				comp_details = frappe.get_value(
					"Observation Template",
					comp,
					[
						"name",
						"has_component",
						"sample_collection_required",
						"sample",
						"sample_type",
						"container_closure_color",
					],
					as_dict=True,
				)
				if comp_details.get("has_component"):
					# recurse into nested template
					sub_sc, sub_drc = insert_observation_and_sample_collection(
						doc,
						patient,
						comp_details,
						sample_collection,
						child,
						parent_observation=current_parent_observation,
					)
					sample_collection = sub_sc
					diag_report_required = diag_report_required or sub_drc

	else:
		diag_report_required = True
		# create observation for non sample_collection_reqd individual templates
		if not grp.get("sample_collection_required"):
			new_observation(
				patient=patient,
				template=grp.get("name"),
				company=doc.company,
				practitioner=doc.ref_practitioner,
				invoice=doc.name,
				child=child if child else "",
				service_request=grp.get("service_request"),
			)
		else:
			# create sample_colleciton child row for sample_collection_reqd individual templates
			sample_collection.append(
				"observation_sample_collection",
				{
					"observation_template": grp.get("name"),
					"container_closure_color": grp.get("container_closure_color"),
					"sample": grp.get("sample"),
					"sample_type": grp.get("sample_type"),
					"reference_child": child if child else "",
					"service_request": grp.get("service_request"),
				},
			)
	return sample_collection, diag_report_required


def get_ordered_service_request(item):
	"""The order an invoice row bills, so Create Observation on it finds the work."""
	return item.reference_dn if item.reference_dt == "Service Request" else None


def get_billed_observation_template(item):
	"""An observation order bills the template it names; templates can share an item."""
	if item.reference_dt == "Service Request" and item.reference_dn:
		template_doctype, template = frappe.db.get_value(
			"Service Request", item.reference_dn, ["template_dt", "template_dn"]
		) or (None, None)
		return template if template_doctype == "Observation Template" else None
	if item.get("reference_dt"):
		return None
	# An item on two templates is stopped in validate_shared_observation_items.
	templates = get_observation_templates([item.item_code])
	return templates[0].name if len(templates) == 1 else None


def get_observation_templates(items):
	return frappe.get_all("Observation Template", {"item": ["in", items]}, ["name", "item"])


def validate_shared_observation_items(invoice):
	"""A row without an order can't tell which of the templates sharing its item it bills."""
	if invoice.get("is_return") or not frappe.db.get_single_value(
		"Healthcare Settings", "create_observation_on_si_submit"
	):
		return
	items = [item for item in invoice.items if item.item_code and not item.get("reference_dt")]
	if not items:
		return
	templates_by_item = {}
	for template in get_observation_templates([item.item_code for item in items]):
		templates_by_item.setdefault(template.item, []).append(template.name)
	for item in items:
		templates = templates_by_item.get(item.item_code, [])
		if len(templates) > 1:
			frappe.throw(
				_(
					"Row #{0}: Item {1} is on more than one Observation Template ({2}). Bill it through"
					" a Service Request, so the order names the test."
				).format(item.idx, frappe.bold(item.item_code), ", ".join(templates)),
				title=_("Item on Several Observation Templates"),
			)


def has_sample_required_component(template_name):
	"""True if `template_name` has a sample-required leaf anywhere
	beneath it, at any depth - not just among its direct children."""
	sample_reqd_component_obs, non_sample_reqd_component_obs = get_observation_template_details(template_name)
	all_components = sample_reqd_component_obs + non_sample_reqd_component_obs

	for comp in all_components:
		comp_details = frappe.db.get_value(
			"Observation Template",
			comp,
			["has_component", "sample_collection_required"],
			as_dict=True,
		)
		if comp_details.get("has_component"):
			if has_sample_required_component(comp):
				return True
		elif comp_details.get("sample_collection_required"):
			return True

	return False


def create_non_sample_observations(template, parent_observation, observation_kwargs):
	"""Observations for `template`'s non-sample-required children and any
	sub-panel with no sample-required descendants at all, recursively."""
	_, non_sample_reqd_component_obs = get_observation_template_details(template)
	for comp in non_sample_reqd_component_obs:
		comp_has_component = frappe.db.get_value("Observation Template", comp, "has_component")
		if comp_has_component and has_sample_required_component(comp):
			continue
		observation_name = new_observation(template=comp, parent=parent_observation, **observation_kwargs)
		if comp_has_component:
			create_non_sample_observations(comp, observation_name, observation_kwargs)


@frappe.whitelist()
def generate_barcodes(in_val: str | int):
	from io import BytesIO

	from barcode import Code128
	from barcode.writer import ImageWriter

	stream = BytesIO()
	Code128(str(in_val), writer=ImageWriter()).write(
		stream,
		{
			"module_height": 3,
			"text_distance": 0.9,
			"write_text": False,
		},
	)
	barcode_base64 = base64.b64encode(stream.getbuffer()).decode()
	stream.close()

	return barcode_base64


@frappe.whitelist()
def add_node():
	from frappe.desk.treeview import make_tree_args

	args = make_tree_args(**frappe.form_dict)

	if cint(args.is_root):
		args.parent_healthcare_service_unit = None

	frappe.get_doc(args).insert()
