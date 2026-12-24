import { beforeEach, describe, expect, it } from "vitest";
import { formatAge, temperatureInCelsius, toNumber } from "./format";

describe("format", () => {
	beforeEach(() => {
		globalThis.__ = text => text;
	});
	it("treats empty values as missing", () => {
		expect(toNumber(null)).toBe(null);
		expect(toNumber("")).toBe(null);
		expect(toNumber("0")).toBe(0);
	});
	it("converts Fahrenheit temperatures to Celsius", () => {
		expect(temperatureInCelsius("98.6")).toBeCloseTo(37, 5);
		expect(temperatureInCelsius("99")).toBeGreaterThan(37.2);
		expect(temperatureInCelsius("37.5")).toBe(37.5);
		expect(temperatureInCelsius("")).toBe(null);
	});
	it("shows months and days for infants", () => {
		const now = new Date(2026, 11, 14);
		expect(formatAge("1990-06-01", now)).toBe("36 yrs");
		expect(formatAge("2026-09-04", now)).toBe("3 mo 10 d");
		expect(formatAge("2026-10-14", now)).toBe("2 mo");
		expect(formatAge("2026-12-09", now)).toBe("5 d");
		expect(formatAge("", now)).toBe("");
	});
	it("never shows negative days for month-end births", () => {
		expect(formatAge("2026-01-31", new Date(2026, 2, 1))).toBe("1 mo 1 d");
		expect(formatAge("2026-01-31", new Date(2026, 1, 28))).toBe("28 d");
		expect(formatAge("2024-01-31", new Date(2024, 2, 1))).toBe("1 mo 1 d");
		expect(formatAge("2026-03-31", new Date(2026, 4, 1))).toBe("1 mo 1 d");
	});
});
