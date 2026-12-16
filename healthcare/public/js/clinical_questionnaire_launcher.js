frappe.provide("healthcare");

healthcare.ClinicalQuestionnaireLauncher = class ClinicalQuestionnaireLauncher {
	static DOCTYPES_MAX_AGE_MS = 60000;

	// Kept briefly, so ordinary forms make no call but a new clinical questionnaire shows within a minute.
	static get_doctypes() {
		const { doctypes_fetched_at, DOCTYPES_MAX_AGE_MS } =
			ClinicalQuestionnaireLauncher;
		if (
			!doctypes_fetched_at ||
			Date.now() - doctypes_fetched_at > DOCTYPES_MAX_AGE_MS
		) {
			ClinicalQuestionnaireLauncher.doctypes_fetched_at = Date.now();
			ClinicalQuestionnaireLauncher.doctypes = frappe.xcall(
				"healthcare.healthcare.doctype.clinical_questionnaire.clinical_questionnaire.get_clinical_questionnaire_doctypes",
				{},
				"GET",
			);
		}
		return ClinicalQuestionnaireLauncher.doctypes;
	}

	static async add_buttons(frm) {
		if (
			frm.is_new() ||
			!(await ClinicalQuestionnaireLauncher.get_doctypes()).includes(frm.doctype)
		)
			return;
		const name = frm.doc.name;
		const clinical_questionnaires = await frappe.xcall(
			"healthcare.healthcare.doctype.clinical_questionnaire.clinical_questionnaire.get_clinical_questionnaires_for",
			{ doctype: frm.doctype, name },
			"GET",
		);
		// The form may have moved to another record while the request was pending.
		if (frm.doc.name !== name) return;
		clinical_questionnaires.forEach(clinical_questionnaire => {
			frm.add_custom_button(
				frappe.utils.escape_html(clinical_questionnaire),
				() =>
					new ClinicalQuestionnaireLauncher(
						frm,
						clinical_questionnaire,
					).open(),
				__("Clinical Questionnaire"),
			);
		});
	}

	constructor(frm, clinical_questionnaire) {
		this.frm = frm;
		this.clinical_questionnaire = clinical_questionnaire;
		// Captured now, so the dialog keeps answering this record if the form moves to another one.
		this.reference_doctype = frm.doctype;
		this.reference_name = frm.doc.name;
		this.patient = frm.doctype === "Patient" ? frm.doc.name : frm.doc.patient;
		this.company = frm.doc.company;
	}

	async open() {
		if (this.frm.is_dirty()) {
			frappe.msgprint(
				__("Save {0} before opening a clinical questionnaire.", [
					__(this.reference_doctype),
				]),
			);
			return;
		}
		this.dialog = new frappe.ui.Dialog({
			title: frappe.utils.escape_html(this.clinical_questionnaire),
			size: "large",
			static: true,
			fields: [
				{
					fieldtype: "Link",
					fieldname: "patient",
					label: __("Patient"),
					options: "Patient",
					default: this.patient, // Shown only; the server reads the patient from the saved document.
					read_only: 1,
				},
				{ fieldtype: "Column Break" },
				{
					fieldtype: "Link",
					fieldname: "company",
					label: __("Company"),
					options: "Company",
					default:
						this.company || frappe.defaults.get_user_default("Company"),
					read_only: this.company ? 1 : 0,
				},
				{ fieldtype: "Section Break" },
				{ fieldtype: "HTML", fieldname: "questions" },
			],
			primary_action_label: __("Submit"),
			primary_action: () => this.submit(),
		});
		// Static stops an outside click or Escape from losing the answers; the cross still closes it.
		this.dialog.get_close_btn().show();
		this.dialog.$wrapper.addClass("clinical-questionnaire-dialog");
		this.$status = $(
			`<span class="clinical-questionnaire-status"></span>`,
		).prependTo(this.dialog.$wrapper.find(".modal-footer"));
		this.form = new healthcare.ClinicalQuestionnaireForm({
			$wrapper: this.dialog.fields_dict.questions.$wrapper,
			clinical_questionnaire: this.clinical_questionnaire,
			on_change: () => this.refresh_status(),
		});
		await this.form.render();
		this.refresh_status();
		this.dialog.show();
	}

	refresh_status() {
		const total = this.form.items.length;
		this.$status.text(
			__("{0} of {1} answered", [this.form.count_answered(), total]),
		);
		this.dialog
			.get_primary_btn()
			.prop("disabled", this.submitting || this.form.has_missing_required());
	}

	async submit() {
		if (this.submitting) return;
		this.submitting = true;
		this.refresh_status();
		try {
			const result = await frappe.xcall(
				"healthcare.healthcare.doctype.clinical_questionnaire_response.clinical_questionnaire_response.submit_response",
				{
					clinical_questionnaire: this.clinical_questionnaire,
					reference_doctype: this.reference_doctype,
					reference_name: this.reference_name,
					answers: this.form.answers,
					company: this.dialog.get_value("company"),
				},
			);
			this.dialog.hide();
			this.show_result(result);
		} finally {
			this.submitting = false;
			this.refresh_status();
		}
	}
	show_result({ name, alerts, reviewers, scores }) {
		const escape = frappe.utils.escape_html;
		const totals = scores.map(
			score =>
				`${escape(score.score_group)}: ${score.score}${
					score.flag ? ` (${escape(score.flag)})` : ""
				}`,
		);
		const submitted = __("Clinical Questionnaire Response {0} submitted", [
			escape(name),
		]);
		if (!alerts.length) {
			frappe.show_alert({
				message: [submitted, ...totals].join("<br>"),
				indicator: "green",
			});
			return;
		}
		const questions = alerts
			.map(question => `<li>${escape(question)}</li>`)
			.join("");
		frappe.msgprint({
			title: __("Needs clinical review"),
			indicator: "red",
			message: `<p>${submitted}</p><ul>${questions}</ul><p>${totals.join(
				"<br>",
			)}</p>${this.get_reviewers_html(reviewers)}`,
		});
	}

	get_reviewers_html(reviewers) {
		if (!reviewers.length) {
			return `<p class="text-danger">${__(
				"Nobody else was assigned to review it: link a user to the practitioner, or set a Clinical Questionnaire Alert Role with users in Healthcare Settings.",
			)}</p>`;
		}
		const names = reviewers.map(user =>
			frappe.utils.escape_html(frappe.user.full_name(user)),
		);
		return `<p>${__("Assigned for review to {0}", [names.join(", ")])}</p>`;
	}
};

$(document).on("form-refresh", (event, frm) =>
	healthcare.ClinicalQuestionnaireLauncher.add_buttons(frm),
);
