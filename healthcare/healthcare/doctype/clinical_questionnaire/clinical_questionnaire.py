import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cstr, evaluate_filters

from healthcare.healthcare.doctype.clinical_questionnaire.clinical_questionnaire_scoring import (
	validate_score_groups,
)


class ClinicalQuestionnaire(Document):
	def validate(self):
		self.set_missing_link_ids()
		self.validate_unique_link_ids()
		self.validate_answer_options()
		self.validate_questions_have_options()
		self.validate_answer_codes()
		self.validate_applies_to()
		validate_score_groups(self)
		self.validate_questions_unchanged_once_answered()

	def set_missing_link_ids(self):
		for item in self.items:
			item.link_id = (item.link_id or "").strip() or str(item.idx)

	def validate_unique_link_ids(self):
		seen = set()
		for item in self.items:
			if item.link_id in seen:
				frappe.throw(_("Row #{0}: Question ID {1} is used twice").format(item.idx, item.link_id))
			seen.add(item.link_id)

	def validate_answer_options(self):
		questions = self.get_questions()
		seen = set()
		for option in self.answer_options:
			if (option.link_id, option.display) in seen:
				frappe.throw(
					_("Answer Options row #{0}: {1} is already an answer to question {2}").format(
						option.idx, frappe.bold(option.display), option.link_id
					)
				)
			seen.add((option.link_id, option.display))
			if option.link_id not in questions:
				frappe.throw(
					_("Answer Options row #{0}: there is no question {1}").format(option.idx, option.link_id)
				)

	def validate_questions_have_options(self):
		answered = {option.link_id for option in self.answer_options}
		for item in self.items:
			if item.link_id not in answered:
				frappe.throw(
					_("Row #{0}: Add answer options for question {1}").format(item.idx, item.link_id)
				)

	def validate_applies_to(self):
		for row in self.applies_to:
			if not get_patient_field(row.document_type):
				frappe.throw(
					_(
						"Applies To: {0} has no Patient, so its forms cannot answer a clinical questionnaire"
					).format(frappe.bold(row.document_type))
				)
			row.filters_summary = summarise_filters(row.document_type, read_filters(row))

	def validate_questions_unchanged_once_answered(self):
		"""Responses keep the questions they were answered with, so answered questions are frozen."""
		before = self.get_doc_before_save()
		if not before or question_content(before) == question_content(self):
			return
		if frappe.db.exists("Clinical Questionnaire Response", {"clinical_questionnaire": self.name}):
			frappe.throw(
				_(
					"Clinical Questionnaire {0} has responses, so its questions, answers and score groups cannot change. Duplicate it instead."
				).format(frappe.bold(self.name))
			)

	def applies_to_document(self, doc) -> bool:
		return any(
			row.document_type == doc.doctype and evaluate_filters(doc, read_filters(row))
			for row in self.applies_to
		)

	def validate_answer_codes(self):
		codes = {option.code for option in self.answer_options if option.code}
		if not codes:
			return
		if not self.answer_code_system:
			frappe.throw(_("Set the Answer Code System of the answers' codes"))
		valid = set(
			frappe.get_all(
				"Code Value",
				filters={"name": ["in", list(codes)], "code_system": self.answer_code_system},
				pluck="name",
			)
		)
		for option in self.answer_options:
			if option.code and option.code not in valid:
				frappe.throw(
					_("Answer Options row #{0}: code {1} is not in {2}").format(
						option.idx, frappe.bold(option.code), self.answer_code_system
					)
				)

	def get_questions(self) -> dict:
		return {item.link_id: item for item in self.items}

	def get_options(self, link_id: str) -> dict:
		return {option.display: option for option in self.answer_options if option.link_id == link_id}


def get_patient_field(doctype: str) -> str | None:
	if doctype == "Patient":
		return "name"
	patient = frappe.get_meta(doctype).get_field("patient")
	return "patient" if patient and patient.options == "Patient" else None


def question_content(clinical_questionnaire) -> tuple:
	"""What answered responses depend on. Alerts are left out: they only flag responses submitted later."""
	questions = [(q.link_id, q.text, q.required, q.group_label, q.code) for q in clinical_questionnaire.items]
	options = [
		(o.link_id, o.display, o.code, o.score_group, o.score) for o in clinical_questionnaire.answer_options
	]
	scores = [(row.score_group, row.observation_template) for row in clinical_questionnaire.scores]
	return clinical_questionnaire.answer_code_system, questions, options, scores


def read_filters(row) -> list:
	filters = frappe.parse_json(row.filters) if row.filters else []
	if not isinstance(filters, list):
		frappe.throw(_("Applies To row #{0}: Filters must be a list").format(row.idx))
	meta = frappe.get_meta(row.document_type)
	for condition in filters:
		if len(condition) < 4 or condition[0] != row.document_type or not meta.has_field(condition[1]):
			frappe.throw(
				_("Applies To row #{0}: filter on {1} is not a field of {2}").format(
					row.idx, frappe.bold(condition[1] if len(condition) > 1 else condition), row.document_type
				)
			)
	return [condition[:4] for condition in filters]


def summarise_filters(doctype: str, filters: list) -> str:
	meta = frappe.get_meta(doctype)
	return f" {_('and')} ".join(
		f"{_(meta.get_label(fieldname))} {operator} {format_filter_value(value)}"
		for _doctype, fieldname, operator, value in filters
	)


def format_filter_value(value) -> str:
	if isinstance(value, list):
		return ", ".join(cstr(item) for item in value)
	return cstr(value)


@frappe.whitelist(methods=["GET"])
def get_clinical_questionnaires_for(doctype: str, name: str) -> list[str]:
	doc = frappe.get_doc(doctype, name)
	doc.check_permission("read")
	if not frappe.has_permission("Clinical Questionnaire Response", "create"):
		return []
	return sorted(
		{row.parent for row in get_active_applies_to(doctype) if evaluate_filters(doc, read_filters(row))}
	)


def get_active_applies_to(doctype: str | None = None) -> list:
	clinical_questionnaire = frappe.qb.DocType("Clinical Questionnaire")
	applies_to = frappe.qb.DocType("Clinical Questionnaire Applies To")
	query = (
		frappe.qb.from_(applies_to)
		.join(clinical_questionnaire)
		.on(clinical_questionnaire.name == applies_to.parent)
		.select(applies_to.parent, applies_to.idx, applies_to.document_type, applies_to.filters)
		.where(
			(clinical_questionnaire.status == "Active") & (applies_to.parenttype == "Clinical Questionnaire")
		)
	)
	if doctype:
		query = query.where(applies_to.document_type == doctype)
	return query.run(as_dict=True)


@frappe.whitelist(methods=["GET"])
def get_clinical_questionnaire_doctypes() -> list[str]:
	if not frappe.has_permission("Clinical Questionnaire Response", "create"):
		return []
	return sorted({row.document_type for row in get_active_applies_to()})


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_applicable_doctypes(
	doctype: str, txt: str, searchfield: str, start: int, page_len: int, filters: dict | None = None
):
	frappe.has_permission("Clinical Questionnaire", "write", throw=True)
	modules = frappe.get_all("Module Def", filters={"app_name": "healthcare"}, pluck="name")
	doctypes = frappe.qb.DocType("DocType")
	fields = frappe.qb.DocType("DocField")
	with_patient = (
		frappe.qb.from_(fields)
		.select(fields.parent)
		.where(
			(fields.fieldname == "patient") & (fields.options == "Patient") & (fields.parenttype == "DocType")
		)
	)
	return (
		frappe.qb.from_(doctypes)
		.select(doctypes.name)
		.where(
			doctypes.module.isin(modules)
			& (doctypes.istable == 0)
			& (doctypes.issingle == 0)
			& doctypes.name.like(f"%{txt}%")
			& ((doctypes.name == "Patient") | doctypes.name.isin(with_patient))
		)
		.orderby(doctypes.name)
		.limit(page_len)
		.offset(start)
	).run()
