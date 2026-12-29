# Copyright (c) 2026, earthians Health Informatics Pvt. Ltd. and contributors
# For license information, please see license.txt

import json
import re
from collections import defaultdict
from html import unescape

import frappe
from frappe import _
from frappe.utils import flt, get_datetime

from healthcare.healthcare.api.nursing_common import has_value
from healthcare.healthcare.doctype.observation.observation import (
	NUMERIC_DATA_TYPES,
	SHORTHAND_CONDITION,
	band_boundary_distance,
	condition_threshold,
	get_result_display,
	match_reference_band,
	reference_applies_to_patient,
	reference_matches_age,
)

OBSERVATION_FIELDS = [
	"name",
	"parent_observation",
	"observation_template",
	"preferred_display_name",
	"observation_idx",
	"observation_category",
	"patient",
	"gender",
	"days",
	"docstatus",
	"status",
	"has_component",
	"permitted_data_type",
	"permitted_unit",
	"result",
	"reference",
	"note",
	"result_interpretation",
	"method",
	"observation_method",
	"sample",
	"sample_type",
	"specimen",
	"sample_collection_time",
	"reference_doctype",
	"reference_docname",
	"time_of_result",
	"posting_date",
]

ABNORMAL_CATEGORIES = ("high", "low", "borderline", "abnormal")

INVALID_STATUSES = ["Cancelled", "Entered in Error"]

COMPARED_RESULT = re.compile(r"^\s*(<=|>=|<|>)?\s*([+-]?(?:\d[\d,]*(?:\.\d*)?|\.\d+))\s*$")

BAND_WORDING = (
	("abnormal", r"\babnormal"),
	("borderline", r"\bborder|\bnear\b|\bequivocal|\bintermediate|\b(high|low)[ -]normal"),
	("normal", r"\b(low|no|minimal)[ -]risk\b"),
	("high", r"\bhigh|\babove\b|\belevated|\bincreased|\braised"),
	("low", r"\blow|\bbelow\b|\bdecreased|\bdeficien"),
	("normal", r"\bnormal|\bdesirable|\boptimal|\bnegative|\bno(n|t)?[ -]?reactive"),
	("normal", r"\babsent|\bnot (detected|present)"),
	("abnormal", r"\bpositive|\breactive|\bdetected|\bpresent"),
)


def get_observation_results(names):
	if not names:
		return {}

	roots = frappe.get_list(
		"Observation",
		filters={"name": ["in", list(set(names))]},
		fields=OBSERVATION_FIELDS,
		limit_page_length=0,
	)
	children = _get_components(roots)
	observations = roots + [child for rows in children.values() for child in rows]
	context = _get_context(roots, observations)

	return {root.name: _build_root(root, children, context) for root in roots}


def get_abnormal_observations(names):
	if not names:
		return set()

	roots = frappe.get_list(
		"Observation",
		filters={"name": ["in", list(set(names))]},
		fields=OBSERVATION_FIELDS,
		limit_page_length=0,
	)
	children = _get_components(roots)
	return {root.name for root in roots if any(_is_abnormal(leaf) for leaf in _get_leaves(root, children))}


def _is_abnormal(row):
	if row.status in INVALID_STATUSES:
		return False
	bands = _get_bands(row)
	return get_result_category(row, bands, _get_normal_band(bands))[0] in ABNORMAL_CATEGORIES


def _get_components(roots):
	children = defaultdict(list)
	expanded = set()
	level = list({root.name for root in roots})
	while level:
		expanded.update(level)
		rows = frappe.get_list(
			"Observation",
			filters={
				"parent_observation": ["in", level],
				"status": ["not in", INVALID_STATUSES],
				"docstatus": ["!=", 2],
			},
			fields=OBSERVATION_FIELDS,
			order_by="observation_idx asc, creation asc",
			limit_page_length=0,
		)
		for row in rows:
			children[row.parent_observation].append(row)
		level = list({row.name for row in rows} - expanded)

	return children


def _get_context(roots, observations):
	templates = {row.observation_template for row in observations if row.observation_template}
	return frappe._dict(
		templates={
			row.name: row
			for row in _get_rows(
				"Observation Template", templates, ["name", "observation", "preferred_display_name"]
			)
		},
		calculated={
			(row.parent, row.observation_template)
			for row in frappe.get_all(
				"Observation Component",
				filters={"parent": ["in", list(templates)], "based_on_formula": 1},
				fields=["parent", "observation_template"],
			)
		}
		if templates
		else set(),
		methods={
			row.name: row.display
			for row in _get_rows(
				"Code Value", {row.observation_method for row in observations}, ["name", "display"]
			)
		},
		received={
			row.name: row.received_time
			for row in _get_rows(
				"Specimen", {row.specimen for row in observations}, ["name", "received_time"]
			)
		},
		collections={row.name: row for row in _get_collections(observations)},
		approvers=_get_approvers(roots),
		earlier=_get_earlier_results(observations),
	)


def _get_collections(observations):
	if not frappe.has_permission("Sample Collection", "read"):
		return []
	return _get_rows(
		"Sample Collection",
		{row.reference_docname for row in observations if row.reference_doctype == "Sample Collection"},
		["name", "collected_time", "sample_details"],
		frappe.get_list,
	)


def _get_rows(doctype, names, fields, query=frappe.get_all):
	names = [name for name in names if name]
	if not names:
		return []
	return query(doctype, filters={"name": ["in", names]}, fields=fields, limit_page_length=0)


def _get_approvers(roots):
	names = [root.name for root in roots if root.status == "Approved"]
	if not names:
		return {}

	users = {}
	for version in frappe.get_all(
		"Version",
		filters={
			"ref_doctype": "Observation",
			"docname": ["in", names],
			"data": ["like", '%"Approved"%'],
		},
		fields=["docname", "owner", "data"],
		order_by="creation asc",
	):
		changed = json.loads(version.data or "{}").get("changed") or []
		if any(row[0] == "status" and row[2] == "Approved" for row in changed):
			users[version.docname] = version.owner

	full_names = {
		row.name: row.full_name for row in _get_rows("User", set(users.values()), ["name", "full_name"])
	}
	return {name: full_names.get(user) or user for name, user in users.items()}


def _get_earlier_results(observations):
	tests = [row for row in observations if _has_comparable_result(row)]
	if not tests:
		return {}

	earlier = defaultdict(list)
	for row in frappe.get_list(
		"Observation",
		filters={
			"patient": ["in", list({row.patient for row in tests})],
			"observation_template": ["in", list({row.observation_template for row in tests})],
			"docstatus": 1,
			"status": ["not in", ["Cancelled", "Entered in Error"]],
			"result": ["is", "set"],
		},
		fields=[
			"name",
			"patient",
			"observation_template",
			"observation_category",
			"permitted_data_type",
			"permitted_unit",
			"result",
			"time_of_result",
			"posting_date",
		],
		limit_page_length=0,
	):
		if _has_comparable_result(row) and _result_time(row):
			earlier[(row.patient, row.observation_template)].append(row)

	for rows in earlier.values():
		rows.sort(key=_result_time, reverse=True)
	return earlier


def _has_comparable_result(row):
	return (
		has_value(row.result)
		and row.observation_template
		and row.permitted_data_type != "Attach"
		and row.observation_category != "Imaging"
	)


def _result_time(row):
	value = row.time_of_result or row.posting_date
	return get_datetime(value) if value else None


def _build_root(root, children, context):
	tree = _build_node(root, children, context, None, 1)
	leaves = [row for row in _get_leaves(root, children) if has_value(row.result)]
	samples = _get_leaves(root, children)

	collected = [value for value in (_collected_time(row, context) for row in [root, *samples]) if value]
	reported = [row.time_of_result for row in leaves if row.time_of_result]
	details = [
		context.collections[row.reference_docname].sample_details
		for row in samples
		if row.reference_docname in context.collections
	]
	previous = [row["date"] for row in _get_previous_values(tree)]

	tree.update(
		{
			"sample": ", ".join(_unique(row.sample_type or row.sample for row in samples)),
			"sample_details": "\n".join(_unique(details)),
			"collected_on": str(min(collected)) if collected else None,
			"result_date": str(max(reported)) if reported else None,
			"status": _get_tree_status(root, samples),
			"approved_by": context.approvers.get(root.name),
			"previous_date": max(previous) if previous else None,
		}
	)
	return tree


def _build_node(row, children, context, parent_template, level):
	template = context.templates.get(row.observation_template) or frappe._dict()
	node = {
		"name": row.name,
		"label": row.preferred_display_name
		or template.preferred_display_name
		or template.observation
		or row.observation_template
		or row.name,
		"level": level,
		"status": row.status,
		"note": row.note,
		"interpretation": row.result_interpretation,
		"has_component": bool(row.has_component or children.get(row.name)),
	}
	if node["has_component"]:
		node["children"] = [
			_build_node(
				child,
				children,
				context,
				row.observation_template,
				level + 1 if child.has_component or children.get(child.name) else level,
			)
			for child in children.get(row.name, [])
		]
		return node

	bands = _get_bands(row)
	normal = _get_normal_band(bands)
	category, wording = get_result_category(row, bands, normal)
	method = row.method or context.methods.get(row.observation_method)
	if not method and (parent_template, row.observation_template) in context.calculated:
		method = _("Calculated")

	node.update(
		{
			"result": get_result_display(row) if has_value(row.result) else None,
			"data_type": row.permitted_data_type,
			"category": row.observation_category,
			"unit": row.permitted_unit,
			"flag": category,
			"flag_text": wording,
			"range": _get_range(row, normal),
			"previous": _get_previous(row, context),
			"method": method,
		}
	)
	return node


def _get_leaves(row, children):
	if not (row.has_component or children.get(row.name)):
		return [row]
	return [leaf for child in children.get(row.name, []) for leaf in _get_leaves(child, children)]


def _unique(values):
	return list(dict.fromkeys(value.strip() for value in values if value and value.strip()))


def _collected_time(row, context):
	collection = context.collections.get(row.reference_docname)
	return (
		row.sample_collection_time
		or (collection and collection.collected_time)
		or context.received.get(row.specimen)
	)


def _get_tree_status(root, leaves):
	if root.status == "Approved" or not root.has_component:
		return root.status
	if any(leaf.status == "Approved" for leaf in leaves):
		return "Partially Approved"
	return root.status


def _get_previous_values(node):
	if node.get("previous"):
		yield node["previous"]
	for child in node.get("children", []):
		yield from _get_previous_values(child)


def _get_previous(row, context):
	current = _result_time(row)
	if not _has_comparable_result(row) or not current:
		return None

	previous = next(
		(
			earlier
			for earlier in context.earlier.get((row.patient, row.observation_template), [])
			if earlier.name != row.name and _result_time(earlier) < current
		),
		None,
	)
	if not previous:
		return None

	return {
		"name": previous.name,
		"result": get_result_display(previous),
		"unit": previous.permitted_unit,
		"date": str(_result_time(previous)),
		"change": _get_change(row, previous),
	}


def _get_change(row, previous):
	if row.permitted_unit != previous.permitted_unit:
		return None
	(operator, value), (previous_operator, previous_value) = (
		parse_number(row.result),
		parse_number(previous.result),
	)
	if operator or previous_operator or value is None or previous_value is None:
		return None
	if value == previous_value:
		return "same"
	return "up" if value > previous_value else "down"


def parse_number(result):
	match = COMPARED_RESULT.match(str(result or ""))
	if not match:
		return None, None
	return match.group(1), flt(match.group(2).replace(",", ""))


def _get_bands(row):
	if not row.observation_template:
		return []
	template = frappe.get_cached_doc("Observation Template", row.observation_template)
	return [
		band
		for band in template.observation_reference_range
		if reference_applies_to_patient(band, row) and reference_matches_age(band, row)
	]


def _get_band_wording(band):
	if band.short_interpretation:
		return band.short_interpretation
	if not band.reference_type:
		return ""
	return frappe.get_cached_value("Code Value", band.reference_type, "display") or ""


def classify_wording(wording):
	wording = (wording or "").lower()
	return next((category for category, pattern in BAND_WORDING if re.search(pattern, wording)), None)


def _get_normal_band(bands):
	for band in bands:
		if classify_wording(_get_band_wording(band)) == "normal":
			return band
	lone = bands[0] if len(bands) == 1 else None
	if lone and not _get_band_wording(lone) and (_is_range(lone) or not lone.show_indicator_on_report):
		return lone


def _get_bounds(band):
	if not band:
		return None, None
	if band.conditions:
		threshold = condition_threshold(band.conditions)
		if threshold is None:
			return None, None
		operator = SHORTHAND_CONDITION.match(band.conditions).group(1)
		if operator in ("<", "<="):
			return None, threshold
		if operator in (">", ">="):
			return threshold, None
		return None, None
	return tuple(
		parse_number(bound)[1] if has_value(bound) else None
		for bound in (band.reference_from, band.reference_to)
	)


def _get_limits(band):
	low, high = _get_bounds(band)
	operator = None
	if band and band.conditions and (low is not None or high is not None):
		operator = SHORTHAND_CONDITION.match(band.conditions).group(1)
	return low, operator != ">", high, operator != "<"


def _is_above(value, high, high_inclusive, strict=False):
	return high is not None and (value > high or (value == high and (strict or not high_inclusive)))


def _is_below(value, low, low_inclusive, strict=False):
	return low is not None and (value < low or (value == low and (strict or not low_inclusive)))


def get_result_category(row, bands, normal):
	if not has_value(row.result) or not bands:
		return None, None

	limits = _get_limits(normal)
	low, low_inclusive, high, high_inclusive = limits
	operator, value = parse_number(row.result)
	if row.permitted_data_type in NUMERIC_DATA_TYPES:
		if value is None:
			return None, None
		if operator:
			return _categorise_limit(operator, value, limits), None

	numeric = row.permitted_data_type in NUMERIC_DATA_TYPES
	doc = frappe._dict(row, result=str(value) if numeric and value is not None else row.result)
	matched = match_reference_band(doc, bands)
	nearest = False
	if not matched and value is not None:
		matched = _get_nearest_band(bands, normal, value)
		nearest = bool(matched)

	wording = _get_band_wording(matched) if matched else ""
	category = classify_wording(wording)
	if matched and matched == normal:
		return "normal", matched.short_interpretation
	if category in ("normal", "borderline") and not nearest:
		return category, wording

	if value is not None:
		if _is_above(value, high, high_inclusive):
			return "high", wording
		if _is_below(value, low, low_inclusive):
			return "low", wording
	if category:
		return category, wording
	if matched and matched != normal and matched.show_indicator_on_report:
		return "abnormal", wording or None
	if not matched and normal and (value is None or not numeric) and row.permitted_data_type != "Text":
		return "abnormal", None
	if numeric and value is not None and _is_evaluable(normal):
		return "abnormal", wording or None
	return None, wording or None


def _is_evaluable(band):
	return bool(band) and (
		has_value(band.conditions) or has_value(band.reference_from) or has_value(band.reference_to)
	)


def _is_range(band):
	return _is_evaluable(band) or any(
		has_value(band.get(field))
		for field in ("from_duration", "to_duration", "from_datetime", "to_datetime")
	)


def _categorise_limit(operator, value, limits):
	low, low_inclusive, high, high_inclusive = limits
	strict = operator in ("<", ">")
	if operator.startswith("<"):
		if _is_below(value, low, low_inclusive, strict):
			return "low"
		if (
			low is None
			and high is not None
			and (value < high or (value == high and (strict or high_inclusive)))
		):
			return "normal"
	else:
		if _is_above(value, high, high_inclusive, strict):
			return "high"
		if high is None and low is not None and (value > low or (value == low and (strict or low_inclusive))):
			return "normal"


def _get_nearest_band(bands, normal, value):
	distances = [(band_boundary_distance(band, value), index) for index, band in enumerate(bands)]
	distances = [row for row in distances if row[0] is not None]
	if len(distances) < 2:
		return None
	nearest = bands[min(distances)[1]]
	return None if nearest == normal else nearest


def _get_range(row, normal):
	low, high = _get_bounds(normal)
	return {
		"text": _get_range_text(normal) or _clean_reference(row.reference),
		"low": low,
		"high": high,
		"all": _clean_reference(row.reference),
	}


def _get_range_text(band):
	if not band:
		return ""
	if band.conditions:
		return band.conditions.strip()
	has_from, has_to = has_value(band.reference_from), has_value(band.reference_to)
	if has_from and has_to:
		return f"{band.reference_from}–{band.reference_to}"
	if has_from:
		return f"≥{band.reference_from}"
	if has_to:
		return f"≤{band.reference_to}"
	return band.options or band.boolean_value or band.ratio or band.reference_text or ""


def _clean_reference(reference):
	lines = re.split(r"(?i)<br\s*/?>", unescape(reference or ""))
	return "; ".join(line.strip() for line in lines if line.strip())
