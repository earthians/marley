import frappe
from frappe import _

from healthcare.healthcare.doctype.observation.observation import NUMERIC_DATA_TYPES


def get_group_questions(clinical_questionnaire) -> dict[str, set]:
	groups = {}
	for option in clinical_questionnaire.answer_options:
		if option.score_group:
			groups.setdefault(option.score_group, set()).add(option.link_id)
	return groups


def validate_score_groups(clinical_questionnaire):
	declared = validate_declared_groups(clinical_questionnaire)
	for option in clinical_questionnaire.answer_options:
		if option.score_group and option.score_group not in declared:
			frappe.throw(
				_("Answer Options row #{0}: {1} is not one of the Score Groups").format(
					option.idx, frappe.bold(option.score_group)
				)
			)


def validate_declared_groups(clinical_questionnaire) -> set:
	scored = get_group_questions(clinical_questionnaire)
	declared = set()
	for row in clinical_questionnaire.scores:
		if row.score_group in declared:
			frappe.throw(
				_("Score Groups row #{0}: {1} is listed twice").format(row.idx, frappe.bold(row.score_group))
			)
		if row.score_group not in scored:
			frappe.throw(
				_("Score Groups row #{0}: no answer scores the group {1}").format(
					row.idx, frappe.bold(row.score_group)
				)
			)
		if row.observation_template:
			validate_numeric_template(row)
		declared.add(row.score_group)
	return declared


def validate_numeric_template(row):
	template = frappe.db.get_value(
		"Observation Template",
		row.observation_template,
		["permitted_data_type", "consume_stock"],
		as_dict=True,
	)
	if template.permitted_data_type not in NUMERIC_DATA_TYPES:
		frappe.throw(
			_("Score Groups row #{0}: Observation Template {1} must take a number, not {2}").format(
				row.idx,
				frappe.bold(row.observation_template),
				template.permitted_data_type or _("nothing"),
			)
		)
	if template.consume_stock:
		frappe.throw(
			_(
				"Score Groups row #{0}: Observation Template {1} consumes stock, which a score cannot issue"
			).format(row.idx, frappe.bold(row.observation_template))
		)


def record_score_observations(response, clinical_questionnaire):
	answered = {row.link_id for row in response.items if row.answer}
	groups = get_group_questions(clinical_questionnaire)
	templates = {
		row.score_group: row.observation_template
		for row in clinical_questionnaire.scores
		if row.observation_template
	}
	for score in response.scores:
		template = templates.get(score.score_group)
		if template and groups[score.score_group] <= answered:
			score.db_set("observation", make_observation(response, template, score.score))


def make_observation(response, template: str, total: float) -> str:
	template_doc = frappe.get_cached_doc("Observation Template", template)
	observation = frappe.get_doc(
		{
			"doctype": "Observation",
			"observation_template": template,
			"observation_category": template_doc.observation_category,
			"permitted_data_type": template_doc.permitted_data_type,
			"patient": response.patient,
			"company": response.company,
			"healthcare_practitioner": response.practitioner,
			"reference_doctype": response.doctype,
			"reference_docname": response.name,
			"posting_date": frappe.utils.getdate(response.authored),
			"time_of_result": response.authored,
			"result": frappe.utils.cstr(int(total) if total == int(total) else total),
			"consume_stock": 0,
		}
	)
	# A derived record of the response the user just submitted; they need not have Observation access.
	observation.flags.ignore_permissions = True
	observation.insert()
	# A template changed after the questionnaire was saved may list consumables; a score issues none.
	observation.set("consumables", [])
	# An Observation is approved by submitting it, which also adds it to the patient history.
	observation.status = "Approved"
	observation.submit()
	return observation.name


def cancel_score_observations(response):
	for score in response.scores:
		if score.observation and frappe.db.get_value("Observation", score.observation, "docstatus") == 1:
			observation = frappe.get_doc("Observation", score.observation)
			observation.flags.ignore_permissions = True
			observation.cancel()
