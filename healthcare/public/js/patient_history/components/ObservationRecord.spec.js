import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createApp, nextTick } from "vue";

const translate = (text, args = []) =>
	args.reduce((result, value, index) => result.replace(`{${index}}`, value), text);
globalThis.__ = translate;
const { default: ObservationRecord } = await import("./ObservationRecord.vue");

const test = (name, fields) => ({
	name,
	label: name,
	level: 1,
	status: "Approved",
	has_component: false,
	range: { text: "1–6", low: 1, high: 6, all: "" },
	...fields,
});
let app, target;

function mount(observation) {
	target = document.createElement("div");
	document.body.append(target);
	app = createApp(ObservationRecord, {
		record: {
			name: "PMR-1",
			reference_doctype: "Observation",
			reference_name: "OBS-1",
			communication_date: "2026-03-09",
			observation,
		},
	});
	Object.assign(app.config.globalProperties, {
		__: translate,
		moment: globalThis.moment,
		frappe: { set_route: vi.fn() },
	});
	app.mount(target);
}
const texts = selector =>
	[...target.querySelectorAll(selector)].map(node => node.textContent);

beforeEach(() => {
	globalThis.moment = value => ({ format: () => value, isSame: () => true });
});
afterEach(() => {
	app?.unmount();
	document.body.innerHTML = "";
});

describe("ObservationRecord", () => {
	it("shows nested components and filters them to the abnormal ones", async () => {
		mount({
			name: "OBS-1",
			label: "Panel",
			level: 1,
			status: "Approved",
			has_component: true,
			children: [
				test("First", { result: "9", flag: "high" }),
				test("Second", { result: "3", flag: "normal" }),
				test("Third", { result: null }),
				{
					name: "OBS-2",
					label: "Sub panel",
					level: 2,
					has_component: true,
					children: [test("Fourth", { result: "0", flag: "low" })],
				},
			],
		});
		expect(texts(".ph-flag-counts .ph-flag")).toEqual([
			"↑1High",
			"↓1Low",
			"1Normal",
			"1 Pending",
		]);
		expect(texts(".ph-result-pills li")).toHaveLength(2);

		target.querySelector(".ph-toggle-record").click();
		await nextTick();
		expect(texts("td.ph-col-test strong")).toEqual([
			"First",
			"Second",
			"Third",
			"Fourth",
		]);
		expect(target.querySelector(".ph-panel-children h4").textContent).toBe(
			"Sub panel",
		);

		target.querySelectorAll(".ph-segmented button")[1].click();
		await nextTick();
		expect(texts("td.ph-col-test strong")).toEqual(["First", "Fourth"]);
	});

	it("shows a single value in one row and its details on request", async () => {
		mount(
			test("Eosinophils", {
				result: "4",
				unit: "%",
				flag: "normal",
				method: "Microscopy",
				sample: "Serum",
			}),
		);
		expect(target.querySelector(".ph-single-result").textContent).toContain(
			"Eosinophils",
		);
		expect(target.querySelector(".ph-results")).toBeNull();
		expect(target.querySelector(".ph-single-details")).toBeNull();

		target.querySelector(".ph-toggle-record").click();
		await nextTick();
		expect(target.querySelector(".ph-sample-strip").textContent).toContain("Serum");
		expect(target.querySelector(".ph-single-details").textContent).toContain(
			"Microscopy",
		);
	});
});
