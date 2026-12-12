# Copyright (c) 2026, earthians Health Informatics Pvt. Ltd. and contributors
# See license.txt

import frappe

from healthcare.healthcare.api.patient_portal import (
	build_order_map,
	get_data_from_invoices,
	get_data_from_service_requests,
	get_orders,
	get_payer_email,
)
from healthcare.healthcare.doctype.observation.observation import set_observation_status
from healthcare.healthcare.doctype.observation.test_observation import bill_observations
from healthcare.healthcare.doctype.service_request.service_request import make_observation
from healthcare.healthcare.doctype.service_request.test_service_request import (
	collect_order_sample,
	order_observation_template,
	order_without_encounter,
)
from healthcare.tests.factories.billing import invoice_items, invoice_service_request
from healthcare.tests.utils import HealthcareTestSuite


class TestPatientPortal(HealthcareTestSuite):
	def test_payer_email_is_the_users_email_not_their_id(self):
		with self.set_user("portal-patient-user"):
			self.assertEqual(get_payer_email(), "portal_id_patient@marleyhealth.io")

	def test_a_user_without_patients_has_no_orders(self):
		with self.set_user("portal-other-user"):
			self.assertEqual(get_orders(), [])

	def test_invoice_results_show_only_the_patients_own_observations(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		frappe.db.set_single_value("Selling Settings", "allow_multiple_items", 1)
		template = "_Test Observation without Sample"
		rows = [{"item": template}, {"item": template, "patient": "_Test Patient 1"}]
		sales_invoice = invoice_items("_Test Patient", rows)
		other_patient = {"sales_invoice": sales_invoice.name, "patient": "_Test Patient 1"}
		observation = frappe.get_doc("Observation", frappe.db.get_value("Observation", other_patient))
		observation.result = "5"
		observation.save()
		set_observation_status(observation.name, "Approved")

		results = [
			row for row in get_data_from_invoices(["_Test Patient"]) if row.order_name == sales_invoice.name
		]

		self.assertTrue(results)
		self.assertNotIn(observation.name, [row.observation for row in results])

	def test_a_shared_invoice_shows_one_order_per_patient(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		frappe.db.set_single_value("Selling Settings", "allow_multiple_items", 1)
		template = "_Test Observation without Sample"
		rows = [{"item": template}, {"item": template, "patient": "_Test Patient 1"}]
		sales_invoice = invoice_items("_Test Patient", rows)

		patients = ["_Test Patient", "_Test Patient 1"]
		for patient in patients:
			frappe.db.set_value("Patient", patient, "dob", "2000-01-01")
		orders = build_order_map(get_data_from_invoices(patients), from_invoice=True).values()
		invoice_orders = [order for order in orders if order["order_name"] == sales_invoice.name]

		self.assertEqual(sorted(order["patient"] for order in invoice_orders), patients)
		for order in invoice_orders:
			report = {"docname": sales_invoice.name, "patient": order["patient"]}
			self.assertEqual(order["diagnostic_report"], frappe.db.get_value("Diagnostic Report", report))
			self.assertEqual(len(order["tests"]), 1)

	def test_standalone_orders_show_as_their_own_orders_with_their_reports(self):
		frappe.db.set_single_value("Healthcare Settings", "process_service_request_only_if_paid", 0)
		frappe.db.set_value("Patient", "_Test Patient", "dob", "2000-01-01")
		orders = [
			order_without_encounter("_Test Patient", "_Test Observation without Sample") for _ in range(2)
		]
		for order in orders:
			make_observation(order)

		cards = build_order_map(get_data_from_service_requests(["_Test Patient"])).values()
		order_cards = {card["order_name"]: card for card in cards if card["order_name"] in orders}

		self.assertEqual(sorted(order_cards), sorted(orders))
		for order, card in order_cards.items():
			report = {"ref_doctype": "Service Request", "docname": order}
			self.assertEqual(card["diagnostic_report"], frappe.db.get_value("Diagnostic Report", report))

	def test_an_order_billed_with_its_work_shows_the_invoice_report(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		frappe.db.set_value("Patient", "_Test Patient", "dob", "2000-01-01")
		service_request, template = order_observation_template()
		sales_invoice = invoice_service_request("_Test Patient", service_request, template, "observation")
		observation = approve_order_result(service_request.name)

		cards = build_order_map(get_data_from_service_requests(["_Test Patient"])).values()
		card = next(card for card in cards if card["order_name"] == service_request.order_group)

		self.assertEqual(card["diagnostic_report"], get_invoice_report(sales_invoice.name))
		self.assertEqual([test["observation"] for test in card["tests"]], [observation])

	def test_orders_of_one_encounter_billed_apart_show_a_card_for_each_report(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		frappe.db.set_value("Patient", "_Test Patient", "dob", "2000-01-01")
		first_order, template = order_observation_template()
		second_order = frappe.copy_doc(first_order).insert()
		expected_cards = {}
		for order in (first_order, second_order):
			sales_invoice = invoice_service_request("_Test Patient", order, template, "observation")
			expected_cards[get_invoice_report(sales_invoice.name)] = [approve_order_result(order.name)]

		cards = build_order_map(get_data_from_service_requests(["_Test Patient"])).values()
		encounter_cards = {
			card["diagnostic_report"]: [test["observation"] for test in card["tests"]]
			for card in cards
			if card["order_name"] == first_order.order_group
		}

		self.assertEqual(encounter_cards, expected_cards)

	def test_an_uncollected_billed_order_shows_the_invoice_report(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		frappe.db.set_value("Patient", "_Test Patient", "dob", "2000-01-01")
		service_request, template = order_observation_template("_Test Observation with Sample")
		sales_invoice = invoice_service_request("_Test Patient", service_request, template, "observation")

		cards = build_order_map(get_data_from_service_requests(["_Test Patient"])).values()
		card = next(card for card in cards if card["order_name"] == service_request.order_group)

		self.assertEqual(card["diagnostic_report"], get_invoice_report(sales_invoice.name))

	def test_an_approved_child_of_a_draft_panel_is_not_shown_as_a_panel(self):
		service_request, _sales_invoice = order_panel_with_an_approved_child()

		card = get_order_card(service_request)

		self.assertEqual([test["observation"] for test in card["tests"]], [None])

	def test_a_billed_panel_awaiting_approval_shows_the_invoice_report(self):
		service_request, sales_invoice = order_panel_with_an_approved_child()

		card = get_order_card(service_request)

		self.assertEqual(card["diagnostic_report"], get_invoice_report(sales_invoice.name))

	def test_existing_results_billed_on_an_invoice_show_once_each(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		frappe.db.set_single_value("Selling Settings", "allow_multiple_items", 1)
		observations = [approved_result("_Test Observation without Sample") for _ in range(2)]
		sales_invoice = bill_observations(observations)

		rows = get_data_from_invoices(["_Test Patient"])

		billed = [row.observation for row in rows if row.order_name == sales_invoice.name]
		self.assertEqual(sorted(billed), sorted(observation.name for observation in observations))

	def test_a_new_test_of_a_billed_results_template_does_not_show_that_result(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
		frappe.db.set_single_value("Selling Settings", "allow_multiple_items", 1)
		template = "_Test Observation without Sample"
		observation = approved_result(template)
		sales_invoice = bill_observations([observation], new_templates=[template])

		rows = get_data_from_invoices(["_Test Patient"])

		billed = [row.observation for row in rows if row.order_name == sales_invoice.name]
		self.assertEqual(sorted(billed, key=str), sorted([observation.name, None], key=str))


def order_panel_with_an_approved_child():
	"""A billed panel order whose collected child is approved while the panel waits."""
	frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)
	frappe.db.set_value("Patient", "_Test Patient", "dob", "2000-01-01")
	service_request, template = order_observation_template("_Test Observation Grouped with Sample")
	sales_invoice = invoice_service_request("_Test Patient", service_request, template, "observation")
	collect_order_sample(service_request.name)
	child = frappe.db.get_value(
		"Observation", {"service_request": service_request.name, "parent_observation": ["is", "set"]}
	)
	approve_result(child)
	return service_request, sales_invoice


def get_order_card(service_request):
	cards = build_order_map(get_data_from_service_requests(["_Test Patient"])).values()
	return next(card for card in cards if card["order_name"] == service_request.order_group)


def approve_order_result(service_request):
	return approve_result(frappe.db.get_value("Observation", {"service_request": service_request}))


def approved_result(template):
	"""An approved result of `template` for _Test Patient, made without an order."""
	observation = frappe.get_doc(
		{
			"doctype": "Observation",
			"observation_template": template,
			"patient": "_Test Patient",
			"company": "_Test Company",
			"observation_category": "Laboratory",
			"permitted_data_type": "Quantity",
		}
	).insert()
	approve_result(observation.name)
	return observation


def approve_result(observation):
	observation = frappe.get_doc("Observation", observation)
	observation.result = "5"
	observation.save()
	set_observation_status(observation.name, "Approved")
	return observation.name


def get_invoice_report(sales_invoice):
	report = {"ref_doctype": "Sales Invoice", "docname": sales_invoice, "patient": "_Test Patient"}
	return frappe.db.get_value("Diagnostic Report", report)
