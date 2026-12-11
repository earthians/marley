import frappe
from frappe import _
from frappe.query_builder import Case
from frappe.query_builder.functions import Sum

from healthcare.healthcare.doctype.observation.observation import set_diagnostic_report_status


def move_rebilled_order_work(invoice, service_request, patient):
	"""Move an order's work off the invoices that no longer bill it and return (invoice, patient) pairs."""
	previous_invoices = get_previous_invoices(service_request)
	for previous_invoice in previous_invoices:
		move_observations(invoice, service_request, previous_invoice)
	return {(previous_invoice, patient) for previous_invoice in previous_invoices}


def move_rebilled_invoice_records(invoice, previous_invoices):
	"""Move the sample collections and reports of the previous invoices to the new invoice."""
	for previous_invoice, patient in previous_invoices:
		move_sample_collections(invoice, previous_invoice)
		move_report(invoice, previous_invoice, patient)


def get_previous_invoices(service_request):
	"""The invoices that billed the order or still hold its work, but no longer bill it:
	cancelled ones, and ones a credit note gave the order back from."""
	return (
		get_billing_invoices(service_request)
		| get_observation_invoices(service_request)
		| get_collection_invoices(service_request)
	) - get_current_invoices(service_request)


def get_billing_invoices(service_request):
	# An uncollected order leaves no work on its invoice; its billing row still names it.
	item = frappe.qb.DocType("Sales Invoice Item")
	invoice = frappe.qb.DocType("Sales Invoice")
	query = (
		frappe.qb.from_(item)
		.join(invoice)
		.on(invoice.name == item.parent)
		.select(invoice.name)
		.distinct()
		.where(
			(item.reference_dt == "Service Request")
			& (item.reference_dn == service_request)
			& (invoice.docstatus != 0)
			& (invoice.is_return == 0)
		)
	)
	return set(query.run(pluck=True))


def get_observation_invoices(service_request):
	filters = {"service_request": service_request, "sales_invoice": ["is", "set"]}
	return set(frappe.get_all("Observation", filters, pluck="sales_invoice", distinct=True))


def get_collection_invoices(service_request):
	sample_collection = frappe.qb.DocType("Sample Collection")
	collection_row = frappe.qb.DocType("Observation Sample Collection")
	query = (
		frappe.qb.from_(collection_row)
		.join(sample_collection)
		.on(sample_collection.name == collection_row.parent)
		.select(sample_collection.reference_name)
		.distinct()
		.where(
			(collection_row.service_request == service_request)
			& (sample_collection.reference_doc == "Sales Invoice")
		)
	)
	return set(query.run(pluck=True))


def move_observations(invoice, service_request, previous_invoice):
	roots = frappe.get_all(
		"Observation",
		{"service_request": service_request, "sales_invoice": previous_invoice},
		pluck="name",
	)
	set_observation_invoice(invoice.name, with_components(roots, {"sales_invoice": previous_invoice}))


def bill_existing_observation(invoice, observation):
	"""An invoice item billing an existing result puts it on the invoice report.
	Returns the (invoice, patient) pair it leaves, cancelled or credited, so its records can follow."""
	billed = frappe.db.get_value("Observation", observation, ["patient", "sales_invoice"], as_dict=True)
	if not billed:
		return set()
	set_observation_invoice(invoice.name, with_components([observation]))
	# Imported here: healthcare.utils imports this module.
	from healthcare.healthcare.utils import insert_diagnostic_report

	insert_diagnostic_report(invoice, billed.patient)
	refresh_report_status(invoice.name, billed.patient)
	previous = billed.sales_invoice
	if not previous or previous == invoice.name:
		return set()
	return {(previous, billed.patient)}


def rebill_returned_observation(invoice, billing_method, observation):
	"""Cancelling an invoice or submitting its credit note gives the result back.
	Cancelling the credit note bills it again on the returned invoice."""
	billed_invoice = invoice.get("return_against") or invoice.name
	if billing_method == "on_cancel":
		unbill_existing_observation(billed_invoice, observation)
	elif invoice.get("is_return"):
		bill_existing_observation(frappe.get_cached_doc("Sales Invoice", billed_invoice), observation)


def set_results_invoiced(invoice, invoiced):
	"""Results an invoice row made without an order follow that row's billing."""
	billed_invoice = invoice.get("return_against") or invoice.name
	filters = {"sales_invoice": billed_invoice, "service_request": ["is", "not set"]}
	if invoice.get("is_return"):
		rows = [
			item.sales_invoice_item
			for item in invoice.items
			if item.get("sales_invoice_item") and not item.get("reference_dt")
		]
		if not rows:
			return
		if invoiced:
			validate_results_not_billed_again(billed_invoice, rows)
			bill_given_back_results(billed_invoice, rows)
		filters["sales_invoice_item"] = ["in", rows]
	# Submitted results can't be saved again; only the billing flag changes.
	frappe.db.set_value("Observation", filters, "invoiced", invoiced)


def validate_results_not_billed_again(invoice, invoice_rows):
	"""Cancelling a credit note bills its results again, unless another invoice bills them now."""
	billed_again = frappe.get_all(
		"Observation",
		[
			["sales_invoice_item", "in", invoice_rows],
			["sales_invoice", "is", "set"],
			["sales_invoice", "!=", invoice],
		],
		["name", "sales_invoice"],
		limit=1,
	)
	if billed_again:
		frappe.throw(
			_(
				"Observation {0} is billed again on Sales Invoice {1}. Cancel or return that invoice first."
			).format(billed_again[0].name, billed_again[0].sales_invoice),
			title=_("Billed Again"),
		)


def bill_given_back_results(invoice, invoice_rows):
	"""A result billed on another invoice that was cancelled since has no invoice; it comes back here."""
	roots = frappe.get_all(
		"Observation",
		{
			"sales_invoice_item": ["in", invoice_rows],
			"sales_invoice": ["is", "not set"],
			"parent_observation": ["is", "not set"],
			"docstatus": ["!=", 2],
		},
		pluck="name",
	)
	for root in roots:
		bill_existing_observation(frappe.get_cached_doc("Sales Invoice", invoice), root)


def unbill_existing_observation(invoice, observation):
	"""A cancelled or returned invoice gives back the result it billed, so a new invoice can bill it."""
	billed = {"sales_invoice": invoice}
	patient = frappe.db.get_value("Observation", {"name": observation, **billed}, "patient")
	if not patient:
		return
	set_observation_invoice(None, with_components([observation], billed))
	report = get_invoice_report(invoice, patient)
	if not report:
		return
	if has_work(invoice, patient):
		refresh_report_status(invoice, patient)
	else:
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


def move_sample_collections(invoice, previous_invoice):
	"""A collection moves once every order on it is billed again, maybe on separate invoices.
	The invoice that bills the last of them takes it; each result already follows its order's invoice."""
	for sample_collection in frappe.get_all(
		"Sample Collection",
		{"reference_doc": "Sales Invoice", "reference_name": previous_invoice},
		pluck="name",
	):
		if is_billed_again(sample_collection, previous_invoice):
			frappe.db.set_value("Sample Collection", sample_collection, "reference_name", invoice.name)


def is_billed_again(sample_collection, previous_invoice):
	"""Every order on a collection must be billed again, and every row without an order must have
	its result off the previous invoice; an uncollected row has no result yet, so it keeps the collection there."""
	rows = frappe.get_all(
		"Observation Sample Collection",
		{"parent": sample_collection, "parenttype": "Sample Collection"},
		["service_request", "reference_child"],
	)
	orders = {row.service_request for row in rows if row.service_request}
	if orders and not are_orders_moved(orders, previous_invoice):
		return False
	invoice_rows = {row.reference_child for row in rows if not row.service_request}
	if not invoice_rows:
		return bool(orders)
	return all(invoice_rows) and are_results_moved(invoice_rows, previous_invoice)


def are_orders_moved(orders, previous_invoice):
	"""A credited invoice may still bill some of the orders."""
	return orders <= get_billed_orders(orders) and not orders & get_invoice_orders(previous_invoice)


def are_results_moved(invoice_rows, previous_invoice):
	results = frappe.get_all(
		"Observation",
		{"sales_invoice_item": ["in", list(invoice_rows)], "docstatus": ["!=", 2]},
		["sales_invoice", "sales_invoice_item"],
	)
	has_results = {result.sales_invoice_item for result in results} == invoice_rows
	return has_results and all(result.sales_invoice != previous_invoice for result in results)


def get_billed_orders(orders):
	"""The orders a submitted invoice bills now."""
	if not orders:
		return set()
	item, _billed_invoice, query = current_billing_query()
	return set(query.select(item.reference_dn).where(item.reference_dn.isin(list(orders))).run(pluck=True))


def get_current_invoices(service_request):
	item, billed_invoice, query = current_billing_query()
	return set(query.select(billed_invoice).where(item.reference_dn == service_request).run(pluck=True))


def get_order_invoice_query(service_request):
	"""A subquery for the first submitted invoice that bills the `service_request` table's order now."""
	item, billed_invoice, query = current_billing_query()
	return (
		query.select(billed_invoice)
		.where(item.reference_dn == service_request.name)
		.orderby(billed_invoice)
		.limit(1)
	)


def get_invoice_orders(invoice):
	"""The orders the invoice bills now."""
	item, _billed_invoice, query = current_billing_query()
	sales_invoice = frappe.qb.DocType("Sales Invoice")
	query = query.where((sales_invoice.name == invoice) | (sales_invoice.return_against == invoice))
	return set(query.select(item.reference_dn).run(pluck=True))


def current_billing_query():
	"""Submitted invoices billing an order, less what their credit notes gave back."""
	item = frappe.qb.DocType("Sales Invoice Item")
	invoice = frappe.qb.DocType("Sales Invoice")
	billed_invoice = Case().when(invoice.is_return == 1, invoice.return_against).else_(invoice.name)
	query = (
		frappe.qb.from_(item)
		.join(invoice)
		.on(invoice.name == item.parent)
		.where((item.reference_dt == "Service Request") & (invoice.docstatus == 1))
		.groupby(billed_invoice, item.reference_dn)
		.having(Sum(item.qty) > 0)
	)
	return item, billed_invoice, query


def move_report(invoice, previous_invoice, patient):
	"""Each invoice with work keeps its own report; an empty report of the previous invoice goes."""
	# Imported here: healthcare.utils imports this module.
	from healthcare.healthcare.utils import insert_diagnostic_report

	report = get_invoice_report(previous_invoice, patient)
	if report and not has_work(previous_invoice, patient):
		replace_report(invoice, report, patient)
	else:
		insert_diagnostic_report(invoice, patient)
		refresh_report_status(previous_invoice, patient)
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
	return min(get_current_invoices(service_request), default=None)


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
