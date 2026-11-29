frappe.ui.form.on("Clinical Questionnaire Response", {
	refresh(frm) {
		render_questions(frm);
		show_alerts(frm);
	},

	clinical_questionnaire(frm) {
		frm.clear_table("items");
		render_questions(frm);
	},
});

function render_questions(frm) {
	const $wrapper = frm.get_field("questions_html").$wrapper;
	if (frm.doc.docstatus > 0) {
		healthcare.ClinicalQuestionnaireForm.render_saved($wrapper, frm.doc.items);
		return;
	}
	if (!frm.doc.clinical_questionnaire) {
		healthcare.ClinicalQuestionnaireForm.release($wrapper);
		return;
	}
	const answers = {};
	frm.doc.items.forEach(row => (answers[row.link_id] = row.answer));
	new healthcare.ClinicalQuestionnaireForm({
		$wrapper,
		clinical_questionnaire: frm.doc.clinical_questionnaire,
		answers,
		on_change: (link_id, answer) => set_answer(frm, link_id, answer),
	}).render();
}

function set_answer(frm, link_id, answer) {
	const row = frm.doc.items.find(item => item.link_id === link_id);
	if (row) {
		frappe.model.set_value(row.doctype, row.name, "answer", answer);
		return;
	}
	frm.add_child("items", { link_id, answer });
	frm.dirty();
}

function show_alerts(frm) {
	if (!frm.doc.has_alert) return;
	const questions = frm.doc.items
		.filter(row => row.alert)
		.map(row => frappe.utils.escape_html(row.question));
	frm.dashboard.set_headline_alert(
		__("Needs clinical review: {0}", [questions.join(", ")]),
		"red",
	);
}
