import frappe

from healthcare.healthcare.doctype.observation.observation import set_diagnostic_report_status


def move_rebilled_order_work(invoice, service_request, patient):
	"""Move an order's work off its cancelled invoices and return (invoice, patient) pairs."""
	cancelled_invoices = get_cancelled_invoices(service_request)
	for cancelled_invoice in cancelled_invoices:
		move_observations(invoice, service_request, cancelled_invoice)
	return {(cancelled_invoice, patient) for cancelled_invoice in cancelled_invoices}


def move_rebilled_invoice_records(invoice, cancelled_invoices):
	"""Move the sample collections and reports of the cancelled invoices to the new invoice."""
	billed_orders = get_billed_orders(invoice)
	for cancelled_invoice, patient in cancelled_invoices:
		move_sample_collections(invoice, cancelled_invoice, billed_orders)
		move_report(invoice, cancelled_invoice, patient)


def get_billed_orders(invoice):
	return {
		item.reference_dn
		for item in invoice.items
		if item.reference_dt == "Service Request" and item.reference_dn
	}


def get_cancelled_invoices(service_request):
	invoice = frappe.qb.DocType("Sales Invoice")
	observation = frappe.qb.DocType("Observation")
	sample_collection = frappe.qb.DocType("Sample Collection")
	collection_row = frappe.qb.DocType("Observation Sample Collection")
	observation_invoices = (
		frappe.qb.from_(observation)
		.join(invoice)
		.on(invoice.name == observation.sales_invoice)
		.select(invoice.name)
		.where((observation.service_request == service_request) & (invoice.docstatus == 2))
	)
	collection_invoices = (
		frappe.qb.from_(collection_row)
		.join(sample_collection)
		.on(sample_collection.name == collection_row.parent)
		.join(invoice)
		.on(invoice.name == sample_collection.reference_name)
		.select(invoice.name)
		.where(
			(collection_row.service_request == service_request)
			& (sample_collection.reference_doc == "Sales Invoice")
			& (invoice.docstatus == 2)
		)
	)
	return set(observation_invoices.run(pluck=True)) | set(collection_invoices.run(pluck=True))


def move_observations(invoice, service_request, cancelled_invoice):
	observations = frappe.get_all(
		"Observation",
		{"service_request": service_request, "sales_invoice": cancelled_invoice},
		pluck="name",
	)
	components = observations
	while components:
		components = frappe.get_all(
			"Observation",
			{"parent_observation": ["in", components], "sales_invoice": cancelled_invoice},
			pluck="name",
		)
		observations += components
	if observations:
		# Submitted observations can't be saved again; only the invoice link moves.
		frappe.db.set_value("Observation", {"name": ["in", observations]}, "sales_invoice", invoice.name)


def move_sample_collections(invoice, cancelled_invoice, billed_orders):
	"""A collection moves once the new invoice bills every order on it."""
	for sample_collection in frappe.get_all(
		"Sample Collection",
		{"reference_doc": "Sales Invoice", "reference_name": cancelled_invoice},
		pluck="name",
	):
		orders = frappe.get_all(
			"Observation Sample Collection",
			{"parent": sample_collection, "parenttype": "Sample Collection"},
			pluck="service_request",
		)
		if set(orders) <= billed_orders:
			frappe.db.set_value("Sample Collection", sample_collection, "reference_name", invoice.name)


def move_report(invoice, cancelled_invoice, patient):
	"""Each invoice with work keeps its own report; an empty report of the cancelled invoice goes."""
	# Imported here: healthcare.utils imports this module.
	from healthcare.healthcare.utils import insert_diagnostic_report

	report = get_invoice_report(cancelled_invoice, patient)
	if report and not has_work(cancelled_invoice, patient):
		replace_report(invoice, report, patient)
	else:
		insert_diagnostic_report(invoice, patient)
		refresh_report_status(cancelled_invoice, patient)
	refresh_report_status(invoice.name, patient)


def replace_report(invoice, report, patient):
	"""The new invoice takes over the report, or keeps its own when it already has one."""
	if get_invoice_report(invoice.name, patient):
		# Runs on invoice submit; the report is system-made and has no work left.
		frappe.delete_doc("Diagnostic Report", report, ignore_permissions=True)
		return
	frappe.db.set_value(
		"Diagnostic Report",
		report,
		{"docname": invoice.name, "reference_posting_date": invoice.posting_date},
	)


def get_order_invoice(service_request):
	"""The submitted invoice that bills the order now."""
	return frappe.db.get_value(
		"Sales Invoice Item",
		{"reference_dt": "Service Request", "reference_dn": service_request, "docstatus": 1},
		"parent",
	)


def get_invoice_report(invoice, patient):
	return frappe.db.get_value(
		"Diagnostic Report", {"ref_doctype": "Sales Invoice", "docname": invoice, "patient": patient}
	)


def has_work(invoice, patient):
	observation = {"sales_invoice": invoice, "patient": patient, "docstatus": ["!=", 2]}
	sample_collection = {"reference_doc": "Sales Invoice", "reference_name": invoice, "patient": patient}
	return frappe.db.exists("Observation", observation) or frappe.db.exists(
		"Sample Collection", sample_collection
	)


def refresh_report_status(invoice, patient):
	observation = frappe.db.get_value(
		"Observation",
		{"sales_invoice": invoice, "patient": patient, "has_component": 0, "docstatus": ["!=", 2]},
	)
	if observation:
		set_diagnostic_report_status(frappe.get_doc("Observation", observation))
