# Copyright (c) 2027, Frappe Technologies Pvt. Ltd. and Contributors
# See license.txt

import frappe
from frappe.tests import IntegrationTestCase

from healthcare.healthcare.doctype.treatment_plan_template.treatment_plan_template import (
	get_medication_linked_items,
)

# Self-contained tests create their own records; skip auto-generating linked ERPNext/Healthcare
# test records (which can fail against existing Fiscal Year data on configured sites).
IGNORE_TEST_RECORD_DEPENDENCIES = [
	"Medical Department",
	"Patient Encounter",
	"Gender",
	"Healthcare Service Unit Type",
	"Healthcare Practitioner",
	"Complaint",
	"Diagnosis",
	"Medication",
	"Item",
	"UOM",
	"Dosage Form",
	"Prescription Dosage",
	"Prescription Duration",
	"Code Value",
	"DocType",
]


class TestTreatmentPlanTemplate(IntegrationTestCase):
	def tearDown(self):
		frappe.set_user("Administrator")
		super().tearDown()

	def _ensure_master(self, doctype: str, filters: dict, create_payload: dict) -> str:
		existing = frappe.db.get_value(doctype, filters, "name")
		if existing:
			return existing
		return frappe.get_doc({"doctype": doctype, **create_payload}).insert(ignore_permissions=True).name

	def _get_defaults(self) -> dict:
		uom = self._ensure_master("UOM", {"name": "Nos"}, {"uom_name": "Nos"})
		item_group = frappe.db.get_value("Item Group", {"is_group": 0}, "name")
		if not item_group:
			root_group = frappe.db.get_value("Item Group", {"is_group": 1}, "name")
			item_group = self._ensure_master(
				"Item Group",
				{"item_group_name": "_Test TPT Drug Group"},
				{
					"item_group_name": "_Test TPT Drug Group",
					"parent_item_group": root_group,
					"is_group": 0,
				},
			)
		price_list = frappe.db.get_single_value(
			"Selling Settings", "selling_price_list"
		) or self._ensure_master(
			"Price List",
			{"selling": 1},
			{"price_list_name": "_Test TPT Selling", "selling": 1, "currency": "INR"},
		)
		return {
			"medication_class": self._ensure_master(
				"Medication Class",
				{},
				{"medication_class": "_Test TPT Analgesics"},
			),
			"dosage_form": self._ensure_master(
				"Dosage Form",
				{},
				{"dosage_form": "_Test TPT Tablet"},
			),
			"uom": uom,
			"dosage": self._ensure_master(
				"Prescription Dosage",
				{},
				{
					"dosage": "_Test TPT Once Daily",
					"dosage_strength": [{"strength": 1, "strength_time": "09:00:00"}],
				},
			),
			"period": self._ensure_master(
				"Prescription Duration",
				{},
				{"number": 3, "period": "Day"},
			),
			"item_group": item_group,
			"price_list": price_list,
		}

	def _get_hsn_code(self) -> str | None:
		if not frappe.get_meta("Item").has_field("gst_hsn_code"):
			return None
		if not frappe.db.exists("DocType", "GST HSN Code"):
			return None
		hsn = frappe.db.get_value("Item", {"gst_hsn_code": ["is", "set"]}, "gst_hsn_code")
		if hsn:
			return hsn
		return frappe.db.get_value("GST HSN Code", {}, "name")

	def _make_item(
		self,
		item_code: str,
		item_name: str,
		is_stock_item: int = 1,
		disabled: int = 0,
	) -> str:
		defaults = self._get_defaults()
		payload = {
			"doctype": "Item",
			"item_code": item_code,
			"item_name": item_name,
			"item_group": defaults["item_group"],
			"stock_uom": defaults["uom"],
			"is_stock_item": is_stock_item,
			"is_sales_item": 1,
			"disabled": disabled,
		}
		hsn_code = self._get_hsn_code()
		if hsn_code:
			payload["gst_hsn_code"] = hsn_code
		doc = frappe.get_doc(payload).insert(ignore_permissions=True)
		return doc.name

	def _make_medication(self, item_specs: list[dict]) -> tuple[str, list[str]]:
		defaults = self._get_defaults()
		hsn_code = self._get_hsn_code()
		has_linked_hsn = frappe.get_meta("Medication Linked Item").has_field("gst_hsn_code")
		item_codes = []
		linked_items = []
		for spec in item_specs:
			code = self._make_item(
				item_code=spec["item_code"],
				item_name=spec["item_name"],
				is_stock_item=spec.get("is_stock_item", 1),
				disabled=spec.get("disabled", 0),
			)
			item_codes.append(code)
			row = {
				"item": code,
				"item_code": code,
				"item_group": defaults["item_group"],
				"stock_uom": defaults["uom"],
				"is_billable": 0 if spec.get("disabled", 0) else 1,
				"rate": 10,
			}
			if hsn_code and has_linked_hsn:
				row["gst_hsn_code"] = hsn_code
			linked_items.append(row)

		suffix = frappe.generate_hash(length=6)
		med = frappe.get_doc(
			{
				"doctype": "Medication",
				"generic_name": f"TPT Test Med {suffix}",
				"medication_class": defaults["medication_class"],
				"dosage_form": defaults["dosage_form"],
				"strength": 10,
				"strength_uom": defaults["uom"],
				"is_orderable": 1,
				"default_prescription_dosage": defaults["dosage"],
				"default_prescription_duration": defaults["period"],
				"price_list": defaults["price_list"],
				"linked_items": linked_items,
			}
		).insert(ignore_permissions=True)

		# Restore custom item_name because Medication.insert_item overwrites item_name with item_code.
		for spec in item_specs:
			frappe.db.set_value("Item", spec["item_code"], "item_name", spec["item_name"])

		return med.name, item_codes

	def _make_template_doc(self, drugs: list[dict]):
		suffix = frappe.generate_hash(length=6)
		return frappe.get_doc(
			{
				"doctype": "Treatment Plan Template",
				"template_name": f"TPT Test {suffix}",
				"drugs": drugs,
			}
		)

	def _make_user(self, roles: list[str]) -> str:
		suffix = frappe.generate_hash(length=6)
		email = f"tpt_test_{suffix}@example.com"
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": "TPT",
				"last_name": suffix,
				"send_welcome_email": 0,
				"roles": [{"role": role} for role in roles],
			}
		).insert(ignore_permissions=True)
		return user.name

	def test_single_active_stock_item_autofills_drug_code_and_name(self):
		defaults = self._get_defaults()
		suffix = frappe.generate_hash(length=6)
		item_code = f"TPT-SINGLE-{suffix}"
		item_name = f"Single Active Drug {suffix}"
		med_name, _ = self._make_medication(
			[{"item_code": item_code, "item_name": item_name, "is_stock_item": 1, "disabled": 0}]
		)

		items = get_medication_linked_items(med_name)
		self.assertEqual(items, [{"item": item_code, "item_name": item_name}])

		tpl = self._make_template_doc(
			[
				{
					"medication": med_name,
					"dosage": defaults["dosage"],
					"period": defaults["period"],
					"dosage_form": defaults["dosage_form"],
				}
			]
		).insert(ignore_permissions=True)
		tpl.reload()

		self.assertEqual(tpl.drugs[0].drug_code, item_code)
		self.assertEqual(tpl.drugs[0].drug_name, item_name)

	def test_multiple_active_stock_items_do_not_autoselect(self):
		defaults = self._get_defaults()
		suffix = frappe.generate_hash(length=6)
		code_a = f"TPT-MULTI-A-{suffix}"
		name_a = f"Multi Drug A {suffix}"
		code_b = f"TPT-MULTI-B-{suffix}"
		name_b = f"Multi Drug B {suffix}"
		med_name, _ = self._make_medication(
			[
				{"item_code": code_a, "item_name": name_a, "is_stock_item": 1, "disabled": 0},
				{"item_code": code_b, "item_name": name_b, "is_stock_item": 1, "disabled": 0},
			]
		)

		items = get_medication_linked_items(med_name)
		self.assertEqual(
			items,
			[
				{"item": code_a, "item_name": name_a},
				{"item": code_b, "item_name": name_b},
			],
		)

		# Without drug_code, before_validate must not guess when multiple active stock items exist.
		tpl_missing = self._make_template_doc(
			[
				{
					"medication": med_name,
					"dosage": defaults["dosage"],
					"period": defaults["period"],
					"dosage_form": defaults["dosage_form"],
				}
			]
		).insert(ignore_permissions=True)
		tpl_missing.reload()
		self.assertFalse(tpl_missing.drugs[0].drug_code)
		self.assertFalse(tpl_missing.drugs[0].drug_name)

		tpl_explicit = self._make_template_doc(
			[
				{
					"medication": med_name,
					"drug_code": code_b,
					"dosage": defaults["dosage"],
					"period": defaults["period"],
					"dosage_form": defaults["dosage_form"],
				}
			]
		).insert(ignore_permissions=True)
		tpl_explicit.reload()

		self.assertEqual(tpl_explicit.drugs[0].drug_code, code_b)
		self.assertEqual(tpl_explicit.drugs[0].drug_name, name_b)

	def test_disabled_and_non_stock_items_are_excluded(self):
		defaults = self._get_defaults()
		suffix = frappe.generate_hash(length=6)
		med_name, _ = self._make_medication(
			[
				{
					"item_code": f"TPT-DIS-{suffix}",
					"item_name": f"Disabled Drug {suffix}",
					"is_stock_item": 1,
					"disabled": 1,
				},
				{
					"item_code": f"TPT-NS-{suffix}",
					"item_name": f"Non Stock Drug {suffix}",
					"is_stock_item": 0,
					"disabled": 0,
				},
			]
		)

		self.assertEqual(get_medication_linked_items(med_name), [])

		tpl = self._make_template_doc(
			[
				{
					"medication": med_name,
					"dosage": defaults["dosage"],
					"period": defaults["period"],
					"dosage_form": defaults["dosage_form"],
				}
			]
		).insert(ignore_permissions=True)
		tpl.reload()
		self.assertFalse(tpl.drugs[0].drug_code)
		self.assertFalse(tpl.drugs[0].drug_name)

	def test_explicit_drug_code_is_preserved(self):
		defaults = self._get_defaults()
		suffix = frappe.generate_hash(length=6)
		linked_code = f"TPT-LINKED-{suffix}"
		explicit_code = f"TPT-EXPLICIT-{suffix}"
		explicit_name = f"Explicit Override Drug {suffix}"
		med_name, _ = self._make_medication(
			[
				{
					"item_code": linked_code,
					"item_name": f"Linked Drug {suffix}",
					"is_stock_item": 1,
					"disabled": 0,
				}
			]
		)
		self._make_item(explicit_code, explicit_name, is_stock_item=1, disabled=0)

		tpl = self._make_template_doc(
			[
				{
					"medication": med_name,
					"drug_code": explicit_code,
					"dosage": defaults["dosage"],
					"period": defaults["period"],
					"dosage_form": defaults["dosage_form"],
				}
			]
		).insert(ignore_permissions=True)
		tpl.reload()

		self.assertEqual(tpl.drugs[0].drug_code, explicit_code)
		self.assertEqual(tpl.drugs[0].drug_name, explicit_name)

	def test_permissions_for_unauthorized_and_physician_users(self):
		suffix = frappe.generate_hash(length=6)
		item_code = f"TPT-PERM-{suffix}"
		item_name = f"Perm Test Drug {suffix}"
		med_name, _ = self._make_medication(
			[{"item_code": item_code, "item_name": item_name, "is_stock_item": 1, "disabled": 0}]
		)

		unauthorized_user = self._make_user(roles=[])
		frappe.set_user(unauthorized_user)
		with self.assertRaises(frappe.PermissionError):
			get_medication_linked_items(med_name)

		physician_user = self._make_user(roles=["Physician"])
		frappe.set_user(physician_user)
		self.assertTrue(frappe.has_permission("Treatment Plan Template", "read"))
		self.assertEqual(
			get_medication_linked_items(med_name),
			[{"item": item_code, "item_name": item_name}],
		)
