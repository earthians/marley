// Copyright (c) 2020, Frappe Technologies Pvt. Ltd. and contributors
// For license information, please see license.txt

frappe.ui.form.on("Therapy Type", {
	onload_post_render: function (frm) {
		frm.get_field("exercises").grid.editable_fields = [
			{ fieldname: "exercise_type", columns: 7 },
			{ fieldname: "difficulty_level", columns: 1 },
			{ fieldname: "counts_target", columns: 1 },
			{ fieldname: "assistance_level", columns: 1 },
		];
	},

	refresh: function (frm) {
		if (!frm.is_new()) {
			frm.add_custom_button(__("Change Item Code"), function () {
				change_template_code(frm);
			});
		}

		frm.set_query("code_value", "codification_table", function (doc, cdt, cdn) {
			let row = frappe.get_doc(cdt, cdn);
			if (row.code_system) {
				return {
					filters: {
						code_system: row.code_system,
					},
				};
			}
		});

		frm.set_query("staff_role", function () {
			return {
				filters: {
					restrict_to_domain: "Healthcare",
				},
			};
		});

		frm.set_query("item", function () {
			return {
				filters: {
					disabled: false,
					is_stock_item: false,
				},
			};
		});
	},

	therapy_type: function (frm) {
		if (!frm.doc.item_code) frm.set_value("item_code", frm.doc.therapy_type);
		if (!frm.doc.description) frm.set_value("description", frm.doc.therapy_type);
	},

	link_existing_item: function (frm) {
		if (frm.doc.link_existing_item) {
			frm.set_value("item_code", "");
		} else {
			frm.set_value("item", "");
			frm.set_value("item_code", "");
		}
	},

	item: function (frm) {
		let requested_item = frm.doc.item;
		if (requested_item) {
			frappe.db
				.get_value("Item", requested_item, ["item_group", "item_name"])
				.then(r => {
					if (frm.doc.item !== requested_item) return;
					frm.set_value({
						item_group: r.message.item_group,
						item_name: r.message.item_name,
						item_code: requested_item,
					});
				});

			let rate_is_auto_filled =
				!frm.doc.rate || frm.doc.rate === frm.__therapy_type_auto_rate;
			if (rate_is_auto_filled) {
				frappe
					.call({
						method: "healthcare.healthcare.doctype.therapy_type.therapy_type.get_item_rate",
						args: { item: requested_item },
					})
					.then(r => {
						if (frm.doc.item !== requested_item) return;
						if (
							!frm.doc.rate ||
							frm.doc.rate === frm.__therapy_type_auto_rate
						) {
							frm.__therapy_type_auto_rate = r.message || null;
							frm.set_value("rate", r.message || null);
						}
					});
			}
		}
	},
});

let change_template_code = function (frm) {
	let d = new frappe.ui.Dialog({
		title: __("Change Item Code"),
		fields: [
			{
				fieldtype: "Data",
				label: "Item Code",
				fieldname: "item_code",
				reqd: 1,
			},
		],
		primary_action: function () {
			let values = d.get_values();

			if (values) {
				frappe.call({
					method: "healthcare.healthcare.doctype.therapy_type.therapy_type.change_item_code_from_therapy",
					args: { item_code: values.item_code, doc: frm.doc },
					callback: function () {
						frm.reload_doc();
						frappe.show_alert({
							message: "Item Code renamed successfully",
							indicator: "green",
						});
					},
				});
			}
			d.hide();
		},
		primary_action_label: __("Change Item Code"),
	});
	d.show();

	d.set_values({
		item_code: frm.doc.item_code,
	});
};
