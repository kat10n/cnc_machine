/**
 * Типы повторяют Pydantic-контракты выбранной сборки API.
 * Источник: worker/cnc_team/contracts.py, worker/cnc_team/run_store.py, api/views.py.
 * При изменении схемы сверяй GET /openapi.json.
 */

export type RunStatus = 'queued' | 'running' | 'completed' | 'blocked' | 'needs_engineer' | 'failed';
export type RunMode = 'live' | 'fixture';
export type ViewKind = 'route' | 'forecast' | 'documents' | 'comparison' | 'rules';

export interface RunRecord {
  run_id: string;
  parent_run_id: string | null;
  part_id: string;
  revision: string;
  mode: RunMode;
  status: RunStatus;
  created_at: string;
  updated_at: string;
  reason: string | null;
  error_code: string | null;
}

export interface SourceRef {
  file_id: string;
  locator: string;
}

export interface RunContext {
  purpose: 'case' | 'fixture';
  run_id: string;
  part_id: string;
  revision: string;
  as_of: string;
  dataset_version: string;
  parent_run_id: string | null;
}

export interface Job {
  material: string;
  stock_mm: [number, number, number];
  lot_size: number;
  source: SourceRef;
}

export type MachineId = 'M01' | 'M02' | 'M03';

export interface MachineRisk {
  machine_id: MachineId;
  probability: number | null;
  status: 'estimated' | 'active_failure' | 'insufficient_data';
  reason: string | null;
}

export interface ForecastMetrics {
  metric: string;
  value: number;
  training_rows: number;
  validation_rows: number;
  validation_start: string;
  validation_end: string;
}

export interface ForecastOutput {
  context: RunContext;
  model_version: string;
  horizon_hours: 24;
  risks: MachineRisk[];
  feature_names: string[];
  alert_threshold: number | null;
  data_notes: string[];
  metrics: ForecastMetrics | null;
}

export interface StationCandidate {
  workstation_id: string;
  status: 'selected' | 'alternative' | 'rejected';
  code: string;
  message: string;
  source: SourceRef;
  risk: number | null;
}

export interface Issue {
  code: string;
  message: string;
  source: SourceRef;
  operation_number: string | null;
  op_uid: string | null;
  candidates: StationCandidate[];
}

export interface Operation {
  number: string;
  operation_code: string;
  workstation_id: string;
  feature_ids: string[];
  setup: string;
  rationale: string;
  sources: SourceRef[];
  depends_on: string[];
  setup_min_per_batch: number | null;
  piece_min: number | null;
  op_uid: string | null;
  candidates: StationCandidate[];
}

export interface Transition {
  operation_number: string;
  transition_code: string;
  description: string;
  setup: string;
  sources: SourceRef[];
  tool_id: string | null;
  fixture_id: string | null;
  holder_id: string | null;
  mode_id: string | null;
  spindle_rpm: number | null;
  feed_mm_min: number | null;
  depth_mm: number | null;
}

export interface Requirement {
  requirement_id: string;
  feature_id: string;
  parameter: string;
  instrument_id: string | null;
  source: SourceRef;
  nominal: number | string | null;
  lower: number | null;
  upper: number | null;
  unit: string | null;
  datum_ids: string[];
}

export interface Inspection {
  operation_number: string;
  requirement_id: string;
  instrument_id: string;
  method: string;
  sources: SourceRef[];
  lower: number | null;
  upper: number | null;
  unit: string | null;
  conclusion: 'Подлежит измерению';
}

export type DocumentKind =
  | 'route_card'
  | 'operation_card'
  | 'inspection_card'
  | 'input_summary'
  | 'risk_summary'
  | 'questions'
  | 'sketch';

export interface DocumentRef {
  kind: DocumentKind;
  artifact_id: string;
  operation_numbers: string[];
  section: string | null;
}

export interface OperationView {
  operation: Operation;
  transitions: Transition[];
  requirements: Requirement[];
  inspections: Inspection[];
  documents: DocumentRef[];
}

export interface RunResult {
  run: RunRecord;
  context: RunContext | null;
  job: Job | null;
  rules?: RulesOutput | null;
  forecast: ForecastOutput | null;
  operations: OperationView[];
  documents: DocumentRef[];
  issues: Issue[];
  attempts: number;
}

export interface OperationChange {
  op_uid: string;
  kind: 'added' | 'removed' | 'changed';
  before: OperationView | null;
  after: OperationView | null;
  reason: string;
}

export interface Comparison {
  before_run_id: string;
  after_run_id: string;
  before_status: RunStatus;
  after_status: RunStatus;
  availability_changes: Record<string, boolean>;
  changes: OperationChange[];
  issues: Issue[];
}

export interface Rule {
  rule_id: string;
  quote: string;
  applies_to: string;
  source: SourceRef;
}

export interface RuleQuestionAnswer {
  question: string;
  method: 'search' | 'local' | 'alice';
  model_id: string;
  status: 'answered' | 'no_answer' | 'unavailable' | 'invalid_response';
  matches: Rule[];
  note: string | null;
}

export interface RulesOutput {
  rules: Rule[];
  pending_rules: Rule[];
  reference_only_rules: Rule[];
  question_answer: RuleQuestionAnswer | null;
}

export const TERMINAL_STATUSES: readonly RunStatus[] = ['completed', 'blocked', 'needs_engineer', 'failed'];

export function isTerminal(status: RunStatus): boolean {
  return TERMINAL_STATUSES.includes(status);
}
