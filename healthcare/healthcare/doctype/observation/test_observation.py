# Copyright (c) 2023, healthcare and Contributors
# See license.txt

import json

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.utils import flt, getdate, nowtime

from erpnext.accounts.doctype.sales_invoice.mapper import make_sales_return

from healthcare.healthcare.doctype.observation.observation import (
	add_note,
	get_root_observations,
	is_numbers_with_exceptions,
	numeric_value_in_band,
	record_observation_result,
	set_observation_status,
)
from healthcare.healthcare.doctype.service_request.service_request import make_observation
from healthcare.healthcare.utils import get_billed_observation_template, get_observations_to_invoice
from healthcare.patches.v16_0 import (
	add_patient_to_sales_invoice_item,
	set_invoiced_on_billed_walk_in_results,
)
from healthcare.tests.factories.billing import invoice_item, invoice_items
from healthcare.tests.factories.lab import (
	create_mixed_sub_panel_template,
	create_multi_level_template,
	create_observation_template,
	create_pure_non_sample_sub_panel_template,
)
from healthcare.tests.utils import HealthcareTestSuite


class TestObservation(HealthcareTestSuite):
	def test_single_observation_from_invoice_without_sample(self):
		self.enable_observation_on_invoice_submit()

		obs_name = "_Test Observation without Sample"
		patient = self.get_test_patient()
		obs_template = frappe.get_doc("Observation Template", obs_name)
		sales_invoice = invoice_item(patient, obs_name)

		self.assertTrue(
			frappe.db.exists(
				"Observation",
				{
					"observation_template": obs_template.name,
					"patient": patient,
					"sales_invoice": sales_invoice.name,
				},
			)
		)

		self.assertTrue(
			frappe.db.exists(
				"Diagnostic Report",
				{
					"docname": sales_invoice.name,
					"patient": patient,
				},
			)
		)

	def test_single_observation_from_invoice_with_sample(self):
		self.enable_observation_on_invoice_submit()

		patient = self.get_test_patient()
		obs_name = "_Test Observation with Sample"
		obs_template = frappe.get_doc("Observation Template", obs_name)
		sales_invoice = invoice_item(patient, obs_name)

		sample_docname = frappe.db.exists(
			"Sample Collection",
			{
				"patient": patient,
			},
		)

		self.assertTrue(sample_docname)
		self.assertTrue(
			frappe.db.exists(
				"Observation Sample Collection",
				{
					"parent": sample_docname,
					"observation_template": obs_template.name,
				},
			)
		)

		self.assertTrue(
			frappe.db.exists(
				"Diagnostic Report",
				{
					"docname": sales_invoice.name,
					"patient": patient,
				},
			)
		)

	def test_invoice_bills_existing_observation_without_creating_duplicate_work(self):
		self.enable_observation_on_invoice_submit()
		patient = self.get_test_patient()
		customer = frappe.db.get_value("Patient", patient, "customer")
		without_sample = "_Test Observation without Sample"
		with_sample = "_Test Observation with Sample"
		cases = ((without_sample, None), (with_sample, None), (with_sample, without_sample))

		for existing_template, new_template in cases:
			with self.subTest(existing_template=existing_template, new_template=new_template):
				observation = self.create_lab_observation(patient, existing_template, "100")
				set_observation_status(observation.name, "Approved")
				item = frappe.get_cached_value("Observation Template", existing_template, "item")
				invoice = frappe.new_doc(
					"Sales Invoice", company=observation.company, patient=patient, customer=customer
				)
				invoice.append(
					"items",
					{
						"item_code": item,
						"qty": 1,
						"rate": 300,
						"reference_dt": "Observation",
						"reference_dn": observation.name,
					},
				)
				if new_template:
					new_item = frappe.get_cached_value("Observation Template", new_template, "item")
					invoice.append("items", {"item_code": new_item, "qty": 1, "rate": 300})
				invoice.submit()

				self.assertTrue(observation.reload().invoiced)
				self.assertEqual(observation.sales_invoice, invoice.name)
				self.assertEqual(
					get_root_observations(get_invoice_report(invoice.name))[0].name, observation.name
				)
				created = frappe.get_all(
					"Observation",
					filters={"sales_invoice": invoice.name, "name": ["!=", observation.name]},
					pluck="observation_template",
				)
				self.assertEqual(created, [new_template] if new_template else [])
				sample_filters = {"reference_doc": "Sales Invoice", "reference_name": invoice.name}
				self.assertFalse(frappe.db.exists("Sample Collection", sample_filters))

	def test_rejecting_a_directly_billed_imaging_observation_keeps_its_invoice(self):
		self.enable_observation_on_invoice_submit()
		patient = self.get_test_patient()
		template = frappe.new_doc(
			"Observation Template",
			observation="_Test Imaging Correction",
			item_code="_Test Imaging Correction",
			observation_category="Imaging",
			permitted_data_type="Text",
			item_group="Services",
			is_billable=1,
			rate=300,
		).insert()
		observation = frappe.new_doc(
			"Observation",
			observation_template=template.name,
			patient=patient,
			company="_Test Company",
			result="<p>Original findings</p>",
		).insert()
		set_observation_status(observation.name, "Approved")
		invoice = bill_observation(observation)
		report = get_invoice_report(invoice.name)
		total = invoice.grand_total

		set_observation_status(observation.name, "Rejected", "Correct the findings")

		self.assertEqual(observation.reload().docstatus, 2)
		self.assertEqual(observation.disapproval_reason, "Correct the findings")
		self.assertEqual((invoice.reload().docstatus, invoice.grand_total), (1, total))
		[replacement] = get_root_observations(report)
		self.assertEqual((replacement.docstatus, replacement.amended_from), (0, observation.name))
		self.assertTrue(replacement.invoiced)
		self.assertEqual(invoice.items[0].reference_dn, replacement.name)
		self.assertEqual(frappe.db.get_value("Diagnostic Report", report, "status"), "Open")

		corrected = frappe.get_doc("Observation", replacement.name)
		corrected.result = "<p>Corrected findings</p>"
		corrected.save()
		set_observation_status(corrected.name, "Approved")
		self.assertEqual(frappe.db.get_value("Diagnostic Report", report, "status"), "Approved")

		credit_note = make_sales_return(invoice.name)
		credit_note.submit()
		self.assertFalse(corrected.reload().invoiced)
		credit_note.cancel()
		self.assertTrue(corrected.reload().invoiced)
		invoice.reload().cancel()
		self.assertFalse(corrected.reload().invoiced)
		self.assertFalse(corrected.sales_invoice)

	def test_cancelling_the_invoice_of_a_billed_result_gives_it_back_to_billing(self):
		self.enable_observation_on_invoice_submit()
		observation = self.create_lab_observation("_Test Patient", "_Test Observation without Sample", "100")
		set_observation_status(observation.name, "Approved")
		cancelled = bill_observation(observation)
		cancelled.cancel()

		patient = frappe.get_doc("Patient", "_Test Patient")
		billable = [row["reference_name"] for row in get_observations_to_invoice(patient, "_Test Company")]
		self.assertIn(observation.name, billable)
		self.assertFalse(get_invoice_report(cancelled.name))
		invoice = bill_observation(observation)
		self.assertEqual(get_root_observations(get_invoice_report(invoice.name))[0].name, observation.name)

	def test_a_credit_note_gives_a_billed_result_back_to_billing(self):
		self.enable_observation_on_invoice_submit()
		observation = self.create_lab_observation("_Test Patient", "_Test Observation without Sample", "100")
		set_observation_status(observation.name, "Approved")
		sales_invoice = bill_observation(observation)
		credit_note = make_sales_return(sales_invoice.name)

		credit_note.submit()
		observation.reload()
		self.assertEqual((observation.invoiced, observation.sales_invoice), (0, None))
		self.assertIn(observation.name, billable_observations("_Test Patient"))

		credit_note.cancel()
		observation.reload()
		self.assertEqual((observation.invoiced, observation.sales_invoice), (1, sales_invoice.name))

	def test_a_credit_note_gives_walk_in_work_back_to_billing(self):
		self.enable_observation_on_invoice_submit()
		sales_invoice = invoice_item("_Test Patient", "_Test Observation without Sample")
		observation = walk_in_result(sales_invoice)
		credit_note = make_sales_return(sales_invoice.name)

		credit_note.submit()
		self.assertFalse(observation.reload().invoiced)
		self.assertIn(observation.name, billable_observations("_Test Patient"))

		credit_note.cancel()
		self.assertTrue(observation.reload().invoiced)
		self.assertNotIn(observation.name, billable_observations("_Test Patient"))

	def test_a_credit_note_of_walk_in_work_billed_again_cannot_be_cancelled(self):
		self.enable_observation_on_invoice_submit()
		sales_invoice = invoice_item("_Test Patient", "_Test Observation without Sample")
		observation = walk_in_result(sales_invoice)
		credit_note = make_sales_return(sales_invoice.name)
		credit_note.submit()
		bill_observation(observation)

		with self.assertRaisesRegex(frappe.ValidationError, "is billed again on"):
			credit_note.cancel()

	def test_cancelling_a_credit_note_bills_again_walk_in_work_given_back_by_a_later_invoice(self):
		self.enable_observation_on_invoice_submit()
		sales_invoice = invoice_item("_Test Patient", "_Test Observation without Sample")
		observation = walk_in_result(sales_invoice)
		credit_note = make_sales_return(sales_invoice.name)
		credit_note.submit()
		bill_observation(observation).cancel()

		credit_note.cancel()

		observation.reload()
		self.assertEqual((observation.invoiced, observation.sales_invoice), (1, sales_invoice.name))
		self.assertNotIn(observation.name, billable_observations("_Test Patient"))
		self.assertTrue(get_invoice_report(sales_invoice.name))

	def test_walk_in_work_is_invoiced_until_its_invoice_is_cancelled(self):
		self.enable_observation_on_invoice_submit()
		sales_invoice = invoice_item("_Test Patient", "_Test Observation without Sample")
		observation = walk_in_result(sales_invoice)
		self.assertTrue(observation.invoiced)
		self.assertNotIn(observation.name, billable_observations("_Test Patient"))

		sales_invoice.cancel()

		self.assertFalse(observation.reload().invoiced)
		self.assertIn(observation.name, billable_observations("_Test Patient"))

	def test_rebilling_cancelled_walk_in_work_does_not_create_it_again(self):
		self.enable_observation_on_invoice_submit()
		cancelled = invoice_item("_Test Patient", "_Test Observation without Sample")
		observation = walk_in_result(cancelled)
		cancelled.cancel()

		sales_invoice = bill_observation(observation)

		results = frappe.get_all(
			"Observation", {"sales_invoice": ["in", [cancelled.name, sales_invoice.name]]}
		)
		self.assertEqual([result.name for result in results], [observation.name])
		self.assertEqual(observation.reload().sales_invoice, sales_invoice.name)
		self.assertFalse(get_invoice_report(cancelled.name))
		self.assertTrue(get_invoice_report(sales_invoice.name))

	def test_unfinished_walk_in_work_stays_billable_after_its_new_invoice_is_cancelled(self):
		self.enable_observation_on_invoice_submit()
		cancelled = invoice_item("_Test Patient", "_Test Observation without Sample")
		observation = walk_in_result(cancelled)
		cancelled.cancel()

		bill_observation(observation).cancel()

		self.assertEqual(observation.reload().docstatus, 0)
		self.assertIn(observation.name, billable_observations("_Test Patient"))

	def test_rebilling_a_cancelled_walk_in_panel_moves_its_sample_collection(self):
		self.enable_observation_on_invoice_submit()
		cancelled = invoice_item("_Test Patient", "_Test Observation Grouped with Sample")
		panel = walk_in_result(cancelled)
		cancelled.cancel()

		sales_invoice = bill_observation(panel)

		collection = {"reference_doc": "Sales Invoice", "patient": "_Test Patient"}
		references = frappe.get_all("Sample Collection", collection, pluck="reference_name")
		self.assertIn(sales_invoice.name, references)
		self.assertNotIn(cancelled.name, references)

	def test_rebilling_a_credited_walk_in_panel_moves_its_sample_collection(self):
		self.enable_observation_on_invoice_submit()
		credited = invoice_item("_Test Patient", "_Test Observation Grouped with Sample")
		panel = walk_in_result(credited)
		make_sales_return(credited.name).submit()

		sales_invoice = bill_observation(panel)

		collection = {"reference_doc": "Sales Invoice", "patient": "_Test Patient"}
		references = frappe.get_all("Sample Collection", collection, pluck="reference_name")
		self.assertIn(sales_invoice.name, references)
		self.assertNotIn(credited.name, references)

	def test_giving_back_a_billed_result_refreshes_the_report_it_leaves(self):
		self.enable_observation_on_invoice_submit()
		observation = self.create_lab_observation("_Test Patient", "_Test Observation without Sample", "100")
		set_observation_status(observation.name, "Approved")
		invoice = bill_observations([observation], new_templates=["_Test Observation Operand 2"])
		report = get_invoice_report(invoice.name)
		self.assertEqual(frappe.db.get_value("Diagnostic Report", report, "status"), "Partially Approved")

		invoice.cancel()

		self.assertEqual(frappe.db.get_value("Diagnostic Report", report, "status"), "Open")

	def test_an_uncollected_walk_in_sample_stays_on_its_cancelled_invoice(self):
		self.enable_observation_on_invoice_submit()
		cancelled = invoice_items(
			"_Test Patient",
			[{"item": "_Test Observation without Sample"}, {"item": "_Test Observation with Sample"}],
		)
		observation = walk_in_result(cancelled, "_Test Observation without Sample")
		cancelled.cancel()

		bill_observation(observation)

		collection = {"reference_doc": "Sales Invoice", "reference_name": cancelled.name}
		self.assertTrue(frappe.db.exists("Sample Collection", collection))

	def test_an_item_on_two_templates_cannot_be_billed_without_an_order(self):
		self.enable_observation_on_invoice_submit()
		with self.assertRaisesRegex(frappe.ValidationError, "more than one Observation Template"):
			invoice_item("_Test Patient", "_Test Observation Shared Item")

	def test_a_row_billing_another_record_does_not_make_an_observation_from_its_item(self):
		item = frappe.get_cached_value("Observation Template", "_Test Observation without Sample", "item")
		row = frappe._dict(item_code=item, reference_dt="Patient Appointment", reference_dn="_Test")
		self.assertIsNone(get_billed_observation_template(row))
		self.assertEqual(
			get_billed_observation_template(frappe._dict(item_code=item)), "_Test Observation without Sample"
		)

	def test_patch_marks_billed_walk_in_work_invoiced(self):
		self.enable_observation_on_invoice_submit()
		billed = walk_in_result(invoice_item("_Test Patient", "_Test Observation without Sample"))
		returned_invoice = invoice_item("_Test Patient", "_Test Observation without Sample")
		returned = walk_in_result(returned_invoice)
		make_sales_return(returned_invoice.name).submit()
		frappe.db.set_value("Observation", {"name": ["in", [billed.name, returned.name]]}, "invoiced", 0)

		set_invoiced_on_billed_walk_in_results.execute()

		self.assertTrue(billed.reload().invoiced)
		self.assertFalse(returned.reload().invoiced)

	def test_a_report_with_a_test_waiting_for_its_sample_is_not_approved(self):
		self.enable_observation_on_invoice_submit()
		observation = self.create_lab_observation("_Test Patient", "_Test Observation without Sample", "100")
		set_observation_status(observation.name, "Approved")

		invoice = bill_observations([observation], new_templates=["_Test Observation with Sample"])

		status = frappe.db.get_value("Diagnostic Report", get_invoice_report(invoice.name), "status")
		self.assertEqual(status, "Partially Approved")

	def test_invoice_rejects_a_result_of_another_patient(self):
		observation = self.create_lab_observation("_Test Patient", "_Test Observation without Sample", "100")

		with self.assertRaisesRegex(frappe.ValidationError, "is not a result of this patient"):
			bill_observation(observation, patient="_Test Patient 1")

	def test_has_component_observation_from_invoice_without_sample(self):
		self.enable_observation_on_invoice_submit()

		patient = self.get_test_patient()
		obs_name = "_Test Observation Grouped without Sample"
		obs_template = frappe.get_doc("Observation Template", obs_name)
		sales_invoice = invoice_item(patient, obs_name)

		self.assertTrue(
			frappe.db.exists(
				"Observation",
				{
					"observation_template": obs_template.name,
					"patient": patient,
					"sales_invoice": sales_invoice.name,
				},
			)
		)

		self.assertTrue(
			frappe.db.exists(
				"Observation",
				{
					"observation_template": obs_name,
					"patient": patient,
					"sales_invoice": sales_invoice.name,
				},
			)
		)

		self.assertTrue(
			frappe.db.exists(
				"Diagnostic Report",
				{
					"docname": sales_invoice.name,
					"patient": patient,
				},
			)
		)

	def test_has_component_observation_from_invoice_with_sample(self):
		self.enable_observation_on_invoice_submit()

		patient = self.get_test_patient()
		obs_name = "_Test Observation Grouped with Sample"
		obs_template = frappe.get_doc("Observation Template", obs_name)
		sales_invoice = invoice_item(patient, obs_name)

		self.assertTrue(
			frappe.db.exists(
				"Observation",
				{
					"observation_template": obs_template.name,
					"patient": patient,
					"sales_invoice": sales_invoice.name,
				},
			)
		)

		sample_docname = frappe.db.exists(
			"Sample Collection",
			{
				"patient": patient,
			},
		)

		self.assertTrue(sample_docname)
		self.assertTrue(
			frappe.db.exists(
				"Observation Sample Collection",
				{
					"parent": sample_docname,
					"observation_template": obs_template.name,
				},
			)
		)

		self.assertTrue(
			frappe.db.exists(
				"Diagnostic Report",
				{
					"docname": sales_invoice.name,
					"patient": patient,
				},
			)
		)

	def test_has_component_observation_from_invoice_does_not_duplicate_a_sub_panel_row(self):
		# A sub-panel reached while recursing into the invoiced template's own
		# components (e.g. a Lipid Profile under Package 1) must not also get
		# its own, separate Sample Collection row - it's already represented
		# inside the top-level template's row via its nested
		# component_observations tree.
		self.enable_observation_on_invoice_submit()

		package, sub_panel, _leaf = create_multi_level_template()
		patient = self.get_test_patient()
		sales_invoice = invoice_item(patient, package.name)

		sample_docname = frappe.db.exists("Sample Collection", {"patient": patient})
		self.assertTrue(sample_docname)

		rows = frappe.get_all(
			"Observation Sample Collection",
			filters={"parent": sample_docname},
			pluck="observation_template",
		)
		self.assertEqual(rows, [package.name])
		self.assertNotIn(sub_panel.name, rows)

		# Only one Observation for the sub-panel itself should exist at all -
		# the one set_component_observation_data()/create_component_observations()
		# chain correctly under the package's own Observation once the row is
		# saved, not a second, orphaned one from the invoice-side recursion.
		sub_panel_observations = frappe.get_all(
			"Observation", filters={"observation_template": sub_panel.name, "patient": patient}
		)
		self.assertEqual(len(sub_panel_observations), 1)

		self.assertTrue(
			frappe.db.exists(
				"Diagnostic Report",
				{
					"docname": sales_invoice.name,
					"patient": patient,
				},
			)
		)

	def test_observation_from_encounter(self):
		observation_template = frappe.get_doc("Observation Template", "_Test Observation without Sample")
		patient = self.get_test_patient()
		encounter = create_patient_encounter(patient, observation_template.name)

		self.assertTrue(
			frappe.db.exists(
				"Service Request",
				{
					"patient": patient,
					"template_dn": observation_template.name,
					"order_group": encounter.name,
				},
			)
		)

	def test_laboratory_user_records_a_result_but_cannot_approve_it(self):
		encounter = create_patient_encounter(self.get_test_patient(), "_Test Observation without Sample")
		service_request = frappe.db.get_value("Service Request", {"order_group": encounter.name})
		with self.set_user("lab_permissions@marleyhealth.io"):
			make_observation(service_request)
			observation = frappe.db.get_value("Observation", {"service_request": service_request})
			record_observation_result(json.dumps([{"observation": observation, "result": "12"}]))
			self.assertRaises(frappe.PermissionError, set_observation_status, observation, "Approved")

		self.assertEqual(frappe.db.get_value("Observation", observation, "result"), "12")

	def test_a_draft_cannot_be_saved_as_approved(self):
		observation = self.create_lab_observation(
			self.get_test_patient(), "_Test Observation without Sample", "12"
		)
		with self.set_user("lab_permissions@marleyhealth.io"):
			observation.status = "Approved"
			self.assertRaises(frappe.ValidationError, observation.save)

		self.assertEqual(frappe.db.get_value("Observation", observation.name, "status"), "Preliminary")

	def test_make_observation_from_encounter_does_not_duplicate_a_sub_panel(self):
		# A sub-panel like Lipid Profile under Package 1 used to get a
		# dead-end duplicate Observation alongside its correctly chained one.
		from healthcare.healthcare.doctype.service_request.service_request import make_observation

		package, sub_panel, _leaf = create_multi_level_template()
		patient = self.get_test_patient()
		encounter = create_patient_encounter(patient, package.name)

		service_request = frappe.db.get_value(
			"Service Request",
			{"patient": patient, "template_dn": package.name, "order_group": encounter.name},
		)
		self.assertTrue(service_request)

		make_observation(service_request)

		package_observation = frappe.db.get_value(
			"Observation", {"observation_template": package.name, "reference_docname": encounter.name}
		)
		self.assertTrue(package_observation)

		children = frappe.get_all(
			"Observation", filters={"parent_observation": package_observation}, pluck="observation_template"
		)
		self.assertEqual(children, [sub_panel.name])

	def test_has_component_observation_from_invoice_does_not_duplicate_a_mixed_sub_panel(self):
		# A mixed sub-panel used to get two Observations instead of one,
		# with its children split across them.
		self.enable_observation_on_invoice_submit()

		package, sub_panel, _sample_leaf, non_sample_leaf = create_mixed_sub_panel_template()
		patient = self.get_test_patient()
		sales_invoice = invoice_item(patient, package.name)

		sub_panel_observations = frappe.get_all(
			"Observation", filters={"observation_template": sub_panel.name, "patient": patient}
		)
		self.assertEqual(len(sub_panel_observations), 1)

		non_sample_observation = frappe.db.get_value(
			"Observation",
			{"observation_template": non_sample_leaf.name, "patient": patient},
			["parent_observation", "sales_invoice"],
			as_dict=True,
		)
		self.assertEqual(non_sample_observation.parent_observation, sub_panel_observations[0].name)
		# Diagnostic Report validation/status updates select leaves by
		# sales_invoice - without it, this test's result would never be seen.
		self.assertEqual(non_sample_observation.sales_invoice, sales_invoice.name)

	def test_make_observation_from_encounter_gives_a_pure_non_sample_sub_panel_its_own_observation(self):
		# A sub-panel with nothing sample-required anywhere beneath it used
		# to get no Observation at all, and neither did its own leaf.
		from healthcare.healthcare.doctype.service_request.service_request import make_observation

		package, sub_panel, _sample_leaf, non_sample_leaf = create_pure_non_sample_sub_panel_template()
		patient = self.get_test_patient()
		encounter = create_patient_encounter(patient, package.name)

		service_request = frappe.db.get_value(
			"Service Request",
			{"patient": patient, "template_dn": package.name, "order_group": encounter.name},
		)
		self.assertTrue(service_request)

		make_observation(service_request)

		package_observation = frappe.db.get_value(
			"Observation", {"observation_template": package.name, "reference_docname": encounter.name}
		)
		sub_panel_observation = frappe.db.get_value(
			"Observation", {"observation_template": sub_panel.name, "patient": patient}
		)
		self.assertTrue(sub_panel_observation)
		self.assertEqual(
			frappe.db.get_value("Observation", sub_panel_observation, "parent_observation"),
			package_observation,
		)

		leaf_observation = frappe.db.get_value(
			"Observation",
			{"observation_template": non_sample_leaf.name, "patient": patient},
			"parent_observation",
		)
		self.assertEqual(leaf_observation, sub_panel_observation)

	def test_make_observation_from_encounter_mixed_sub_panel_children_get_encounter_reference(self):
		# A mixed sub-panel's own non-sample children used to be created
		# with no encounter reference at all.
		from healthcare.healthcare.doctype.service_request.service_request import make_observation

		package, _sub_panel, _sample_leaf, non_sample_leaf = create_mixed_sub_panel_template()
		patient = self.get_test_patient()
		encounter = create_patient_encounter(patient, package.name)

		service_request = frappe.db.get_value(
			"Service Request",
			{"patient": patient, "template_dn": package.name, "order_group": encounter.name},
		)
		self.assertTrue(service_request)

		make_observation(service_request)

		leaf_reference = frappe.db.get_value(
			"Observation",
			{"observation_template": non_sample_leaf.name, "patient": patient},
			"reference_docname",
		)
		self.assertEqual(leaf_reference, encounter.name)

	def test_formula_computes_result(self):
		self.enable_observation_on_invoice_submit()
		patient = self.get_test_patient()

		result = self.run_formula_test_case(
			patient=patient,
			input_value_1=5,
			input_value_2=2,
			operator="+",
		)

		self.assertEqual(flt(result["formula_1_result"]), 7)

	def test_formula_with_invalid_operand_keeps_result_empty(self):
		self.enable_observation_on_invoice_submit()
		patient = self.get_test_patient()

		result = self.run_formula_test_case(
			patient=patient,
			input_value_1="a",
			input_value_2=8,
			operator="*",
			operand_1_db_set=True,
		)

		self.assertIsNone(result["formula_1_result"])

	def test_formula_can_use_patient_custom_field(self):
		self.enable_observation_on_invoice_submit()

		patient = self.get_test_patient()
		custom_field_value = 10
		frappe.db.set_value("Patient", patient, "test_custom_field", custom_field_value)

		result = self.run_formula_test_case(
			patient=patient,
			input_value_1=5,
			input_value_2=2,
			operator="+",
			custom_formula=f"+{custom_field_value}",
		)

		self.assertEqual(flt(result["formula_1_result"]), 17)

	def test_formula_respects_patient_condition(self):
		self.enable_observation_on_invoice_submit()
		patient = self.get_test_patient()

		result = self.run_formula_test_case(
			patient=patient,
			input_value_1=7,
			input_value_2=5,
			operator="+",
			condition1="gender=='Male'",
			condition2="gender=='Female'",
		)

		self.assertEqual(flt(result["formula_2_result"]), 2)

	def test_sanitize_input_strips_unsafe_html(self):
		observation = frappe.new_doc("Observation")
		observation.permitted_data_type = "Text"
		observation.result = "<p>Normal</p><script>alert('xyz')</script>"
		observation.result_interpretation = "<b>High</b><img src=xyz onerror=alert(1)>"
		observation.note = "<span onclick='steal_data()'>Note</span>"

		observation.sanitize_input()

		self.assertNotIn("<script", observation.result)
		self.assertIn("Normal", observation.result)
		self.assertNotIn("onerror", observation.result_interpretation)
		self.assertIn("High", observation.result_interpretation)
		self.assertNotIn("onclick", observation.note)
		self.assertIn("Note", observation.note)

	def test_add_note_sanitizes_unsafe_html(self):
		observation = frappe.get_doc(
			{
				"doctype": "Observation",
				"observation_template": "_Test Observation without Sample",
				"patient": self.get_test_patient(),
				"company": "_Test Company",
				"observation_category": "Laboratory",
			}
		).insert()

		add_note(
			note='<p onclick="steal_data()">Note</p><script>alert(1)</script>',
			observation=observation.name,
		)

		observation.reload()
		self.assertNotIn("<script", observation.note)
		self.assertNotIn("onclick", observation.note)
		self.assertIn("Note", observation.note)

	def test_result_flag_matches_band_with_indicator_enabled(self):
		template = create_observation_template("_Test Reference Range Template", sample_required=False)
		template.set("observation_reference_range", [])
		template.append(
			"observation_reference_range",
			{
				"applies_to": "All",
				"age": "All",
				"reference_to": "200",
				"short_interpretation": "Desirable",
				# show_indicator_on_report left unchecked: Normal is informational only.
			},
		)
		template.append(
			"observation_reference_range",
			{
				"applies_to": "All",
				"age": "All",
				"reference_from": "200",
				"reference_to": "239",
				"short_interpretation": "Borderline High",
				"show_indicator_on_report": 1,
				"indicator_color": "#f2994a",
			},
		)
		template.append(
			"observation_reference_range",
			{
				"applies_to": "All",
				"age": "All",
				"reference_from": "239",
				"short_interpretation": "High",
				"show_indicator_on_report": 1,
				"indicator_color": "#e24c4c",
			},
		)
		template.save()

		patient = self.get_test_patient()

		normal = self.create_lab_observation(patient, template.name, "150")
		self.assertEqual(normal.result_flag, "")
		self.assertEqual(normal.result_flag_color, "")

		borderline = self.create_lab_observation(patient, template.name, "220")
		self.assertEqual(borderline.result_flag, "Borderline High")
		self.assertEqual(borderline.result_flag_color, "#f2994a")

		high = self.create_lab_observation(patient, template.name, "275")
		self.assertEqual(high.result_flag, "High")
		self.assertEqual(high.result_flag_color, "#e24c4c")

	def test_result_flag_falls_back_to_reference_type_display(self):
		code_value = self.create_test_reference_type_code_value("High")

		template = create_observation_template(
			"_Test Reference Type Fallback Template", sample_required=False
		)
		template.set("observation_reference_range", [])
		template.append(
			"observation_reference_range",
			{
				"applies_to": "All",
				"age": "All",
				"reference_from": "239",
				"reference_type": code_value,
				"show_indicator_on_report": 1,
				"indicator_color": "#e24c4c",
			},
		)
		template.save()
		# fetch_if_empty copies the Code Value's display into short_interpretation
		# on save; blank it again so this test exercises the Python fallback.
		frappe.db.set_value(
			"Observation Reference Range",
			template.observation_reference_range[0].name,
			"short_interpretation",
			"",
		)

		patient = self.get_test_patient()
		observation = self.create_lab_observation(patient, template.name, "275")

		self.assertEqual(observation.result_flag, "High")
		self.assertEqual(observation.result_flag_color, "#e24c4c")

	def create_test_reference_type_code_value(self, display):
		code_system = "_Test Reference Type Codes"
		if not frappe.db.exists("Code System", code_system):
			frappe.get_doc(
				{"doctype": "Code System", "code_system": code_system, "uri": "urn:test:reference-type-codes"}
			).insert()

		code_value = display.lower()
		existing = frappe.db.exists("Code Value", {"code_system": code_system, "code_value": code_value})
		if existing:
			return existing

		return (
			frappe.get_doc(
				{
					"doctype": "Code Value",
					"code_system": code_system,
					"code_value": code_value,
					"display": display,
				}
			)
			.insert()
			.name
		)

	def test_result_flag_empty_without_reference_ranges(self):
		template = create_observation_template("_Test No Reference Range Template", sample_required=False)
		patient = self.get_test_patient()

		observation = self.create_lab_observation(patient, template.name, "100")

		self.assertEqual(observation.result_flag, "")
		self.assertEqual(observation.result_flag_color, "")

	def test_period_result_stores_as_json_pair(self):
		template = create_observation_template("_Test Period Template", sample_required=False)
		template.permitted_data_type = "Period"
		template.save()

		patient = self.get_test_patient()
		observation = frappe.get_doc(
			{
				"doctype": "Observation",
				"observation_template": template.name,
				"patient": patient,
				"company": "_Test Company",
				"observation_category": "Laboratory",
				"permitted_data_type": "Period",
			}
		).insert()
		observation.result = json.dumps({"from": "2026-01-01 08:00:00", "to": "2026-01-05 08:00:00"})
		observation.save()
		observation.reload()

		parsed = json.loads(observation.result)
		self.assertEqual(parsed["from"], "2026-01-01 08:00:00")
		self.assertEqual(parsed["to"], "2026-01-05 08:00:00")

	def test_new_permitted_data_types_accept_results(self):
		patient = self.get_test_patient()
		for data_type, value in (
			("Quantity", "98.6"),
			("Numeric", "42"),
			("Duration", "3600"),
			("Percent", "87.5"),
			("Range", "12-15"),
			("Ratio", "1:2"),
			("Time", "10:30:00"),
			("DateTime", "2026-01-15 10:30:00"),
			("Attach", "/files/test_report.pdf"),
		):
			template = create_observation_template(f"_Test {data_type} Template", sample_required=False)
			template.permitted_data_type = data_type
			template.abbr = f"T{data_type[:3]}"
			template.save()

			observation = self.create_lab_observation(patient, template.name, value, data_type)

			self.assertEqual(observation.result, value)

	def test_select_result_matches_a_template_option(self):
		template = create_observation_template("_Test Select Template", sample_required=False)
		template.permitted_data_type = "Select"
		template.abbr = "TSel"
		template.options = "Positive\nNegative"
		template.save()

		observation = self.create_lab_observation(
			self.get_test_patient(), template.name, "Positive", "Select"
		)

		self.assertEqual(observation.result, "Positive")

	def test_boolean_result_matches_a_template_option(self):
		template = create_observation_template("_Test Boolean Template", sample_required=False)
		template.permitted_data_type = "Boolean"
		template.abbr = "TBool"
		template.options = "Yes\nNo"
		template.save()

		observation = self.create_lab_observation(self.get_test_patient(), template.name, "Yes", "Boolean")

		self.assertEqual(observation.result, "Yes")

	def test_numeric_decimal_places_survive_save_and_approval(self):
		patient = self.get_test_patient()
		for data_type in ("Numeric", "Quantity"):
			template = create_observation_template(f"_Test {data_type} Precision", sample_required=False)
			template.permitted_data_type = data_type
			template.abbr = f"T{data_type}Precision"
			template.save()
			for value in ("1.0", "1.2", "1.00", "0.0", "12,000", "12,000.00"):
				for entry_path in ("form", "report"):
					with self.subTest(data_type=data_type, value=value, entry_path=entry_path):
						observation = self.create_lab_observation(
							patient, template.name, value if entry_path == "form" else "", data_type
						)
						if entry_path == "report":
							record_observation_result(
								json.dumps([{"observation": observation.name, "result": value}])
							)
						observation.reload()
						self.assertEqual(observation.result, value)

						set_observation_status(observation.name, "Approved")
						observation.reload()
						self.assertEqual(observation.docstatus, 1)
						self.assertEqual(observation.result, value)

	def test_last_of_several_results_for_one_observation_is_kept(self):
		template = create_observation_template("_Test Repeated Result", sample_required=False)
		template.permitted_data_type = "Numeric"
		template.abbr = "TRepeated"
		template.save()
		for sent in (["10", "20"], ["10", "20", "10"]):
			with self.subTest(sent=sent):
				observation = self.create_lab_observation(self.get_test_patient(), template.name, "", "Numeric")
				record_observation_result(
					json.dumps([{"observation": observation.name, "result": result} for result in sent])
				)
				observation.reload()
				self.assertEqual(observation.result, sent[-1])

	def test_grouped_numeric_results_require_valid_thousands_separators(self):
		for data_type in ("Numeric", "Quantity"):
			self.assertTrue(is_numbers_with_exceptions("12,000.00", data_type))
			self.assertFalse(is_numbers_with_exceptions("12,00", data_type))
			self.assertFalse(is_numbers_with_exceptions("1,234,5", data_type))
		self.assertTrue(numeric_value_in_band("12,000", 10000, 16000))
		self.assertFalse(numeric_value_in_band("12,000", 4000, 10000))

	def test_range_result_saved_from_diagnostic_report(self):
		template = create_observation_template("_Test Report Range Template", sample_required=False)
		template.permitted_data_type = "Range"
		template.abbr = "TRangeReport"
		template.save()
		observation = self.create_lab_observation(self.get_test_patient(), template.name, "", "Range")

		# Diagnostic Report widgets submit their results through this endpoint.
		record_observation_result(json.dumps([{"observation": observation.name, "result": "12-15"}]))
		observation.reload()

		self.assertEqual(observation.result, "12-15")

	def test_an_observation_recorded_by_hand_links_its_open_service_request(self):
		service_request = order_observation()
		self.assertEqual(service_request, record_observation().service_request)

	def test_a_recorded_service_request_is_not_linked_again(self):
		service_request = order_observation()
		record_observation()

		second_observation = record_observation()
		self.assertFalse(second_observation.service_request)
		self.assertFalse(message_titles())
		self.assertEqual(1, frappe.db.count("Observation", {"service_request": service_request}))

	def test_two_open_service_requests_are_not_guessed_but_warned(self):
		order_observation()
		order_observation()

		observation = record_observation()
		self.assertFalse(observation.service_request)
		self.assertIn("Service Request Not Linked", message_titles())

	def test_an_observation_keeps_the_service_request_it_was_given(self):
		first_service_request = order_observation()
		second_service_request = order_observation()
		self.assertEqual(second_service_request, record_observation(second_service_request).service_request)
		self.assertEqual(first_service_request, record_observation().service_request)

	def test_an_observation_from_an_invoice_is_not_linked_to_an_open_service_request(self):
		self.enable_observation_on_invoice_submit()
		order_observation()
		sales_invoice = invoice_item("_Test Observation Order Patient", "_Test Observation without Sample")
		self.assertFalse(
			frappe.db.get_value("Observation", {"sales_invoice": sales_invoice.name}, "service_request")
		)

	def test_an_invoice_row_bills_the_invoice_patient_by_default(self):
		self.enable_observation_on_invoice_submit()
		sales_invoice = invoice_item("_Test Patient", "_Test Observation without Sample")
		row = sales_invoice.items[0]
		self.assertEqual(row.patient, "_Test Patient")
		self.assertEqual(
			frappe.db.get_value("Observation", {"sales_invoice": sales_invoice.name}, "sales_invoice_item"),
			row.name,
		)

	def test_changing_the_invoice_patient_moves_only_the_rows_that_inherited_it(self):
		frappe.db.set_single_value("Selling Settings", "allow_multiple_items", 1)
		template = "_Test Observation without Sample"
		rows = [{"item": template}, {"item": template, "patient": "_Test Patient 1"}]
		sales_invoice = invoice_items("_Test Patient", rows, submit=False)

		sales_invoice.patient = "_Test Patient 2"
		sales_invoice.save()

		patients = [row.patient for row in sales_invoice.items]
		self.assertEqual(patients, ["_Test Patient 2", "_Test Patient 1"])

	def test_an_invoice_row_can_bill_an_order_of_its_own_patient(self):
		service_request = order_observation()
		sales_invoice = invoice_items(
			"_Test Patient", [{"item": "_Test Observation without Sample"}], submit=False
		)
		row = sales_invoice.items[0]
		row.update({"reference_dt": "Service Request", "reference_dn": service_request})
		row.patient = "_Test Observation Order Patient"

		sales_invoice.save()

		self.assertEqual(sales_invoice.items[0].patient, "_Test Observation Order Patient")

	def test_an_invoice_for_two_patients_creates_a_sample_collection_for_each_patient(self):
		self.enable_observation_on_invoice_submit()
		frappe.db.set_single_value("Selling Settings", "allow_multiple_items", 1)
		template = "_Test Observation with Sample"
		rows = [{"item": template}, {"item": template, "patient": "_Test Patient 1"}]
		sales_invoice = invoice_items("_Test Patient", rows)

		for patient in ("_Test Patient", "_Test Patient 1"):
			collection = {"reference_name": sales_invoice.name, "patient": patient}
			self.assertEqual(frappe.db.count("Sample Collection", collection), 1)

	def test_each_patient_report_on_a_shared_invoice_holds_only_that_patients_results(self):
		self.enable_observation_on_invoice_submit()
		frappe.db.set_single_value("Selling Settings", "allow_multiple_items", 1)
		template = "_Test Observation without Sample"
		rows = [{"item": template}, {"item": template, "patient": "_Test Patient 1"}]
		sales_invoice = invoice_items("_Test Patient", rows)
		reports = {
			patient: frappe.db.get_value(
				"Diagnostic Report", {"docname": sales_invoice.name, "patient": patient}
			)
			for patient in ("_Test Patient", "_Test Patient 1")
		}

		for patient, report in reports.items():
			self.assertEqual([row.patient for row in get_root_observations(report)], [patient])

		observation = frappe.get_doc("Observation", get_root_observations(reports["_Test Patient"])[0].name)
		observation.result = "5"
		observation.save()
		set_observation_status(observation.name, "Approved")
		self.assertEqual(
			frappe.db.get_value("Diagnostic Report", reports["_Test Patient"], "status"), "Approved"
		)
		self.assertNotEqual(
			frappe.db.get_value("Diagnostic Report", reports["_Test Patient 1"], "status"), "Approved"
		)

	def test_patch_sets_the_invoice_patient_on_rows_without_one(self):
		sales_invoice = invoice_item("_Test Patient", "_Test Observation without Sample")
		row = sales_invoice.items[0].name
		frappe.db.set_value("Sales Invoice Item", row, "patient", None, update_modified=False)
		modified = frappe.db.get_value("Sales Invoice Item", row, "modified")

		add_patient_to_sales_invoice_item.set_patient_from_invoice()

		patched = frappe.db.get_value("Sales Invoice Item", row, ["patient", "modified"], as_dict=True)
		self.assertEqual(patched.patient, "_Test Patient")
		self.assertEqual(patched.modified, modified)

	def test_a_recorded_service_request_cannot_be_chosen_again(self):
		service_request = order_observation()
		record_observation()
		self.assertRaises(frappe.ValidationError, record_observation, service_request)

	def test_a_service_request_of_another_patient_cannot_be_chosen(self):
		encounter = create_patient_encounter("_Test Patient", "_Test Observation without Sample")
		service_request = frappe.db.get_value("Service Request", {"order_group": encounter.name}, "name")
		self.assertRaises(frappe.ValidationError, record_observation, service_request)

	def test_approving_a_linked_observation_approves_its_order_report(self):
		service_request = order_observation()
		observation = record_observation()
		encounter = frappe.db.get_value("Service Request", service_request, "order_group")
		report = {"ref_doctype": "Patient Encounter", "docname": encounter}
		self.assertTrue(frappe.db.exists("Diagnostic Report", report))

		observation.result = "5"
		observation.save()
		set_observation_status(observation.name, "Approved")
		self.assertEqual("Approved", frappe.db.get_value("Diagnostic Report", report, "status"))

	def test_a_linked_observation_cannot_move_to_another_patient(self):
		order_observation()
		observation = record_observation()
		observation.patient = "_Test Patient"
		self.assertRaises(frappe.ValidationError, observation.save)

	def test_a_linked_observation_cannot_move_to_another_company(self):
		order_observation()
		observation = record_observation()
		observation.company = "_Test Company 2"
		self.assertRaises(frappe.ValidationError, observation.save)

	def test_a_panel_recorded_by_hand_leaves_its_order_to_create_the_components(self):
		panel = "_Test Observation Grouped without Sample"
		encounter = create_patient_encounter("_Test Observation Order Patient", panel)
		service_request = frappe.db.get_value("Service Request", {"order_group": encounter.name}, "name")
		self.assertFalse(record_observation(observation_template=panel).service_request)
		self.assertIn("Service Request Not Linked", message_titles())

		ordered_panel, _doctype = make_observation(service_request)
		self.assertTrue(frappe.db.exists("Observation", {"parent_observation": ordered_panel}))

	def test_creating_an_observation_from_a_recorded_service_request_opens_the_recorded_one(self):
		service_request = order_observation()
		observation = record_observation()

		self.assertEqual((observation.name, "Observation", "New"), make_observation(service_request))
		self.assertEqual(1, frappe.db.count("Observation", {"service_request": service_request}))

	def test_a_sample_test_recorded_by_hand_leaves_its_order_to_collect_the_sample(self):
		service_request = order_observation("_Test Observation with Sample")
		self.assertFalse(
			record_observation(observation_template="_Test Observation with Sample").service_request
		)
		self.assertIn("Service Request Not Linked", message_titles())

		self.assertEqual("Sample Collection", make_observation(service_request)[1])

	def test_a_sample_test_cannot_record_its_order_by_hand(self):
		service_request = order_observation("_Test Observation with Sample")
		make_observation(service_request)
		self.assertRaises(
			frappe.ValidationError,
			record_observation,
			service_request,
			"_Test Observation with Sample",
		)

	def test_a_service_request_of_another_template_type_cannot_be_chosen(self):
		service_request = order_observation()
		frappe.db.set_value("Service Request", service_request, "template_dt", "Lab Test Template")
		self.assertRaises(frappe.ValidationError, record_observation, service_request)

	def test_deleting_a_linked_observation_removes_its_empty_order_report(self):
		service_request = order_observation()
		observation = record_observation()
		encounter = frappe.db.get_value("Service Request", service_request, "order_group")
		report = {"ref_doctype": "Patient Encounter", "docname": encounter}
		self.assertTrue(frappe.db.exists("Diagnostic Report", report))

		observation.delete()
		self.assertFalse(frappe.db.exists("Diagnostic Report", report))

	def test_deleting_a_linked_observation_keeps_a_report_with_other_observations(self):
		encounter = create_patient_encounter(
			"_Test Observation Order Patient", "_Test Observation without Sample", orders=2
		)
		first, second = frappe.get_all(
			"Service Request", {"order_group": encounter.name}, pluck="name", order_by="name"
		)
		make_observation(second)
		observation = record_observation(first)

		observation.delete()
		self.assertTrue(
			frappe.db.exists(
				"Diagnostic Report", {"ref_doctype": "Patient Encounter", "docname": encounter.name}
			)
		)

	def test_deleting_an_observation_keeps_the_report_of_a_collected_order(self):
		service_request = order_observation("_Test Observation with Sample")
		make_observation(service_request)
		observation = record_observation(observation_template="_Test Observation with Sample")
		observation.service_request = service_request
		observation.flags.ignore_validate = True
		observation.save()
		encounter = frappe.db.get_value("Service Request", service_request, "order_group")

		observation.delete()
		self.assertTrue(
			frappe.db.exists("Diagnostic Report", {"ref_doctype": "Patient Encounter", "docname": encounter})
		)

	def test_rejecting_a_sample_test_linked_by_hand_replaces_it(self):
		service_request = order_observation("_Test Observation with Sample")
		observation = record_observation(observation_template="_Test Observation with Sample")
		observation.service_request = service_request
		observation.result = "5"
		observation.flags.ignore_validate = True
		observation.save()
		set_observation_status(observation.name, "Approved")

		set_observation_status(observation.name, "Rejected")
		self.assertTrue(frappe.db.exists("Observation", {"service_request": service_request, "docstatus": 0}))

	def test_rejecting_a_panel_linked_by_hand_replaces_it(self):
		panel = "_Test Observation Grouped without Sample"
		service_request = order_observation(panel)
		observation = record_observation(observation_template=panel)
		observation.service_request = service_request
		observation.flags.ignore_validate = True
		observation.save()
		for component in frappe.get_all(
			"Observation", {"parent_observation": observation.name}, pluck="name"
		):
			frappe.get_doc("Observation", component).update({"result": "5"}).save()
		set_observation_status(observation.name, "Approved")

		set_observation_status(observation.name, "Rejected")

		replacement = {"service_request": service_request, "docstatus": 0, "has_component": 1}
		self.assertTrue(frappe.db.exists("Observation", replacement))
		self.assertEqual(frappe.db.get_value("Observation", observation.name, "docstatus"), 2)

	def create_lab_observation(self, patient, observation_template, result, data_type="Quantity"):
		observation = frappe.get_doc(
			{
				"doctype": "Observation",
				"observation_template": observation_template,
				"patient": patient,
				"company": "_Test Company",
				"observation_category": "Laboratory",
				"permitted_data_type": data_type,
			}
		).insert()
		observation.result = result
		observation.save()
		observation.reload()
		return observation

	def run_formula_test_case(
		self,
		patient,
		input_value_1,
		input_value_2,
		operator,
		custom_formula="",
		condition1=None,
		condition2=None,
		operand_1_db_set=False,
	):
		obs_name = "_Test Observation Grouped without Sample"
		obs_template = frappe.get_doc("Observation Template", obs_name)

		first_component = obs_template.observation_component[0]
		first_abbr = first_component.abbr
		first_obs_template = first_component.observation_template

		operand_2_template = frappe.get_doc("Observation Template", "_Test Observation Operand 2")
		result_template_1 = frappe.get_doc("Observation Template", "_Test Observation Formula Result 1")

		obs_template.append(
			"observation_component",
			{
				"observation_template": operand_2_template.name,
				"abbr": operand_2_template.abbr,
			},
		)

		obs_template.append(
			"observation_component",
			{
				"observation_template": result_template_1.name,
				"abbr": "TF1",
				"based_on_formula": 1,
				"formula": f"{first_abbr}{operator}{operand_2_template.abbr} {custom_formula}".strip(),
				"condition": condition1,
			},
		)

		result_template_2 = None
		if condition2:
			result_template_2 = frappe.get_doc("Observation Template", "_Test Observation Formula Result 2")
			obs_template.append(
				"observation_component",
				{
					"observation_template": result_template_2.name,
					"abbr": "TF2",
					"based_on_formula": 1,
					"formula": f"{first_abbr}-{operand_2_template.abbr}",
					"condition": condition2,
				},
			)

		obs_template.save()

		invoice_item(patient, obs_template.name)

		child_obs_1 = self.get_latest_observation_name(patient, first_obs_template)
		child_obs_2 = self.get_latest_observation_name(patient, operand_2_template.name)

		if not operand_1_db_set:
			child_obs_1_doc = frappe.get_doc("Observation", child_obs_1)
			child_obs_1_doc.result = str(input_value_1)
			child_obs_1_doc.save()
		else:
			frappe.db.set_value("Observation", child_obs_1, "result", str(input_value_1))

		child_obs_2_doc = frappe.get_doc("Observation", child_obs_2)
		child_obs_2_doc.result = str(input_value_2)
		child_obs_2_doc.save()

		return {
			"formula_1_result": self.get_result_data(patient, result_template_1.name),
			"formula_2_result": self.get_result_data(patient, result_template_2.name)
			if result_template_2
			else None,
		}

	def get_latest_observation_name(self, patient, observation_template):
		rows = frappe.get_all(
			"Observation",
			filters={
				"patient": patient,
				"observation_template": observation_template,
			},
			fields=["name"],
			order_by="creation desc",
			limit=1,
		)

		self.assertTrue(rows, f"No Observation found for template {observation_template}")
		return rows[0].name

	def get_result_data(self, patient, observation_template):
		rows = frappe.get_all(
			"Observation",
			filters={
				"patient": patient,
				"observation_template": observation_template,
			},
			fields=["name", "result"],
			order_by="creation desc",
			limit=1,
		)

		self.assertTrue(rows, f"No Observation found for template {observation_template}")
		return rows[0].result

	def get_test_patient(self):
		return "_Test Patient"

	def enable_observation_on_invoice_submit(self):
		frappe.db.set_single_value("Healthcare Settings", "create_observation_on_si_submit", 1)


def create_patient_encounter(patient, observation_template, orders=1):
	patient_encounter = frappe.new_doc("Patient Encounter")
	patient_encounter.patient = patient
	patient_encounter.company = "_Test Company"
	patient_encounter.practitioner = "_Test Healthcare Practitioner 2"
	patient_encounter.appointment_type = "_Test Appointment Type"
	patient_encounter.encounter_date = getdate()
	patient_encounter.encounter_time = nowtime()

	for _order in range(orders):
		patient_encounter.append("lab_test_prescription", {"observation_template": observation_template})

	patient_encounter.submit()
	return patient_encounter


def order_observation(observation_template="_Test Observation without Sample"):
	"""No other suite orders for this patient, so its only open Service Requests are the test's."""
	encounter = create_patient_encounter("_Test Observation Order Patient", observation_template)
	return frappe.db.get_value("Service Request", {"order_group": encounter.name}, "name")


def record_observation(service_request=None, observation_template="_Test Observation without Sample"):
	frappe.clear_messages()
	observation = frappe.new_doc("Observation")
	observation.update(
		{
			"patient": "_Test Observation Order Patient",
			"observation_template": observation_template,
			"company": "_Test Company",
			"service_request": service_request,
		}
	)
	observation.insert()
	return observation


def message_titles():
	return [message.get("title") for message in frappe.get_message_log()]


def bill_observation(observation, patient=None):
	"""A submitted invoice of `patient` whose item bills the existing `observation`."""
	return bill_observations([observation], patient)


def bill_observations(observations, patient=None, new_templates=None):
	"""A submitted invoice of `patient` with one item for each existing observation,
	then one for each template in `new_templates`."""
	patient = patient or observations[0].patient
	invoice = frappe.new_doc(
		"Sales Invoice",
		company=observations[0].company,
		patient=patient,
		customer=frappe.db.get_value("Patient", patient, "customer"),
	)
	for observation in observations:
		item = frappe.get_cached_value("Observation Template", observation.observation_template, "item")
		row = {"item_code": item, "qty": 1, "rate": 300}
		invoice.append("items", {**row, "reference_dt": "Observation", "reference_dn": observation.name})
	for template in new_templates or []:
		item = frappe.get_cached_value("Observation Template", template, "item")
		invoice.append("items", {"item_code": item, "qty": 1, "rate": 300})
	invoice.submit()
	return invoice


def walk_in_result(sales_invoice, observation_template=None):
	"""The top-level result an invoice row without an order made."""
	filters = {"sales_invoice": sales_invoice.name, "parent_observation": ["is", "not set"]}
	if observation_template:
		filters["observation_template"] = observation_template
	return frappe.get_doc("Observation", frappe.db.get_value("Observation", filters))


def billable_observations(patient):
	patient = frappe.get_doc("Patient", patient)
	return [row["reference_name"] for row in get_observations_to_invoice(patient, "_Test Company")]


def get_invoice_report(sales_invoice):
	return frappe.db.get_value(
		"Diagnostic Report", {"ref_doctype": "Sales Invoice", "docname": sales_invoice}
	)
