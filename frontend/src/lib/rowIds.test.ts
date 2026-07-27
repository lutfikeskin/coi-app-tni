import { describe, expect, it } from "vitest";

import { ROW_ID_KEY, stripRowIds, withRowId, withRowIds } from "./rowIds";

describe("rowIds", () => {
  it("assigns a stable client id and strips it for API payloads", () => {
    const rows = withRowIds([{ vin: "A" }, { vin: "B" }, { vin: "C" }]);
    expect(new Set(rows.map((row) => row[ROW_ID_KEY])).size).toBe(3);

    const middleRemoved = rows.filter((_, index) => index !== 1);
    expect(middleRemoved.map((row) => row.vin)).toEqual(["A", "C"]);
    expect(middleRemoved[0][ROW_ID_KEY]).toBe(rows[0][ROW_ID_KEY]);
    expect(middleRemoved[1][ROW_ID_KEY]).toBe(rows[2][ROW_ID_KEY]);

    expect(stripRowIds(middleRemoved)).toEqual([{ vin: "A" }, { vin: "C" }]);
  });

  it("keeps an existing row id when rehydrating", () => {
    const first = withRowId({ vin: "A" });
    const again = withRowId(first);
    expect(again[ROW_ID_KEY]).toBe(first[ROW_ID_KEY]);
  });
});
