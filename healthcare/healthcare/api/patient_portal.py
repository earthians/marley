import json
from datetime import datetime

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.query_builder import Case, Order
from frappe.query_builder.functions import Coalesce, IfNull, Max
from frappe.utils import get_datetime, get_email_address, get_time, getdate

import erpnext

from healthcare.healthcare.doctype.observation.observation import get_observation_reference
from healthcare.healthcare.rebilled_orders import get_order_invoice, get_order_invoice_query
from healthcare.healthcare.utils import get_appointment_billing_item_and_rate


@frappe.whitelist()
def get_appointments():
	patients = get_patients_with_relations()

	if not len(patients):
		return

	appointment = frappe.qb.DocType("Patient Appointment")
	encounter = frappe.qb.DocType("Patient Encounter")
	practitioner = frappe.qb.DocType("Healthcare Practitioner")
	patient = frappe.qb.DocType("Patient")
	company = frappe.qb.DocType("Company")

	query = (
		frappe.qb.from_(appointment)
		.left_join(encounter)
		.on((appointment.name == encounter.appointment) & (encounter.docstatus == 1))
		.left_join(practitioner)
		.on(appointment.practitioner == practitioner.name)
		.left_join(patient)
		.on(appointment.patient == patient.name)
		.left_join(company)
		.on(appointment.company == company.name)
		.select(appointment.star)
		.select(encounter.name.as_("encounter"))
		.select(practitioner.image.as_("practitioner_image"))
		.select(patient.image.as_("patient_image"))
		.select(company.default_currency.as_("default_currency"))
		.where(appointment.patient.isin(get_patients_with_relations()))
		.where(appointment.status != "Cancelled")
		.where(appointment.appointment_for == "Practitioner")
		.orderby(appointment.appointment_date, order=Order.desc)
	)

	appointment_details = query.run(as_dict=True)
	printable = get_printable_invoices({row.ref_sales_invoice for row in appointment_details}, patients)
	for row in appointment_details:
		if row.ref_sales_invoice not in printable:
			row.ref_sales_invoice = None

	return appointment_details


@frappe.whitelist()
def get_logged_in_patient():
	patient = frappe.db.exists("Patient", {"status": "Active", "user_id": frappe.session.user})

	if not patient:
		return None

	return {"value": patient, "label": frappe.get_cached_value("Patient", patient, "patient_name")}


@frappe.whitelist()
def get_departments():
	return frappe.db.get_all(
		"Medical Department",
		filters={"show_in_portal": 1},
		fields=["name", "department", "portal_image"],
		order_by="name ASC",
	)


@frappe.whitelist()
def get_practitioners(department: str):
	return frappe.db.get_all(
		"Healthcare Practitioner",
		filters={"department": department, "show_in_portal": 1},
		fields=["name", "practitioner_name", "designation", "department", "image"],
	)


@frappe.whitelist()
def get_patients():
	return frappe.db.get_all(
		"Patient",
		filters={"status": "Active", "name": ["in", get_patients_with_relations()]},
		fields=["name as value", "patient_name as label"],
	)


@frappe.whitelist()
def get_settings():
	return frappe.get_single("Healthcare Settings")


@frappe.whitelist()
def get_slots(practitioner: str | None, date: str | None):
	date = getdate() if date in ["undefined", "", "null"] else getdate(date)
	practitioner = None if practitioner in ["undefined", "", "null"] else practitioner

	if not practitioner:
		return

	current_date = getdate()
	if date < current_date:
		return {"status": "error", "message": "Cannot fetch slots for past dates."}

	practitioner_doc = frappe.get_doc("Healthcare Practitioner", practitioner)
	curr_bookings = frappe.db.get_all(
		"Patient Appointment",
		filters={"practitioner": practitioner_doc.name, "appointment_date": date},
		pluck="appointment_time",
	)
	booked_slots = [(datetime.min + booked_slot).time() for booked_slot in curr_bookings]

	available_slots = full_slots = []
	weekday = date.strftime("%A")

	for schedule_entry in practitioner_doc.practitioner_schedules:
		practitioner_schedule = frappe.get_doc("Practitioner Schedule", schedule_entry.schedule)

		if practitioner_schedule and not practitioner_schedule.disabled:
			available_slots = []
			for time_slot in practitioner_schedule.time_slots:
				if weekday == time_slot.day:
					time = datetime.min + time_slot.from_time
					current_time = get_time(get_datetime())
					time = time.time()
					if date == current_date:
						if time not in booked_slots and time > current_time:
							available_slots.append(time.strftime("%H:%M"))
					else:
						if time not in booked_slots:
							available_slots.append(time.strftime("%H:%M"))
		full_slots.extend(available_slots)

	if len(full_slots) > 0:
		full_slots = list(sorted(full_slots))

	return full_slots if len(full_slots) > 0 else None


@frappe.whitelist()
def make_appointment(practitioner: str, patient: str, date: str, slot: str) -> Document:
	if patient not in get_patients_with_relations():
		frappe.throw(_("You cannot book an appointment for {0}").format(patient), frappe.PermissionError)
	doc = frappe.new_doc("Patient Appointment")
	doc.appointment_type = frappe.db.get_single_value("Healthcare Settings", "default_appointment_type")
	doc.appointment_for = frappe.db.get_value("Appointment Type", doc.appointment_type, "allow_booking_for")
	company = frappe.defaults.get_user_default("company")
	if not company:
		company = frappe.db.get_single_value("Global Defaults", "default_company")
	doc.company = company

	doc.patient = patient
	practitioner = frappe.get_doc("Healthcare Practitioner", practitioner)
	doc.practitioner = practitioner.name
	doc.practitioner_name = practitioner.practitioner_name
	doc.department = practitioner.department
	doc.appointment_date = getdate(date)
	doc.appointment_time = slot

	weekday = getdate(date).strftime("%A")

	for schedule_entry in practitioner.practitioner_schedules:
		# validate_practitioner_schedules(schedule_entry, practitioner)
		practitioner_schedule = frappe.get_doc("Practitioner Schedule", schedule_entry.schedule)
		service_unit = frappe.db.get_value("Healthcare Service Unit", schedule_entry.service_unit, "name")

		if practitioner_schedule and not practitioner_schedule.disabled:
			available_slots = []
			for time_slot in practitioner_schedule.time_slots:
				if weekday == time_slot.day:
					# convert timedelta object to datetime object using a fixed base
					time = datetime.min + time_slot.from_time
					# extracting just the time out of the datetime object
					time = time.time()
					available_slots.append(time.strftime("%H:%M"))

		if frappe.form_dict.get("slot") in available_slots:
			break

	doc.service_unit = service_unit

	practitioner_service = get_appointment_billing_item_and_rate(doc)
	doc.billing_item = practitioner_service["service_item"]
	doc.paid_amount = practitioner_service["practitioner_charge"]
	doc.insert(ignore_permissions=True)

	return doc


@frappe.whitelist()
def get_fees(practitioner: str | None = None, date: str | None = None):
	if not (practitioner or date):
		return

	default_currency = erpnext.get_default_currency()
	default_company = frappe.db.get_single_value("Global Defaults", "default_company")

	doc = frappe._dict(
		{
			"department": frappe.get_cached_value("Healthcare Practitioner", practitioner, "department"),
			"service_unit": "",
			"doctype": "Patient Appointment",
			"inpatient_record": "",
			"practitioner": practitioner,
			"appointment_type": frappe.get_single_value("Healthcare Settings", "default_appointment_type"),
		}
	)

	details = get_appointment_billing_item_and_rate(doc)

	return {
		"details": details,
		"default_currency": default_currency,
		"default_company": default_company,
	}


@frappe.whitelist()
def get_print_format(doctype: str, name: str):
	allowed_doctypes = ["Sales Invoice", "Patient Encounter", "Diagnostic Report"]
	if doctype not in allowed_doctypes:
		frappe.throw(_("Not allowed to print this document."), frappe.PermissionError)

	meta = frappe.get_meta(doctype)

	print_format = (
		"Diagnostic Report" if doctype == "Diagnostic Report" else meta.default_print_format or "Standard"
	)

	letter_head = None
	if meta.has_field("letter_head"):
		letter_head = frappe.db.get_value(doctype, name, "letter_head")

	if not letter_head:
		letter_head = frappe.db.exists("Letter Head", {"is_default": 1})

	return {"letter_head": letter_head, "print_format": print_format}


def get_patients_with_relations(user: str | None = None) -> list[str]:
	user = user or frappe.session.user
	filters = {"status": "Active"}
	if user != "Administrator":
		filters["user_id"] = user

	patients = frappe.db.get_all("Patient", filters=filters, pluck="name")
	relation = frappe.db.get_all("Patient Relation", filters={"parent": ["in", patients]}, pluck="patient")

	return patients + relation


def can_print_for_patient(patient: str | None, ptype: str, user: str) -> bool:
	"""Whether a portal user may read or print a document of `patient`."""
	return ptype in ("read", "print") and patient in get_patients_with_relations(user)


@frappe.whitelist()
def get_orders():
	patients = get_patients_with_relations()
	if not patients:
		return []

	# Get all tests via service requests for the patients
	tests_via_service_requests = get_data_from_service_requests(patients)
	service_request_map = build_order_map(tests_via_service_requests)

	# Get all tests via sale invoice for the patients
	tests_via_invoices = get_data_from_invoices(patients)
	invoice_map = build_order_map(tests_via_invoices, True)

	all_tests = {**service_request_map, **invoice_map}

	# sort by date descending
	sorted_tests = sorted(all_tests.items(), key=lambda x: x[0][1], reverse=True)

	return keep_printable_invoices(list(dict(sorted_tests).values()), patients)


def keep_printable_invoices(cards, patients):
	printable = get_printable_invoices({invoice for card in cards for invoice in card["invoice"]}, patients)
	for card in cards:
		card["invoice"] = [invoice for invoice in card["invoice"] if invoice in printable]
	return cards


def get_printable_invoices(invoices, patients):
	"""An item can bill a patient on another patient's invoice, which they can't print."""
	names = [invoice for invoice in invoices if invoice]
	filters = {"name": ["in", names], "patient": ["in", patients]}
	return set(frappe.get_all("Sales Invoice", filters, pluck="name"))


def build_order_map(orders, from_invoice=False):
	orders_map = {}
	ages = get_patient_ages({row.patient for row in orders})
	for row in orders:
		row["days"] = ages[row.patient]
		# Orders of one encounter billed on separate invoices have separate reports, so separate cards.
		key = (row.order_name, row.order_date, row.patient, row.diagnostic_report)
		card = orders_map.setdefault(key, build_order_card(row))
		invoice = get_row_invoice(row, from_invoice)
		if invoice and invoice not in card["invoice"]:
			card["invoice"].append(invoice)
		card["tests"].append(build_template_dict(row))
	return orders_map


def get_patient_ages(patients):
	"""Age in days of each patient, for the reference ranges."""
	ages = {}
	for patient in patients:
		age = frappe.get_doc("Patient", patient).calculate_age()
		ages[patient] = age.get("age_in_days") or 0
	return ages


def build_order_card(row):
	return {
		"order_name": row.order_name,
		"patient": row.patient,
		"patient_name": row.patient_name,
		"ref_practitioner": row.ref_practitioner_name,
		"order_date": row.order_date,
		"diagnostic_report": row.diagnostic_report,
		"diagnostic_report_status": row.diagnostic_report_status,
		"billing_status": get_card_billing_status(row.billing_status),
		"collection_point": row.collection_point,
		"invoice": [],
		"patient_image": row.patient_image,
		"tests": [],
	}


def get_card_billing_status(billing_status):
	if billing_status in ["Invoiced", "Paid"]:
		return "Paid"
	if billing_status in ["Partly Invoiced", "Partly Paid"]:
		return "Partly Paid"
	return "Unpaid"


def get_row_invoice(row, from_invoice):
	if get_card_billing_status(row.billing_status) == "Unpaid":
		return None
	return row.order_name if from_invoice else get_order_invoice(row.service_request)


def build_template_dict(row):
	test_dict = {
		"observation_template": row.observation_template,
		"service_request": row.get("service_request"),
		"observation": row.observation,
		"reference": get_observation_reference(row) if row.observation else None,
		"result": get_observation_result(row) if row.observation else None,
		"uom": row.permitted_unit,
		"observation_status": "Approved" if row.observation else "Pending",
		"sample_collection_required": row.sample_collection_required,
		"sample_collection": row.sample_collection,
		"observation_sample_collection": row.observation_sample_collection,
		"sample_collection_status": row.sample_collection_status,
		"collection_date_time": row.collection_date_time,
		"has_component": row.has_component,
		"children": [],
	}

	if row.has_component:
		test_dict["children"] = get_child_observations(row)

	return test_dict


def get_child_observations(row):
	if not row.has_component:
		return []

	child_templates = frappe.db.get_all(
		"Observation Component",
		filters={
			"parent": row.observation_template,
			"parentfield": "observation_component",
			"parenttype": "Observation Template",
		},
		pluck="observation_template",
	)

	components = []
	if row.component_observations and isinstance(row.component_observations, str):
		components = json.loads(row.component_observations)

	child_observations = []

	if row.observation:
		child_observations = frappe.get_all(
			"Observation",
			filters={"parent_observation": row.observation, "docstatus": 1, "status": "Approved"},
			fields=["*"],
		)

	results = []
	for obs in child_observations:
		sample_details = next(
			(item for item in components if item.get("observation_template") == obs.observation_template),
			None,
		)
		results.append(
			{
				"observation_template": obs.observation_template,
				"service_request": obs.get("service_request"),
				"observation": obs.name,
				"observation_status": "Approved" if obs.get("docstatus") == 1 else "Pending",
				"reference": get_observation_reference(obs),
				"result": get_observation_result(obs) if obs.get("docstatus") == 1 else None,
				"uom": obs.get("permitted_unit"),
				"sample_collection_required": obs.sample_collection_required,
				"sample_collection": row.sample_collection,
				"observation_sample_collection": row.observation_sample_collection,
				"sample_collection_status": sample_details.get("status") if sample_details else None,
				"collection_date_time": sample_details.get("collection_date_time")
				if sample_details
				else None,
				"has_component": obs.get("has_component"),
			}
		)
		child_templates.remove(obs.observation_template)

	if child_templates:
		for child in child_templates:
			sample_details = next(
				(item for item in components if item["observation_template"] == child), None
			)
			obs = frappe._dict(
				{
					"observation_template": child,
					"gender": row.gender,
					"days": row.days,
				}
			)
			template_doc = frappe.db.get_value(
				"Observation Template", child, ["permitted_unit", "sample_collection_required"], as_dict=True
			)

			results.append(
				{
					"observation_template": child,
					"service_request": row.get("service_request"),
					"observation": None,
					"reference": get_observation_reference(obs) if obs else None,
					"result": None,
					"uom": template_doc.permitted_unit,
					"observation_status": None,
					"sample_collection_required": template_doc.sample_collection_required,
					"sample_collection": row.sample_collection,
					"observation_sample_collection": row.observation_sample_collection,
					"sample_collection_status": sample_details.get("status") if sample_details else None,
					"has_component": template_doc.has_component,
				}
			)

	return results


def get_data_from_service_requests(patients):
	service_request = frappe.qb.DocType("Service Request")
	observation = frappe.qb.DocType("Observation")
	observation_template = frappe.qb.DocType("Observation Template")
	sample_collection = frappe.qb.DocType("Sample Collection")
	sample_collection_item = frappe.qb.DocType("Observation Sample Collection")
	diagnostic_report = frappe.qb.DocType("Diagnostic Report")
	invoice_report = frappe.qb.DocType("Diagnostic Report").as_("invoice_report")
	patient = frappe.qb.DocType("Patient")
	# Mirrors get_root_observations: work billed on an invoice is on that invoice's report,
	# also while its root waits for approval, or for its sample before it has a root.
	root_invoice = Coalesce(get_order_root_invoice(service_request), get_order_invoice_query(service_request))
	billed = invoice_report.name.notnull()
	# Mirrors get_order_reference: an order without an encounter reports on itself.
	grouped = IfNull(service_request.order_group, "") != ""
	report_doctype = Case().when(grouped, service_request.source_doc).else_("Service Request")
	order_name = Case().when(grouped, service_request.order_group).else_(service_request.name)

	rows = (
		frappe.qb.from_(service_request)
		.left_join(observation)
		.on(
			(service_request.name == observation.service_request)
			# A sampled child carries its panel's order too; get_child_observations lists it under the panel.
			& (IfNull(observation.parent_observation, "") == "")
			& (observation.docstatus == 1)
			& (observation.status == "Approved")
		)
		.left_join(observation_template)
		.on(service_request.template_dn == observation_template.name)
		.left_join(sample_collection_item)
		.on(service_request.name == sample_collection_item.service_request)
		.left_join(sample_collection)
		.on(sample_collection_item.parent == sample_collection.name)
		.left_join(diagnostic_report)
		.on((diagnostic_report.ref_doctype == report_doctype) & (diagnostic_report.docname == order_name))
		.left_join(invoice_report)
		.on(
			(invoice_report.ref_doctype == "Sales Invoice")
			& (invoice_report.docname == root_invoice)
			& (invoice_report.patient == service_request.patient)
		)
		.left_join(patient)
		.on(service_request.patient == patient.name)
		.select(
			service_request.name.as_("service_request"),
			order_name.as_("order_name"),
			service_request.patient,
			service_request.patient_name,
			service_request.practitioner.as_("ref_practitioner"),
			service_request.practitioner_name.as_("ref_practitioner_name"),
			service_request.order_date,
			service_request.billing_status,
			service_request.template_dn.as_("observation_template"),
		)
		.select(
			observation.name.as_("observation"),
			observation.result,
		)
		.select(
			observation_template.permitted_unit,
			observation_template.permitted_data_type,
			observation_template.sample_collection_required,
			observation_template.has_component,
		)
		.select(
			sample_collection_item.name.as_("observation_sample_collection"),
			sample_collection_item.parent.as_("sample_collection"),
			sample_collection_item.collection_date_time,
			sample_collection_item.component_observations.as_("component_observations"),
		)
		.select(
			sample_collection.status.as_("sample_collection_status"),
			sample_collection.collection_point,
		)
		.select(
			Case().when(billed, invoice_report.name).else_(diagnostic_report.name).as_("diagnostic_report"),
			Case()
			.when(billed, invoice_report.status)
			.else_(diagnostic_report.status)
			.as_("diagnostic_report_status"),
		)
		.select(
			patient.sex.as_("gender"),
			patient.image.as_("patient_image"),
		)
		.where(service_request.patient.isin(patients))
		.where(service_request.status != "revoked-Request Status")
		.where(service_request.docstatus != 2)
		.where(service_request.template_dt == "Observation Template")
		.orderby(service_request.order_date, order=Order.desc)
	)

	return rows.run(as_dict=True)


def get_order_root_invoice(service_request):
	"""The invoice billing the order's root observation, approved or not."""
	root = frappe.qb.DocType("Observation").as_("order_root")
	return (
		frappe.qb.from_(root)
		.select(Max(root.sales_invoice))
		.where(
			(root.service_request == service_request.name)
			& (IfNull(root.parent_observation, "") == "")
			& (root.docstatus != 2)
		)
	)


def get_data_from_invoices(patients):
	diagnostic_report = frappe.qb.DocType("Diagnostic Report")
	si_item = frappe.qb.DocType("Sales Invoice Item")
	si = frappe.qb.DocType("Sales Invoice")
	observation = frappe.qb.DocType("Observation")
	billed_result = frappe.qb.DocType("Observation").as_("billed_result")
	observation_template = frappe.qb.DocType("Observation Template")
	sample_collection = frappe.qb.DocType("Sample Collection")
	sample_collection_item = frappe.qb.DocType("Observation Sample Collection")
	patient = frappe.qb.DocType("Patient")
	bills_new_work = billed_result.name.isnull()

	rows = (
		frappe.qb.from_(diagnostic_report)
		.left_join(si_item)
		.on(
			(diagnostic_report.docname == si_item.parent)
			# Rows that bill no order: new work, or an existing result.
			& (si_item.reference_dn.isnull() | (si_item.reference_dt == "Observation"))
			& (si_item.patient == diagnostic_report.patient)
		)
		.left_join(si)
		.on(si.name == si_item.parent)
		.left_join(billed_result)
		.on((si_item.reference_dt == "Observation") & (billed_result.name == si_item.reference_dn))
		.left_join(observation_template)
		.on(
			# An existing result names its template; new work is found by the item it bills.
			(bills_new_work & (si_item.item_code == observation_template.item))
			| (billed_result.observation_template == observation_template.name)
		)
		.left_join(sample_collection)
		.on(
			(diagnostic_report.docname == sample_collection.reference_name)
			& (sample_collection.patient == diagnostic_report.patient)
		)
		.left_join(sample_collection_item)
		.on(
			(sample_collection.name == sample_collection_item.parent)
			& (observation_template.name == sample_collection_item.observation_template)
		)
		.left_join(observation)
		.on(
			(
				(diagnostic_report.docname == observation.sales_invoice)
				| (sample_collection.name == observation.reference_docname)
			)
			& (observation.patient == diagnostic_report.patient)
			& (observation.docstatus == 1)
			& (observation.status == "Approved")
			& (observation_template.name == observation.observation_template)
			# New work is the result made for this invoice row; an existing result is the one it names.
			& (
				(bills_new_work & (observation.sales_invoice_item == si_item.name))
				| (observation.name == billed_result.name)
			)
		)
		.left_join(patient)
		.on(diagnostic_report.patient == patient.name)
		.select(
			diagnostic_report.docname.as_("order_name"),
			diagnostic_report.patient,
			diagnostic_report.patient_name,
			diagnostic_report.practitioner.as_("ref_practitioner"),
			diagnostic_report.practitioner_name.as_("ref_practitioner_name"),
			diagnostic_report.reference_posting_date.as_("order_date"),
			diagnostic_report.name.as_("diagnostic_report"),
			diagnostic_report.status.as_("diagnostic_report_status"),
		)
		.select(
			si.status.as_("billing_status"),
		)
		.select(
			observation_template.name.as_("observation_template"),
			observation_template.permitted_unit,
			observation_template.permitted_data_type,
			observation_template.sample_collection_required,
			observation_template.has_component,
		)
		.select(
			observation.name.as_("observation"),
			observation.result,
		)
		.select(
			sample_collection_item.name.as_("observation_sample_collection"),
			sample_collection_item.parent.as_("sample_collection"),
			sample_collection_item.collection_date_time,
			sample_collection_item.component_observations.as_("component_observations"),
		)
		.select(
			sample_collection.status.as_("sample_collection_status"),
			sample_collection.collection_point,
		)
		.select(
			patient.sex.as_("gender"),
			patient.image.as_("patient_image"),
		)
		.where(diagnostic_report.patient.isin(patients))
		.where(observation_template.name.isnotnull())
		.where(si.docstatus == 1)
		.orderby(diagnostic_report.reference_posting_date, order=Order.desc)
		.orderby(si_item.idx, order=Order.asc)
	)

	return rows.run(as_dict=True)


def get_observation_result(obs_data):
	return obs_data.get("result")


def get_payment_gateway():
	return frappe.db.get_single_value("Healthcare Settings", "payment_gateway")


def get_payer_email() -> str | None:
	return get_email_address()


def get_controller(payment_gateway):
	if "payments" in frappe.get_installed_apps():
		from payments.utils import get_payment_gateway_controller

		return get_payment_gateway_controller(payment_gateway)


def validate_currency(payment_gateway, currency):
	controller = get_controller(payment_gateway)
	controller().validate_transaction_currency(currency)


def get_own_appointment_patient(doctype: str, docname: str) -> str:
	if doctype != "Patient Appointment":
		frappe.throw(_("Online payment is only available for appointments."), frappe.PermissionError)
	patient = frappe.db.get_value("Patient Appointment", docname, "patient")
	if not patient or patient not in get_patients_with_relations():
		frappe.throw(_("You cannot pay for this appointment."), frappe.PermissionError)
	return patient


@frappe.whitelist(methods=["POST"])
def get_payment_link(
	doctype: str,
	docname: str,
	title: str,
	amount: float,
	total_amount: float,
	currency: str,
	redirect_to: str,
):
	patient = get_own_appointment_patient(doctype, docname)
	payment_gateway = get_payment_gateway()
	amount_with_gst = total_amount if total_amount != amount else 0

	payment = record_payment(patient, doctype, docname, amount, currency, amount_with_gst)
	controller = get_controller(payment_gateway)

	payment_details = {
		"amount": total_amount,
		"title": f"Payment for {doctype} {title} {docname}",
		"description": f"{patient}'s Consultation Charge payment for {title}",
		"reference_doctype": doctype,
		"reference_docname": docname,
		"payer_email": get_payer_email(),
		"payer_name": patient,
		"currency": currency,
		"payment_gateway": payment_gateway,
		"redirect_to": redirect_to,
		"payment": payment.name,
	}
	if payment_gateway == "Razorpay":
		order = controller.create_order(**payment_details)
		payment_details.update({"order_id": order.get("id")})

	url = controller.get_payment_url(**payment_details)

	return url


def record_payment(
	patient,
	doctype,
	docname,
	amount,
	currency,
	amount_with_gst=0,
):
	payment_doc = frappe.new_doc("Healthcare Payment Record")
	payment_doc.update(
		{
			"user": frappe.session.user,
			"patient": patient,
			"amount": amount,
			"currency": currency,
			"amount_with_gst": amount_with_gst,
			"payment_for_doctype": doctype,
			"payment_for_document": docname,
		}
	)

	payment_doc.save(ignore_permissions=True)
	return payment_doc


def update_payment_record(doctype, docname):
	request = frappe.get_all(
		"Integration Request",
		{
			"reference_doctype": doctype,
			"reference_docname": docname,
			"owner": frappe.session.user,
		},
		order_by="creation desc",
		limit=1,
	)

	if len(request):
		data = frappe.db.get_value("Integration Request", request[0].name, "data")
		data = frappe._dict(json.loads(data))

		payment_gateway = data.get("payment_gateway")
		if payment_gateway == "Razorpay":
			payment_id = "razorpay_payment_id"
		elif "Stripe" in payment_gateway:
			payment_id = "stripe_token_id"
		else:
			payment_id = "order_id"

		payment_doc = frappe.get_doc("Healthcare Payment Record", data.payment)
		payment_doc.update(
			{
				"status": "Captured",
				"payment_id": data.get(payment_id),
				"order_id": data.get("order_id"),
				"signature": data.get("razorpay_signature") or data.get("signature"),
			},
		)
		payment_doc.save(ignore_permissions=True)
