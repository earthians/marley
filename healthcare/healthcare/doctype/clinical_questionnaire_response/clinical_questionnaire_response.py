import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cstr

import erpnext

from healthcare.healthcare.doctype.clinical_questionnaire.clinical_questionnaire import get_patient_field
from healthcare.healthcare.doctype.clinical_questionnaire.clinical_questionnaire_scoring import (
	cancel_score_observations,
	record_score_observations,
)
from healthcare.healthcare.doctype.clinical_questionnaire_response.clinical_questionnaire_alert import (
	assign_alert_reviewers,
	close_alert_assignments,
)


class ClinicalQuestionnaireResponse(Document):
	def validate(self):
		self._clinical_questionnaire = frappe.get_doc("Clinical Questionnaire", self.clinical_questionnaire)
		self.validate_clinical_questionnaire_is_active()
		self.set_patient_from_reference()
		self.set_items()
		self.validate_answers()
		self.set_scores()
		self.set_company()

	def before_submit(self):
		self.validate_required_answers()

	def on_submit(self):
		if self.records_observations():
			record_score_observations(self, self._clinical_questionnaire)
		if self.has_alert:
			assign_alert_reviewers(self)

	def on_cancel(self):
		cancel_score_observations(self)
		close_alert_assignments(self)

	def validate_clinical_questionnaire_is_active(self):
		if self._clinical_questionnaire.status != "Active":
			frappe.throw(
				_("Clinical Questionnaire {0} is not Active").format(frappe.bold(self.clinical_questionnaire))
			)

	def set_patient_from_reference(self):
		if not (self.reference_doctype and self.reference_name):
			return
		reference = frappe.get_doc(self.reference_doctype, self.reference_name)
		reference.check_permission("read")
		if not self._clinical_questionnaire.applies_to_document(reference):
			frappe.throw(
				_("Clinical Questionnaire {0} does not apply to {1} {2}").format(
					frappe.bold(self.clinical_questionnaire), _(self.reference_doctype), self.reference_name
				)
			)
		self.patient = reference.get(get_patient_field(self.reference_doctype))
		self.company = reference.get("company") or self.company
		self.practitioner = self.practitioner or get_practitioner(reference)
		if not self.patient:
			frappe.throw(_("{0} {1} has no Patient").format(_(self.reference_doctype), self.reference_name))

	def set_items(self):
		answers = {row.link_id: (row.answer or "").strip() for row in self.items}
		self.set("items", [])
		for question in self._clinical_questionnaire.items:
			self.append("items", self.make_item(question, answers.get(question.link_id)))

	def make_item(self, question, answer: str | None) -> dict:
		return {
			"link_id": question.link_id,
			"group_label": question.group_label,
			"question": question.text,
			"required": question.required,
			"answer": answer or None,
		}

	def validate_answers(self):
		for row in self.items:
			if row.answer:
				self.set_choice(row)

	def set_choice(self, row):
		option = self._clinical_questionnaire.get_options(row.link_id).get(row.answer)
		if not option:
			frappe.throw(
				_("Row #{0}: {1} is not one of the answers to {2}").format(
					row.idx, frappe.bold(row.answer), frappe.bold(row.question)
				)
			)
		row.answer_code = option.code
		row.score_group = option.score_group
		row.score = option.score
		row.alert = option.alert

	def set_scores(self):
		# Declared groups start at zero, so a group where no chosen answer scores still totals 0.
		totals = {row.score_group: 0 for row in self._clinical_questionnaire.scores}
		for row in self.items:
			if row.score_group:
				totals[row.score_group] += row.score or 0
		self.set("scores", [{"score_group": group, "score": total} for group, total in totals.items()])
		self.has_alert = int(any(row.alert for row in self.items))

	def records_observations(self) -> bool:
		return any(row.observation_template for row in self._clinical_questionnaire.scores)

	def set_company(self):
		self.company = self.company or erpnext.get_default_company()
		if not self.company and self.records_observations():
			frappe.throw(_("Set a Company, so the scores can be recorded as Observations"))

	def get_alerts(self) -> list[str]:
		return [row.question for row in self.items if row.alert]

	def validate_required_answers(self):
		missing = [row.question for row in self.items if row.required and not row.answer]
		if missing:
			frappe.throw(
				_("Answer the required questions: {0}").format(
					", ".join(frappe.bold(text) for text in missing)
				)
			)


@frappe.whitelist(methods=["POST"])
def submit_response(
	clinical_questionnaire: str,
	reference_doctype: str,
	reference_name: str,
	answers: str | dict,
	company: str | None = None,
) -> dict:
	"""`answers` maps Question ID to answer. `company` is used only when the reference has none."""
	answers = frappe.parse_json(answers)
	if not isinstance(answers, dict):
		frappe.throw(_("Answers must map each Question ID to its answer"))
	response = frappe.get_doc(
		{
			"doctype": "Clinical Questionnaire Response",
			"clinical_questionnaire": clinical_questionnaire,
			"reference_doctype": reference_doctype,
			"reference_name": reference_name,
			"company": company,
			"items": [
				{"link_id": cstr(link_id), "answer": cstr(answer)} for link_id, answer in answers.items()
			],
		}
	)
	response.insert()
	response.submit()
	return {
		"name": response.name,
		"alerts": response.get_alerts(),
		"reviewers": get_assigned_reviewers(response),
		"scores": [get_score_summary(row) for row in response.scores],
	}


def get_practitioner(reference) -> str | None:
	for field in reference.meta.get_link_fields():
		if field.options == "Healthcare Practitioner" and reference.get(field.fieldname):
			return reference.get(field.fieldname)
	return None


def get_assigned_reviewers(response) -> list[str]:
	return frappe.get_all(
		"ToDo",
		filters={"reference_type": response.doctype, "reference_name": response.name, "status": "Open"},
		pluck="allocated_to",
	)


def get_score_summary(row) -> dict:
	flag = frappe.db.get_value("Observation", row.observation, "result_flag") if row.observation else None
	return {"score_group": row.score_group, "score": row.score, "observation": row.observation, "flag": flag}
