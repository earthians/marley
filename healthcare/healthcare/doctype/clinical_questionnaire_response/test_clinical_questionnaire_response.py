import frappe
from frappe.desk.notifications import get_open_count

from healthcare.healthcare.doctype.clinical_questionnaire_response.clinical_questionnaire_response import (
	get_practitioner,
	submit_response,
)
from healthcare.tests.factories.encounters import create_encounter
from healthcare.tests.utils import HealthcareTestSuite


def make_response(answers: dict, clinical_questionnaire: str = "_Test Clinical Questionnaire"):
	return frappe.get_doc(
		{
			"doctype": "Clinical Questionnaire Response",
			"clinical_questionnaire": clinical_questionnaire,
			"patient": "_Test Patient",
			"items": [{"link_id": link_id, "answer": answer} for link_id, answer in answers.items()],
		}
	)


SCORING_USER = "gp@marleyhealth.io"


def submit_scored(answers: dict) -> dict:
	return submit_response(
		"_Test Scored Clinical Questionnaire", "Patient", "_Test Patient", {"smoker": "No", **answers}
	)


def submit_with_practitioner(answers: dict):
	response = make_response({"smoker": "No", **answers}, "_Test Scored Clinical Questionnaire")
	response.practitioner = "_Test Clinical Questionnaire Practitioner"
	response.insert()
	response.submit()
	return response


def get_open_todos(response) -> dict:
	todos = frappe.get_all(
		"ToDo",
		filters={"reference_type": response.doctype, "reference_name": response.name, "status": "Open"},
		fields=["allocated_to", "priority"],
	)
	return {todo.allocated_to: todo.priority for todo in todos}


def get_link_counts(doctype: str, name: str) -> dict:
	links = get_open_count(doctype, name)["count"]["external_links_found"]
	return {link["doctype"]: link["count"] for link in links}


class TestClinicalQuestionnaireResponse(HealthcareTestSuite):
	def test_questions_come_from_the_clinical_questionnaire(self):
		response = make_response({"sleep": "Light"})
		response.items[0].question = "Changed by the client"
		response.insert()
		self.assertEqual([row.link_id for row in response.items][:3], ["frame", "sleep", "smoker"])
		self.assertEqual(response.items[1].question, "Sleep")
		self.assertEqual(response.items[1].answer, "Light")

	def test_answer_to_an_unknown_question_is_dropped(self):
		response = make_response({"unknown": "Yes"}).insert()
		self.assertNotIn("unknown", [row.link_id for row in response.items])

	def test_choice_sets_code_and_score(self):
		response = make_response({"frame": "Thin"}).insert()
		self.assertEqual(response.items[0].answer_code, "T-_Test Answer Codes")
		self.assertEqual(response.items[0].score_group, "_Test Air")
		self.assertEqual(response.items[0].score, 2)

	def test_scores_add_up_per_group(self):
		response = make_response({"frame": "Thin", "sleep": "Light"}).insert()
		self.assertEqual(
			[(row.score_group, row.score) for row in response.scores],
			[("_Test Air", 3), ("_Test Fire", 0), ("_Test Earth", 0)],
		)
		response.items[1].answer = "Sound"
		response.save()
		scores = {row.score_group: row.score for row in response.scores}
		self.assertEqual(scores, {"_Test Air": 2, "_Test Fire": 0, "_Test Earth": 1})

	def test_choice_outside_the_options_is_rejected(self):
		with self.assertRaisesRegex(frappe.ValidationError, "is not one of the answers to"):
			make_response({"frame": "Huge"}).insert()

	def test_submit_needs_required_answers(self):
		response = make_response({"frame": "Thin"}).insert()
		with self.assertRaisesRegex(frappe.ValidationError, "Answer the required questions: .*Smokes"):
			response.submit()
		response.reload()
		response.items[2].answer = "No"
		response.submit()
		response.cancel()
		self.assertEqual(response.docstatus, 2)

	def test_clinical_questionnaire_must_be_active(self):
		with self.assertRaisesRegex(frappe.ValidationError, "is not Active"):
			make_response({}, "_Test Draft Clinical Questionnaire").insert()

	def test_clinical_users_answer_and_others_cannot(self):
		for user in ("gp@marleyhealth.io", "nurse@marleyhealth.io"):
			with self.subTest(user=user):
				self.assertTrue(frappe.has_permission("Clinical Questionnaire Response", "submit", user=user))
		self.assertFalse(
			frappe.has_permission(
				"Clinical Questionnaire Response", "create", user="test_user@marleyhealth.io"
			)
		)

	def test_administrators_only_read_responses(self):
		user = "healthcare.admin@marleyhealth.io"
		self.assertTrue(frappe.has_permission("Clinical Questionnaire Response", "read", user=user))
		for permission in ("create", "write", "submit", "cancel"):
			with self.subTest(permission=permission):
				self.assertFalse(
					frappe.has_permission("Clinical Questionnaire Response", permission, user=user)
				)

	def test_patient_comes_from_the_reference(self):
		response = make_response({"frame": "Thin"})
		response.update({"reference_doctype": "Patient", "reference_name": "_Test Patient 1"})
		response.insert()
		self.assertEqual(response.patient, "_Test Patient 1")

	def test_reference_must_be_in_applies_to(self):
		response = make_response({})
		response.update({"reference_doctype": "User", "reference_name": "Administrator"})
		with self.assertRaisesRegex(frappe.ValidationError, "does not apply to"):
			response.insert()

	def test_submit_response_answers_in_one_step(self):
		result = submit_response(
			"_Test Clinical Questionnaire", "Patient", "_Test Patient", {"smoker": "No", "frame": "Thin"}
		)
		response = frappe.get_doc("Clinical Questionnaire Response", result["name"])
		self.assertEqual((response.docstatus, response.patient), (1, "_Test Patient"))
		self.assertEqual(response.scores[0].score, 2)

	def test_submit_response_needs_required_answers(self):
		with self.assertRaisesRegex(frappe.ValidationError, "Answer the required questions"):
			submit_response("_Test Clinical Questionnaire", "Patient", "_Test Patient", {"frame": "Thin"})

	def test_submit_response_needs_read_access_to_the_reference(self):
		nurse = "nurse@marleyhealth.io"
		self.start_without_user_permissions(nurse)
		frappe.get_doc(
			{"doctype": "User Permission", "user": nurse, "allow": "Patient", "for_value": "_Test Patient 0"}
		).insert()
		frappe.clear_cache(user=nurse)
		with self.set_user(nurse):
			with self.assertRaises(frappe.PermissionError):
				submit_response("_Test Clinical Questionnaire", "Patient", "_Test Patient", {"smoker": "No"})

	def test_submit_response_takes_answers_as_json(self):
		result = submit_response(
			"_Test Clinical Questionnaire", "Patient", "_Test Patient", '{"smoker": "Yes"}'
		)
		self.assertEqual(
			frappe.db.get_value("Clinical Questionnaire Response", result["name"], "docstatus"), 1
		)

	def test_submit_response_rejects_answers_that_are_not_a_mapping(self):
		with self.assertRaisesRegex(frappe.ValidationError, "Answers must map"):
			submit_response("_Test Clinical Questionnaire", "Patient", "_Test Patient", '["Yes"]')

	def test_company_of_the_reference_cannot_be_changed(self):
		clinical_questionnaire = frappe.copy_doc(
			frappe.get_doc("Clinical Questionnaire", "_Test Clinical Questionnaire")
		)
		clinical_questionnaire.title = "_Test Encounter Clinical Questionnaire"
		clinical_questionnaire.applies_to[0].document_type = "Patient Encounter"
		clinical_questionnaire.insert()
		encounter = create_encounter("_Test Patient", "_Test Clinical Questionnaire Practitioner")
		result = submit_response(
			clinical_questionnaire.name,
			"Patient Encounter",
			encounter.name,
			{"smoker": "No"},
			"_Test Company 2",
		)
		self.assertEqual(
			frappe.db.get_value("Clinical Questionnaire Response", result["name"], "company"), "_Test Company"
		)

	def test_company_is_chosen_when_the_reference_has_none(self):
		result = submit_response(
			"_Test Clinical Questionnaire", "Patient", "_Test Patient", {"smoker": "No"}, "_Test Company 2"
		)
		self.assertEqual(
			frappe.db.get_value("Clinical Questionnaire Response", result["name"], "company"),
			"_Test Company 2",
		)

	def test_chosen_company_needs_user_permission(self):
		nurse = "nurse@marleyhealth.io"
		self.start_without_user_permissions(nurse)
		frappe.get_doc(
			{"doctype": "User Permission", "user": nurse, "allow": "Company", "for_value": "_Test Company"}
		).insert()
		frappe.clear_cache(user=nurse)
		with self.set_user(nurse):
			submit_response(
				"_Test Clinical Questionnaire", "Patient", "_Test Patient", {"smoker": "No"}, "_Test Company"
			)
			with self.assertRaises(frappe.PermissionError):
				submit_response(
					"_Test Clinical Questionnaire",
					"Patient",
					"_Test Patient",
					{"smoker": "No"},
					"_Test Company 2",
				)

	def test_reference_must_match_the_applies_to_filters(self):
		clinical_questionnaire = frappe.copy_doc(
			frappe.get_doc("Clinical Questionnaire", "_Test Clinical Questionnaire")
		)
		clinical_questionnaire.title = "_Test Clinical Questionnaire For Patient 1"
		clinical_questionnaire.applies_to[0].filters = '[["Patient", "patient_name", "=", "_Test Patient 1"]]'
		clinical_questionnaire.insert()
		submit_response(clinical_questionnaire.name, "Patient", "_Test Patient 1", {"smoker": "No"})
		with self.assertRaisesRegex(frappe.ValidationError, "does not apply to"):
			submit_response(clinical_questionnaire.name, "Patient", "_Test Patient", {"smoker": "No"})

	def test_complete_score_group_is_recorded_as_an_observation(self):
		with self.set_user(SCORING_USER):
			result = submit_scored({"frame": "Thin", "sleep": "Light"})
			score = result["scores"][0]
			self.assertEqual((score["score_group"], score["score"], score["flag"]), ("_Test Air", 3, "High"))
			observation = frappe.get_doc("Observation", score["observation"])
			self.assertEqual(
				(
					observation.docstatus,
					observation.observation_category,
					observation.result,
					observation.patient,
				),
				(1, "Survey", "3", "_Test Patient"),
			)
			self.assertEqual(
				(observation.reference_doctype, observation.reference_docname),
				("Clinical Questionnaire Response", result["name"]),
			)

	def test_connections_show_the_score_observations(self):
		with self.set_user(SCORING_USER):
			result = submit_scored({"frame": "Thin", "sleep": "Light"})
			response_counts = get_link_counts("Clinical Questionnaire Response", result["name"])
			clinical_questionnaire_counts = get_link_counts(
				"Clinical Questionnaire", "_Test Scored Clinical Questionnaire"
			)
		self.assertEqual(response_counts["Observation"], 1)
		self.assertGreaterEqual(clinical_questionnaire_counts["Clinical Questionnaire Response"], 1)

	def test_score_observation_takes_the_answer_date(self):
		with self.set_user(SCORING_USER):
			response = make_response(
				{"smoker": "No", "frame": "Thin", "sleep": "Light"}, "_Test Scored Clinical Questionnaire"
			)
			response.authored = "2026-01-15 09:30:00"
			response.insert()
			response.submit()
		observation = frappe.db.get_value(
			"Observation", response.scores[0].observation, ["posting_date", "time_of_result"], as_dict=True
		)
		self.assertEqual(str(observation.posting_date), "2026-01-15")
		self.assertEqual(str(observation.time_of_result), "2026-01-15 09:30:00")

	def test_score_observation_is_added_to_the_patient_history(self):
		with self.set_user(SCORING_USER):
			result = submit_scored({"frame": "Thin", "sleep": "Light"})
			observation = result["scores"][0]["observation"]
			self.assertTrue(frappe.db.exists("Patient Medical Record", {"reference_name": observation}))

	def test_score_observation_issues_no_stock_when_the_template_later_consumes_it(self):
		template = frappe.get_doc("Observation Template", "_Test Air Score")
		template.consume_stock = 1
		template.append("consumables", {"item_code": "_Test_Stock_Item", "consumed_at": "Observation"})
		template.save()
		with self.set_user(SCORING_USER):
			result = submit_scored({"frame": "Thin", "sleep": "Light"})
			observation = frappe.get_doc("Observation", result["scores"][0]["observation"])
			self.assertEqual(
				(observation.docstatus, observation.consume_stock, len(observation.consumables)), (1, 0, 0)
			)
			self.assertFalse(observation.stock_entry)

	def test_group_that_no_chosen_answer_scores_totals_zero(self):
		with self.set_user(SCORING_USER):
			result = submit_scored({"frame": "Medium", "sleep": "Sound"})
			score = result["scores"][0]
			self.assertEqual((score["score_group"], score["score"]), ("_Test Air", 0))
			self.assertTrue(score["observation"])

	def test_incomplete_score_group_records_no_observation(self):
		with self.set_user(SCORING_USER):
			result = submit_scored({"frame": "Thin"})
			self.assertIsNone(result["scores"][0]["observation"])

	def test_cancelling_the_response_cancels_its_observations(self):
		with self.set_user(SCORING_USER):
			result = submit_scored({"frame": "Thin", "sleep": "Sound"})
			frappe.get_doc("Clinical Questionnaire Response", result["name"]).cancel()
			self.assertEqual(
				frappe.db.get_value("Observation", result["scores"][0]["observation"], "docstatus"), 2
			)

	def test_alert_answer_flags_the_response(self):
		with self.set_user(SCORING_USER):
			result = submit_scored({"frame": "Medium", "sleep": "Sound"})
			self.assertEqual(result["alerts"], ["Body frame"])
			self.assertTrue(
				frappe.db.get_value("Clinical Questionnaire Response", result["name"], "has_alert")
			)
			self.assertEqual(submit_scored({"frame": "Thin"})["alerts"], [])

	def test_submit_result_names_the_reviewers(self):
		frappe.db.set_single_value("Healthcare Settings", "clinical_questionnaire_alert_role", "")
		with self.set_user(SCORING_USER):
			self.assertEqual(submit_scored({"frame": "Medium"})["reviewers"], [])
		frappe.db.set_single_value("Healthcare Settings", "clinical_questionnaire_alert_role", "Nursing User")
		with self.set_user(SCORING_USER):
			self.assertIn("nurse@marleyhealth.io", submit_scored({"frame": "Medium"})["reviewers"])

	def test_alert_assigns_the_practitioner_and_the_alert_role(self):
		frappe.db.set_single_value("Healthcare Settings", "clinical_questionnaire_alert_role", "Physician")
		with self.set_user("nurse@marleyhealth.io"):
			response = submit_with_practitioner({"frame": "Medium"})
		todos = get_open_todos(response)
		self.assertIn("scale.practitioner@marleyhealth.io", todos)
		self.assertIn("abdm_user@marleyhealth.io", todos)
		self.assertNotIn("nurse@marleyhealth.io", todos)
		self.assertEqual(set(todos.values()), {"High"})

	def test_no_alert_assigns_nobody(self):
		frappe.db.set_single_value("Healthcare Settings", "clinical_questionnaire_alert_role", "Nursing User")
		with self.set_user(SCORING_USER):
			response = submit_with_practitioner({"frame": "Thin"})
		self.assertEqual(get_open_todos(response), {})

	def test_cancel_closes_the_alert_assignments(self):
		with self.set_user("nurse@marleyhealth.io"):
			response = submit_with_practitioner({"frame": "Medium"})
			self.assertIn("scale.practitioner@marleyhealth.io", get_open_todos(response))
			response.cancel()
		self.assertEqual(get_open_todos(response), {})

	def test_practitioner_comes_from_the_reference(self):
		patient = frappe.get_doc("Patient", "_Test Patient")
		self.assertEqual(get_practitioner(patient), None)
		patient_encounter = frappe.new_doc("Patient Encounter")
		patient_encounter.practitioner = "_Test Clinical Questionnaire Practitioner"
		self.assertEqual(get_practitioner(patient_encounter), "_Test Clinical Questionnaire Practitioner")

	def test_yes_answer_can_flag_the_response(self):
		clinical_questionnaire = frappe.copy_doc(
			frappe.get_doc("Clinical Questionnaire", "_Test Clinical Questionnaire")
		)
		clinical_questionnaire.title = "_Test Yes Alert Clinical Questionnaire"
		next(row for row in clinical_questionnaire.answer_options if row.display == "Yes").alert = 1
		clinical_questionnaire.insert()
		flagged = make_response({"smoker": "Yes"}, clinical_questionnaire.name).insert()
		self.assertTrue(flagged.has_alert)
		self.assertEqual(flagged.get_alerts(), ["Smokes"])
		self.assertFalse(make_response({"smoker": "No"}, clinical_questionnaire.name).insert().has_alert)
