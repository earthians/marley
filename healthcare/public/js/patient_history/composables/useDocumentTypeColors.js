import { ref } from "vue";

export const DEFAULT_TYPE_COLORS = {
	"Patient Encounter": "sky",
	"Vital Signs": "emerald",
	Observation: "amber",
	"Clinical Procedure": "indigo",
	"Lab Test": "teal",
	"Therapy Session": "violet",
	"Inpatient Medication Order": "rose",
	"Discharge Summary": "slate",
};

const configuredColors = ref({});
let request = null,
	loaded = false;

export function loadDocumentTypeColors(api) {
	if (request || !api?.getDocumentTypeColors) return request;
	request = api
		.getDocumentTypeColors()
		.then(colors => {
			configuredColors.value = colors || {};
			loaded = true;
		})
		.catch(() => {})
		.finally(() => {
			request = null;
		});
	return request;
}

export function useDocumentTypeColors(api) {
	if (!loaded) loadDocumentTypeColors(api);
	return type => configuredColors.value[type] || DEFAULT_TYPE_COLORS[type] || "slate";
}
