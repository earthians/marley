frappe.ui.form.on("Clinical Questionnaire", {
	refresh(frm) {
		set_score_group_options(frm);
		set_question_options(frm);
	},

	setup(frm) {
		frm.set_query("code", "answer_options", () => ({
			filters: { code_system: frm.doc.answer_code_system || "" },
		}));
		frm.set_query("document_type", "applies_to", () => ({
			query: "healthcare.healthcare.doctype.clinical_questionnaire.clinical_questionnaire.get_applicable_doctypes",
		}));
	},
});

frappe.ui.form.on("Clinical Questionnaire Applies To", {
	async set_filters(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		await frappe.model.with_doctype(row.document_type);
		const dialog = new frappe.ui.Dialog({
			title: __("Show on {0} where", [__(row.document_type)]),
			fields: [{ fieldtype: "HTML", fieldname: "filter_area" }],
			primary_action_label: __("Set"),
			primary_action: () => {
				const filters = filter_group.get_filters();
				frappe.model.set_value(
					cdt,
					cdn,
					"filters",
					filters.length ? JSON.stringify(filters) : "",
				);
				dialog.hide();
			},
		});
		const filter_group = new frappe.ui.FilterGroup({
			parent: dialog.get_field("filter_area").$wrapper,
			doctype: row.document_type,
			on_change: () => {},
		});
		if (row.filters)
			filter_group.add_filters_to_filter_group(JSON.parse(row.filters));
		dialog.show();
	},
});

frappe.ui.form.on("Clinical Questionnaire Score Group", {
	score_group: set_score_group_options,
	scores_remove: set_score_group_options,
});

function set_score_group_options(frm) {
	const groups = (frm.doc.scores || []).map(row => row.score_group).filter(Boolean);
	frm.fields_dict.answer_options.grid.update_docfield_property(
		"score_group",
		"options",
		["", ...groups],
	);
}

frappe.ui.form.on("Clinical Questionnaire Question", {
	items_add(frm, cdt, cdn) {
		frappe.model.set_value(cdt, cdn, "link_id", get_next_link_id(frm));
	},
	link_id: set_question_options,
	text: set_question_options,
	items_remove: set_question_options,
});

// Question IDs stay fixed once given, so answers and responses keep pointing at the same question.
function get_next_link_id(frm) {
	const numbers = frm.doc.items
		.map(row => parseInt(row.link_id, 10))
		.filter(Number.isInteger);
	return String(Math.max(0, ...numbers) + 1);
}

function set_question_options(frm) {
	const choices = frm.doc.items
		.filter(row => row.link_id)
		.map(row => ({
			value: row.link_id,
			label: `${row.link_id}: ${row.text || ""}`,
		}));
	frm.fields_dict.answer_options.grid.update_docfield_property("link_id", "options", [
		"",
		...choices,
	]);
}
