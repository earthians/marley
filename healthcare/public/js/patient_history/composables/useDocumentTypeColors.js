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
let request = null;

export function useDocumentTypeColors(api) {
	if (!request && api?.getDocumentTypeColors) {
		request = api
			.getDocumentTypeColors()
			.then(colors => {
				configuredColors.value = colors || {};
			})
			.catch(() => {});
	}
	return type => configuredColors.value[type] || DEFAULT_TYPE_COLORS[type] || "slate";
}
