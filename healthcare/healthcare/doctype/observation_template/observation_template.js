// Copyright (c) 2023, healthcare and contributors
// For license information, please see license.txt

let fetch_item_rate = function (frm) {
	let requested_item = frm.doc.item;
	if (!requested_item) return;

	let rate_is_auto_filled =
		!frm.doc.rate || frm.doc.rate === frm.__observation_template_auto_rate;
	if (frm.doc.is_billable && rate_is_auto_filled) {
		frappe
			.call({
				method: "healthcare.healthcare.doctype.observation_template.observation_template.get_item_rate",
				args: { item: requested_item },
			})
			.then(r => {
				if (frm.doc.item !== requested_item) return;
				if (
					!frm.doc.rate ||
					frm.doc.rate === frm.__observation_template_auto_rate
				) {
					frm.__observation_template_auto_rate = r.message || null;
					frm.set_value("rate", r.message || null);
				}
			});
	}
};

frappe.ui.form.on("Observation Template", {
	setup: function (frm) {
		if (frappe.meta.has_field(frm.doc.doctype, "gst_hsn_code")) {
			frm.add_fetch("item", "gst_hsn_code", "gst_hsn_code");
		}
	},

	onload: function (frm) {
		set_select_field_options(frm);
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
			frappe.db.get_value("Item", requested_item, ["item_group"]).then(r => {
				if (frm.doc.item !== requested_item) return;
				frm.set_value({
					item_group: r.message.item_group,
					item_code: requested_item,
				});
			});
		}
		fetch_item_rate(frm);
	},

	is_billable: function (frm) {
		fetch_item_rate(frm);
	},

	observation: function (frm) {
		if (!frm.doc.observation_code) {
			frm.set_value("item_code", frm.doc.observation);
		}
		if (!frm.doc.has_component && !frm.doc.abbr) {
			frm.set_value("abbr", frappe.get_abbr(frm.doc.observation).toUpperCase());
		}
	},

	preferred_display_name: function (frm) {
		if (!frm.doc.has_component && !frm.doc.abbr) {
			frm.set_value(
				"abbr",
				frappe.get_abbr(frm.doc.preferred_display_name).toUpperCase(),
			);
		}
	},

	refresh: function (frm) {
		frm.set_query("method", function () {
			return {
				filters: {
					code_system: "Observation Method",
				},
			};
		});
		frm.set_query("reference_type", "observation_reference_range", function () {
			return {
				filters: {
					code_system: "Reference Type",
				},
			};
		});
	},

	permitted_data_type: function (frm) {
		set_observation_reference_range(frm);
	},
});

frappe.ui.form.on("Observation Reference Range", {
	observation_reference_range_add: function (frm) {
		set_observation_reference_range(frm);
	},
});

var set_observation_reference_range = function (frm) {
	$.each(frm.doc.observation_reference_range, function (i, value) {
		frappe.model.set_value(
			value.doctype,
			value.name,
			"permitted_data_type",
			frm.doc.permitted_data_type,
		);
	});
};

var set_select_field_options = function (frm) {
	if (frm.doc.permitted_data_type == "Select") {
		var normal_df = frappe.meta.get_docfield(
			"Observation Reference Range",
			"options",
			frm.doc.name,
		);
		normal_df.options = frm.doc.options;
	}
};
