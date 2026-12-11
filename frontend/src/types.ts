export type Fields = Record<string, string | number>;
export type Kind = "customer" | "order";
export type Receipt = {
  operation: string;
  kind: Kind;
  id: string;
  sourceVersion: number;
  payloadHash: string;
  etag: string;
  committedAt: string;
};
export type Op = {
  seq: number;
  kind: Kind;
  recordId: string;
  sourceVersion: number;
  source: Fields;
  payload: Fields | null;
  state: string;
  reason: string;
  attempts: number;
  revision: number;
  baseEtag: string | null;
  requestBody: {
    operation: string;
    sourceVersion: number;
    payload: Fields;
  } | null;
  receipt: Receipt | null;
  updated: string;
  planHash: string;
};
export type Journal = {
  id: number;
  seq: number;
  event: string;
  detail: string;
  at: string;
};
export type Workspace = {
  cursor: number;
  highwater: number;
  operations: Op[];
  totalOperations: number;
  journal: Journal[];
  contract: string;
  csrf?: string;
  updatedAt: string;
  localOnly: boolean;
};
export type BusinessRecord = {
  kind: Kind;
  id: string;
  version: number;
  payload: Fields;
  etag: string;
  operation: string | null;
  updated: string;
};
export type System = {
  ready: boolean;
  records: BusinessRecord[];
  error?: string;
};
export type Systems = { source: System; crm: System };
export type Comparison = {
  operation: Op;
  target: BusinessRecord | null;
  comparisonHash: string;
};
export type Showcase = {
  readOnly: true;
  state: Workspace;
  systems: Systems;
  comparisons: Record<string, Comparison>;
  curation: { actualHttpEvidence: boolean; scope: string };
};
