import { beforeEach, describe, expect, it, vi } from "vitest";

let useDocumentTypeColors;
beforeEach(async () => {
	vi.resetModules();
	({ useDocumentTypeColors } = await import("./useDocumentTypeColors.js"));
});

describe("useDocumentTypeColors", () => {
	it("prefers configured colours and falls back to the defaults", async () => {
		const api = {
			getDocumentTypeColors: vi.fn().mockResolvedValue({
				"Patient Encounter": "rose",
				"Emergency Record": "teal",
			}),
		};
		const typeColor = useDocumentTypeColors(api);
		useDocumentTypeColors(api);
		await new Promise(resolve => setTimeout(resolve, 0));

		expect(api.getDocumentTypeColors).toHaveBeenCalledTimes(1);
		expect(typeColor("Patient Encounter")).toBe("rose");
		expect(typeColor("Emergency Record")).toBe("teal");
		expect(typeColor("Vital Signs")).toBe("emerald");
		expect(typeColor("Unknown Record")).toBe("slate");
	});

	it("keeps the defaults when the settings cannot be loaded", async () => {
		const typeColor = useDocumentTypeColors({
			getDocumentTypeColors: vi.fn().mockRejectedValue(new Error("offline")),
		});
		await new Promise(resolve => setTimeout(resolve, 0));

		expect(typeColor("Lab Test")).toBe("teal");
		expect(typeColor("Unknown Record")).toBe("slate");
	});
});
