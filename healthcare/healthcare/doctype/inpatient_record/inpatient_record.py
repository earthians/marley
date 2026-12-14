# Copyright (c) 2018, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt


import json
from datetime import datetime
from math import ceil

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.model.mapper import get_mapped_doc
from frappe.utils import (
	cint,
	flt,
	get_datetime,
	get_link_to_form,
	getdate,
	now,
	now_datetime,
	time_diff_in_hours,
	today,
)

from erpnext.stock.get_item_details import ItemDetailsCtx, get_item_details

from healthcare.healthcare.doctype.healthcare_settings.healthcare_settings import get_account
from healthcare.healthcare.doctype.inpatient_occupancy.inpatient_occupancy import (
	close_at_discharge,
	get_drafted_rows,
	get_patient_qty,
	get_rent_unit_type,
	get_valid_coverage,
	has_insured_rent_pending,
	is_rent_pending,
	is_rent_row_pending,
)
from healthcare.healthcare.doctype.inpatient_occupancy.legacy_rent import get_legacy_rows
from healthcare.healthcare.doctype.nursing_task.nursing_task import NursingTask
from healthcare.healthcare.doctype.patient_insurance_coverage.patient_insurance_coverage import (
	make_insurance_coverage as generate_insurance_coverage,
)
from healthcare.healthcare.utils import get_default_selling_price_list, validate_nursing_tasks

# Insurance approves a stay in steps of half a unit, and at least one step.
CLAIM_QTY_STEP = 0.5

ADMISSION_ORDER_FIELDS = (
	"patient",
	"admission_encounter",
	"referring_practitioner",
	"company",
	"medical_department",
	"primary_practitioner",
	"secondary_practitioner",
	"admission_ordered_for",
	"admission_service_unit_type",
	"expected_length_of_stay",
	"admission_instruction",
	"admission_nursing_checklist_template",
	"paid_amount",
)
TREATMENT_COUNSELLING_ORDER_FIELDS = (
	*ADMISSION_ORDER_FIELDS,
	"treatment_plan_template",
	"inpatient_record",
)
DISCHARGE_ORDER_FIELDS = (
	"discharge_ordered_date",
	"discharge_encounter",
	"discharge_practitioner",
	"followup_date",
	"discharge_instructions",
	"discharge_note",
	"discharge_nursing_checklist_template",
)


class InpatientRecord(Document):
	def after_insert(self):
		frappe.db.set_value("Patient", self.patient, "inpatient_record", self.name)
		frappe.db.set_value("Patient", self.patient, "inpatient_status", self.status)

		if self.admission_encounter:  # Update encounter
			frappe.db.set_value(
				"Patient Encounter",
				self.admission_encounter,
				{"inpatient_record": self.name, "inpatient_status": self.status},
			)

			filters = {"order_group": self.admission_encounter, "docstatus": 1}
			medication_requests = frappe.get_all("Medication Request", filters, ["name"])
			service_requests = frappe.get_all("Service Request", filters, ["name"])

			for service_request in service_requests:
				frappe.db.set_value(
					"Service Request",
					service_request.name,
					{"inpatient_record": self.name, "inpatient_status": self.status},
				)

			for medication_request in medication_requests:
				frappe.db.set_value(
					"Medication Request",
					medication_request.name,
					{"inpatient_record": self.name, "inpatient_status": self.status},
				)

		if self.admission_nursing_checklist_template:
			NursingTask.create_nursing_tasks_from_template(
				template=self.admission_nursing_checklist_template,
				doc=self,
			)

		insert_pending_service_request(self)

	def validate(self):
		self.validate_dates()
		self.validate_already_scheduled_or_admitted()
		if self.status in ["Discharged", "Cancelled"]:
			frappe.db.set_value("Patient", self.patient, {"inpatient_status": None, "inpatient_record": None})

		set_item_rate(self)
		set_total(self)

	def validate_dates(self):
		if (getdate(self.expected_discharge) < getdate(self.scheduled_date)) or (
			getdate(self.discharge_ordered_date) < getdate(self.scheduled_date)
		):
			frappe.throw(_("Expected and Discharge dates cannot be less than Admission Schedule date"))

		for entry in self.inpatient_occupancies:
			if (
				entry.check_in
				and entry.check_out
				and get_datetime(entry.check_in) > get_datetime(entry.check_out)
			):
				frappe.throw(
					_("Row #{0}: Check Out datetime cannot be less than Check In datetime").format(entry.idx)
				)

	def validate_already_scheduled_or_admitted(self):
		inpatient_record = frappe.qb.DocType("Inpatient Record")

		open_records = (
			frappe.qb.from_(inpatient_record)
			.select(inpatient_record.name, inpatient_record.status)
			.where(inpatient_record.status.isin(["Admission Scheduled", "Admitted", "Discharge Scheduled"]))
			.where(inpatient_record.name != self.name)
			.where(inpatient_record.patient == self.patient)
			.limit(1)
		).run(as_dict=True)

		if open_records:
			frappe.throw(self.get_open_record_message(open_records[0]), title=_("Already Admitted"))

	def get_open_record_message(self, open_record):
		if frappe.has_permission("Inpatient Record", "read", open_record.name):
			return _("Patient {0} already has Inpatient Record {1} with status {2}").format(
				self.patient, get_link_to_form("Inpatient Record", open_record.name), _(open_record.status)
			)
		return _("Patient {0} already has an Inpatient Record with status {1}").format(
			self.patient, _(open_record.status)
		)

	@frappe.whitelist()
	def admit(
		self,
		service_unit: str,
		check_in: str | datetime,
		expected_discharge: str | datetime | None = None,
		currency: str | None = None,
		price_list: str | None = None,
	):
		validate_status(
			self,
			"Admission Scheduled",
			_("Only a scheduled admission can be admitted. Inpatient Record {0} is {1}."),
		)
		validate_check_in_not_in_future(check_in)
		admit_patient(self, service_unit, check_in, expected_discharge, currency, price_list)
		create_orders_from_treatment_counselling(self)

	@frappe.whitelist()
	def discharge(self):
		validate_status(
			self,
			"Discharge Scheduled",
			_("Only a scheduled discharge can be completed. Inpatient Record {0} is {1}."),
		)
		discharge_patient(self)

	@frappe.whitelist()
	def transfer(
		self,
		service_unit: str | None,
		check_in: str | datetime,
		leave_from: str | None = None,
		txred: int = 0,
	):
		validate_check_in_not_in_future(check_in)
		if leave_from:
			patient_leave_service_unit(self, check_in, leave_from)
		if service_unit:
			transfer_patient(self, service_unit, check_in, txred)

	def onload(self):
		self.set_onload("automatic_billables", has_automatic_billables())

	@frappe.whitelist()
	def add_service_unit_rent_to_billable_items(self):
		"""Rent rows exist only with automatic billables; otherwise the bill takes rent from the
		stay itself."""
		if not has_automatic_billables():
			return
		stays = self.get_billable_stays()
		if not stays:
			return

		billing_context = get_billing_context(self)
		item_details_by_code = get_item_details_by_code([unit_type.item for occupancy, unit_type in stays])
		for occupancy, unit_type in stays:
			item = item_details_by_code[unit_type.item]
			self.set_rent_row(occupancy, unit_type, item, get_rent_rate(billing_context, item.name))
			occupancy.scheduled_billing_time = now()

		self.save()

	def get_billable_stays(self):
		"""Each stay in a billable bed, with the bed's Service Unit Type."""
		stays = [(occupancy, get_rent_unit_type(occupancy)) for occupancy in self.inpatient_occupancies]
		return [(occupancy, unit_type) for occupancy, unit_type in stays if unit_type]

	def set_rent_row(self, occupancy, unit_type, item, rate):
		"""One uninvoiced row for each stay, holding the rent not billed yet that insurance
		does not pay. The insured days are billed from the stay itself."""
		qty = get_patient_qty(occupancy, unit_type, get_valid_coverage(occupancy, self.company))
		rows = self.remove_rent_rows(self.get_uninvoiced_rent_rows(occupancy.name), keep=1 if qty else 0)
		if not qty:
			return

		row = rows[0] if rows else self.append_rent_row(occupancy, item)
		row.uom = unit_type.uom
		row.quantity = qty
		row.rate = rate

	def remove_rent_rows(self, rows, keep):
		"""Remove the stay's rows past the first `keep`, but not one a saved invoice draft bills:
		the draft would link a missing row. Returns the rows kept, drafted ones first."""
		if len(rows) <= keep:
			return rows
		drafted = get_drafted_rows([row.name for row in rows])
		rows = sorted(rows, key=lambda row: row.name not in drafted)
		for row in rows[keep:]:
			if row.name not in drafted:
				self.remove(row)
		return rows[:keep] + [row for row in rows[keep:] if row.name in drafted]

	def get_uninvoiced_rent_rows(self, occupancy_name):
		return [row for row in self.items if row.inpatient_occupancy == occupancy_name and not row.invoiced]

	def append_rent_row(self, occupancy, item):
		return self.append(
			"items",
			{
				"item_code": item.name,
				"item_name": item.item_name,
				"stock_uom": item.stock_uom,
				"inpatient_occupancy": occupancy.name,
			},
		)

	@frappe.whitelist()
	def create_insurance_coverage(self):
		if self.insurance_policy and self.inpatient_occupancies:
			if any(not data_row.insurance_coverage for data_row in self.inpatient_occupancies):
				for inpatient_occupancy in self.inpatient_occupancies:
					if inpatient_occupancy.left and not inpatient_occupancy.insurance_coverage:
						service_unit_type = frappe.db.get_value(
							"Healthcare Service Unit", inpatient_occupancy.service_unit, "service_unit_type"
						)
						service_unit_type = frappe.get_doc("Healthcare Service Unit Type", service_unit_type)
						hours_occupied = flt(
							time_diff_in_hours(inpatient_occupancy.check_out, inpatient_occupancy.check_in), 2
						)
						qty = get_claim_qty(hours_occupied, service_unit_type.no_of_hours)
						coverage = self.make_insurance_coverage(service_unit_type.name, qty)
						if coverage and coverage.get("coverage"):
							frappe.db.set_value(
								"Inpatient Occupancy",
								inpatient_occupancy.name,
								{
									"insurance_coverage": coverage.get("coverage"),
									"coverage_status": coverage.get("coverage_status"),
								},
							)
			else:
				frappe.throw(_("Claim already created for all Inpatient Occupancies"))

	def make_insurance_coverage(self, service_unit_type, qty):
		return generate_insurance_coverage(
			patient=self.patient,
			policy=self.insurance_policy,
			company=self.company,
			template_dt="Healthcare Service Unit Type",
			template_dn=service_unit_type,
			qty=qty,
		)


def get_claim_qty(hours: float, hours_per_unit: int) -> float:
	"""The stay in half units, rounded up, and at least half a unit. The precision keeps a
	float error from adding half a unit."""
	if not hours_per_unit:
		return CLAIM_QTY_STEP
	steps = ceil(flt(hours / hours_per_unit / CLAIM_QTY_STEP, 3))
	return max(steps * CLAIM_QTY_STEP, CLAIM_QTY_STEP)


@frappe.whitelist()
def schedule_inpatient(admission_order: str | dict) -> None:
	frappe.has_permission("Inpatient Record", "create", throw=True)
	if isinstance(admission_order, str):
		admission_order = json.loads(admission_order)  # admission order via Encounter

	validate_admission_ordered_for(admission_order.get("admission_ordered_for"))
	if admission_order.get("treatment_plan_template") and frappe.db.get_value(
		"Treatment Plan Template",
		admission_order.get("treatment_plan_template"),
		"treatment_counselling_required_for_ip",
	):
		make_treatment_counselling(admission_order)
	else:
		create_inpatient_record(admission_order)


def validate_admission_ordered_for(admission_ordered_for):
	if admission_ordered_for and getdate(admission_ordered_for) < getdate(today()):
		frappe.throw(
			_("Admission Ordered For {0} cannot be earlier than today").format(
				frappe.format(admission_ordered_for, "Date")
			),
			title=_("Invalid Admission Date"),
		)


def create_inpatient_record(admission_order):
	if isinstance(admission_order, str):
		admission_order = json.loads(admission_order)

	if not admission_order or not admission_order["patient"] or not admission_order["admission_encounter"]:
		frappe.throw(_("Missing required details, did not create Inpatient Record"))

	inpatient_record = frappe.new_doc("Inpatient Record")

	set_details_from_ip_order(inpatient_record, admission_order, ADMISSION_ORDER_FIELDS)

	# Patient details
	patient = frappe.get_doc("Patient", admission_order["patient"])
	inpatient_record.patient = patient.name
	inpatient_record.patient_name = patient.patient_name
	inpatient_record.gender = patient.sex
	inpatient_record.blood_group = patient.blood_group
	inpatient_record.dob = patient.dob
	inpatient_record.mobile = patient.mobile
	inpatient_record.email = patient.email
	inpatient_record.phone = patient.phone
	inpatient_record.scheduled_date = today()

	# Set encounter details
	encounter = frappe.get_doc("Patient Encounter", admission_order["admission_encounter"])
	if encounter and encounter.symptoms:
		set_ip_child_records(inpatient_record, "chief_complaint", encounter.symptoms)

	if encounter and encounter.diagnosis:
		set_ip_child_records(inpatient_record, "diagnosis", encounter.diagnosis)

	if encounter and encounter.drug_prescription:
		set_ip_child_records(inpatient_record, "drug_prescription", encounter.drug_prescription)

	if encounter and encounter.lab_test_prescription:
		set_ip_child_records(inpatient_record, "lab_test_prescription", encounter.lab_test_prescription)

	if encounter and encounter.procedure_prescription:
		set_ip_child_records(inpatient_record, "procedure_prescription", encounter.procedure_prescription)

	if encounter and encounter.therapies:  # Therapies
		set_ip_child_records(inpatient_record, "therapies", encounter.therapies)

	inpatient_record.insurance_policy = encounter.insurance_policy
	inpatient_record.status = "Admission Scheduled"
	inpatient_record.save(ignore_permissions=True)
	return inpatient_record.name


@frappe.whitelist()
def schedule_discharge(discharge_order: str) -> None:
	discharge_order = json.loads(discharge_order)
	inpatient_record_id = frappe.db.get_value("Patient", discharge_order["patient"], "inpatient_record")

	if inpatient_record_id:
		frappe.has_permission("Inpatient Record", "write", inpatient_record_id, throw=True)
		inpatient_record = frappe.get_doc("Inpatient Record", inpatient_record_id)
		validate_status(
			inpatient_record,
			"Admitted",
			_("Only an admitted patient can have a discharge scheduled. Inpatient Record {0} is {1}."),
		)

		set_details_from_ip_order(inpatient_record, discharge_order, DISCHARGE_ORDER_FIELDS)
		stamp_discharge_order(inpatient_record)
		inpatient_record.status = "Discharge Scheduled"
		inpatient_record.save(ignore_permissions=True)

		frappe.db.set_value(
			"Patient", discharge_order["patient"], "inpatient_status", inpatient_record.status
		)
		if inpatient_record.discharge_encounter:
			frappe.db.set_value(
				"Patient Encounter",
				inpatient_record.discharge_encounter,
				"inpatient_status",
				inpatient_record.status,
			)

		if inpatient_record.discharge_nursing_checklist_template:
			NursingTask.create_nursing_tasks_from_template(
				inpatient_record.discharge_nursing_checklist_template,
				inpatient_record,
				start_time=now_datetime(),
			)


def stamp_discharge_order(inpatient_record):
	"""The discharge times are the server's, whatever the order sends."""
	inpatient_record.discharge_ordered_datetime = now_datetime()
	inpatient_record.discharge_ordered_date = getdate(inpatient_record.discharge_ordered_datetime)
	inpatient_record.discharge_datetime = None


def set_details_from_ip_order(doc, ip_order, fields):
	for fieldname in fields:
		if fieldname in ip_order:
			doc.set(fieldname, ip_order[fieldname])


def set_ip_child_records(inpatient_record, inpatient_record_child, encounter_child):
	for item in encounter_child:
		table = inpatient_record.append(inpatient_record_child)
		for df in table.meta.get("fields"):
			table.set(df.fieldname, item.get(df.fieldname))


def check_out_inpatient(inpatient_record):
	if inpatient_record.inpatient_occupancies:
		for inpatient_occupancy in inpatient_record.inpatient_occupancies:
			if inpatient_occupancy.left != 1:
				close_at_discharge(inpatient_occupancy)
				check_out_of_bed(inpatient_occupancy, now_datetime())


def check_out_of_bed(inpatient_occupancy, check_out):
	"""A bed left without a check out would bill rent until now, and stay occupied."""
	inpatient_occupancy.left = 1
	inpatient_occupancy.check_out = check_out
	frappe.db.set_value(
		"Healthcare Service Unit", inpatient_occupancy.service_unit, "occupancy_status", "Vacant"
	)


def discharge_patient(inpatient_record):
	validate_nursing_tasks(inpatient_record)

	refresh_rent_rows(inpatient_record)
	validate_inpatient_invoicing(inpatient_record)

	validate_incomplete_service_requests(inpatient_record)

	check_out_inpatient(inpatient_record)
	inpatient_record.discharge_datetime = now_datetime()
	inpatient_record.status = "Discharged"

	inpatient_record.save(ignore_permissions=True)
	close_active_nursing_care_plans(inpatient_record)


def refresh_rent_rows(inpatient_record):
	"""The daily job skips a discharged record, so the rent rows must be current now, also
	when a coverage changed or expired since the last run. A refused discharge rolls them
	back, so Generate Billables writes them before the bill."""
	inpatient_record.add_service_unit_rent_to_billable_items()


def has_automatic_billables():
	return frappe.db.get_single_value("Healthcare Settings", "automatically_generate_billable")


def close_active_nursing_care_plans(inpatient_record):
	active_plans = frappe.get_all(
		"Nursing Care Plan",
		filters={
			"inpatient_record": inpatient_record.name,
			"status": "Active",
		},
		pluck="name",
	)

	for plan_name in active_plans:
		plan = frappe.get_doc("Nursing Care Plan", plan_name)
		if plan.patient != inpatient_record.patient:
			# Legacy mismatches must not block discharge or retain the wrong admission.
			plan.inpatient_record = None
		plan.status = "Closed"
		plan.save(ignore_permissions=True)


def validate_inpatient_invoicing(inpatient_record):
	if frappe.db.get_single_value("Healthcare Settings", "allow_discharge_despite_unbilled_services"):
		return

	pending_invoices = get_pending_invoices(inpatient_record)

	if pending_invoices:
		message = _("Cannot mark Inpatient Record as Discharged since there are unbilled services. ")

		formatted_doc_rows = ""

		for doctype, docnames in pending_invoices.items():
			formatted_doc_rows += f"""
				<td>{doctype}</td>
				<td>{docnames}</td>
			</tr>"""

		message += f"""
			<table class='table'>
				<thead>
					<th>{_("Healthcare Service")}</th>
					<th>{_("Documents")}</th>
				</thead>
				{formatted_doc_rows}
			</table>
		"""

		frappe.throw(message, title=_("Unbilled Services"), is_minimizable=True, wide=True)


def get_pending_invoices(inpatient_record):
	pending_invoices = {}
	automatic = frappe.db.get_single_value("Healthcare Settings", "automatically_generate_billable")
	unbilled_stays = [
		occupancy.service_unit
		for occupancy in inpatient_record.inpatient_occupancies
		if (
			has_insured_rent_pending(occupancy, inpatient_record.company)
			if automatic
			else is_rent_pending(occupancy)
		)
	]
	if unbilled_stays:
		pending_invoices["Inpatient Occupancy"] = ", ".join(unbilled_stays)

	if automatic:
		pending_items = get_pending_items(inpatient_record)
		if pending_items:
			pending_invoices["Items"] = ", ".join(pending_items)

	if not frappe.db.get_single_value("Healthcare Settings", "do_not_bill_inpatient_encounters"):
		docs = ["Patient Appointment", "Patient Encounter", "Lab Test", "Clinical Procedure"]
	else:
		docs = ["Lab Test", "Clinical Procedure"]

	for doc in docs:
		doc_name_list = get_unbilled_inpatient_docs(doc, inpatient_record)
		if doc_name_list:
			pending_invoices = get_pending_doc(doc, doc_name_list, pending_invoices)

	return pending_invoices


def get_pending_items(inpatient_record):
	"""An old rent row kept for its draft invoice is billed by that draft; the stay's own row
	carries its days."""
	uninvoiced = [item for item in inpatient_record.items if not item.invoiced]
	legacy_rows = {row.name for row in get_legacy_rows([item.name for item in uninvoiced])}
	return [
		item.item_code
		for item in uninvoiced
		if item.name not in legacy_rows and is_item_pending(item, inpatient_record.company)
	]


def is_item_pending(item, company):
	return not item.inpatient_occupancy or is_rent_row_pending(item, company)


def get_pending_doc(doc, doc_name_list, pending_invoices):
	if doc_name_list:
		doc_ids = False
		for doc_name in doc_name_list:
			doc_link = get_link_to_form(doc, doc_name.name)
			if doc_ids:
				doc_ids += ", " + doc_link
			else:
				doc_ids = doc_link
		if doc_ids:
			pending_invoices[doc] = doc_ids

	return pending_invoices


def get_unbilled_inpatient_docs(doc, inpatient_record):
	filters = {
		"patient": inpatient_record.patient,
		"inpatient_record": inpatient_record.name,
		"docstatus": 1,
	}
	if doc in ["Service Request", "Medication Request"]:
		filters.update(
			{
				"billing_status": "Pending",
			}
		)
	else:
		if doc == "Patient Encounter":
			filters.update(
				{
					"appointment": "",
				}
			)
		else:
			del filters["docstatus"]
		filters.update(
			{
				"invoiced": 0,
			}
		)
	if doc in ["Lab Test", "Clinical Procedure"]:
		filters.update(
			{
				"docstatus": ["<", 2],
				"service_request": "",
			}
		)
	return frappe.db.get_list(doc, filters=filters)


def admit_patient(
	inpatient_record, service_unit, check_in, expected_discharge=None, currency=None, price_list=None
):
	validate_nursing_tasks(inpatient_record)

	inpatient_record.admitted_datetime = check_in
	inpatient_record.status = "Admitted"
	inpatient_record.expected_discharge = expected_discharge
	inpatient_record.currency = currency or inpatient_record.currency
	inpatient_record.price_list = price_list

	inpatient_record.set("inpatient_occupancies", [])
	transfer_patient(inpatient_record, service_unit, check_in)

	frappe.db.set_value(
		"Patient",
		inpatient_record.patient,
		{"inpatient_status": "Admitted", "inpatient_record": inpatient_record.name},
	)


def validate_check_in_not_in_future(check_in):
	if get_datetime(check_in) > now_datetime():
		frappe.throw(
			_("Check In {0} cannot be later than the current time").format(
				frappe.format(check_in, "Datetime")
			),
			title=_("Invalid Check In"),
		)


def transfer_patient(inpatient_record, service_unit, check_in, txred=0):
	if any(
		(inpat_occup.service_unit == service_unit and inpat_occup.left == 0)
		for inpat_occup in inpatient_record.inpatient_occupancies
	):
		return

	# Keep the vacancy check and the subsequent occupancy update in the same row lock.
	status = frappe.db.get_value("Healthcare Service Unit", service_unit, "occupancy_status", for_update=True)
	if status != "Vacant":
		frappe.throw(
			_(
				"The selected Service Unit <strong>{0}</strong> is already occupied. Please choose a vacant Service Unit."
			).format(service_unit),
			title=_("Service Unit Occupied"),
		)

	if not txred:
		for inpat_occup in inpatient_record.inpatient_occupancies:
			if inpat_occup.transferred_for_procedure == 0 and inpat_occup.left == 0:
				check_out_of_bed(inpat_occup, check_in)

	item_line = inpatient_record.append("inpatient_occupancies", {})
	item_line.service_unit = service_unit
	item_line.check_in = check_in
	item_line.transferred_for_procedure = cint(txred)

	inpatient_record.save(ignore_permissions=True)

	frappe.db.set_value("Healthcare Service Unit", service_unit, "occupancy_status", "Occupied")


def patient_leave_service_unit(inpatient_record, check_out, leave_from):
	if inpatient_record.inpatient_occupancies:
		for inpatient_occupancy in inpatient_record.inpatient_occupancies:
			if inpatient_occupancy.left != 1 and inpatient_occupancy.service_unit == leave_from:
				check_out_of_bed(inpatient_occupancy, check_out)
	inpatient_record.save(ignore_permissions=True)


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_leave_from(
	doctype: str | None, txt: str, searchfield: str | None, start: int, page_len: int, filters: dict
):
	docname = filters["docname"]
	frappe.has_permission("Inpatient Record", "read", docname, throw=True)

	io = frappe.qb.DocType("Inpatient Occupancy")

	query = (
		frappe.qb.from_(io)
		.select(io.service_unit)
		.where(io.parent == docname)
		.where(io.parenttype == "Inpatient Record")
		.where(io.parentfield == "inpatient_occupancies")
		.where(io.left != 1)
	)

	if txt:
		query = query.where(io.service_unit.like(f"%{txt}%"))

	return query.limit(page_len).offset(start).run()


@frappe.whitelist()
def set_ip_order_cancelled(inpatient_record: str, reason: str, encounter: str | None = None) -> None:
	frappe.has_permission("Inpatient Record", "write", inpatient_record, throw=True)
	inpatient_record = frappe.get_doc("Inpatient Record", inpatient_record)
	validate_status(
		inpatient_record,
		"Admission Scheduled",
		_("Only a scheduled admission can be cancelled. Inpatient Record {0} is {1}."),
	)
	validate_cancellation_encounter(inpatient_record, encounter)
	inpatient_record.status = "Cancelled"
	inpatient_record.reason_for_cancellation = reason
	inpatient_record.cancellation_encounter = encounter
	inpatient_record.cancellation_datetime = now_datetime()
	inpatient_record.save(ignore_permissions=True)
	frappe.db.set_value(
		"Patient Encounter",
		{"inpatient_record": inpatient_record.name},
		{"inpatient_status": None, "inpatient_record": None},
	)


def validate_status(inpatient_record, required_status, message):
	if inpatient_record.status != required_status:
		frappe.throw(
			message.format(inpatient_record.name, _(inpatient_record.status)), title=_("Invalid Status")
		)


def validate_cancellation_encounter(inpatient_record, encounter):
	if encounter and (
		frappe.db.get_value("Patient Encounter", encounter, "inpatient_record") != inpatient_record.name
	):
		frappe.throw(
			_("Patient Encounter {0} is not linked to Inpatient Record {1}").format(
				encounter, inpatient_record.name
			)
		)


@frappe.whitelist()
def cancel_amend_treatment_counselling(args: str | dict, treatment_counselling: str):
	if isinstance(args, str):
		args = json.loads(args)
	frappe.has_permission("Treatment Counselling", "create", throw=True)
	tpc_doc = frappe.get_doc("Treatment Counselling", treatment_counselling)
	tpc_doc.check_permission("cancel")
	tpc_doc.flags.ignore_validate = True
	tpc_doc.cancel()
	make_treatment_counselling(args, amended_from=treatment_counselling)


@frappe.whitelist()
def make_discharge_summary(
	source_name: str, target_doc: Document | None = None, ignore_permissions: bool = False
) -> Document:
	doclist = get_mapped_doc(
		"Inpatient Record",
		source_name,
		{
			"Inpatient Record": {
				"doctype": "Discharge Summary",
				"field_map": {
					"name": "inpatient_record",
				},
				"field_no_map": ["naming_series", "status", "chief_complaint", "diagnosis"],
			},
		},
		target_doc,
	)

	return doclist


@frappe.whitelist()
def create_treatment_counselling(ip_order: str | dict):
	frappe.has_permission("Treatment Counselling", "create", throw=True)
	make_treatment_counselling(ip_order)


def make_treatment_counselling(ip_order, amended_from=None):
	if isinstance(ip_order, str):
		ip_order = json.loads(ip_order)
	financial_counselling = frappe.new_doc("Treatment Counselling")
	set_details_from_ip_order(financial_counselling, ip_order, TREATMENT_COUNSELLING_ORDER_FIELDS)
	financial_counselling.amended_from = amended_from
	financial_counselling.encounter_status = "Admission Scheduled"
	financial_counselling.status = "Active"
	financial_counselling.save(ignore_permissions=True)


@frappe.whitelist()
def create_stock_entry(items: str | list, inpatient_record: str):
	items = frappe.parse_json(items)
	ip_record_doc = frappe.get_doc("Inpatient Record", inpatient_record)
	stock_entry = frappe.new_doc("Stock Entry")

	stock_entry.stock_entry_type = "Material Issue"
	stock_entry.to_warehouse = ip_record_doc.warehouse
	stock_entry.company = ip_record_doc.company
	expense_account = get_account(None, "expense_account", "Healthcare Settings", ip_record_doc.company)
	for item in items:
		se_child = stock_entry.append("items")
		se_child.item_code = item.get("item_code")
		se_child.uom = item.get("uom")
		se_child.qty = item.get("quantity")
		se_child.s_warehouse = ip_record_doc.warehouse
		cost_center = frappe.get_cached_value("Company", ip_record_doc.company, "cost_center")
		se_child.cost_center = cost_center
		se_child.expense_account = expense_account
	stock_entry.save().submit()

	return stock_entry.name


def set_item_rate(doc):
	items_without_rate = [item for item in doc.items if not item.rate]
	if items_without_rate:
		billing_context = get_billing_context(doc)
		for item in items_without_rate:
			item.rate = get_billing_rate(billing_context, item.item_code)

	for item in doc.items:
		item.amount = flt(item.rate) * flt(item.quantity)


def get_billing_context(doc) -> dict:
	price_list = doc.price_list or get_default_selling_price_list()
	if not price_list:
		frappe.throw(
			_("Set a Price List on Inpatient Record {0}, or create a selling Price List").format(
				get_link_to_form("Inpatient Record", doc.name)
			),
			title=_("Price List Missing"),
		)

	currency = doc.currency or frappe.get_cached_value("Price List", price_list, "currency")
	return {
		"company": doc.company,
		"customer": frappe.db.get_value("Patient", doc.patient, "customer"),
		"selling_price_list": price_list,
		"price_list_currency": currency,
		"currency": currency,
	}


def get_billing_rate(billing_context: dict, item_code: str) -> float:
	ctx = ItemDetailsCtx(
		{
			**billing_context,
			"doctype": "Sales Invoice",
			"item_code": item_code,
			"plc_conversion_rate": 1.0,
			"conversion_rate": 1.0,
			"qty": 1,
		}
	)
	return flt(get_item_details(ctx).get("price_list_rate"))


def get_item_details_by_code(item_codes: list[str]) -> dict:
	items = frappe.get_all(
		"Item", filters={"name": ["in", item_codes]}, fields=["name", "item_name", "stock_uom"]
	)
	return {item.name: item for item in items}


def get_rent_rate(billing_context: dict, item_code: str) -> float:
	rate = get_billing_rate(billing_context, item_code)
	if not rate:
		frappe.msgprint(
			_("Item Price for {0} is set to zero. Please verify.").format(
				get_link_to_form("Item", item_code)
			),
			alert=1,
			indicator="warning",
			title=_("Warning!"),
		)
	return rate


def add_occupied_service_unit_in_ip_to_billables():
	if not frappe.db.get_single_value("Healthcare Settings", "automatically_generate_billable"):
		return

	inpatient_records = frappe.get_all(
		"Inpatient Record", {"status": ("in", ["Admitted", "Discharge Scheduled"])}, pluck="name"
	)
	for inpatient_record in inpatient_records:
		add_billables_for_inpatient_record(inpatient_record)


def add_billables_for_inpatient_record(inpatient_record: str):
	# Scheduler entry point: undo and log one failing record, then let the others carry on.
	frappe.db.savepoint("inpatient_billables")
	try:
		frappe.get_doc("Inpatient Record", inpatient_record).add_service_unit_rent_to_billable_items()
	except Exception:
		frappe.db.rollback(save_point="inpatient_billables")
		frappe.log_error(
			title=_("Inpatient billables not generated"),
			reference_doctype="Inpatient Record",
			reference_name=inpatient_record,
		)


def set_total(self):
	total = 0
	if self.items:
		for p in self.items:
			if p.get("amount"):
				total += p.get("amount")
	self.total = total


def validate_incomplete_service_requests(inpatient_record):
	if frappe.db.get_single_value(
		"Healthcare Settings", "allow_discharge_despite_pending_healthcare_services"
	):
		return

	filters = {
		"patient": inpatient_record.patient,
		"inpatient_record": inpatient_record.name,
		"docstatus": 1,
		"status": [
			"not in",
			[
				"completed-Request Status",
				"revoked-Request Status",
				"entered-in-error-Request Status",
			],
		],
	}

	service_requests = frappe.db.get_list("Service Request", filters=filters, pluck="name")
	if service_requests and len(service_requests) > 0:
		service_requests = [
			get_link_to_form("Service Request", service_request) for service_request in service_requests
		]
		service_request_list = ", ".join(str(request) for request in service_requests)
		message = _("There are Orders yet to be carried out<b> {0}").format(frappe.bold(service_request_list))

		frappe.throw(message, title=_("Incomplete Services"), is_minimizable=True, wide=True)


def insert_pending_service_request(doc):
	treatment_counselling = frappe.db.exists(
		{"doctype": "Treatment Counselling", "inpatient_record": doc.name}
	)
	if treatment_counselling:
		counselling_doc = frappe.get_doc("Treatment Counselling", treatment_counselling)

		for treatment_items in counselling_doc.treatment_plan_template_items:
			if not treatment_items.service_request:
				template_doc = frappe.get_doc(treatment_items.type, treatment_items.template)
				order = frappe.get_doc(
					{
						"doctype": "Service Request",
						"order_date": today(),
						"order_time": now(),
						"company": doc.company,
						"status": "Draft",
						"patient": doc.get("patient"),
						"practitioner": doc.primary_practitioner,
						"source_doc": "Inpatient Record",
						"order_group": doc.name,
						"patient_care_type": template_doc.get("patient_care_type"),
						"staff_role": template_doc.get("staff_role"),
						"medical_code": template_doc.get("medical_code"),
						"medical_code_standard": template_doc.get("medical_code_standard"),
						"template_dt": treatment_items.get("type"),
						"template_dn": treatment_items.get("template"),
					}
				)
				order.insert(ignore_permissions=True, ignore_mandatory=True)
				order.submit()


def create_orders_from_treatment_counselling(doc):
	treatment_councelling = frappe.db.get_value(
		"Treatment Counselling", {"inpatient_record": doc.name, "status": "Completed"}, "name"
	)
	if not treatment_councelling:
		return
	tc_doc = frappe.get_doc("Treatment Counselling", treatment_councelling)
	create_orders = False
	for item in tc_doc.treatment_plan_template_items:
		if not item.service_request:
			if item.get("type") == "Medication":
				medication = frappe.get_doc("Medication", item.get("template"))
				order = get_order_details(tc_doc, medication, item, doc.name, True)
				order.insert(ignore_permissions=True, ignore_mandatory=True)
				order.submit()
				item.service_request = order.name
				create_orders = True

			elif item.get("type") in [
				"Observation Template",
				"Lab Test Template",
				"Therapy Type",
				"Clinical Procedure Template",
			]:
				lab_template = frappe.get_doc(item.get("type"), item.get("template"))
				order = get_order_details(tc_doc, lab_template, item, doc.name)
				order.insert(ignore_permissions=True, ignore_mandatory=True)
				order.submit()
				item.service_request = order.name
				create_orders = True
	tc_doc.save("Update")

	if create_orders:
		frappe.msgprint(
			_("Orders Created from Treatment Counselling"),
			alert=True,
		)


def get_order_details(doc, template_doc, line_item, ip_name, medication_request=False):
	order = frappe.get_doc(
		{
			"doctype": "Medication Request" if medication_request else "Service Request",
			"order_date": frappe.utils.nowdate(),
			"order_time": frappe.utils.nowtime(),
			"company": doc.company,
			"status": "draft-Medication Request Status" if medication_request else "draft-Request Status",
			"patient": doc.get("patient"),
			"practitioner": doc.primary_practitioner,
			"source_doc": "Inpatient Record",
			"order_group": doc.admission_encounter if medication_request else ip_name,
			"sequence": line_item.get("sequence"),
			"patient_care_type": template_doc.get("patient_care_type"),
			"intent": line_item.get("intent"),
			"priority": line_item.get("priority"),
			"quantity": line_item.get_quantity() if line_item.get("doctype") == "Drug Prescription" else 1,
			"dosage": line_item.get("dosage"),
			"dosage_form": line_item.get("dosage_form"),
			"period": line_item.get("period"),
			"expected_date": line_item.get("expected_date"),
			"as_needed": line_item.get("as_needed"),
			"staff_role": template_doc.get("staff_role"),
			"note": line_item.get("note"),
			"patient_instruction": line_item.get("patient_instruction"),
			"medical_code": template_doc.get("medical_code"),
			"medical_code_standard": template_doc.get("medical_code_standard"),
		}
	)

	if not line_item.get("description"):
		if template_doc.doctype == "Lab Test Template":
			description = template_doc.get("lab_test_description")
		else:
			description = template_doc.get("description")
	else:
		description = line_item.get("description")

	if template_doc.doctype == "Clinical Procedure Template":
		order.update(
			{
				"referred_to_practitioner": line_item.get("practitioner"),
				"ordered_for": line_item.get("date"),
			}
		)
	elif template_doc.doctype == "Healthcare Activity":
		order.update(
			{
				"repeat_in_every": line_item.get("repeat_in_every"),
			}
		)
	if medication_request:
		order.update(
			{
				"source_dt": "Inpatient Record",
				"medication": template_doc.name,
				"number_of_repeats_allowed": line_item.get("number_of_repeats_allowed"),
				"medication_item": line_item.get("drug_code") if line_item.get("drug_code") else "",
				"healthcare_activity": line_item.get("healthcare_activity")
				if line_item.get("healthcare_activity")
				else "",
			}
		)
	else:
		order.update({"template_dt": template_doc.doctype, "template_dn": template_doc.name})

	order.update({"order_description": description})

	return order
