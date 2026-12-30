# Copyright (c) 2020, Frappe Technologies Pvt. Ltd. and Contributors
# See license.txt

import copy

import frappe
from frappe.utils import add_days, add_years, nowdate, today

from healthcare.healthcare.doctype.insurance_claim.insurance_claim import create_payment_entry
from healthcare.healthcare.utils import get_appointments_to_invoice
from healthcare.tests.factories.billing import (
	create_insured_appointment,
	create_item_insurance_eligibility,
	create_payor_insurance_eligibility_plan,
	get_new_insurance_policy,
	get_new_payor_contract_doc,
	invoice_insured_appointments,
)
from healthcare.tests.utils import HealthcareTestSuite


class TestInsuranceClaim(HealthcareTestSuite):
	def setUp(self):
		super().setUp()
		self.patient = "_Test Patient"
		self.practitioner = "_Test Healthcare Practitioner 2"

	def test_insurance_claim_and_payment(self):
		frappe.db.delete("Appointment Type", {"name": "_Test Appointment"})
		frappe.db.delete("Patient Appointment", {"appointment_type": "_Test Appointment"})
		frappe.db.delete("Insurance Payor Contract", {"insurance_payor": "_Test Insurance Payor"})

		eligibility_plan = create_payor_insurance_eligibility_plan()
		contract = get_new_payor_contract_doc(today(), add_years(today(), 1))
		contract.submit()

		insurance_policy = get_new_insurance_policy(self.patient, eligibility_plan)
		insurance_policy.submit()

		appointment_type = "_Test Appointment Type"
		create_item_insurance_eligibility("Service", "Appointment Type", appointment_type, eligibility_plan)

		# Book Appointment and Invoice
		# invoice total 400 (after 20% discount) coverage 80%
		appointment = create_insured_appointment(
			self.patient, self.practitioner, nowdate(), appointment_type, insurance_policy.name
		)
		appointments_to_invoice = get_appointments_to_invoice(
			frappe.get_doc("Patient", self.patient), "_Test Company"
		)
		invoice_insured_appointments(appointment, appointments_to_invoice)

		# Create Insurance Claim
		claim_name, claim_doc = create_insurance_claim(self.patient, insurance_policy.name)

		self.assertEqual(claim_doc.insurance_claim_amount, 192)
		self.assertEqual(claim_doc.approved_amount, 192)
		self.assertEqual(claim_doc.outstanding_amount, 192)
		self.assertEqual(claim_doc.paid_amount, 0)

		# Create Payment Entry of the Insurance Claim
		payment_entry_dict = create_payment_entry(claim_doc)
		payment_entry_doc = frappe.get_doc(payment_entry_dict).insert()
		payment_entry_doc.submit()
		claim_dict = frappe.db.get_value(
			"Insurance Claim",
			claim_name,
			["approved_amount", "outstanding_amount", "paid_amount"],
			as_dict=1,
		)
		self.assertEqual(claim_dict.approved_amount, 192)
		self.assertEqual(claim_dict.outstanding_amount, 0)
		self.assertEqual(claim_dict.paid_amount, 192)

	def test_payment_entry_validates_and_links_claim_fields(self):
		eligibility_plan = create_payor_insurance_eligibility_plan()
		contract = get_new_payor_contract_doc(today(), add_years(today(), 1))
		contract.submit()

		insurance_policy = get_new_insurance_policy(self.patient, eligibility_plan)
		insurance_policy.submit()

		appointment_type = "_Test Appointment Type"
		create_item_insurance_eligibility("Service", "Appointment Type", appointment_type, eligibility_plan)

		appointment = create_insured_appointment(
			self.patient, self.practitioner, nowdate(), appointment_type, insurance_policy.name
		)
		appointments_to_invoice = get_appointments_to_invoice(
			frappe.get_doc("Patient", self.patient), "_Test Company"
		)
		invoice_insured_appointments(appointment, appointments_to_invoice)

		claim_name, claim_doc = create_insurance_claim(self.patient, insurance_policy.name)
		journal_entry = claim_doc.coverages[0].journal_entry
		self.assertEqual(
			frappe.db.get_value("Journal Entry", journal_entry, "insurance_coverage"),
			appointment.insurance_coverage,
		)

		payment_entry_dict = create_payment_entry(claim_doc)
		payment_entry_dict["references"][0]["insurance_claim"] = None
		payment_entry_dict["references"][0]["insurance_claim_coverage"] = None

		# Reject Payment Entry when the claim coverage is not Approved
		claim_doc.coverages[0].status = "Submitted"
		claim_doc.save()
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc(copy.deepcopy(payment_entry_dict)).insert()

		# Populate claim links on validate once Approved and update paid_amount on submit
		claim_doc.coverages[0].status = "Approved"
		claim_doc.save()
		payment_entry_doc = frappe.get_doc(payment_entry_dict).insert()
		self.assertEqual(payment_entry_doc.references[0].insurance_claim, claim_name)
		self.assertEqual(
			payment_entry_doc.references[0].insurance_claim_coverage,
			claim_doc.coverages[0].name,
		)

		payment_entry_doc.submit()
		claim_dict = frappe.db.get_value(
			"Insurance Claim",
			claim_name,
			["approved_amount", "outstanding_amount", "paid_amount"],
			as_dict=1,
		)
		self.assertEqual(claim_dict.approved_amount, 192)
		self.assertEqual(claim_dict.outstanding_amount, 0)
		self.assertEqual(claim_dict.paid_amount, 192)

	def test_a_claim_with_a_rejected_and_a_still_open_coverage_is_not_completed(self):
		"""A claim must not be marked Completed while a coverage is still open (Submitted).
		A Submitted coverage zeroes its own approved/rejected/paid and contributes nothing to
		the totals, so with one Rejected coverage and one still-Submitted coverage the claim has
		approved_amount = 0 and paid_amount = 0: the amount test (outstanding == 0 and
		paid == approved) holds trivially and would complete the claim with a service still open
		and nothing paid. The claim must stay Submitted."""
		frappe.db.delete("Appointment Type", {"name": "_Test Appointment"})
		frappe.db.delete("Patient Appointment", {"appointment_type": "_Test Appointment"})
		frappe.db.delete("Insurance Payor Contract", {"insurance_payor": "_Test Insurance Payor"})

		eligibility_plan = create_payor_insurance_eligibility_plan()
		contract = get_new_payor_contract_doc(today(), add_years(today(), 1))
		contract.submit()

		insurance_policy = get_new_insurance_policy(self.patient, eligibility_plan)
		insurance_policy.submit()

		appointment_type = "_Test Appointment Type"
		create_item_insurance_eligibility("Service", "Appointment Type", appointment_type, eligibility_plan)

		# two insured appointments -> a claim with two coverages
		for day_offset in (0, 1):
			appointment = create_insured_appointment(
				self.patient,
				self.practitioner,
				add_days(nowdate(), day_offset),
				appointment_type,
				insurance_policy.name,
			)
			appointments_to_invoice = get_appointments_to_invoice(
				frappe.get_doc("Patient", self.patient), "_Test Company"
			)
			invoice_insured_appointments(appointment, appointments_to_invoice)

		claim = frappe.new_doc("Insurance Claim")
		claim.insurance_payor = "_Test Insurance Payor"
		claim.mode_of_payment = "Cash"
		claim.company = "_Test Company"
		claim.due_date = today()
		claim.patient = self.patient
		claim.insurance_policy = insurance_policy.name
		claim.valid_till = add_years(today(), 1)
		claim.get_coverages()
		claim.save()
		claim.submit()
		claim.reload()
		self.assertEqual(len(claim.coverages), 2)

		# reject one coverage, leave the other open (Submitted)
		claim.coverages[0].status = "Rejected"
		claim.coverages[0].payment_error_reason = "not covered"
		claim.coverages[1].status = "Submitted"
		claim.save()
		claim.reload()
		self.assertEqual(
			claim.status,
			"Submitted",
			"a claim with a still-open coverage must not be marked Completed",
		)


def create_insurance_claim(patient, insurance_policy):
	claim = frappe.new_doc("Insurance Claim")
	claim.insurance_payor = "_Test Insurance Payor"
	claim.mode_of_payment = "Cash"
	claim.company = "_Test Company"
	claim.due_date = today()
	claim.patient = patient
	claim.insurance_policy = insurance_policy
	claim.valid_till = add_years(today(), 1)
	claim.get_coverages()
	claim.save()
	claim.submit()
	claim.reload()
	claim.coverages[0].status = "Approved"
	claim.save()

	return claim.name, claim
