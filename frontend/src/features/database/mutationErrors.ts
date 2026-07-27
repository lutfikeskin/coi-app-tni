import { ApiError } from "../../api/client";

export function isConflict(error: unknown) {
  return error instanceof ApiError && error.status === 409;
}
