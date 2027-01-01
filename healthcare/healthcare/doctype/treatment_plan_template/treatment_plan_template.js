// Copyright (c) 2021, Frappe Technologies Pvt. Ltd. and contributors
// For license information, please see license.txt

frappe.ui.form.on("Treatment Plan Template", {
	refresh: function (frm) {
		frm.set_query("type", "items", function () {
			return {
				filters: {
					name: [
						"in",
						[
							"Lab Test Template",
							"Clinical Procedure Template",
							"Therapy Type",
							"Observation Template",
						],
					],
				},
			};
		});

		frm.set_query("drug_code", "drugs", function (doc, cdt, cdn) {
			let row = frappe.get_doc(cdt, cdn);
			if (row.medication) {
				return {
					query: "healthcare.healthcare.doctype.patient_encounter.patient_encounter.get_medications_query",
					filters: { is_stock_item: 1, medication: row.medication },
				};
			} else {
				return {
					filters: {
						is_stock_item: 1,
					},
				};
			}
		});
	},
});

frappe.ui.form.on("Drug Prescription", {
	medication: function (frm, cdt, cdn) {
		if (frm.doctype !== "Treatment Plan Template") {
			return;
		}

		const row = locals[cdt]?.[cdn];
		const selected_medication = row?.medication;
		const refresh_drug_name = () => {
			frm.fields_dict.drugs?.grid?.grid_rows_by_docname?.[cdn]?.refresh_field(
				"drug_name",
			);
		};

		if (!selected_medication) {
			frappe.model.set_value(cdt, cdn, "drug_code", "").then(() => {
				const current_row = locals[cdt]?.[cdn];
				if (current_row && !current_row.medication) {
					if (current_row.drug_name) {
						frappe.model
							.set_value(cdt, cdn, "drug_name", "")
							.then(refresh_drug_name);
					} else {
						refresh_drug_name();
					}
				}
			});
			return;
		}

		frappe.call({
			method: "healthcare.healthcare.doctype.treatment_plan_template.treatment_plan_template.get_medication_linked_items",
			freeze: true,
			args: {
				medication: selected_medication,
			},
			callback: function (r) {
				const current_row = locals[cdt]?.[cdn];
				if (!current_row || current_row.medication !== selected_medication) {
					return;
				}

				const items = (r && !r.exc && r.message) || [];
				if (items.length === 1 && items[0].item) {
					const target_item = items[0].item;
					const target_name = items[0].item_name || "";
					frappe.model
						.set_value(cdt, cdn, "drug_code", target_item)
						.then(() => {
							const updated_row = locals[cdt]?.[cdn];
							if (
								updated_row &&
								updated_row.medication === selected_medication &&
								updated_row.drug_code === target_item
							) {
								if (!updated_row.drug_name && target_name) {
									frappe.model
										.set_value(cdt, cdn, "drug_name", target_name)
										.then(refresh_drug_name);
								} else {
									refresh_drug_name();
								}
							}
						});
				} else {
					frappe.model.set_value(cdt, cdn, "drug_code", "").then(() => {
						const updated_row = locals[cdt]?.[cdn];
						if (
							updated_row &&
							updated_row.medication === selected_medication &&
							!updated_row.drug_code
						) {
							if (updated_row.drug_name) {
								frappe.model
									.set_value(cdt, cdn, "drug_name", "")
									.then(refresh_drug_name);
							} else {
								refresh_drug_name();
							}
						}
					});
				}
			},
		});
	},
});
