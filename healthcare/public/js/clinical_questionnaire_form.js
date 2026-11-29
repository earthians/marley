frappe.provide("healthcare");

healthcare.ClinicalQuestionnaireForm = class ClinicalQuestionnaireForm {
	static GRID_MAX_CHOICES = 5;
	static COLUMNS_FROM_QUESTIONS = 7;

	constructor({ $wrapper, clinical_questionnaire, answers = {}, on_change }) {
		this.$wrapper = $wrapper;
		this.clinical_questionnaire = clinical_questionnaire;
		this.answers = { ...answers };
		this.on_change = on_change;
		$wrapper.data("clinical-questionnaire-form", this);
	}

	async render() {
		const doc = await frappe.db.get_doc(
			"Clinical Questionnaire",
			this.clinical_questionnaire,
		);
		if (this.$wrapper.data("clinical-questionnaire-form") !== this) return;
		this.items = doc.items;
		this.options = doc.answer_options;
		const sections = ClinicalQuestionnaireForm.sections(this.items);
		const columns =
			this.items.length >= ClinicalQuestionnaireForm.COLUMNS_FROM_QUESTIONS
				? " clinical-questionnaire-columns"
				: "";
		this.$wrapper.html(
			`<div class="clinical-questionnaire-form${columns}">${sections
				.map(section => this.section_html(section))
				.join("")}</div>`,
		);
		this.bind();
	}

	bind() {
		this.$wrapper.off(".clinical_questionnaire");
		this.$wrapper.on("click.clinical_questionnaire", "[data-answer]", event =>
			this.pick($(event.currentTarget)),
		);
	}

	section_html({ title, items }) {
		const blocks = this.blocks(items).map(block => this.block_html(block));
		return ClinicalQuestionnaireForm.section_html(title, blocks);
	}

	blocks(items) {
		const blocks = [];
		items.forEach(item => {
			const choices = this.choices_for(item);
			const key = choices.join("\n");
			const last = blocks.at(-1);
			if (last?.key === key) last.items.push(item);
			else blocks.push({ key, choices, items: [item] });
		});
		return blocks;
	}

	choices_for(item) {
		return this.options
			.filter(option => option.link_id === item.link_id)
			.map(option => option.display);
	}

	block_html(block) {
		const is_grid =
			block.items.length > 1 &&
			block.choices.length <= ClinicalQuestionnaireForm.GRID_MAX_CHOICES;
		if (is_grid) return this.grid_html(block);
		return block.items
			.map(item => this.question_html(item, block.choices))
			.join("");
	}

	grid_html({ choices, items }) {
		const heads = choices.map(choice => `<th>${escape_html(choice)}</th>`);
		const mark_required = items.some(item => !item.required);
		const rows = items.map(item => {
			const cells = choices.map(
				choice =>
					`<td>${this.choice_html(
						item,
						choice,
						"clinical-questionnaire-radio",
					)}</td>`,
			);
			return `<tr role="radiogroup" aria-label="${escape_html(item.text)}">
				<td class="clinical-questionnaire-grid-question">${
					mark_required ? this.text_html(item) : escape_html(item.text)
				}</td>${cells.join("")}</tr>`;
		});
		return `<table class="clinical-questionnaire-grid">
			<thead><tr><th></th>${heads.join("")}</tr></thead><tbody>${rows.join(
				"",
			)}</tbody></table>`;
	}

	question_html(item, choices) {
		return `<div class="clinical-questionnaire-question">
			<div class="clinical-questionnaire-question-text">${this.text_html(
				item,
			)}</div>${this.options_html(item, choices)}</div>`;
	}

	text_html(item) {
		const required = item.required
			? `<span class="clinical-questionnaire-required">*</span>`
			: "";
		return `${escape_html(item.text)}${required}`;
	}

	options_html(item, choices) {
		const options = choices.map(choice =>
			this.choice_html(
				item,
				choice,
				"clinical-questionnaire-option",
				escape_html(choice),
			),
		);
		return `<div class="clinical-questionnaire-options" role="radiogroup" aria-label="${escape_html(
			item.text,
		)}">${options.join("")}</div>`;
	}

	choice_html(item, choice, css_class, content = "") {
		const selected = this.answers[item.link_id] === choice;
		return `<button type="button" role="radio" aria-checked="${selected}"
			aria-label="${escape_html(choice)}"
			class="${css_class}${selected ? " selected" : ""}"
			data-link-id="${escape_html(item.link_id)}" data-answer="${escape_html(
				choice,
			)}">${content}</button>`;
	}

	pick($choice) {
		const link_id = $choice.attr("data-link-id");
		const answer = $choice.hasClass("selected") ? "" : $choice.attr("data-answer");
		this.$wrapper
			.find(`[data-link-id="${CSS.escape(link_id)}"]`)
			.removeClass("selected")
			.attr("aria-checked", "false");
		if (answer) $choice.addClass("selected").attr("aria-checked", "true");
		this.set_answer(link_id, answer);
	}

	set_answer(link_id, answer) {
		this.answers[link_id] = answer;
		this.on_change?.(link_id, answer);
	}

	count_answered() {
		return this.items.filter(item => this.answers[item.link_id]).length;
	}

	has_missing_required() {
		return this.items.some(item => item.required && !this.answers[item.link_id]);
	}

	// Drops the form on the wrapper, so a render still fetching cannot draw over what replaces it.
	static release($wrapper) {
		$wrapper.removeData("clinical-questionnaire-form");
		$wrapper.off(".clinical_questionnaire");
		$wrapper.empty();
	}

	static render_saved($wrapper, rows) {
		ClinicalQuestionnaireForm.release($wrapper);
		const sections = ClinicalQuestionnaireForm.sections(rows).map(
			({ title, items }) => {
				const answers = items.map(
					row => `<div class="clinical-questionnaire-saved">
					<div class="clinical-questionnaire-saved-question">${escape_html(row.question)}</div>
					<div class="clinical-questionnaire-saved-answer">${escape_html(
						row.answer || "—",
					)}</div></div>`,
				);
				return ClinicalQuestionnaireForm.section_html(title, answers);
			},
		);
		$wrapper.html(
			`<div class="clinical-questionnaire-form">${sections.join("")}</div>`,
		);
	}

	static section_html(title, blocks) {
		const heading = title
			? `<div class="clinical-questionnaire-section-title">${escape_html(
					title,
			  )}</div>`
			: "";
		return `<section class="clinical-questionnaire-section">${heading}${blocks.join(
			"",
		)}</section>`;
	}

	static sections(items) {
		const sections = [];
		items.forEach(item => {
			const title = item.group_label || "";
			const last = sections.at(-1);
			if (last?.title === title) last.items.push(item);
			else sections.push({ title, items: [item] });
		});
		return sections;
	}
};

function escape_html(value) {
	return frappe.utils.escape_html(value);
}
