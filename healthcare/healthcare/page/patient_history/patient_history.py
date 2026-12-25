# Copyright (c) 2018, ESS LLP and contributors
# For license information, please see license.txt


import json
import re
from html import unescape

import frappe
from frappe import _
from frappe.utils import cint, escape_html, get_fullname, strip_html


@frappe.whitelist()
def get_feed(
	name: str,
	document_types: str | None = None,
	date_range: str | None = None,
	start: int = 0,
	page_length: int = 20,
) -> list:
	"""get feed"""
	frappe.has_permission("Patient", "read", name, throw=True)
	filters = get_filters(name, document_types, date_range)

	query = frappe.get_list(
		"Patient Medical Record",
		fields=["name", "owner", "communication_date", "reference_doctype", "reference_name", "subject"],
		filters=filters,
		order_by="communication_date DESC",
		limit=cint(page_length),
		start=cint(start),
		run=False,
	)

	# Apply Clinical Note permissions before pagination so hidden notes don't consume page slots.
	record = frappe.qb.DocType("Patient Medical Record")
	visible = record.reference_doctype.isnull() | (record.reference_doctype != "Clinical Note")
	if frappe.has_permission("Clinical Note", "read"):
		readable_notes = frappe.get_list(
			"Clinical Note", filters={"patient": name}, fields=["name"], order_by="", run=False
		)
		visible |= record.reference_name.isin(readable_notes)

	return add_clinical_note_previews(query.where(visible).run(as_dict=True))


def get_filters(name, document_types=None, date_range=None):
	filters = {"patient": name}
	if document_types:
		document_types = json.loads(document_types)
		if len(document_types):
			filters["reference_doctype"] = ["IN", document_types]

	if date_range:
		try:
			date_range = json.loads(date_range)
			if date_range:
				filters["communication_date"] = ["between", [date_range[0], date_range[1]]]
		except json.decoder.JSONDecodeError:
			pass

	return filters


@frappe.whitelist()
def get_feed_for_dt(doctype: str, docname: str) -> list:
	"""get feed"""
	frappe.has_permission(doctype, "read", docname, throw=True)
	result = frappe.get_list(
		"Patient Medical Record",
		fields=["name", "owner", "communication_date", "reference_doctype", "reference_name", "subject"],
		filters={"reference_doctype": doctype, "reference_name": docname},
		order_by="communication_date DESC",
	)

	return add_clinical_note_previews(result)


def add_clinical_note_previews(records):
	note_names = [row.reference_name for row in records if row.reference_doctype == "Clinical Note"]
	if not note_names:
		return records

	selected_fields = frappe.db.get_value(
		"Patient History Standard Document Type", {"document_type": "Clinical Note"}, "selected_fields"
	)
	valid_fields = frappe.get_meta("Clinical Note").get_valid_columns()
	fields = {
		field["fieldname"]: field["label"]
		for field in json.loads(selected_fields or "[]")
		if field["fieldname"] in valid_fields
	}
	notes = frappe.get_list(
		"Clinical Note",
		filters={"name": ["in", note_names]},
		fields=list(dict.fromkeys(["name", "owner", *fields])),
	)
	previews = {note.name: format_clinical_note_preview(note, fields) for note in notes}
	for row in records:
		if row.reference_doctype == "Clinical Note":
			row.subject = previews.get(row.reference_name, "")
	return records


def format_clinical_note_preview(note, fields):
	lines = []
	for fieldname, label in fields.items():
		value = note.get(fieldname)
		if fieldname == "practitioner":
			if value:
				value = (
					frappe.get_cached_value("Healthcare Practitioner", value, "practitioner_name") or value
				)
			elif note.owner:
				label = "Recorded by"
				value = get_fullname(note.owner)
		if value:
			text = str(value)
			if fieldname == "note":
				text = re.sub(r"<br\b[^>]*>|</(?:div|li|p|tr)>", "\n", text, flags=re.IGNORECASE)
				text = unescape(strip_html(text))
			text = text.strip()
			if text:
				formatted_text = "<br>".join(escape_html(line) for line in text.splitlines())
				lines.append(f"<strong>{escape_html(_(label))}:</strong> {formatted_text}")
	return "<br>".join(lines)


@frappe.whitelist()
def get_patient_history_doctypes():
	document_types = []
	settings = frappe.get_single("Patient History Settings")

	for entry in settings.standard_doctypes:
		document_types.append(entry.document_type)

	for entry in settings.custom_doctypes:
		document_types.append(entry.document_type)

	return document_types
