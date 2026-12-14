# Copyright (c) 2022, healthcare and Contributors
# See license.txt

import frappe
from frappe.utils import get_time, now

from healthcare.healthcare.utils import get_drugs_to_invoice
from healthcare.tests.factories.billing import invoice_service_request
from healthcare.tests.factories.encounters import create_encounter_with_order
from healthcare.tests.utils import HealthcareTestSuite

PATIENT = "_Test Patient"
PRACTITIONER = "_Test Healthcare Practitioner 2"
COMPANY = "_Test Company"


class TestMedicationRequest(HealthcareTestSuite):
	def test_medication_request(self):
		patient = "_Test Patient"
		practitioner = "_Test Healthcare Practitioner 2"
		medication = frappe.get_doc("Medication", "Tablet Paracetamol 300Milligram")
		encounter = create_encounter_with_order(
			patient, practitioner, "drug_prescription", medication, submit=True
		)
		self.assertTrue(frappe.db.exists("Medication Request", {"order_group": encounter.name}))
		medication_request = frappe.db.get_value(
			"Medication Request", {"order_group": encounter.name}, "name"
		)
		if medication_request:
			medication_request_doc = frappe.get_doc("Medication Request", medication_request)
			medication_request_doc.submit()
			invoice_service_request(patient, medication_request_doc, medication, "drug_prescription")
			self.assertEqual(
				frappe.db.get_value("Medication Request", medication_request_doc.name, "qty_invoiced"),
				1,
			)
			self.assertEqual(
				frappe.db.get_value("Medication Request", medication_request_doc.name, "billing_status"),
				"Invoiced",
			)

	def test_medication_qty_calculation(self):
		patient = "_Test Patient"
		practitioner = "_Test Healthcare Practitioner 2"
		medication = frappe.get_doc("Medication", "Tablet Paracetamol 300Milligram")

		# Create Medication Request
		medication_item = (
			medication.linked_items[0].item
			if hasattr(medication, "linked_items") and len(medication.linked_items) > 0
			else ""
		)

		medication_request = frappe.get_doc(
			{
				"doctype": "Medication Request",
				"patient": patient,
				"practitioner": practitioner,
				"medication": medication.name,
				"medication_item": medication_item,
				"dosage": "1-0-1",
				"period": "2 Day",
				"dosage_form": medication.dosage_form,
				"number_of_repeats_allowed": 2,
				"order_time": get_time(now()),
				"company": "_Test Company",
			}
		).insert(ignore_permissions=True)

		self.assertEqual(medication_request.quantity, 4)
		self.assertEqual(medication_request.total_dispensable_quantity, 12)

	def test_request_without_encounter_is_listed_for_invoicing(self):
		medication_request = create_medication_request()

		drugs = get_drugs_to_invoice(PATIENT, COMPANY)

		row = next(row for row in drugs if row["reference_name"] == medication_request.name)
		self.assertEqual(row["drug_code"], "Paracetamol")
		self.assertEqual(row["quantity"], 1)

	def test_request_for_a_non_billable_linked_item_is_not_listed_for_invoicing(self):
		medication_request = create_medication_request()
		frappe.db.set_value(
			"Medication Linked Item",
			{"parent": "Tablet Paracetamol 300Milligram", "item": "Paracetamol"},
			"is_billable",
			0,
		)

		drugs = get_drugs_to_invoice(PATIENT, COMPANY)

		self.assertNotIn(medication_request.name, [row["reference_name"] for row in drugs])

	def test_request_of_draft_encounter_is_listed_for_invoicing(self):
		medication = frappe.get_doc("Medication", "Tablet Paracetamol 300Milligram")
		encounter = create_encounter_with_order(PATIENT, PRACTITIONER, "drug_prescription", medication)
		encounter.submit_orders_on_save = 1
		encounter.save()
		create_medication_request()  # not of this encounter, so filtered out

		drugs = get_drugs_to_invoice(PATIENT, COMPANY, encounter=encounter.name)

		self.assertEqual(encounter.docstatus, 0)
		self.assertEqual(
			[row["reference_name"] for row in drugs],
			[encounter.drug_prescription[0].medication_request],
		)


def create_medication_request():
	medication_request = frappe.get_doc(
		{
			"doctype": "Medication Request",
			"patient": PATIENT,
			"practitioner": PRACTITIONER,
			"medication": "Tablet Paracetamol 300Milligram",
			"medication_item": "Paracetamol",
			"dosage": "0-0-1",
			"period": "1 Day",
			"dosage_form": "Tablet",
			"order_time": get_time(now()),
			"company": COMPANY,
		}
	)
	medication_request.flags.medication_safety_checked = True
	return medication_request.submit()
