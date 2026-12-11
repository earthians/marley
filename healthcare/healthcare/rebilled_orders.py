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
	for cancelled_invoice, patient in cancelled_invoices:
		move_sample_collections(invoice, cancelled_invoice)
		move_report(invoice, cancelled_invoice, patient)


def get_cancelled_invoices(service_request):
	"""The cancelled invoices that billed the order or still hold its work."""
	return (
		get_cancelled_billing_invoices(service_request)
		| get_cancelled_observation_invoices(service_request)
		| get_cancelled_collection_invoices(service_request)
	)


def get_cancelled_billing_invoices(service_request):
	# An uncollected order leaves no work on its invoice; its billing row still names it.
	item, query = order_billing_query(docstatus=2)
	return set(query.select(item.parent).where(item.reference_dn == service_request).run(pluck=True))


def get_cancelled_observation_invoices(service_request):
	invoice = frappe.qb.DocType("Sales Invoice")
	observation = frappe.qb.DocType("Observation")
	query = (
		frappe.qb.from_(observation)
		.join(invoice)
		.on(invoice.name == observation.sales_invoice)
		.select(invoice.name)
		.where((observation.service_request == service_request) & (invoice.docstatus == 2))
	)
	return set(query.run(pluck=True))


def get_cancelled_collection_invoices(service_request):
	invoice = frappe.qb.DocType("Sales Invoice")
	sample_collection = frappe.qb.DocType("Sample Collection")
	collection_row = frappe.qb.DocType("Observation Sample Collection")
	query = (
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
	return set(query.run(pluck=True))


def move_observations(invoice, service_request, cancelled_invoice):
	roots = frappe.get_all(
		"Observation",
		{"service_request": service_request, "sales_invoice": cancelled_invoice},
		pluck="name",
	)
	set_observation_invoice(invoice.name, with_components(roots, {"sales_invoice": cancelled_invoice}))


def bill_existing_observation(invoice, observation):
	"""An invoice item billing an existing result puts it on the invoice report.
	Returns the (invoice, patient) pair it leaves, if that invoice was cancelled."""
	billed = frappe.db.get_value("Observation", observation, ["patient", "sales_invoice"], as_dict=True)
	if not billed:
		return set()
	set_observation_invoice(invoice.name, with_components([observation]))
	# Imported here: healthcare.utils imports this module.
	from healthcare.healthcare.utils import insert_diagnostic_report

	insert_diagnostic_report(invoice, billed.patient)
	refresh_report_status(invoice.name, billed.patient)
	previous = billed.sales_invoice
	if previous and frappe.db.get_value("Sales Invoice", previous, "docstatus") == 2:
		return {(previous, billed.patient)}
	return set()


def unbill_existing_observation(invoice, observation):
	"""A cancelled invoice gives back the result it billed, so a new invoice can bill it."""
	billed = {"sales_invoice": invoice.name}
	patient = frappe.db.get_value("Observation", {"name": observation, **billed}, "patient")
	if not patient:
		return
	set_observation_invoice(None, with_components([observation], billed))
	report = get_invoice_report(invoice.name, patient)
	if report and not has_work(invoice.name, patient):
		# Runs on invoice cancel; the report is system-made and has no work left.
		frappe.delete_doc("Diagnostic Report", report, ignore_permissions=True)


def with_components(observations, filters=None):
	"""The observations and every component below them that matches `filters`."""
	observations = list(observations)
	components = observations
	while components:
		components = frappe.get_all(
			"Observation", {"parent_observation": ["in", components], **(filters or {})}, pluck="name"
		)
		observations += components
	return observations


def set_observation_invoice(invoice, observations):
	if observations:
		# Submitted observations can't be saved again; only the invoice link moves.
		frappe.db.set_value("Observation", {"name": ["in", observations]}, "sales_invoice", invoice)


def move_sample_collections(invoice, cancelled_invoice):
	"""A collection moves once every order on it is billed again, maybe on separate invoices.
	The invoice that bills the last of them takes it; each result already follows its order's invoice."""
	for sample_collection in frappe.get_all(
		"Sample Collection",
		{"reference_doc": "Sales Invoice", "reference_name": cancelled_invoice},
		pluck="name",
	):
		orders = set(
			frappe.get_all(
				"Observation Sample Collection",
				{
					"parent": sample_collection,
					"parenttype": "Sample Collection",
					"service_request": ["is", "set"],
				},
				pluck="service_request",
			)
		)
		# A row billed without an order is never billed again, so only the orders decide.
		if orders and orders <= get_billed_orders(orders):
			frappe.db.set_value("Sample Collection", sample_collection, "reference_name", invoice.name)


def get_billed_orders(orders):
	"""The orders a submitted invoice bills now."""
	if not orders:
		return set()
	item, query = order_billing_query()
	return set(
		query.select(item.reference_dn).distinct().where(item.reference_dn.isin(list(orders))).run(pluck=True)
	)


def order_billing_query(docstatus=1):
	"""Invoice rows that bill an order. A credit note copies the order link, so it doesn't count."""
	item = frappe.qb.DocType("Sales Invoice Item")
	invoice = frappe.qb.DocType("Sales Invoice")
	query = (
		frappe.qb.from_(item)
		.join(invoice)
		.on(invoice.name == item.parent)
		.where(
			(item.reference_dt == "Service Request")
			& (invoice.docstatus == docstatus)
			& (invoice.is_return == 0)
		)
	)
	return item, query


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
	item, query = order_billing_query()
	invoices = query.select(item.parent).where(item.reference_dn == service_request).limit(1).run(pluck=True)
	return invoices[0] if invoices else None


def get_invoice_report(invoice, patient):
	return frappe.db.get_value(
		"Diagnostic Report", {"ref_doctype": "Sales Invoice", "docname": invoice, "patient": patient}
	)


def has_work(invoice, patient):
	observation = {"sales_invoice": invoice, "patient": patient, "docstatus": ["!=", 2]}
	sample_collection = {
		"reference_doc": "Sales Invoice",
		"reference_name": invoice,
		"patient": patient,
		"docstatus": ["!=", 2],
	}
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
