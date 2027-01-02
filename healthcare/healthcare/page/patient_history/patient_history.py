# Copyright (c) 2018, ESS LLP and contributors
# For license information, please see license.txt

import json
import re
from collections import defaultdict
from datetime import datetime, time
from html import unescape
from html.parser import HTMLParser

import frappe
from frappe.utils import cint, flt, get_datetime, get_fullname, get_time, getdate, strip_html_tags

from healthcare.healthcare.page.patient_history.observation_results import (
	get_abnormal_observations,
	get_observation_results,
)


def _clean_text(value, max_length=160):
	if value in (None, ""):
		return ""
	text = unescape(str(value)).replace("\xa0", " ")
	text = re.sub(r"(?i):\s*(</(?:b|strong)\s*>)", r":\1 ", text)
	text = re.sub(r"(?i)</t[dh]\s*>", " ", text)
	text = re.sub(r"(?i)</tr\s*>", "; ", text)
	text = re.sub(r"(?i)<br\s*/?>|</p\s*>", ". ", text)
	text = strip_html_tags(text)
	text = strip_html_tags(unescape(text))
	text = re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()
	if len(text) > max_length:
		text = text[: max_length - 1].rstrip() + "…"
	return text


class _SubjectFieldParser(HTMLParser):
	"""Split a Patient History subject (``<b>Label:</b>value<br>`` blocks, tables for child
	rows) into labelled fields so the timeline can show them as readable rows."""

	def __init__(self):
		super().__init__(convert_charrefs=True)
		self.fields = []
		self.in_label = False
		self.label = ""
		self.current = None
		self.row = None
		self.cell = None
		self.in_table = False

	def handle_starttag(self, tag, attrs):
		if tag in ("b", "strong") and not self.in_table:
			self.in_label = True
			self.label = ""
		elif tag == "table":
			self.in_table = True
		elif tag == "tr" and self.in_table:
			self.row = []
		elif tag in ("td", "th") and self.in_table:
			self.cell = ""
		elif tag == "br" and self.current is not None and not self.in_table:
			self.current["text"] += " "

	def handle_endtag(self, tag):
		if tag in ("b", "strong") and self.in_label:
			self.in_label = False
			self.current = {"label": self.label.strip().rstrip(":").strip(), "text": "", "rows": []}
			self.fields.append(self.current)
		elif tag in ("td", "th") and self.cell is not None:
			if self.row is not None:
				self.row.append(self.cell.strip())
			self.cell = None
		elif tag == "tr" and self.row is not None:
			values = [value for value in self.row if value]
			if values and self.current is not None:
				self.current["rows"].append(" · ".join(values))
			self.row = None
		elif tag == "table":
			self.in_table = False

	def handle_data(self, data):
		if self.in_label:
			self.label += data
		elif self.cell is not None:
			self.cell += data
		elif self.current is not None and not self.in_table:
			self.current["text"] += data


def _subject_fields(subject, max_fields=6, max_length=160):
	if not subject or "<" not in str(subject):
		return []
	parser = _SubjectFieldParser()
	try:
		parser.feed(unescape(str(subject)).replace("\xa0", " "))
		parser.close()
	except Exception:
		return []
	fields = []
	for field in parser.fields:
		value = _join([re.sub(r"\s+", " ", field["text"]).strip(), *field["rows"]], "; ")
		if not field["label"] or not value:
			continue
		if len(value) > max_length:
			value = value[: max_length - 1].rstrip() + "…"
		fields.append({"label": field["label"], "value": value})
	return fields[:max_fields]


def _as_list(value):
	if not value:
		return []
	if isinstance(value, str):
		try:
			value = json.loads(value)
		except (TypeError, json.JSONDecodeError):
			return [value]
	return value if isinstance(value, (list, tuple)) else [value]


def get_filters(name, document_types=None, date_range=None):
	filters = {"patient": name}
	document_types = _as_list(document_types)
	if document_types:
		filters["reference_doctype"] = ["in", document_types]
	date_range = _as_list(date_range)
	if len(date_range) == 2 and date_range[0] and date_range[1]:
		date_from, date_to = date_range
		if isinstance(date_from, str) and len(date_from) == 10:
			date_from += " 00:00:00"
		if isinstance(date_to, str) and len(date_to) == 10:
			date_to += " 23:59:59"
		filters["communication_date"] = ["between", [date_from, date_to]]
	return filters


def _get_visible_history_rows(patient, filters, fields, *, order_by=None):
	query = frappe.get_list(
		"Patient Medical Record",
		filters=filters,
		fields=fields,
		order_by=order_by,
		limit_page_length=0,
		run=False,
	)
	record = frappe.qb.DocType("Patient Medical Record")
	visible = record.reference_doctype.isnull() | (record.reference_doctype != "Clinical Note")
	if frappe.has_permission("Clinical Note", "read"):
		readable_notes = frappe.get_list(
			"Clinical Note", filters={"patient": patient}, fields=["name"], order_by="", run=False
		)
		visible |= record.reference_name.isin(readable_notes)
	return query.where(visible).run(as_dict=True)


def _temperature_celsius(value):
	if value in (None, ""):
		return None
	try:
		number = float(value)
	except (TypeError, ValueError):
		return None
	return (number - 32) * 5 / 9 if number > 50 else number


def _join(parts, separator=" · "):
	return separator.join(str(part) for part in parts if part)


RECORD_TIME_FIELDS = {
	"Patient Encounter": ("encounter_date", "encounter_time"),
	"Clinical Note": ("posting_date", None),
	"Vital Signs": ("signs_date", "signs_time"),
	"Clinical Procedure": ("start_date", "start_time"),
	"Therapy Session": ("start_date", "start_time"),
	"Lab Test": ("date", "time"),
	"Observation": ("posting_date", "time_of_result"),
}


def _record_datetime(date_value, doctype, fields):
	date_field, time_field = RECORD_TIME_FIELDS.get(doctype, (None, None))
	if not date_field:
		return date_value
	try:
		if time_field is None:
			# The source field already contains both date and time.
			source_datetime = fields.get(date_field) or fields.get("creation")
			return (get_datetime(source_datetime) or date_value) if source_datetime else date_value
		if not fields.get(date_field):
			return date_value
		current = get_datetime(date_value) if date_value else None
		if not current or current.time() == time.min:
			fallback_time = fields.get(time_field)
			if fallback_time is None:
				fallback_time = fields.get("creation")
			ref_time = get_time(fallback_time) if fallback_time else time.min
			day = getdate(current) if current else getdate(fields.get(date_field))
			return datetime.combine(day, ref_time)
	except (TypeError, ValueError):
		pass
	return date_value


def _order_by_record_time(rows):
	sources = {}
	for doctype, (date_field, time_field) in RECORD_TIME_FIELDS.items():
		names = [row.reference_name for row in rows if row.reference_doctype == doctype]
		if not names:
			continue
		meta = frappe.get_meta(doctype)
		fields = [field for field in (date_field, time_field) if field and meta.has_field(field)]
		for source in frappe.get_all(
			doctype,
			filters={"name": ["in", names]},
			fields=["name", "creation", *fields],
			limit_page_length=0,
		):
			sources[(doctype, source.name)] = source

	def key(row):
		value = _record_datetime(
			row.communication_date,
			row.reference_doctype,
			sources.get((row.reference_doctype, row.reference_name)) or {},
		)
		return get_datetime(value) if value else datetime.min, row.creation or datetime.min

	return sorted(rows, key=key, reverse=True)


def _reference_details(record):
	doctype = record.reference_doctype
	name = record.reference_name
	if not doctype or not name or not frappe.db.exists(doctype, name):
		return {}

	try:
		doc = frappe.get_doc(doctype, name)
	except (frappe.DoesNotExistError, frappe.PermissionError):
		return {}
	if not frappe.has_permission(doctype, "read", doc):
		return {}

	fields = doc.as_dict()
	practitioner = fields.get("practitioner_name") or fields.get("healthcare_practitioner_name")
	practitioner_id = fields.get("practitioner") or fields.get("healthcare_practitioner")
	if not practitioner and practitioner_id:
		practitioner = frappe.db.get_value(
			"Healthcare Practitioner", practitioner_id, "practitioner_name"
		) or frappe.db.get_value("Healthcare Practitioner", practitioner_id, "name")
	if doctype == "Clinical Note" and not practitioner and fields.get("owner"):
		practitioner = get_fullname(fields["owner"])
	department = (
		fields.get("medical_department") or fields.get("department") or fields.get("requesting_department")
	)

	date_value = _record_datetime(record.communication_date, doctype, fields)

	result = {
		"practitioner_name": practitioner,
		"department": department,
		"communication_date": str(date_value) if date_value else None,
	}
	if doctype == "Patient Encounter":
		symptoms = _join(
			[
				row.get("complaint") or row.get("symptom") or row.get("description")
				for row in fields.get("symptoms", [])
			],
			", ",
		)
		diagnoses = _join([row.get("diagnosis") for row in fields.get("diagnosis", [])], ", ")
		result["summary"] = _join(
			[symptoms and f"Symptoms: {symptoms}", diagnoses and f"Diagnosis: {diagnoses}"]
		)
	elif doctype == "Vital Signs":
		parts = []
		for label, key, suffix in (
			("Temp", "temperature", "°C"),
			("Pulse", "pulse", "bpm"),
			("BP", "bp", "mmHg"),
			("SpO2", "spo2", "%"),
			("Weight", "weight", "kg"),
		):
			value = fields.get(key)
			if value is None and key == "spo2":
				for candidate in ("spo2", "sp_o2", "oxygen_saturation", "blood_oxygen_saturation"):
					if frappe.get_meta(doctype).has_field(candidate):
						value = fields.get(candidate)
						break
			if key == "bp" and not value and fields.get("bp_systolic") and fields.get("bp_diastolic"):
				value = f"{fields['bp_systolic']}/{fields['bp_diastolic']}"
			if key == "weight" and not flt(value):
				continue
			if key == "temperature" and flt(value) > 50:
				suffix = "°F"
			if value not in (None, ""):
				parts.append(f"{label} {value} {suffix}".strip())
		result["summary"] = " · ".join(parts)
	elif doctype == "Observation":
		name_part = (
			fields.get("preferred_display_name")
			or fields.get("description")
			or fields.get("observation_template")
			or doctype
		)
		if fields.get("observation_template"):
			name_part = (
				frappe.db.get_value(
					"Observation Template", fields.get("observation_template"), "preferred_display_name"
				)
				or frappe.db.get_value(
					"Observation Template", fields.get("observation_template"), "observation"
				)
				or name_part
			)
		result_value = fields.get("result")
		flag = fields.get("result_flag") or fields.get("result_interpretation")
		result["result_flag"] = flag
		result["summary"] = _join([name_part, result_value, flag])
	elif doctype == "Lab Test":
		name_part = fields.get("lab_test_name") or fields.get("template") or doctype
		items = fields.get("normal_test_items") or fields.get("descriptive_test_items") or []
		key_result = next((row for row in items if row.get("result_value")), None)
		result_text = ""
		if key_result:
			result_text = _join(
				[
					key_result.get("lab_test_name") or key_result.get("lab_test_particulars"),
					key_result.get("result_value"),
					key_result.get("lab_test_uom"),
				],
				" ",
			)
		result["summary"] = _join([name_part, result_text])
	elif doctype == "Clinical Procedure":
		result["summary"] = _join(
			[fields.get("procedure_template"), fields.get("service_unit"), fields.get("body_part")]
		)
	else:
		result["summary"] = fields.get("subject") or fields.get("title") or fields.get("description")
	return result


@frappe.whitelist()
def get_feed(
	name: str,
	document_types: str | None = None,
	date_range: str | None = None,
	start: int = 0,
	page_length: int = 20,
) -> list:
	frappe.has_permission("Patient", "read", name, throw=True)
	rows = _get_visible_history_rows(
		name,
		get_filters(name, document_types, date_range),
		["name", "communication_date", "reference_doctype", "reference_name", "creation"],
		order_by="communication_date desc, creation desc",
	)
	page = [row.name for row in _order_by_record_time(rows)[cint(start) : cint(start) + cint(page_length)]]
	if not page:
		return []
	records = {
		record.name: record
		for record in frappe.get_list(
			"Patient Medical Record",
			fields=["name", "owner", "communication_date", "reference_doctype", "reference_name", "subject"],
			filters={"name": ["in", page]},
			limit_page_length=0,
		)
	}
	result = [records[name] for name in page if name in records]
	for record in result:
		record.update(_reference_details(record))
		_set_summary_fields(record)
		if not record.get("practitioner_name"):
			record["practitioner_name"] = frappe.get_value("User", record.owner, "full_name") or record.owner
		for field in ("subject", "summary", "practitioner_name", "department", "result_flag"):
			if record.get(field):
				record[field] = _clean_text(record[field])

	observations = get_observation_results(
		[record.reference_name for record in result if record.reference_doctype == "Observation"]
	)
	for record in result:
		if record.reference_doctype == "Observation" and record.reference_name in observations:
			record["observation"] = observations[record.reference_name]
	_add_clinical_note_fields(result)
	return result


def _set_summary_fields(record):
	if record.get("summary") and record.reference_doctype != "Patient Encounter":
		return
	fields = _subject_fields(record.get("subject"))
	if fields or not record.get("summary"):
		record["summary_fields"] = fields


@frappe.whitelist()
def get_feed_count(name: str, document_types: str | None = None, date_range: str | None = None) -> int:
	frappe.has_permission("Patient", "read", name, throw=True)
	return len(_get_visible_history_rows(name, get_filters(name, document_types, date_range), ["name"]))


@frappe.whitelist()
def get_patient_encounter_markers(patient: str) -> list:
	frappe.has_permission("Patient", "read", patient, throw=True)
	return frappe.get_list(
		"Patient Medical Record",
		fields=["reference_name", "communication_date"],
		filters={"patient": patient, "reference_doctype": "Patient Encounter"},
		order_by="communication_date asc",
		limit_page_length=0,
	)


@frappe.whitelist()
def get_activity_years(patient: str) -> list:
	frappe.has_permission("Patient", "read", patient, throw=True)
	rows = _get_visible_history_rows(
		patient, {"patient": patient, "communication_date": ["is", "set"]}, ["communication_date"]
	)
	return sorted({getdate(row.communication_date).year for row in rows}, reverse=True)


@frappe.whitelist()
def get_activity_summary(
	patient: str, from_date: str, to_date: str, document_types: str | None = None
) -> list:
	frappe.has_permission("Patient", "read", patient, throw=True)
	filters = get_filters(patient, document_types, [from_date, to_date])
	rows = _get_visible_history_rows(
		patient,
		filters,
		["communication_date", "reference_doctype", "reference_name"],
		order_by="communication_date asc",
	)
	days = defaultdict(lambda: {"date": None, "total": 0, "by_type": {}, "abnormal": False})
	refs_by_type = defaultdict(dict)
	for row in rows:
		day = getdate(row.communication_date).isoformat()
		entry = days[day]
		entry["date"] = day
		entry["total"] += 1
		entry["by_type"][row.reference_doctype] = entry["by_type"].get(row.reference_doctype, 0) + 1
		refs_by_type[row.reference_doctype][row.reference_name] = day

	if refs_by_type.get("Vital Signs") and frappe.has_permission("Vital Signs", "read"):
		meta = frappe.get_meta("Vital Signs")
		fields = [
			field
			for field in ("signs_date", "bp_systolic", "bp_diastolic", "temperature")
			if meta.has_field(field)
		]
		for optional in ("spo2", "sp_o2", "oxygen_saturation", "blood_oxygen_saturation"):
			if meta.has_field(optional):
				fields.append(optional)
				break
		for vital in frappe.get_list(
			"Vital Signs",
			filters={"name": ["in", list(refs_by_type["Vital Signs"])]},
			fields=["name", *fields],
			limit_page_length=0,
		):
			day = refs_by_type["Vital Signs"].get(vital.name)
			spo2 = next(
				(
					vital.get(key)
					for key in ("spo2", "sp_o2", "oxygen_saturation", "blood_oxygen_saturation")
					if vital.get(key) is not None
				),
				None,
			)
			if (
				flt(vital.get("bp_systolic")) >= 140
				or flt(vital.get("bp_diastolic")) >= 90
				or (_temperature_celsius(vital.get("temperature")) or 0) > 37.5
				or (spo2 is not None and flt(spo2) < 94)
			):
				if day in days:
					days[day]["abnormal"] = True

	if refs_by_type.get("Observation") and frappe.has_permission("Observation", "read"):
		for name in get_abnormal_observations(list(refs_by_type["Observation"])):
			day = refs_by_type["Observation"][name]
			if day in days:
				days[day]["abnormal"] = True
	return [days[key] for key in sorted(days)]


@frappe.whitelist()
def get_feed_for_dt(doctype: str, docname: str) -> list:
	frappe.has_permission(doctype, "read", docname, throw=True)
	result = frappe.get_list(
		"Patient Medical Record",
		fields=["name", "owner", "communication_date", "reference_doctype", "reference_name", "subject"],
		filters={"reference_doctype": doctype, "reference_name": docname},
		order_by="communication_date desc, creation desc",
	)
	for record in result:
		record.update(_reference_details(record))
		_set_summary_fields(record)
	_add_clinical_note_fields(result)
	return result


def _add_clinical_note_fields(records):
	note_records = [row for row in records if row.reference_doctype == "Clinical Note"]
	if not note_records:
		return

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
		filters={"name": ["in", [row.reference_name for row in note_records]]},
		fields=list(dict.fromkeys(["name", "owner", *fields])),
		limit_page_length=0,
	)
	previews = {note.name: _clinical_note_fields(note, fields) for note in notes}
	for row in note_records:
		row.subject = ""
		row.summary = ""
		row.summary_fields = previews.get(row.reference_name, [])


def _clinical_note_fields(note, fields):
	preview = []
	for fieldname, label in fields.items():
		value = note.get(fieldname)
		if fieldname == "practitioner":
			if value:
				value = (
					frappe.get_cached_value("Healthcare Practitioner", value, "practitioner_name") or value
				)
			elif "practitioner" in note and note.owner:
				label = "Recorded by"
				value = get_fullname(note.owner)
		if value:
			text = str(value)
			if fieldname == "note":
				text = re.sub(r"<br\b[^>]*>|</(?:div|li|p|tr)>", "\n", text, flags=re.IGNORECASE)
				text = unescape(strip_html_tags(text))
			if text := text.strip():
				preview.append({"label": label, "value": text})
	return preview


DEFAULT_DOCUMENT_TYPE_COLORS = {
	"Patient Encounter": "Sky",
	"Clinical Note": "Slate",
	"Vital Signs": "Emerald",
	"Observation": "Amber",
	"Clinical Procedure": "Indigo",
	"Lab Test": "Teal",
	"Therapy Session": "Violet",
	"Inpatient Medication Order": "Rose",
	"Discharge Summary": "Slate",
}


@frappe.whitelist()
def get_document_type_colors() -> dict:
	settings = frappe.get_single("Patient History Settings")
	return {
		entry.document_type: entry.color.lower()
		for entry in [*settings.standard_doctypes, *settings.custom_doctypes]
		if entry.color
	}


@frappe.whitelist()
def get_patient_history_doctypes():
	document_types = []
	settings = frappe.get_single("Patient History Settings")
	for entry in settings.standard_doctypes:
		document_types.append(entry.document_type)
	for entry in settings.custom_doctypes:
		document_types.append(entry.document_type)
	return document_types
