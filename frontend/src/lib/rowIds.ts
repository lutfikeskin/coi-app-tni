/** Client-only stable identity for editable collection rows. Never send to the API. */
export const ROW_ID_KEY = "_rowId";

export type WithRowId<T extends Record<string, unknown>> = T & { [ROW_ID_KEY]: string };

export function withRowId<T extends Record<string, unknown>>(row: T): WithRowId<T> {
  if (typeof row[ROW_ID_KEY] === "string" && row[ROW_ID_KEY]) {
    return row as WithRowId<T>;
  }
  return { ...row, [ROW_ID_KEY]: crypto.randomUUID() };
}

export function withRowIds<T extends Record<string, unknown>>(rows: T[]): Array<WithRowId<T>> {
  return rows.map((row) => withRowId(row));
}

export function stripRowIds<T extends Record<string, unknown>>(
  rows: Array<T & { [ROW_ID_KEY]?: string }>,
): T[] {
  return rows.map((row) => {
    const next = { ...row };
    delete next[ROW_ID_KEY];
    return next as T;
  });
}

export function rowKey(row: { [ROW_ID_KEY]?: string }, fallback: string): string {
  return typeof row[ROW_ID_KEY] === "string" && row[ROW_ID_KEY] ? row[ROW_ID_KEY] : fallback;
}
