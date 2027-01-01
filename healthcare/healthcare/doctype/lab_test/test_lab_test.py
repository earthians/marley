# Copyright (c) 2015, ESS LLP and Contributors
# See license.txt


import frappe
from frappe.utils import getdate, nowdate

from healthcare.healthcare.doctype.healthcare_settings.healthcare_settings import (
	get_income_account,
	get_receivable_account,
)
from healthcare.healthcare.doctype.lab_test.lab_test import create_multiple
from healthcare.healthcare.doctype.service_request.service_request import set_service_request_status
from healthcare.tests.factories.billing import invoice_items
from healthcare.tests.factories.encounters import create_encounter_with_lab_tests, create_lab_test
from healthcare.tests.utils import HealthcareTestSuite


class TestLabTest(HealthcareTestSuite):
	def test_lab_test_item(self):
		lab_template = frappe.get_doc("Lab Test Template", "_Test Lab Test - with Sample")
		self.assertTrue(frappe.db.exists("Item", lab_template.item))
		self.assertEqual(
			frappe.db.get_value("Item Price", {"item_code": lab_template.item}, "price_list_rate"),
			lab_template.lab_test_rate,
		)

		lab_template.disabled = 1
		lab_template.save()
		self.assertEqual(frappe.db.get_value("Item", lab_template.item, "disabled"), 1)

		lab_template.lab_test_rate += 100
		lab_template.change_in_item = 1
		lab_template.save()
		self.assertEqual(frappe.db.get_value("Item", lab_template.item, "disabled"), 1)
		self.assertEqual(
			frappe.db.get_value(
				"Item Price", {"item_code": lab_template.item, "valid_from": nowdate()}, "price_list_rate"
			),
			lab_template.lab_test_rate,
		)

		lab_template.disabled = 0
		lab_template.save()
		self.assertEqual(frappe.db.get_value("Item", lab_template.item, "disabled"), 0)

	def test_reqd_result_lab_test_raises(self):
		lab_template = frappe.get_doc("Lab Test Template", "_Test Lab Test - without Sample")

		# blank result value not allowed as per template
		lab_test = create_lab_test(lab_template)
		lab_test.descriptive_test_items[0].result_value = 12
		lab_test.descriptive_test_items[2].result_value = 1
		lab_test.save()
		self.assertRaises(frappe.ValidationError, lab_test.submit)

	def test_sample_collection(self):
		frappe.db.set_single_value("Healthcare Settings", "create_sample_collection_for_lab_test", 1)
		lab_template = frappe.get_doc("Lab Test Template", "_Test Lab Test - with Sample")

		lab_test = create_lab_test(lab_template)
		lab_test.descriptive_test_items[0].result_value = 12
		lab_test.descriptive_test_items[1].result_value = 1
		lab_test.descriptive_test_items[2].result_value = 2.3
		lab_test.save()

		# check sample collection created
		self.assertTrue(frappe.db.exists("Sample Collection", {"sample": lab_template.sample}))

		frappe.db.set_single_value("Healthcare Settings", "create_sample_collection_for_lab_test", 0)
		lab_test = create_lab_test(lab_template)
		lab_test.descriptive_test_items[0].result_value = 12
		lab_test.descriptive_test_items[1].result_value = 1
		lab_test.descriptive_test_items[2].result_value = 2.3
		lab_test.save()

		# sample collection should not be created
		lab_test.reload()
		self.assertEqual(lab_test.sample, None)

	def test_create_lab_tests_from_sales_invoice(self):
		sales_invoice = create_sales_invoice()
		create_multiple("Sales Invoice", sales_invoice.name)
		sales_invoice.reload()
		self.assertIsNotNone(sales_invoice.items[0].reference_dn)
		self.assertIsNotNone(sales_invoice.items[1].reference_dn)

	def test_a_lab_test_billed_for_another_patient_is_created_for_that_patient(self):
		template = frappe.get_doc("Lab Test Template", "_Test Lab Test - with Sample")
		rows = [{"item": template.item, "patient": "_Test Patient 1"}]
		sales_invoice = invoice_items("_Test Patient", rows)

		create_multiple("Sales Invoice", sales_invoice.name)

		lab_test = frappe.db.get_value("Sales Invoice Item", sales_invoice.items[0].name, "reference_dn")
		self.assertEqual(frappe.db.get_value("Lab Test", lab_test, "patient"), "_Test Patient 1")

	def test_lab_tests_from_an_encounter_skip_its_revoked_order(self):
		patient_encounter = create_encounter_with_lab_tests()
		revoked, active = frappe.get_all(
			"Service Request", {"order_group": patient_encounter.name}, pluck="name", order_by="name"
		)
		set_service_request_status(revoked, "revoked-Request Status")

		create_multiple("Patient Encounter", patient_encounter.name)

		self.assertFalse(frappe.db.exists("Lab Test", {"service_request": revoked}))
		self.assertTrue(frappe.db.exists("Lab Test", {"service_request": active}))

	def test_create_lab_tests_from_patient_encounter(self):
		patient_encounter = create_encounter_with_lab_tests()
		create_multiple("Patient Encounter", patient_encounter.name)
		patient_encounter.reload()
		service_requests = frappe.db.get_list(
			"Service Request",
			filters={
				"order_group": patient_encounter.name,
				"status": ["!=", "Completed"],
				"template_dt": "Lab Test Template",
			},
			fields=["name"],
		)
		if service_requests:
			for service_request in service_requests:
				self.assertTrue(
					frappe.db.exists("Lab Test", {"service_request": service_request.get("name")})
				)


def create_lab_test_sample():
	blood_sample = frappe.db.exists("Lab Test Sample", "Blood Sample")
	if blood_sample:
		return blood_sample

	sample = frappe.new_doc("Lab Test Sample")
	sample.sample = "Blood Sample"
	sample.sample_uom = "U/ml"
	sample.save()

	return sample.name


def create_sales_invoice():
	patient = "_Test Patient"
	insulin_resistance_template = frappe.get_doc("Lab Test Template", "_Test Lab Test - Sensitivity")
	blood_test_template = frappe.get_doc("Lab Test Template", "_Test Lab Test - with Sample")

	sales_invoice = frappe.new_doc("Sales Invoice")
	sales_invoice.patient = patient
	sales_invoice.customer = frappe.db.get_value("Patient", patient, "customer")
	sales_invoice.due_date = getdate()
	sales_invoice.company = "_Test Company"
	sales_invoice.debit_to = get_receivable_account("_Test Company")

	tests = [insulin_resistance_template, blood_test_template]
	for entry in tests:
		sales_invoice.append(
			"items",
			{
				"item_code": entry.item,
				"item_name": entry.lab_test_name,
				"description": entry.lab_test_description,
				"qty": 1,
				"uom": "Nos",
				"conversion_factor": 1,
				"income_account": get_income_account(None, "_Test Company"),
				"rate": entry.lab_test_rate,
				"amount": entry.lab_test_rate,
			},
		)

	sales_invoice.set_missing_values()

	sales_invoice.submit()
	return sales_invoice


class TestLabTestPrint(HealthcareTestSuite):
	LAB_USER = "lab_permissions@marleyhealth.io"
	PRINT_FORMAT = "Lab Test Print"

	def _descriptive_lab_test(self):
		# a descriptive Lab Test with every result value filled so it can be submitted
		template = frappe.get_doc("Lab Test Template", "_Test Lab Test - without Sample")
		lab_test = create_lab_test(template)
		for item in lab_test.descriptive_test_items:
			if not item.result_value:
				item.result_value = "1"
		return lab_test

	def test_draft_lab_test_print_escapes_lab_test_particulars(self):
		payload = "<script>LAB_PARTICULARS</script>"
		frappe.set_user(self.LAB_USER)
		try:
			lab_test = self._descriptive_lab_test()
			lab_test.descriptive_test_items[0].lab_test_particulars = payload
			lab_test.save()  # left as a draft: the worksheet branch renders particulars
		finally:
			frappe.set_user("Administrator")

		printed = frappe.get_print("Lab Test", lab_test.name, self.PRINT_FORMAT)
		self.assertNotIn(
			payload,
			printed,
			msg="a draft lab test's particulars must be HTML-escaped in the Lab Test Print format",
		)
		self.assertIn("&lt;script&gt;LAB_PARTICULARS", printed)
