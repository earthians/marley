import frappe

from healthcare.healthcare.doctype.clinical_questionnaire.clinical_questionnaire import (
	get_applicable_doctypes,
	get_clinical_questionnaire_doctypes,
	get_clinical_questionnaires_for,
)
from healthcare.healthcare.doctype.clinical_questionnaire.clinical_questionnaire_seed import (
	create_clinical_questionnaires,
	create_score_template,
)
from healthcare.tests.utils import HealthcareTestSuite

PATIENT_1_FILTER = '[["Patient", "patient_name", "=", "_Test Patient 1"]]'
SEEDED = ("PHQ-9 Depression Screening", "GAD-7 Anxiety Screening")


def copy_test_clinical_questionnaire():
	clinical_questionnaire = frappe.copy_doc(
		frappe.get_doc("Clinical Questionnaire", "_Test Clinical Questionnaire")
	)
	clinical_questionnaire.title = "_Test Clinical Questionnaire Copy"
	return clinical_questionnaire


class TestClinicalQuestionnaire(HealthcareTestSuite):
	def test_empty_question_id_is_set_to_the_row_number(self):
		clinical_questionnaire = copy_test_clinical_questionnaire()
		clinical_questionnaire.append("items", {"link_id": "", "text": "Diet"})
		clinical_questionnaire.append("answer_options", {"link_id": "4", "display": "Vegetarian"})
		clinical_questionnaire.insert()
		self.assertEqual(clinical_questionnaire.items[3].link_id, "4")

	def test_duplicate_question_id_is_rejected(self):
		clinical_questionnaire = copy_test_clinical_questionnaire()
		clinical_questionnaire.items[1].link_id = "frame"
		with self.assertRaisesRegex(frappe.ValidationError, "Question ID frame is used twice"):
			clinical_questionnaire.insert()

	def test_answer_option_for_a_missing_question_is_rejected(self):
		clinical_questionnaire = copy_test_clinical_questionnaire()
		clinical_questionnaire.append("answer_options", {"link_id": "unknown", "display": "Maybe"})
		with self.assertRaisesRegex(frappe.ValidationError, "there is no question unknown"):
			clinical_questionnaire.insert()

	def test_question_without_options_is_rejected(self):
		clinical_questionnaire = copy_test_clinical_questionnaire()
		clinical_questionnaire.append("items", {"link_id": "diet", "text": "Diet"})
		with self.assertRaisesRegex(frappe.ValidationError, "Add answer options for question diet"):
			clinical_questionnaire.insert()

	def test_only_administrators_change_clinical_questionnaires(self):
		self.assertTrue(frappe.has_permission("Clinical Questionnaire", "read", user="gp@marleyhealth.io"))
		self.assertFalse(frappe.has_permission("Clinical Questionnaire", "write", user="gp@marleyhealth.io"))
		self.assertFalse(
			frappe.has_permission("Clinical Questionnaire", "read", user="test_user@marleyhealth.io")
		)

	def test_seed_template_takes_a_free_abbreviation_when_its_own_is_used(self):
		band = {"from": 0, "to": 1, "interpretation": "Low", "color": "Green"}
		template = {"observation": "_Test Seed Abbreviation Clash", "abbr": "_TAS", "ranges": [band]}
		create_score_template(template, False)
		self.assertEqual(
			frappe.db.get_value("Observation Template", template["observation"], "abbr"), "_TAS2"
		)

	def test_seed_creates_active_clinical_questionnaires_once(self):
		create_clinical_questionnaires()
		create_clinical_questionnaires()
		for title in SEEDED:
			with self.subTest(title=title):
				self.assertEqual(frappe.db.get_value("Clinical Questionnaire", title, "status"), "Active")
		phq9 = frappe.get_doc("Clinical Questionnaire", "PHQ-9 Depression Screening")
		self.assertEqual(len(phq9.answer_options), 36)
		self.assertEqual(sum(option.alert for option in phq9.answer_options), 3)
		self.assertEqual(phq9.scores[0].observation_template, "PHQ-9 Total Score")
		template = frappe.get_doc("Observation Template", "PHQ-9 Total Score")
		self.assertEqual(
			(template.observation_category, len(template.observation_reference_range)), ("Survey", 5)
		)
		yes_no = frappe.get_all(
			"Code Value", filters={"code_value": ["in", ["LA33-6", "LA32-8"]]}, pluck="display"
		)
		self.assertEqual(sorted(yes_no), ["No", "Yes"])

	def test_applies_to_needs_a_doctype_with_a_patient(self):
		clinical_questionnaire = copy_test_clinical_questionnaire()
		clinical_questionnaire.append("applies_to", {"document_type": "Patient Encounter"})
		clinical_questionnaire.insert()
		clinical_questionnaire.append("applies_to", {"document_type": "Item"})
		with self.assertRaisesRegex(frappe.ValidationError, "Item.* has no Patient"):
			clinical_questionnaire.save()

	def test_clinical_questionnaire_doctypes_for_users_who_can_answer(self):
		with self.set_user("nurse@marleyhealth.io"):
			self.assertIn("Patient", get_clinical_questionnaire_doctypes())
		with self.set_user("test_user@marleyhealth.io"):
			self.assertEqual(get_clinical_questionnaire_doctypes(), [])

	def test_filters_get_a_readable_summary(self):
		clinical_questionnaire = copy_test_clinical_questionnaire()
		clinical_questionnaire.applies_to[0].filters = PATIENT_1_FILTER
		clinical_questionnaire.insert()
		self.assertEqual(clinical_questionnaire.applies_to[0].filters_summary, "Full Name = _Test Patient 1")

	def test_filter_on_an_unknown_field_is_rejected(self):
		clinical_questionnaire = copy_test_clinical_questionnaire()
		clinical_questionnaire.applies_to[0].filters = '[["Patient", "no_such_field", "=", "x"]]'
		with self.assertRaisesRegex(frappe.ValidationError, "no_such_field.* is not a field of Patient"):
			clinical_questionnaire.insert()

	def test_menu_lists_only_clinical_questionnaires_whose_filters_match(self):
		clinical_questionnaire = copy_test_clinical_questionnaire()
		clinical_questionnaire.applies_to[0].filters = PATIENT_1_FILTER
		clinical_questionnaire.insert()
		self.assertIn(
			"_Test Clinical Questionnaire Copy", get_clinical_questionnaires_for("Patient", "_Test Patient 1")
		)
		self.assertNotIn(
			"_Test Clinical Questionnaire Copy", get_clinical_questionnaires_for("Patient", "_Test Patient")
		)
		self.assertIn(
			"_Test Clinical Questionnaire", get_clinical_questionnaires_for("Patient", "_Test Patient")
		)

	def test_applies_to_offers_healthcare_doctypes_with_a_patient(self):
		doctypes = [row[0] for row in get_applicable_doctypes("DocType", "", "name", 0, 500, {})]
		self.assertIn("Patient", doctypes)
		self.assertIn("Patient Encounter", doctypes)
		self.assertNotIn("Sales Invoice", doctypes)
		self.assertNotIn("Medical Department", doctypes)

	def test_applies_to_search_needs_write_access(self):
		with self.set_user("gp@marleyhealth.io"):
			with self.assertRaises(frappe.PermissionError):
				get_applicable_doctypes("DocType", "", "name", 0, 20, {})

	def test_answered_questions_cannot_change(self):
		clinical_questionnaire = copy_test_clinical_questionnaire()
		clinical_questionnaire.insert()
		clinical_questionnaire.items[0].text = "Body build"
		clinical_questionnaire.save()
		frappe.get_doc(
			{
				"doctype": "Clinical Questionnaire Response",
				"clinical_questionnaire": clinical_questionnaire.name,
				"patient": "_Test Patient",
				"items": [{"link_id": "frame", "answer": "Thin"}],
			}
		).insert()
		clinical_questionnaire.reload()
		clinical_questionnaire.items[0].text = "Frame"
		with self.assertRaisesRegex(frappe.ValidationError, "has responses"):
			clinical_questionnaire.save()
		clinical_questionnaire.reload()
		clinical_questionnaire.description = "Still editable"
		clinical_questionnaire.answer_options[0].alert = 1
		clinical_questionnaire.save()

	def test_score_group_needs_an_answer_that_scores_it(self):
		clinical_questionnaire = copy_test_clinical_questionnaire()
		clinical_questionnaire.append("scores", {"score_group": "_Test Water"})
		with self.assertRaisesRegex(frappe.ValidationError, "no answer scores the group"):
			clinical_questionnaire.insert()

	def test_answer_must_use_a_declared_score_group(self):
		clinical_questionnaire = copy_test_clinical_questionnaire()
		clinical_questionnaire.answer_options[0].score_group = "_Test Ari"
		with self.assertRaisesRegex(frappe.ValidationError, "_Test Ari.* is not one of the Score Groups"):
			clinical_questionnaire.insert()

	def test_score_observation_needs_a_numeric_template(self):
		clinical_questionnaire = copy_test_clinical_questionnaire()
		clinical_questionnaire.scores[0].observation_template = "_Test Text Score"
		with self.assertRaisesRegex(frappe.ValidationError, "must take a number"):
			clinical_questionnaire.insert()

	def test_score_observation_cannot_consume_stock(self):
		frappe.db.set_value("Observation Template", "_Test Air Score", "consume_stock", 1)
		clinical_questionnaire = copy_test_clinical_questionnaire()
		clinical_questionnaire.scores[0].observation_template = "_Test Air Score"
		with self.assertRaisesRegex(frappe.ValidationError, "consumes stock"):
			clinical_questionnaire.insert()

	def test_score_group_is_declared_once(self):
		clinical_questionnaire = copy_test_clinical_questionnaire()
		clinical_questionnaire.append("scores", {"score_group": "_Test Air"})
		with self.assertRaisesRegex(frappe.ValidationError, "listed twice"):
			clinical_questionnaire.insert()

	def test_duplicate_answer_to_one_question_is_rejected(self):
		clinical_questionnaire = copy_test_clinical_questionnaire()
		clinical_questionnaire.append("answer_options", {"link_id": "frame", "display": "Thin", "score": 5})
		with self.assertRaisesRegex(frappe.ValidationError, "Thin.* is already an answer to question frame"):
			clinical_questionnaire.insert()

	def test_answer_code_must_be_in_the_answer_code_system(self):
		clinical_questionnaire = copy_test_clinical_questionnaire()
		clinical_questionnaire.answer_options[0].code = "X-_Test Other Codes"
		with self.assertRaisesRegex(
			frappe.ValidationError, "code .*X-_Test Other Codes.* is not in _Test Answer Codes"
		):
			clinical_questionnaire.insert()

	def test_answer_codes_need_an_answer_code_system(self):
		clinical_questionnaire = copy_test_clinical_questionnaire()
		clinical_questionnaire.answer_code_system = None
		with self.assertRaisesRegex(frappe.ValidationError, "Set the Answer Code System"):
			clinical_questionnaire.insert()

	def test_empty_answer_takes_the_display_of_its_code(self):
		clinical_questionnaire = copy_test_clinical_questionnaire()
		clinical_questionnaire.answer_options[0].display = ""
		clinical_questionnaire.insert()
		self.assertEqual(clinical_questionnaire.answer_options[0].display, "Thin build")
