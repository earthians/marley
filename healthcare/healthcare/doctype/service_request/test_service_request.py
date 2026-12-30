# Copyright (c) 2020, earthians and Contributors
# See license.txt

import json

import frappe
from frappe.tests.classes.context_managers import freeze_time
from frappe.utils import add_years, getdate, nowdate, nowtime, today

from erpnext.accounts.doctype.sales_invoice.mapper import make_sales_return

from healthcare.healthcare.doctype.healthcare_settings.healthcare_settings import (
	get_income_account,
	get_receivable_account,
)
from healthcare.healthcare.doctype.observation.observation import (
	get_root_observations,
	set_observation_status,
)
from healthcare.healthcare.doctype.observation.test_observation import bill_observation
from healthcare.healthcare.doctype.patient_appointment.patient_appointment import (
	check_in_appointment,
	update_status,
)
from healthcare.healthcare.doctype.patient_appointment.test_patient_appointment import create_appointment
from healthcare.healthcare.doctype.patient_encounter.patient_encounter import (
	create_patient_referral,
)
from healthcare.healthcare.doctype.sample_collection.sample_collection import insert_observation
from healthcare.healthcare.doctype.service_request.service_request import (
	STOPPED_STATUSES,
	make_appointment,
	make_clinical_procedure,
	make_observation,
	set_service_request_status,
	update_service_request_status,
)
from healthcare.healthcare.utils import get_service_requests_to_invoice
from healthcare.tests.factories.billing import (
	get_new_insurance_policy,
	get_new_payor_contract_doc,
	invoice_service_request,
)
from healthcare.tests.factories.encounters import (
	create_encounter_with_order,
	create_lab_test,
	create_therapy_plan,
)
from healthcare.tests.utils import HealthcareTestSuite


class TestServiceRequest(HealthcareTestSuite):
	def test_service_request_creation_on_encounter_submission(self):
		patient = "_Test Patient"
		practitioner = "_Test Healthcare Practitioner 2"
		lab_test_template = frappe.get_doc("Lab Test Template", "_Test Lab Test - Sensitivity")
		cpt = "_Test Procedure - Wound Inspection and Cleaning"
		procedure_template = frappe.get_doc("Clinical Procedure Template", cpt)
		procedure_template.allow_stock_consumption = 1
		therapy_type = frappe.get_doc("Therapy Type", "Basic Rehab")
		encounter = create_encounter_with_order(
			patient,
			practitioner,
			"lab_test_prescription",
			lab_test_template,
			procedure_template=procedure_template,
			therapy_type=therapy_type,
			submit=True,
		)
		self.assertTrue(frappe.db.exists("Service Request", {"order_group": encounter.name}))
		service_request = frappe.db.get_all(
			"Service Request", {"order_group": encounter.name}, ["name", "template_dt"]
		)
		if service_request:
			for sr in service_request:
				service_request_doc = frappe.get_doc("Service Request", sr.get("name"))
				service_request_doc.submit()
				if sr.get("name"):
					if sr.get("template_dt") == "Lab Test Template":
						template = lab_test_template
						type = "lab_test_prescription"
						doc = "Lab Test"
						test = create_lab_test(template)
						test.service_request = sr.get("name")
						test.descriptive_test_items[0].result_value = 1
						test.descriptive_test_items[1].result_value = 2
						test.descriptive_test_items[2].result_value = 3
						test.submit()
					elif sr.get("template_dt") == "Clinical Procedure Template":
						test = make_clinical_procedure(service_request_doc.name)
						test.submit()
						doc = "Clinical Procedure"
						template = procedure_template
						type = "procedure_prescription"
					elif sr.get("template_dt") == "Therapy Type":
						test = make_therapy_session(service_request_doc.name)
						test.submit()
						doc = "Therapy Session"
						template = therapy_type
						type = "therapies"

					# create sales invoice with service request and check service request and lab test is marked as invoiced
					invoice_service_request(patient, service_request_doc, template, type)
					self.assertEqual(
						frappe.db.get_value("Service Request", sr.get("name"), "billing_status"), "Invoiced"
					)
					self.assertEqual(
						frappe.db.get_value("Service Request", sr.get("name"), "status"),
						"completed-Request Status",
					)
					self.assertTrue(frappe.db.get_value(doc, test.name, "invoiced"))

	def test_creation_on_encounter_with_create_order_on_save_checked(self):
		patient = "_Test Patient"
		practitioner = "_Test Healthcare Practitioner 2"
		lab_test_template = frappe.get_doc("Lab Test Template", "_Test Lab Test - with Sample")
		encounter = create_encounter_with_order(
			patient, practitioner, "lab_test_prescription", lab_test_template
		)
		encounter.submit_orders_on_save = True
		encounter.save()
		self.assertTrue(frappe.db.exists("Service Request", {"order_group": encounter.name}))
		encounter.submit()

		# to check if submit creates order
		self.assertEqual(
			frappe.db.count(
				"Service Request",
				filters={"order_group": encounter.name},
			),
			1,
		)

	def test_lab_prescription_expected_date_is_copied_to_service_request(self):
		obs_template = frappe.get_doc("Observation Template", "_Test Observation without Sample")
		encounter = create_encounter_with_order(
			"_Test Patient",
			"_Test Healthcare Practitioner 2",
			"lab_test_prescription",
			obs_template,
			obs=True,
		)
		encounter.lab_test_prescription[0].expected_date = "2026-12-15"
		encounter.save()
		encounter.reload()
		self.assertEqual(str(encounter.lab_test_prescription[0].expected_date), "2026-12-15")
		encounter.submit()

		service_request = encounter.lab_test_prescription[0].service_request
		self.assertEqual(
			str(frappe.db.get_value("Service Request", service_request, "expected_date")), "2026-12-15"
		)

	def test_mark_observation_as_invoiced(self):
		obs_template = frappe.get_doc("Observation Template", "_Test Observation without Sample")
		patient = "_Test Patient"
		practitioner = "_Test Healthcare Practitioner 2"
		encounter = create_encounter_with_order(
			patient, practitioner, "lab_test_prescription", obs_template, submit=True, obs=True
		)
		service_request = frappe.db.get_value("Service Request", {"order_group": encounter.name}, "name")
		if service_request:
			service_request_doc = frappe.get_doc("Service Request", service_request)
			observation = create_observation(patient, service_request, obs_template.name)
			invoice_service_request(patient, service_request_doc, obs_template, "observation")
			self.assertEqual(frappe.db.get_value("Observation", observation.name, "invoiced"), 1)

	def test_cancelling_the_invoice_sets_the_order_back_to_pending(self):
		service_request, template = order_observation_template()
		sales_invoice = invoice_service_request("_Test Patient", service_request, template, "observation")

		sales_invoice.cancel()

		billing_status = frappe.db.get_value("Service Request", service_request.name, "billing_status")
		self.assertEqual(billing_status, "Pending")

	def test_observation_made_after_billing_its_order_is_invoiced(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 0)
		service_request, template = order_observation_template()
		invoice_service_request("_Test Patient", service_request, template, "observation")

		observation, _doctype = make_observation(service_request.name)

		self.assertEqual(frappe.db.get_value("Observation", observation, "invoiced"), 1)

	def test_invoice_makes_the_ordered_template_when_templates_share_an_item(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		service_request, template = order_observation_template("_Test Observation Shared Item Retest")
		invoice_service_request("_Test Patient", service_request, template, "observation")

		templates = frappe.get_all(
			"Observation", {"service_request": service_request.name}, pluck="observation_template"
		)
		self.assertEqual(templates, [template.name])

	def test_unlinking_an_observation_from_its_billed_order_unbills_it(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 0)
		service_request, template = order_observation_template()
		invoice_service_request("_Test Patient", service_request, template, "observation")
		observation = create_observation("_Test Patient", service_request.name, template.name)

		observation.service_request = None
		observation.save()

		self.assertEqual(frappe.db.get_value("Observation", observation.name, "invoiced"), 0)

	def test_invoice_rejects_an_order_of_another_patient(self):
		service_request, template = order_observation_template()

		with self.assertRaisesRegex(frappe.ValidationError, "is not an order of this patient"):
			invoice_service_request("_Test Patient 2", service_request, template, "observation")

	def test_invoice_checks_every_row_of_a_repeated_order(self):
		frappe.db.set_single_value("Selling Settings", "allow_multiple_items", 1)
		service_request, template = order_observation_template()
		sales_invoice = invoice_service_request(
			"_Test Patient", service_request, template, "observation", submit=False
		)
		sales_invoice.items[0].patient = "_Test Patient 2"
		sales_invoice.append("items", sales_invoice.items[0].as_dict(no_default_fields=True))
		sales_invoice.items[1].patient = "_Test Patient"

		with self.assertRaisesRegex(frappe.ValidationError, "Row #1: Service Request"):
			sales_invoice.save()

	def test_observation_made_on_invoice_submit_records_its_order(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		service_request, template = order_observation_template()
		sales_invoice = invoice_service_request("_Test Patient", service_request, template, "observation")

		make_observation(service_request.name)

		invoices = frappe.get_all(
			"Observation", {"service_request": service_request.name}, pluck="sales_invoice"
		)
		self.assertEqual(invoices, [sales_invoice.name])

	def test_rebilling_an_order_moves_its_work_off_the_cancelled_invoice(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		service_request, template = order_observation_template()
		cancelled = invoice_service_request("_Test Patient", service_request, template, "observation")
		cancelled.cancel()

		sales_invoice = invoice_service_request("_Test Patient", service_request, template, "observation")

		invoices = frappe.get_all(
			"Observation", {"service_request": service_request.name}, pluck="sales_invoice"
		)
		self.assertEqual(invoices, [sales_invoice.name])
		self.assertFalse(frappe.db.exists("Diagnostic Report", {"docname": cancelled.name}))
		self.assertTrue(frappe.db.exists("Diagnostic Report", {"docname": sales_invoice.name}))

	def test_a_credit_note_gives_an_invoiced_order_back_to_billing(self):
		service_request, template = order_observation_template()
		sales_invoice = invoice_service_request("_Test Patient", service_request, template, "observation")
		credit_note = make_sales_return(sales_invoice.name)

		credit_note.submit()
		service_request.reload()
		self.assertEqual((service_request.billing_status, service_request.qty_invoiced), ("Pending", 0))

		credit_note.cancel()
		service_request.reload()
		self.assertEqual((service_request.billing_status, service_request.qty_invoiced), ("Invoiced", 1))

	def test_partly_invoiced_order_bills_only_the_quantity_left(self):
		service_request, template = order_observation_template()
		service_request.db_set("quantity", 5)
		self.assertEqual(get_billable_qty(service_request), 5)

		invoice_service_request("_Test Patient", service_request, template, "observation")

		self.assertEqual(get_billable_qty(service_request), 4)

	def test_insurance_pays_the_approved_quantity_and_the_patient_the_rest(self):
		service_request, coverage = order_insured_observation(quantity=5, approved_qty=2)
		self.assertEqual([(2, coverage), (3, None)], billable_lines(service_request))

		invoice = bill_orders(get_billable_orders(service_request)[:1])
		self.assertEqual((invoice.items[0].qty, invoice.items[0].insurance_coverage), (2, coverage))
		self.assertEqual([(3, None)], billable_lines(service_request))

		invoice = bill_orders(get_billable_orders(service_request))
		self.assertEqual((invoice.items[0].qty, invoice.items[0].insurance_coverage), (3, None))
		self.assertEqual(invoice.total_insurance_coverage_amount, 0)
		self.assertEqual([], billable_lines(service_request))

	def test_used_up_insurance_that_is_still_open_bills_the_rest_without_it(self):
		service_request, coverage = order_insured_observation(quantity=5, approved_qty=2)
		bill_orders(get_billable_orders(service_request)[:1])
		frappe.db.set_value("Patient Insurance Coverage", coverage, "status", "Partly Invoiced")

		self.assertEqual([(3, None)], billable_lines(service_request))

	def test_insured_and_uninsured_quantity_on_one_invoice(self):
		frappe.db.set_single_value("Selling Settings", "allow_multiple_items", 1)
		service_request, coverage = order_insured_observation(quantity=5, approved_qty=2)

		invoice = bill_orders(get_billable_orders(service_request))
		self.assertEqual(
			[(2, coverage), (3, None)], [(row.qty, row.insurance_coverage) for row in invoice.items]
		)
		self.assertEqual(invoiced_qty(service_request, coverage), ("Invoiced", 5, "Invoiced", 2))
		self.assertEqual([], billable_lines(service_request))

		for journal_entry in frappe.get_all("Journal Entry", {"insurance_coverage": coverage}, pluck="name"):
			frappe.get_doc("Journal Entry", journal_entry).cancel()
		invoice.reload()
		invoice.cancel()
		self.assertEqual(invoiced_qty(service_request, coverage), ("Pending", 0, "Approved", 0))
		self.assertEqual([(2, coverage), (3, None)], billable_lines(service_request))

	def test_insurance_covering_more_than_the_order_bills_only_the_order(self):
		service_request, coverage = order_insured_observation(quantity=2, approved_qty=5)
		self.assertEqual([(2, coverage)], billable_lines(service_request))

		bill_orders(get_billable_orders(service_request))
		self.assertEqual([], billable_lines(service_request))

	def test_an_order_billed_on_two_lines_makes_its_observation_once(self):
		frappe.db.set_single_value("Selling Settings", "allow_multiple_items", 1)
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		service_request, _coverage = order_insured_observation(quantity=5, approved_qty=2)

		bill_orders(get_billable_orders(service_request))

		self.assertEqual(frappe.db.count("Observation", {"service_request": service_request.name}), 1)

	def test_rebilling_a_credited_order_moves_its_work_off_the_credited_invoice(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		service_request, template = order_observation_template("_Test Observation Grouped with Sample")
		credited = invoice_service_request("_Test Patient", service_request, template, "observation")
		make_sales_return(credited.name).submit()

		sales_invoice = invoice_service_request("_Test Patient", service_request, template, "observation")

		invoices = frappe.get_all(
			"Observation", {"service_request": service_request.name}, pluck="sales_invoice"
		)
		collection = {"reference_doc": "Sales Invoice", "patient": "_Test Patient"}
		references = frappe.get_all("Sample Collection", collection, pluck="reference_name")
		self.assertEqual(set(invoices), {sales_invoice.name})
		self.assertIn(sales_invoice.name, references)
		self.assertNotIn(credited.name, references)
		self.assertFalse(frappe.db.exists("Diagnostic Report", {"docname": credited.name}))
		self.assertTrue(frappe.db.exists("Diagnostic Report", {"docname": sales_invoice.name}))

	def test_sample_of_a_credited_order_is_billed_on_its_new_invoice(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		service_request, template = order_observation_template("_Test Observation with Sample")
		credited = invoice_service_request("_Test Patient", service_request, template, "observation")
		make_sales_return(credited.name).submit()
		sales_invoice = invoice_service_request("_Test Patient", service_request, template, "observation")

		collect_order_sample(service_request.name)

		invoices = frappe.get_all(
			"Observation", {"service_request": service_request.name}, pluck="sales_invoice"
		)
		self.assertEqual(invoices, [sales_invoice.name])

	def test_rebilling_a_panel_moves_its_sample_collection(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		service_request, template = order_observation_template("_Test Observation Grouped with Sample")
		cancelled = invoice_service_request("_Test Patient", service_request, template, "observation")
		cancelled.cancel()

		sales_invoice = invoice_service_request("_Test Patient", service_request, template, "observation")

		collection = {"reference_doc": "Sales Invoice", "patient": "_Test Patient"}
		references = frappe.get_all("Sample Collection", collection, pluck="reference_name")
		self.assertIn(sales_invoice.name, references)
		self.assertNotIn(cancelled.name, references)

	def test_sample_of_a_rebilled_order_is_billed_on_its_new_invoice(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		rebilled_order, template = order_observation_template("_Test Observation with Sample")
		cancelled = invoice_orders(
			[(rebilled_order, template), order_observation_template("_Test Observation Grouped with Sample")]
		)
		cancelled.cancel()
		sales_invoice = invoice_service_request("_Test Patient", rebilled_order, template, "observation")

		collect_order_sample(rebilled_order.name)

		invoices = frappe.get_all(
			"Observation", {"service_request": rebilled_order.name}, pluck="sales_invoice"
		)
		self.assertEqual(invoices, [sales_invoice.name])

	def test_orders_rebilled_on_separate_invoices_each_keep_their_own_work(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		orders = [
			order_observation_template("_Test Observation with Sample"),
			order_observation_template("_Test Observation Grouped with Sample"),
		]
		cancelled = invoice_orders(orders)
		sample_collection = frappe.db.get_value("Sample Collection", {"reference_name": cancelled.name})
		cancelled.cancel()
		invoices = [invoice_service_request("_Test Patient", *order, "observation") for order in orders]

		collect_order_sample(orders[0][0].name)

		reference = frappe.db.get_value("Sample Collection", sample_collection, "reference_name")
		self.assertEqual(reference, invoices[-1].name)
		self.assertFalse(frappe.db.exists("Diagnostic Report", {"docname": cancelled.name}))
		results = frappe.get_all("Observation", {"service_request": orders[0][0].name}, pluck="sales_invoice")
		self.assertEqual(results, [invoices[0].name])

	def test_an_uncollected_test_billed_without_an_order_keeps_its_collection_on_the_cancelled_invoice(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		service_request, template = order_observation_template("_Test Observation with Sample")
		cancelled = invoice_service_request(
			"_Test Patient", service_request, template, "observation", submit=False
		)
		direct_test = frappe.get_doc("Observation Template", "_Test Observation Grouped with Sample")
		cancelled.append("items", {"item_code": direct_test.item, "qty": 1, "rate": direct_test.rate})
		cancelled.submit()
		sample_collection = frappe.db.get_value("Sample Collection", {"reference_name": cancelled.name})
		cancelled.cancel()

		# The new invoice bills only the order, not the test billed without one.
		invoice_service_request("_Test Patient", service_request, template, "observation")

		reference = frappe.db.get_value("Sample Collection", sample_collection, "reference_name")
		self.assertEqual(reference, cancelled.name)

	def test_a_collection_with_an_order_its_credited_invoice_still_bills_stays_there(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		service_request, template = order_observation_template("_Test Observation with Sample")
		credited = invoice_service_request(
			"_Test Patient", service_request, template, "observation", submit=False
		)
		direct_test = frappe.get_doc("Observation Template", "_Test Observation Grouped with Sample")
		credited.append("items", {"item_code": direct_test.item, "qty": 1, "rate": direct_test.rate})
		credited.submit()
		sample_collection = frappe.db.get_value("Sample Collection", {"reference_name": credited.name})
		credit_note = make_sales_return(credited.name)
		credit_note.items = [row for row in credit_note.items if not row.reference_dt]
		credit_note.submit()
		panel = frappe.db.get_value(
			"Observation", {"sales_invoice": credited.name, "observation_template": direct_test.name}
		)

		bill_observation(frappe.get_doc("Observation", panel))

		reference = frappe.db.get_value("Sample Collection", sample_collection, "reference_name")
		self.assertEqual(reference, credited.name)

	def test_an_uncollected_order_billed_again_twice_keeps_a_report(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		orders = [
			order_observation_template("_Test Observation with Sample"),
			order_observation_template("_Test Observation Grouped with Sample"),
		]
		invoice_orders(orders).cancel()
		first_invoice = invoice_service_request("_Test Patient", *orders[0], "observation")
		invoice_service_request("_Test Patient", *orders[1], "observation")
		first_invoice.cancel()

		replacement = invoice_service_request("_Test Patient", *orders[0], "observation")

		report = {"ref_doctype": "Sales Invoice", "docname": replacement.name, "patient": "_Test Patient"}
		self.assertTrue(frappe.db.exists("Diagnostic Report", report))

	def test_panel_leaf_of_a_rebilled_order_is_billed_on_its_new_invoice(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		rebilled_order, template = order_observation_template("_Test Observation Grouped with Sample")
		cancelled = invoice_orders(
			[(rebilled_order, template), order_observation_template("_Test Observation with Sample")]
		)
		cancelled.cancel()
		sales_invoice = invoice_service_request("_Test Patient", rebilled_order, template, "observation")

		leaf = collect_panel_leaf(rebilled_order.name)

		collected = {"observation_template": leaf, "reference_doctype": "Sample Collection"}
		invoices = frappe.get_all("Observation", collected, pluck="sales_invoice")
		self.assertEqual(invoices, [sales_invoice.name])

	def test_a_cancelled_collection_left_on_a_rebilled_invoice_does_not_keep_its_report(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		frappe.db.set_single_value("Selling Settings", "allow_multiple_items", 1)
		rebilled_order, template = order_observation_template("_Test Observation with Sample")
		cancelled = invoice_orders(
			[(rebilled_order, template), order_observation_template("_Test Observation with Sample")]
		)
		sample_collection = frappe.get_doc("Sample Collection", {"reference_name": cancelled.name})
		# As a report made by an earlier rebilling: not linked to the collection, so its cancel keeps it.
		frappe.db.set_value("Diagnostic Report", {"docname": cancelled.name}, "sample_collection", None)
		for row in sample_collection.observation_sample_collection:
			row.status = "Collected"
		sample_collection.submit()
		sample_collection.cancel()
		cancelled.cancel()

		sales_invoice = invoice_service_request("_Test Patient", rebilled_order, template, "observation")

		self.assertFalse(frappe.db.exists("Diagnostic Report", {"docname": cancelled.name}))
		self.assertTrue(frappe.db.exists("Diagnostic Report", {"docname": sales_invoice.name}))

	def test_a_moved_collection_waits_only_on_the_samples_its_invoice_bills(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		frappe.db.set_single_value("Selling Settings", "allow_multiple_items", 1)
		first_order, template = order_observation_template("_Test Observation with Sample")
		second_order, _template = order_observation_template("_Test Observation with Sample")
		invoice_orders([(first_order, template), (second_order, template)]).cancel()
		first_invoice = invoice_service_request("_Test Patient", first_order, template, "observation")
		# Billing the last order moves the shared collection to this invoice.
		second_invoice = invoice_service_request("_Test Patient", second_order, template, "observation")

		collect_order_sample(second_order.name)
		result = frappe.db.get_value("Observation", {"service_request": second_order.name})
		frappe.get_doc("Observation", result).update({"result": "5"}).save()
		set_observation_status(result, "Approved")

		report = {"ref_doctype": "Sales Invoice", "patient": "_Test Patient"}
		statuses = {
			invoice.name: frappe.db.get_value(
				"Diagnostic Report", {**report, "docname": invoice.name}, "status"
			)
			for invoice in (first_invoice, second_invoice)
		}
		self.assertEqual(statuses[second_invoice.name], "Approved")
		self.assertNotEqual(statuses[first_invoice.name], "Approved")

	def test_rebilling_with_a_new_order_drops_the_empty_old_report(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		rebilled_order, template = order_observation_template("_Test Observation Grouped without Sample")
		cancelled = invoice_service_request("_Test Patient", rebilled_order, template, "observation")
		cancelled.cancel()
		new_order = order_observation_template("_Test Observation Grouped with Sample")

		sales_invoice = invoice_orders([new_order, (rebilled_order, template)])

		self.assertFalse(frappe.db.exists("Diagnostic Report", {"docname": cancelled.name}))
		self.assertEqual(frappe.db.count("Diagnostic Report", {"docname": sales_invoice.name}), 1)

	def test_encounter_report_leaves_out_work_made_on_invoice_submit(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		frappe.db.set_single_value("Healthcare Settings", "process_service_request_only_if_paid", 0)
		billed_order, template = order_observation_template()
		invoice_service_request("_Test Patient", billed_order, template, "observation")
		other_order = frappe.copy_doc(billed_order).insert()

		observation, _doctype = make_observation(other_order.name)

		report = frappe.db.get_value(
			"Diagnostic Report",
			{"ref_doctype": "Patient Encounter", "docname": billed_order.order_group},
		)
		self.assertEqual([row.name for row in get_root_observations(report)], [observation])

	def test_billing_a_referral_order(self):
		service_request = frappe.get_doc(
			{
				"doctype": "Service Request",
				"patient": "_Test IPD Patient",
				"company": "_Test Company",
				"practitioner": "_Test Healthcare Practitioner 2",
				"order_date": nowdate(),
				"order_time": nowtime(),
				"template_dt": "Appointment Type",
				"template_dn": "_Test Appointment Type with Items",
				"quantity": 1,
			}
		).insert()

		service_request.update_invoice_details(1)

		billing_status = frappe.db.get_value("Service Request", service_request.name, "billing_status")
		self.assertEqual(billing_status, "Invoiced")

	def test_make_observation_maps_practitioner(self):
		obs_template = frappe.get_doc("Observation Template", "_Test Observation without Sample")
		patient = "_Test Patient"
		practitioner = "_Test Healthcare Practitioner 2"
		encounter = create_encounter_with_order(
			patient, practitioner, "lab_test_prescription", obs_template, submit=True, obs=True
		)
		service_request = frappe.db.get_value("Service Request", {"order_group": encounter.name}, "name")

		observation, _doctype = make_observation(service_request)

		self.assertEqual(
			frappe.db.get_value("Observation", observation, "healthcare_practitioner"), practitioner
		)

	def test_make_observation_records_a_panel_ordered_without_an_encounter(self):
		frappe.db.set_single_value("Healthcare Settings", "process_service_request_only_if_paid", 0)
		service_request = order_without_encounter("_Test Patient", "_Test Observation Grouped without Sample")

		make_observation(service_request)

		panel = {"service_request": service_request, "has_component": 1, "docstatus": 0}
		self.assertTrue(frappe.db.exists("Observation", panel))

	def test_orders_without_an_encounter_get_a_report_each(self):
		frappe.db.set_single_value("Healthcare Settings", "process_service_request_only_if_paid", 0)
		for patient in ("_Test Patient", "_Test IPD Patient"):
			service_request = order_without_encounter(patient, "_Test Observation without Sample")
			observation, _doctype = make_observation(service_request)

			report = frappe.db.get_value(
				"Diagnostic Report",
				{"ref_doctype": "Service Request", "docname": service_request},
				["name", "patient"],
				as_dict=True,
			)
			self.assertEqual(report.patient, patient)
			self.assertEqual([row.name for row in get_root_observations(report.name)], [observation])

	def test_approving_a_panel_ordered_without_an_encounter_approves_its_report(self):
		frappe.db.set_single_value("Healthcare Settings", "process_service_request_only_if_paid", 0)
		service_request = order_without_encounter("_Test Patient", "_Test Observation Grouped without Sample")
		make_observation(service_request)
		panel = frappe.db.get_value("Observation", {"service_request": service_request})

		for component in frappe.get_all("Observation", {"parent_observation": panel}, pluck="name"):
			frappe.get_doc("Observation", component).update({"result": "5"}).save()
			set_observation_status(component, "Approved")

		report = {"ref_doctype": "Service Request", "docname": service_request}
		self.assertEqual(frappe.db.get_value("Diagnostic Report", report, "status"), "Approved")

	def test_report_of_a_panel_ordered_without_an_encounter_waits_for_its_sample(self):
		frappe.db.set_single_value("Healthcare Settings", "process_service_request_only_if_paid", 0)
		service_request = order_without_encounter("_Test Patient", "_Test Observation Grouped Mixed")
		make_observation(service_request)
		panel = frappe.db.get_value("Observation", {"service_request": service_request})

		for component in frappe.get_all("Observation", {"parent_observation": panel}, pluck="name"):
			frappe.get_doc("Observation", component).update({"result": "5"}).save()
			set_observation_status(component, "Approved")

		report = {"ref_doctype": "Service Request", "docname": service_request}
		self.assertEqual(frappe.db.get_value("Diagnostic Report", report, "status"), "Partially Approved")

	def test_report_of_a_revoked_standalone_order_leaves_out_its_observations(self):
		frappe.db.set_single_value("Healthcare Settings", "process_service_request_only_if_paid", 0)
		service_request = order_without_encounter("_Test Patient", "_Test Observation without Sample")
		make_observation(service_request)
		report = frappe.db.get_value(
			"Diagnostic Report", {"ref_doctype": "Service Request", "docname": service_request}
		)

		# Revoking a started order is blocked now; orders revoked before that still exist.
		update_service_request_status(service_request, "revoked-Request Status")

		self.assertEqual(get_root_observations(report), [])

	def test_a_billed_order_cannot_be_revoked_by_any_status_path(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 0)
		service_request, template = order_observation_template()
		invoice_service_request("_Test Patient", service_request, template, "observation")
		revoked = "revoked-Request Status"
		service_request.reload().status = revoked

		for revoke in (
			lambda: set_service_request_status(service_request.name, revoked),
			service_request.save,
		):
			with self.assertRaisesRegex(frappe.ValidationError, "Cancel or return its Sales Invoice"):
				revoke()

	def test_an_order_with_a_draft_observation_can_be_stopped_only_once_it_is_deleted(self):
		frappe.db.set_single_value("Healthcare Settings", "process_service_request_only_if_paid", 0)
		service_request, _template = order_observation_template()
		make_observation(service_request.name)

		for status in STOPPED_STATUSES:
			with self.assertRaisesRegex(frappe.ValidationError, "Cancel or delete it first"):
				set_service_request_status(service_request.name, status)
		with self.assertRaisesRegex(frappe.ValidationError, "Cancel or delete it first"):
			service_request.reload().cancel()

		for observation in frappe.get_all(
			"Observation", {"service_request": service_request.name}, pluck="name"
		):
			frappe.delete_doc("Observation", observation)
		service_request.reload().cancel()
		self.assertEqual(service_request.docstatus, 2)

	def test_a_draft_order_with_an_observation_cannot_be_saved_as_revoked(self):
		service_request = order_without_encounter("_Test Patient", "_Test Observation without Sample")
		create_observation("_Test Patient", service_request, "_Test Observation without Sample")
		service_request = frappe.get_doc("Service Request", service_request)
		service_request.status = "revoked-Request Status"

		with self.assertRaisesRegex(frappe.ValidationError, "linked Observation"):
			service_request.save()

	def test_an_order_whose_template_changed_after_its_observation_cannot_be_revoked(self):
		service_request = order_without_encounter("_Test Patient", "_Test Observation without Sample")
		create_observation("_Test Patient", service_request, "_Test Observation without Sample")
		service_request = frappe.get_doc("Service Request", service_request)
		service_request.template_dt = "Lab Test Template"
		service_request.template_dn = "_Test Lab Test - without Sample"
		service_request.save()

		with self.assertRaisesRegex(frappe.ValidationError, "linked Observation"):
			set_service_request_status(service_request.name, "revoked-Request Status")

	def test_an_order_waiting_for_its_sample_cannot_be_revoked(self):
		frappe.db.set_single_value("Healthcare Settings", "process_service_request_only_if_paid", 0)
		service_request, _template = order_observation_template("_Test Observation with Sample")
		make_observation(service_request.name)
		self.assertFalse(frappe.db.exists("Observation", {"service_request": service_request.name}))

		with self.assertRaisesRegex(frappe.ValidationError, "linked Sample Collection"):
			set_service_request_status(service_request.name, "revoked-Request Status")

	def test_an_order_is_revoked_once_its_appointment_is_a_no_show_and_then_refuses_work(self):
		frappe.db.set_single_value("Healthcare Settings", "process_service_request_only_if_paid", 0)
		service_request, template = order_observation_template()
		with freeze_time("2026-01-05 10:00:00"):
			appointment = create_appointment("_Test Patient", "_Test Healthcare Practitioner 2", save=0)
			appointment.service_request = service_request.name
			appointment.insert(ignore_permissions=True, ignore_links=True)

		with self.assertRaisesRegex(frappe.ValidationError, "linked Patient Appointment"):
			set_service_request_status(service_request.name, "revoked-Request Status")

		appointment.db_set("status", "No Show")
		set_service_request_status(service_request.name, "revoked-Request Status")
		status = frappe.db.get_value("Service Request", service_request.name, "status")
		self.assertEqual(status, "revoked-Request Status")

		with self.assertRaisesRegex(frappe.ValidationError, "No new Observation can be added"):
			make_observation(service_request.name)
		with self.assertRaisesRegex(frappe.ValidationError, "No new Observation can be added"):
			create_observation("_Test Patient", service_request.name, template.name)
		with self.assertRaisesRegex(frappe.ValidationError, "No new Patient Appointment can be added"):
			check_in_appointment(appointment.name)
		with self.assertRaisesRegex(frappe.ValidationError, "No new Patient Appointment can be added"):
			update_status(appointment.name, "Open")

		update_status(appointment.name, "Cancelled")
		status = frappe.db.get_value("Service Request", service_request.name, "status")
		self.assertEqual(status, "revoked-Request Status")

	def test_cancelling_a_shared_collection_removes_every_order_report(self):
		frappe.db.set_single_value("Healthcare Settings", "process_service_request_only_if_paid", 0)
		orders = [order_without_encounter("_Test Patient", "_Test Observation with Sample") for _ in range(2)]
		collections = {make_observation(order)[0] for order in orders}
		self.assertEqual(len(collections), 1)
		sample_collection = frappe.get_doc("Sample Collection", collections.pop())
		for row in sample_collection.observation_sample_collection:
			row.status = "Collected"
		sample_collection.submit()

		sample_collection.cancel()

		reports = frappe.get_all("Diagnostic Report", {"sample_collection": sample_collection.name})
		self.assertEqual(reports, [])

	def test_patient_referral(self):
		patient = "_Test Patient"
		practitioner_1 = "_Test Healthcare Practitioner 2"
		practitioner_2 = "_Test Healthcare Practitioner 1"
		obs_template = frappe.get_doc("Observation Template", "_Test Observation without Sample")
		encounter = create_encounter_with_order(
			patient, practitioner_1, "lab_test_prescription", obs_template, submit=True, obs=True
		)
		appointment_type = frappe.get_doc("Appointment Type", "_Test Appointment Type with Items")
		refer_to_practitioner(encounter, practitioner_2, appointment_type.name)

		self.assertTrue(
			frappe.db.exists(
				"Service Request",
				{
					"order_group": encounter.name,
					"template_dt": "Appointment Type",
					"template_dn": appointment_type.name,
				},
			)
		)

		self.assertEqual(
			frappe.db.get_value(
				"Service Request",
				{
					"order_group": encounter.name,
					"template_dt": "Appointment Type",
					"template_dn": appointment_type.name,
				},
				"referred_to_practitioner",
			),
			practitioner_2,
		)

	def test_make_appointment_from_service_request_does_not_copy_order_source(self):
		patient = "_Test IPD Patient"
		referring_practitioner = "_Test Healthcare Practitioner 0"
		referred_practitioner = "_Test Healthcare Practitioner 1"
		appointment_type = frappe.get_doc("Appointment Type", "_Test Appointment Type with Items")
		referred_practitioner_name = frappe.db.get_value(
			"Healthcare Practitioner", referred_practitioner, "practitioner_name"
		)
		service_request = frappe.get_doc(
			{
				"doctype": "Service Request",
				"order_date": getdate(),
				"order_time": nowtime(),
				"company": "_Test Company",
				"patient": patient,
				"practitioner": referring_practitioner,
				"source": "Direct",
				"template_dt": "Appointment Type",
				"template_dn": appointment_type.name,
				"referred_to_practitioner": referred_practitioner,
				"quantity": 1,
			}
		).insert(ignore_permissions=True)

		appointment = make_appointment(service_request.name)

		self.assertEqual(appointment.service_request, service_request.name)
		self.assertEqual(appointment.practitioner, referred_practitioner)
		self.assertEqual(appointment.practitioner_name, referred_practitioner_name)
		self.assertFalse(appointment.source)

	def test_make_appointment_without_referred_practitioner_returns_draft(self):
		patient = "_Test IPD Patient"
		practitioner = "_Test Healthcare Practitioner 0"
		appointment_type = frappe.get_doc("Appointment Type", "_Test Appointment Type with Items")
		service_request = frappe.get_doc(
			{
				"doctype": "Service Request",
				"order_date": getdate(),
				"order_time": nowtime(),
				"company": "_Test Company",
				"patient": patient,
				"practitioner": practitioner,
				"source": "Direct",
				"template_dt": "Appointment Type",
				"template_dn": appointment_type.name,
				"quantity": 1,
			}
		).insert(ignore_permissions=True)

		appointment = make_appointment(service_request.name)

		self.assertEqual(appointment.service_request, service_request.name)
		self.assertFalse(appointment.source)


def order_observation_template(template="_Test Observation without Sample"):
	"""An encounter order for `template`, with the template it bills."""
	template = frappe.get_doc("Observation Template", template)
	encounter = create_encounter_with_order(
		"_Test Patient",
		"_Test Healthcare Practitioner 2",
		"lab_test_prescription",
		template,
		submit=True,
		obs=True,
	)
	name = frappe.db.get_value("Service Request", {"order_group": encounter.name}, "name")
	return frappe.get_doc("Service Request", name), template


def get_billable_qty(service_request):
	"""The quantity of the order that a new invoice for its patient bills."""
	return sum(order["qty"] for order in get_billable_orders(service_request))


def get_billable_orders(service_request):
	"""The lines a new invoice for the patient gets for this order."""
	patient = frappe.get_doc("Patient", service_request.patient)
	orders = get_service_requests_to_invoice(patient, service_request.company)
	return [order for order in orders if order["reference_name"] == service_request.name]


def billable_lines(service_request):
	return [(order["qty"], order.get("insurance_coverage")) for order in get_billable_orders(service_request)]


def order_insured_observation(quantity, approved_qty):
	"""An order for `quantity`, with a manually approved insurance coverage for `approved_qty`."""
	service_request, template = order_observation_template()
	frappe.db.delete("Insurance Payor Contract", {"insurance_payor": "_Test Insurance Payor"})
	get_new_payor_contract_doc(today(), add_years(today(), 1)).submit()
	policy = get_new_insurance_policy(service_request.patient)
	policy.submit()
	coverage = frappe.get_doc(
		{
			"doctype": "Patient Insurance Coverage",
			"patient": service_request.patient,
			"company": service_request.company,
			"posting_date": today(),
			"insurance_policy": policy.name,
			"template_dt": "Observation Template",
			"template_dn": template.name,
			"qty": approved_qty,
			"price_list_rate": 100,
			"coverage": 80,
			"mode_of_approval": "Manual",
			"status": "Approved",
			"coverage_validity_end_date": policy.policy_expiry_date,
		}
	).insert()
	coverage.submit()
	service_request.db_set(
		{
			"quantity": quantity,
			"insurance_policy": policy.name,
			"insurance_payor": policy.insurance_payor,
			"insurance_coverage": coverage.name,
		}
	)
	return service_request, coverage.name


def bill_orders(orders):
	"""Submit one invoice with these lines, added as Get Items From > Healthcare Services adds them."""
	invoice = frappe.new_doc("Sales Invoice")
	invoice.update(
		{
			"company": "_Test Company",
			"patient": "_Test Patient",
			"customer": frappe.db.get_value("Patient", "_Test Patient", "customer"),
			"currency": "INR",
			"due_date": getdate(),
			"debit_to": get_receivable_account("_Test Company"),
		}
	)
	invoice.set_healthcare_services(
		[
			{
				**order,
				"item": order["service"],
				"dt": order["reference_type"],
				"dn": order["reference_name"],
				"income_account": get_income_account(None, "_Test Company"),
			}
			for order in orders
		]
	)
	invoice.submit()
	return invoice


def invoiced_qty(service_request, coverage):
	return (
		*frappe.db.get_value("Service Request", service_request.name, ["billing_status", "qty_invoiced"]),
		*frappe.db.get_value("Patient Insurance Coverage", coverage, ["status", "qty_invoiced"]),
	)


def invoice_orders(orders):
	"""One submitted invoice billing each (order, template) pair."""
	sales_invoice = invoice_service_request("_Test Patient", *orders[0], "observation", submit=False)
	for order, template in orders[1:]:
		item = sales_invoice.items[0].as_dict(no_default_fields=True)
		sales_invoice.append(
			"items", {**item, "reference_dn": order.name, "item_code": template.item, "rate": template.rate}
		)
	sales_invoice.submit()
	return sales_invoice


def collect_order_sample(service_request):
	"""Collect the sample of one order on its sample collection."""
	row = frappe.db.get_value(
		"Observation Sample Collection", {"service_request": service_request}, "*", as_dict=True
	)
	insert_observation(
		selected=json.dumps([row], default=str), sample_collection=row.parent, child_name=row.name
	)


def collect_panel_leaf(service_request):
	"""Collect the first leaf of an ordered panel through the sample tree, as the form does."""
	row = frappe.db.get_value(
		"Observation Sample Collection", {"service_request": service_request}, "*", as_dict=True
	)
	components = json.loads(row.component_observations)
	leaf = next(component for component in components if not component.get("has_component"))
	insert_observation(
		selected=json.dumps([leaf], default=str),
		sample_collection=row.parent,
		component_observations=row.component_observations,
		child_name=row.name,
	)
	return leaf["observation_template"]


def order_without_encounter(patient, template):
	service_request = frappe.get_doc(
		{
			"doctype": "Service Request",
			"patient": patient,
			"company": "_Test Company",
			"practitioner": "_Test Healthcare Practitioner 2",
			"order_date": nowdate(),
			"order_time": nowtime(),
			"template_dt": "Observation Template",
			"template_dn": template,
		}
	).insert()
	return service_request.name


def create_observation(patient, service_request, obs_template):
	observation = frappe.new_doc("Observation")
	observation.patient = patient
	observation.service_request = service_request
	observation.observation_template = obs_template
	observation.company = "_Test Company"
	observation.insert()
	return observation


def make_therapy_session(service_request):
	plan = create_therapy_plan()

	start_date = nowdate()
	therapy_session = frappe.new_doc("Therapy Session")
	therapy_session.patient = plan.patient
	therapy_session.therapy_type = "Basic Rehab"
	therapy_session.therapy_plan = plan.name
	therapy_session.duration = 1
	therapy_session.start_date = start_date
	therapy_session.service_request = service_request
	therapy_session.company = "_Test Company"
	therapy_session.save()

	return therapy_session


def refer_to_practitioner(encounter, practitioner=None, appointment_type=None):
	if not practitioner:
		return

	if not appointment_type:
		return

	references = [
		{
			"refer_to": practitioner,
			"appointment_type": appointment_type,
			"referral_note": f"Patient {encounter.patient} referred to practitioner {practitioner}",
		}
	]

	create_patient_referral(encounter.name, references)
