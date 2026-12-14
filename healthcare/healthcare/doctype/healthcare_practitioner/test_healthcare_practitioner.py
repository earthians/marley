# Copyright (c) 2018, Frappe Technologies Pvt. Ltd. and Contributors
# See license.txt

import frappe

from healthcare.tests.utils import HealthcareTestSuite


class TestHealthcarePractitioner(HealthcareTestSuite):
	def test_practitioner_mandatory_charges(self):
		fieldnames = ["op_consulting_charge", "inpatient_visit_charge"]
		for idx, fieldname in enumerate(fieldnames):
			item_fieldname = f"{fieldname}_item"
			charge_fieldname = f"{fieldname}"
			practitioner = frappe.get_doc(
				{
					"doctype": "Healthcare Practitioner",
					"first_name": f"__Test Healthcare Practitioner {idx}",
					"gender": "Female",
					item_fieldname: "HLC-SI-002",
					charge_fieldname: 0,
				}
			)
			self.assertRaises(frappe.MandatoryError, practitioner.insert)

	def test_practitioner_zero_charge_is_accepted_when_zero_rate_billing_is_allowed(self):
		frappe.db.set_single_value("Healthcare Settings", "allow_zero_rate_billing", 1)
		practitioner = frappe.get_doc(
			{
				"doctype": "Healthcare Practitioner",
				"first_name": "__Test Free Healthcare Practitioner",
				"gender": "Female",
				"op_consulting_charge_item": "HLC-SI-002",
				"op_consulting_charge": 0,
			}
		)

		practitioner.insert()

		self.assertEqual(practitioner.op_consulting_charge, 0)

	def test_practitioner_zero_inpatient_charge_follows_zero_rate_billing(self):
		practitioner = frappe.get_doc(
			{
				"doctype": "Healthcare Practitioner",
				"first_name": "__Test Free Inpatient Practitioner",
				"gender": "Female",
				"inpatient_visit_charge_item": "HLC-SI-002",
				"inpatient_visit_charge": 0,
			}
		)
		frappe.db.set_single_value("Healthcare Settings", "allow_zero_rate_billing", 0)
		self.assertRaises(frappe.MandatoryError, practitioner.insert)

		frappe.db.set_single_value("Healthcare Settings", "allow_zero_rate_billing", 1)
		practitioner.insert()

		self.assertEqual(practitioner.inpatient_visit_charge, 0)

	def test_practitioner_service_item(self):
		fieldnames = ["op_consulting_charge", "inpatient_visit_charge"]
		for idx, fieldname in enumerate(fieldnames):
			item_fieldname = f"{fieldname}_item"
			charge_fieldname = f"{fieldname}"
			practitioner = frappe.get_doc(
				{
					"doctype": "Healthcare Practitioner",
					"first_name": f"__Test Healthcare Practitioner {idx}",
					"gender": "Male",
					item_fieldname: "HLC-SI-001",
					charge_fieldname: 0,
				}
			)
			self.assertRaises(frappe.ValidationError, practitioner.insert)
