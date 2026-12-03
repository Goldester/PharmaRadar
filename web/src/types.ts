export interface Model {
  data_series?: string
  overlay?: { pending?: number; pending_studies?: number; runtime?:string; warning?: string; source_timestamp?: string; encoder_date?: string; extended?: boolean }
  model_id: string
  target: string
  title: string
  target_definition: string
  horizon_months: number
  score_date: string
  issued_on: string | null
  model_issued_on?: string
  training_date?: string
  series_kind?: string
  model_sha256?: string
  validation_sha256?: string
  normalizer: string
  risk_set: string
  score_interpretation: string
  ranking_rows: number
  experimental: boolean
  risk: boolean
}
export interface Page<T> {
  total: number
  items: T[]
}
export interface Mol {
  molecule_id: string
  display: string
  phase: number | null
  trials: number
  sponsors: string[]
  rank?: number
  score?: number
}
export type Obj = Record<string, unknown>
export interface Molecule extends Mol {
  aliases: string[]
  identifiers: string[]
  identity: Obj
  models: Array<{
    model_id: string
    status: "scored" | "missing" | "ineligible"
    rank: number | null
    score: number | null
  }>
  conditions: string[]
  source: string
}
export interface Study {
  nct_id: string
  title: string
  sponsor: string
  phase: string
  status: string
  conditions: string[]
  interventions: string[]
  posted: string
  url: string
}
export interface Protocol extends Study {
  record: Obj
  links: Array<{ molecule_id: string; display: string; role: string }>
}
export interface Source {
  operations: string[]
  hint: string
  estimate_bytes: number | null
  required_bytes: number | null
  last: Obj | null
  id: string
  name: string
  category: string
  url: string
  terms_url: string
  access: string
  coverage: string
  redistribution: string
  commercial: string
  checked_at: string
  credentials: string[]
}
export interface Credential {
  id: string
  name: string
  description: string
  configured: boolean
  storage: string
  editable: boolean
}
