import type {
  ProcessPoliciesReviewCollectionEditor,
  ProcessPoliciesReviewData,
} from "../../api/client";
import { ROW_ID_KEY, stripRowIds, withRowId, withRowIds } from "../../lib/rowIds";

export type CollectionKind = "vehicles" | "drivers" | "coverages" | "interests";
export type CollectionRow = Record<string, string> & { [ROW_ID_KEY]?: string };

export type ReviewEditorState = {
  display: ProcessPoliciesReviewData;
  draftVersion: number;
  saveKey: string;
  skipKey: string;
  policyValues: Record<string, string>;
  vehicleRows: CollectionRow[];
  driverRows: CollectionRow[];
  coverageRows: CollectionRow[];
  interestRows: CollectionRow[];
  collectionsPresent: Record<CollectionKind, boolean>;
  duplicateAction: string;
  confirmExistingUpdate: boolean;
  customerMatchAction: string;
  confirmCustomerId: number | null;
  commercialOwnerName: string;
  relatedPolicyId: number | null;
  relationshipType: string;
  dirty: boolean;
  draftNotice: string;
  draftError: unknown;
};

export type ReviewEditorAction =
  | { type: "hydrate"; data: ProcessPoliciesReviewData; notice?: string }
  | { type: "draftSaved"; data: ProcessPoliciesReviewData }
  | { type: "setPolicyField"; name: string; value: string }
  | { type: "setCollectionCell"; kind: CollectionKind; index: number; field: string; value: string }
  | { type: "addCollectionRow"; kind: CollectionKind; template: CollectionRow }
  | { type: "removeCollectionRow"; kind: CollectionKind; index: number }
  | { type: "setDuplicateAction"; value: string }
  | { type: "setConfirmExistingUpdate"; value: boolean }
  | { type: "confirmCustomer"; customerId: number | null }
  | { type: "denyCustomer" }
  | { type: "setCommercialOwnerName"; value: string }
  | { type: "setRelatedPolicy"; policyId: number; relationshipType: string }
  | { type: "setDraftError"; error: unknown }
  | { type: "clearDirty" };

export function editorRows(editor: ProcessPoliciesReviewCollectionEditor | null | undefined): CollectionRow[] {
  return withRowIds((editor?.rows ?? []).map((row) => ({ ...(row.values ?? {}) })));
}

export function buildCollections(
  vehicleRows: CollectionRow[],
  driverRows: CollectionRow[],
  coverageRows: CollectionRow[],
  interestRows: CollectionRow[],
  present: Record<CollectionKind, boolean>,
) {
  return {
    vehicles: present.vehicles ? stripRowIds(vehicleRows) : null,
    drivers: present.drivers ? stripRowIds(driverRows) : null,
    coverages: present.coverages ? stripRowIds(coverageRows) : null,
    interests: present.interests ? stripRowIds(interestRows) : null,
  };
}

export function policyMap(data: ProcessPoliciesReviewData) {
  const next: Record<string, string> = {};
  for (const field of data.editable_policy_fields ?? []) {
    next[field.name] = field.value;
  }
  return next;
}

function customerMatchActionFrom(data: ProcessPoliciesReviewData): string {
  if (data.customer_match?.denied) return "deny";
  if (data.customer_match?.confirmed_customer_id) return "confirm";
  return "";
}

function collectionsPresentFrom(data: ProcessPoliciesReviewData): Record<CollectionKind, boolean> {
  return {
    vehicles: Boolean(data.vehicle_editor?.enabled),
    drivers: Boolean(data.driver_editor?.enabled),
    coverages: Boolean(data.coverage_editor?.enabled),
    interests: Boolean(data.interest_editor?.enabled),
  };
}

function markDirty(state: ReviewEditorState): ReviewEditorState {
  return { ...state, dirty: true, draftNotice: "", draftError: null };
}

function hydrateFrom(data: ProcessPoliciesReviewData, notice?: string): Omit<ReviewEditorState, "saveKey" | "skipKey" | "confirmExistingUpdate" | "relatedPolicyId" | "relationshipType"> {
  return {
    display: data,
    draftVersion: data.draft_version ?? 0,
    policyValues: policyMap(data),
    vehicleRows: editorRows(data.vehicle_editor),
    driverRows: editorRows(data.driver_editor),
    coverageRows: editorRows(data.coverage_editor),
    interestRows: editorRows(data.interest_editor),
    collectionsPresent: collectionsPresentFrom(data),
    duplicateAction: data.selected_duplicate_action || "",
    customerMatchAction: customerMatchActionFrom(data),
    confirmCustomerId: data.customer_match?.confirmed_customer_id ?? data.customer_match?.customer_id ?? null,
    commercialOwnerName: data.customer_match?.commercial_owner_name || "",
    dirty: false,
    draftNotice: notice ?? (data.draft_notice || ""),
    draftError: null,
  };
}

export function createInitialReviewState(initial: ProcessPoliciesReviewData): ReviewEditorState {
  return {
    ...hydrateFrom(initial),
    saveKey: initial.save_idempotency_key ?? "",
    skipKey: initial.skip_idempotency_key ?? "",
    confirmExistingUpdate: false,
    relatedPolicyId: null,
    relationshipType: "",
  };
}

function collectionRows(state: ReviewEditorState, kind: CollectionKind): CollectionRow[] {
  switch (kind) {
    case "vehicles":
      return state.vehicleRows;
    case "drivers":
      return state.driverRows;
    case "coverages":
      return state.coverageRows;
    case "interests":
      return state.interestRows;
    default: {
      const _exhaustive: never = kind;
      return _exhaustive;
    }
  }
}

function withCollectionRows(state: ReviewEditorState, kind: CollectionKind, rows: CollectionRow[]): ReviewEditorState {
  switch (kind) {
    case "vehicles":
      return { ...state, vehicleRows: rows };
    case "drivers":
      return { ...state, driverRows: rows };
    case "coverages":
      return { ...state, coverageRows: rows };
    case "interests":
      return { ...state, interestRows: rows };
    default: {
      const _exhaustive: never = kind;
      return _exhaustive;
    }
  }
}

export function reviewEditorReducer(state: ReviewEditorState, action: ReviewEditorAction): ReviewEditorState {
  switch (action.type) {
    case "hydrate":
      return {
        ...state,
        ...hydrateFrom(action.data, action.notice),
        confirmExistingUpdate: false,
        relatedPolicyId: null,
        relationshipType: "",
      };
    case "draftSaved":
      return {
        ...state,
        draftVersion: action.data.draft_version ?? 0,
        display: {
          ...state.display,
          draft_version: action.data.draft_version,
          has_draft: action.data.has_draft,
          draft_notice: action.data.draft_notice,
          draft_notice_tone: action.data.draft_notice_tone,
          editable_policy_fields: action.data.editable_policy_fields,
          vehicle_editor: action.data.vehicle_editor,
          driver_editor: action.data.driver_editor,
          coverage_editor: action.data.coverage_editor,
          interest_editor: action.data.interest_editor,
        },
        dirty: false,
        draftNotice: action.data.draft_notice || "Draft saved.",
        draftError: null,
      };
    case "setPolicyField":
      return markDirty({
        ...state,
        policyValues: { ...state.policyValues, [action.name]: action.value },
      });
    case "setCollectionCell": {
      const rows = collectionRows(state, action.kind).map((row, index) => (
        index === action.index ? { ...row, [action.field]: action.value } : row
      ));
      return markDirty({
        ...withCollectionRows(state, action.kind, rows),
        collectionsPresent: { ...state.collectionsPresent, [action.kind]: true },
      });
    }
    case "addCollectionRow":
      return markDirty({
        ...withCollectionRows(state, action.kind, [...collectionRows(state, action.kind), withRowId(action.template)]),
        collectionsPresent: { ...state.collectionsPresent, [action.kind]: true },
      });
    case "removeCollectionRow":
      return markDirty({
        ...withCollectionRows(
          state,
          action.kind,
          collectionRows(state, action.kind).filter((_, index) => index !== action.index),
        ),
        collectionsPresent: { ...state.collectionsPresent, [action.kind]: true },
      });
    case "setDuplicateAction":
      return markDirty({ ...state, duplicateAction: action.value });
    case "setConfirmExistingUpdate":
      return { ...state, confirmExistingUpdate: action.value };
    case "confirmCustomer":
      return markDirty({ ...state, customerMatchAction: "confirm", confirmCustomerId: action.customerId });
    case "denyCustomer":
      return markDirty({ ...state, customerMatchAction: "deny", confirmCustomerId: null });
    case "setCommercialOwnerName":
      return markDirty({ ...state, commercialOwnerName: action.value });
    case "setRelatedPolicy":
      return markDirty({
        ...state,
        relatedPolicyId: action.policyId,
        relationshipType: action.relationshipType,
      });
    case "setDraftError":
      return { ...state, draftError: action.error };
    case "clearDirty":
      return { ...state, dirty: false };
    default: {
      const _exhaustive: never = action;
      return _exhaustive;
    }
  }
}

export function emptyCollectionTemplate(fields: string[]): CollectionRow {
  return withRowId(Object.fromEntries(fields.map((field) => [field, ""])));
}
