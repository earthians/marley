import frappe
from frappe import get_file_json

SEED_FILE = (
	"healthcare",
	"healthcare",
	"doctype",
	"clinical_questionnaire",
	"clinical_questionnaire_seed.json",
)
LOINC = "LOINC"


def create_clinical_questionnaires():
	seed = get_file_json(frappe.get_app_path(*SEED_FILE))
	has_loinc = frappe.db.exists("Code System", LOINC)
	if has_loinc:
		for answer in seed["answer_codes"]:
			get_loinc_code_value(answer["code"], answer["display"])
	for template in seed["observation_templates"]:
		create_score_template(template, has_loinc)
	for record in seed["clinical_questionnaires"]:
		if not frappe.db.exists("Clinical Questionnaire", record["title"]):
			frappe.get_doc(
				{
					"doctype": "Clinical Questionnaire",
					"status": "Active",
					**with_answer_codes(record, has_loinc),
				}
			).insert()


def create_score_template(template: dict, has_loinc: bool):
	if frappe.db.exists("Observation Template", template["observation"]):
		return
	doc = frappe.get_doc(
		{
			"doctype": "Observation Template",
			"observation": template["observation"],
			"abbr": get_unused_abbreviation(template["abbr"]),
			"observation_category": "Survey",
			"permitted_data_type": "Numeric",
			"observation_reference_range": [make_reference_range(band) for band in template["ranges"]],
		}
	)
	if has_loinc:
		doc.append("codification_table", make_loinc_codification(template))
	doc.insert()


def get_unused_abbreviation(abbr: str) -> str:
	candidate, count = abbr, 1
	while frappe.db.exists("Observation Template", {"abbr": candidate}):
		count += 1
		candidate = f"{abbr}{count}"
	return candidate


def make_reference_range(band: dict) -> dict:
	return {
		"permitted_data_type": "Numeric",
		"applies_to": "All",
		"age": "All",
		"reference_from": str(band["from"]),
		"reference_to": str(band["to"]),
		"short_interpretation": band["interpretation"],
		"show_indicator_on_report": 1,
		"indicator_color": band["color"],
	}


def make_loinc_codification(template: dict) -> dict:
	code_value = get_loinc_code_value(template["loinc"], template["display"])
	return {
		"code_system": LOINC,
		"code_value": code_value,
		"code": template["loinc"],
		"display": template["display"],
	}


def with_answer_codes(record: dict, has_loinc: bool) -> dict:
	if not record.get("answer_code_system"):
		return record
	options = [with_answer_code(option, has_loinc) for option in record["answer_options"]]
	return {**record, "answer_options": options, "answer_code_system": LOINC if has_loinc else None}


def with_answer_code(option: dict, has_loinc: bool) -> dict:
	if not option.get("code"):
		return option
	code = get_loinc_code_value(option["code"], option["display"]) if has_loinc else None
	return {**option, "code": code}


def get_loinc_code_value(code: str, display: str) -> str:
	name = frappe.db.get_value("Code Value", {"code_system": LOINC, "code_value": code})
	if name:
		return name
	return (
		frappe.get_doc(
			{"doctype": "Code Value", "code_system": LOINC, "code_value": code, "display": display}
		)
		.insert()
		.name
	)
