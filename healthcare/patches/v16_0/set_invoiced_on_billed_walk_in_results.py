from pypika.terms import ExistsCriterion

import frappe
from frappe.query_builder.functions import IfNull

BATCH_SIZE = 1000


def execute():
	"""Results an invoice row made without an order are billed by that row, unless a credit note returned it."""
	names = get_billed_walk_in_results()
	for start in range(0, len(names), BATCH_SIZE):
		frappe.db.set_value(
			"Observation",
			{"name": ["in", names[start : start + BATCH_SIZE]]},
			"invoiced",
			1,
			update_modified=False,
		)


def get_billed_walk_in_results():
	observation = frappe.qb.DocType("Observation")
	invoice = frappe.qb.DocType("Sales Invoice")
	return (
		frappe.qb.from_(observation)
		.join(invoice)
		.on(invoice.name == observation.sales_invoice)
		.select(observation.name)
		.where(
			(observation.invoiced == 0)
			& (IfNull(observation.service_request, "") == "")
			& (invoice.docstatus == 1)
			& (invoice.is_return == 0)
			& ExistsCriterion(get_return_rows(observation)).negate()
		)
	).run(pluck=True)


def get_return_rows(observation):
	item = frappe.qb.DocType("Sales Invoice Item")
	return (
		frappe.qb.from_(item)
		.select(item.name)
		.where(
			(item.sales_invoice_item == observation.sales_invoice_item)
			& (IfNull(item.sales_invoice_item, "") != "")
			& (item.docstatus == 1)
		)
	)
