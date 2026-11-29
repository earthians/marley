from frappe import _


def get_data(data=None):
	return {
		"fieldname": "reference_docname",
		"dynamic_links": {"reference_docname": ["Clinical Questionnaire Response", "reference_doctype"]},
		"transactions": [{"label": _("Scores"), "items": ["Observation"]}],
	}
