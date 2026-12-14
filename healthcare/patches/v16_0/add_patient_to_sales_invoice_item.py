from pypika.terms import Bracket

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.query_builder.functions import IfNull


def execute():
	create_custom_fields(
		{
			"Sales Invoice Item": [
				{
					"fieldname": "patient",
					"label": "Patient",
					"fieldtype": "Link",
					"options": "Patient",
					"insert_after": "practitioner",
				},
			]
		}
	)
	set_patient_from_invoice()


def set_patient_from_invoice():
	invoice = frappe.qb.DocType("Sales Invoice")
	item = frappe.qb.DocType("Sales Invoice Item")
	invoice_patient = frappe.qb.from_(invoice).select(invoice.patient).where(invoice.name == item.parent)
	billed_patients = frappe.qb.from_(invoice).select(invoice.name).where(IfNull(invoice.patient, "") != "")
	# Not an update-join: pypika drops the table name in SET, and both tables have `patient`.
	(
		frappe.qb.update(item)
		.set(item.patient, Bracket(invoice_patient))
		.where(IfNull(item.patient, "") == "")
		.where(item.parent.isin(billed_patients))
	).run()
