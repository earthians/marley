# Copyright (c) 2020, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt


import json

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.model.rename_doc import rename_doc
from frappe.query_builder import Order
from frappe.utils import cint, today

from healthcare.healthcare.doctype.clinical_procedure_template.clinical_procedure_template import (
	make_item_price,
)


class TherapyType(Document):
	def before_insert(self):
		if self.link_existing_item and self.item and not self.rate:
			rate = get_valid_item_rate(self.item, get_selling_price_list())
			if rate:
				self.rate = rate

	def validate(self):
		self.enable_disable_item()

	def after_insert(self):
		if not self.link_existing_item:
			create_item_from_therapy(self)
		elif self.rate and not frappe.db.exists(
			"Item Price", {"item_code": self.item, "price_list": get_selling_price_list()}
		):
			make_item_price(self.item, self.rate)

	def on_update(self):
		doc_before_save = self.get_doc_before_save()
		if not doc_before_save:
			return
		if (
			doc_before_save.rate != self.rate
			or doc_before_save.is_billable != self.is_billable
			or doc_before_save.item_group != self.item_group
			or doc_before_save.description != self.description
			or doc_before_save.get("gst_hsn_code") != self.get("gst_hsn_code")
		):
			self.update_item_and_item_price()

	def enable_disable_item(self):
		if self.is_billable:
			if self.disabled:
				frappe.db.set_value("Item", self.item, "disabled", 1)
			else:
				frappe.db.set_value("Item", self.item, "disabled", 0)

	def update_item_and_item_price(self):
		if self.is_billable and self.item:
			item_doc = frappe.get_doc("Item", {"item_code": self.item})
			if item_doc:
				item_doc.item_name = self.item_name
				item_doc.item_group = self.item_group
				item_doc.description = self.description
				item_doc.disabled = cint(self.disabled)
				item_doc.ignore_mandatory = True
				item_doc.save(ignore_permissions=True)

			if self.rate:
				if frappe.db.exists("Item Price", {"item_code": self.item}):
					item_price = frappe.get_doc("Item Price", {"item_code": self.item})
					item_price.item_name = self.item_name
					item_price.price_list_rate = self.rate
					item_price.ignore_mandatory = True
					item_price.save()
				else:
					make_item_price(self.item, self.rate)

		elif not self.is_billable and self.item and not self.link_existing_item:
			frappe.db.set_value("Item", self.item, "disabled", 1)

	@frappe.whitelist()
	def add_exercises(self):
		exercises = self.get_exercises_for_body_parts()
		last_idx = max(
			[cint(d.idx) for d in self.get("exercises")]
			or [
				0,
			]
		)
		for i, d in enumerate(exercises):
			ch = self.append("exercises", {})
			ch.exercise_type = d.parent
			ch.idx = last_idx + i + 1

	def get_exercises_for_body_parts(self):
		body_parts = [entry.body_part for entry in (self.get("therapy_for") or []) if entry.body_part]
		if not body_parts:
			frappe.throw(_("Please select at least one body part in Therapy For before adding exercises."))

		exercise = frappe.qb.DocType("Exercise Type")
		body_part = frappe.qb.DocType("Body Part Link")
		return (
			frappe.qb.from_(exercise)
			.inner_join(body_part)
			.on(body_part.parent == exercise.name)
			.select(body_part.parent, exercise.name, exercise.difficulty_level)
			.distinct()
			.where(body_part.body_part.isin(body_parts))
		).run(as_dict=True)


def create_item_from_therapy(doc):
	disabled = doc.disabled
	if doc.is_billable and not doc.disabled:
		disabled = 0

	uom = frappe.db.exists("UOM", "Unit") or frappe.db.get_single_value("Stock Settings", "stock_uom")

	item = frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": doc.item_code,
			"item_name": doc.item_name,
			"item_group": doc.item_group,
			"description": doc.description,
			"is_sales_item": 1,
			"is_service_item": 1,
			"is_purchase_item": 0,
			"is_stock_item": 0,
			"show_in_website": 0,
			"is_pro_applicable": 0,
			"disabled": disabled,
			"stock_uom": uom,
		}
	).insert(ignore_permissions=True, ignore_mandatory=True)

	make_item_price(item.name, doc.rate)
	doc.db_set("item", item.name)


@frappe.whitelist()
def change_item_code_from_therapy(item_code: str, doc: str) -> None:
	doc = frappe._dict(json.loads(doc))

	if frappe.db.exists("Item", {"item_code": item_code}):
		frappe.throw(_("Item with Item Code {0} already exists").format(item_code))
	else:
		frappe.has_permission("Therapy Type", "write", doc.name, throw=True)
		item = frappe.db.get_value("Therapy Type", doc.name, "item")
		rename_doc("Item", item, item_code, ignore_permissions=True)
		frappe.db.set_value("Therapy Type", doc.name, "item_code", item_code)
	return


def get_selling_price_list():
	return frappe.db.get_single_value("Selling Settings", "selling_price_list") or frappe.db.get_value(
		"Price List", {"selling": 1}
	)


def get_valid_item_rate(item, price_list):
	ItemPrice = frappe.qb.DocType("Item Price")
	price = (
		frappe.qb.from_(ItemPrice)
		.select(ItemPrice.price_list_rate)
		.where(
			(ItemPrice.item_code == item)
			& (ItemPrice.price_list == price_list)
			& (ItemPrice.valid_from.isnull() | (ItemPrice.valid_from <= today()))
		)
		.orderby(ItemPrice.valid_from, order=Order.desc)
		.limit(1)
		.run()
	)
	return price[0][0] if price else None


@frappe.whitelist()
def get_item_rate(item: str):
	return get_valid_item_rate(item, get_selling_price_list())
