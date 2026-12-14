import { describe, expect, it } from "vitest";
import {
	abnormalOnly,
	allTests,
	flagCounts,
	isNarrative,
	levelCount,
	plainText,
	rangeBar,
} from "./observation";

const test = (name, flag) => ({ name, flag, has_component: false });
const panel = (name, level, children) => ({
	name,
	level,
	has_component: true,
	children,
});
const tree = panel("A", 1, [
	test("a1", "high"),
	test("a2", "normal"),
	panel("B", 2, [test("b1", "normal"), panel("C", 3, [test("c1", "low")])]),
	panel("D", 2, [test("d1", "normal")]),
]);

describe("observation tree", () => {
	it("reads the tests of every level", () => {
		expect(allTests(tree).map(row => row.name)).toEqual([
			"a1",
			"a2",
			"b1",
			"c1",
			"d1",
		]);
		expect(levelCount(tree)).toBe(3);
		expect(flagCounts(allTests(tree))).toEqual([
			{ flag: "high", count: 1 },
			{ flag: "low", count: 1 },
			{ flag: "normal", count: 3 },
		]);
	});

	it("keeps the panels leading to an abnormal test and drops the others", () => {
		const filtered = abnormalOnly(tree);
		expect(allTests(filtered).map(row => row.name)).toEqual(["a1", "c1"]);
		expect(filtered.children.map(row => row.name)).toEqual(["a1", "B"]);
		expect(abnormalOnly(panel("E", 1, [test("e1", "normal")]))).toBeNull();
	});
});

describe("rangeBar", () => {
	const bar = (result, low, high) => rangeBar({ result, range: { low, high } });

	it("places a value against a closed range", () => {
		expect(bar("15", 10, 20)).toEqual({ from: 25, width: 50, value: 50 });
	});
	it("reaches the edge of the bar on the open side of a range", () => {
		expect(bar("150", null, 200)).toEqual({
			from: 0,
			width: expect.any(Number),
			value: 50,
		});
		const open = bar("88", 44, null);
		expect(open.from + open.width).toBe(100);
		expect(open.value).toBe(100);
	});
	it("keeps a far-off value on the bar", () => {
		expect(bar("900", 10, 20).value).toBe(100);
		expect(bar("1,200", 1000, 2000).value).toBeCloseTo(35);
	});
	it("is left out without a number or a range", () => {
		expect(bar("<5", 1, 6)).toBeNull();
		expect(bar("", 1, 6)).toBeNull();
		expect(bar("5", null, null)).toBeNull();
	});
});

describe("text", () => {
	it("reads stored markup as text without losing comparison signs", () => {
		expect(plainText("<div><p>Blasts &lt;5%</p><p>Repeat</p></div>")).toBe(
			"Blasts <5% Repeat",
		);
		expect(plainText(null)).toBe("");
	});
	it("treats reports and long text as narrative", () => {
		expect(isNarrative({ result: "Negative", data_type: "Text" })).toBe(false);
		expect(isNarrative({ result: "Clear", category: "Imaging" })).toBe(true);
		expect(isNarrative({ result: "x".repeat(61), data_type: "Text" })).toBe(true);
		expect(isNarrative({ result: null, category: "Imaging" })).toBe(false);
	});
});
