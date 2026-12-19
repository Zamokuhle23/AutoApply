export interface Skill {
  name: string;
  level: string;
  evidence: string;
  source: string;
}

export interface Experience {
  employer: string;
  title: string;
  start_date: string;
  end_date: string;
  location: string;
  responsibilities: string[];
  achievements: string[];
  source: string;
}

export interface Education {
  institution: string;
  degree: string;
  field: string;
  start_date: string;
  end_date: string;
  source: string;
}

export interface Certification {
  name: string;
  issuer: string;
  date: string;
  source: string;
}

export interface Project {
  name: string;
  description: string;
  url: string;
  highlights: string[];
  source: string;
}

export interface Language {
  name: string;
  level: string;
  source: string;
}

export interface ApplicationFact {
  key: string;
  label: string;
  value: string;
  source: string;
}

export interface Preferences {
  target_titles: string[];
  target_locations: string[];
  work_modes: string[];
  employment_types: string[];
  min_salary: number | null;
  currency: string;
  willing_to_relocate: boolean | null;
  notice_period: string;
}

export interface ProfileData {
  full_name: string;
  email: string;
  phone: string;
  location: string;
  linkedin: string;
  github: string;
  portfolio: string;
  headline: string;
  summary: string;
  work_authorization: string;
  salary_expectation: string;
  cover_letter_context: string;
  years_experience: number | null;
  skills: Skill[];
  experience: Experience[];
  education: Education[];
  certifications: Certification[];
  projects: Project[];
  languages: Language[];
  application_facts: ApplicationFact[];
  preferences: Preferences;
}

export interface ProfileResponse {
  data: ProfileData;
  verified: boolean;
  imported_from: string | null;
  completeness: number;
  updated_at: string | null;
  import_note?: string;
}

export interface JobRequirements {
  mandatory_requirements: string[];
  preferred_requirements: string[];
  responsibilities: string[];
  technical_skills: string[];
  experience_level: string;
  min_years_experience: number | null;
  education_requirements: string[];
  certification_requirements: string[];
  location_requirements: string;
  work_authorization_requirements: string;
  salary_information: string;
  application_questions: string[];
  special_instructions: string[];
  extraction_method: string;
}

export interface MatchResult {
  score: number;
  recommendation: string;
  breakdown: Record<string, number>;
  weights: Record<string, number>;
  strong_evidence: string[];
  weak_evidence: string[];
  missing_mandatory: string[];
  unknown_information: string[];
  summary: string;
  method: string;
  disclaimer: string;
}

export interface Job {
  id: number;
  title: string;
  company: string;
  location: string;
  work_mode: string;
  employment_type: string;
  salary_min: number | null;
  salary_max: number | null;
  currency: string;
  description: string;
  application_url: string;
  source: string;
  source_job_id: string | null;
  posted_date: string | null;
  closing_date: string | null;
  requirements: JobRequirements;
  fit: MatchResult;
  fit_score: number | null;
  status: string;
  user_notes: string;
  canonical_url: string | null;
  listing_url: string;
  company_careers_url: string | null;
  external_apply_url: string | null;
  application_route: string;
  application_provider: string;
  application_route_evidence: string;
  route_resolution_status: string;
  redirect_chain: string[];
  route_resolved_at: string | null;
  global_remote_eligibility: string;
  eligibility: Record<string, any>;
  seniority: string;
  saved_search_id: number | null;
  startup: boolean;
  funding_round: string;
  funding_date: string | null;
  company_domain: string | null;
  first_discovered: string | null;
  last_checked: string | null;
  updated_at: string | null;
  document_count: number;
  application_id: number | null;
}

export interface GeneratedExperience {
  employer: string;
  title: string;
  start_date: string;
  end_date: string;
  bullets: string[];
}

export interface GeneratedAnswer {
  question: string;
  answer: string;
  needs_confirmation: boolean;
  source: string;
}

export interface DocumentContent {
  summary: string;
  skills: string[];
  experience: GeneratedExperience[];
  education: string[];
  certifications: string[];
  cover_letter: string;
  answers: GeneratedAnswer[];
}

export interface JobDocument {
  id: number;
  job_id: number | null;
  kind: string;
  title: string;
  content: DocumentContent;
  text: string;
  status: string;
  version: number;
  provider_name: string | null;
  model: string | null;
  prompt_version: string | null;
  change_summary: string;
  issues: string[];
  has_docx: boolean;
  has_pdf: boolean;
  created_at: string | null;
}

export interface Provider {
  id: number;
  name: string;
  kind: string;
  base_url: string;
  model: string;
  has_api_key: boolean;
  is_local: boolean;
  enabled: boolean;
  temperature: number;
  max_tokens: number | null;
  timeout: number;
  context_window: number | null;
  extra_headers: Record<string, string>;
  last_test: Record<string, unknown>;
}

export interface RoutingSettings {
  default_provider_id: number | null;
  fallback_provider_id: number | null;
  task_providers: Record<string, number | null>;
}

export interface AppSettings {
  routing: RoutingSettings;
  scoring_weights: Record<string, number>;
  local_only: boolean;
  allow_remote_ai: boolean;
  provider_count: number;
}

export interface ApplicationEvent {
  id: number;
  status: string;
  note: string;
  created_at: string | null;
}

export interface Application {
  id: number;
  job_id: number;
  job_title: string;
  company: string;
  status: string;
  application_url: string;
  documents: number[];
  document_labels: string[];
  answers: Array<Record<string, unknown>>;
  notes: string;
  next_action: string;
  applied_at: string | null;
  submission_confirmed_at: string | null;
  created_at: string | null;
  updated_at: string | null;
  events: ApplicationEvent[];
}

export interface DashboardData {
  counts: Record<string, number>;
  recent_activity: LogEntry[];
  provider_status: Record<string, unknown>;
  profile_ready: boolean;
  profile_completeness: number;
  top_matches: Array<{
    id: number;
    title: string;
    company: string;
    fit_score: number | null;
    recommendation: string | null;
    status: string;
  }>;
}

export interface LogEntry {
  id: number;
  level: string;
  event: string;
  message: string;
  meta: Record<string, unknown>;
  created_at: string | null;
}

export interface BrowserSession {
  session_id: string;
  job_id: number;
  application_id: number;
  url: string;
  status: string;
  paused_reason: string | null;
  screenshot: string | null;
  filled: Array<{ label: string; key: string; value: string }>;
  skipped: Array<{ label: string; reason: string }>;
  has_screenshot: boolean;
  message?: string;
  verified?: boolean;
  documents?: JobDocument[];
}


export interface SavedSearch {
  id: number;
  name: string;
  criteria: Record<string, unknown>;
  sources: string[];
  enabled: boolean;
  schedule_enabled: boolean;
  interval_hours: number;
  jitter_minutes: number;
  next_run_at: string | null;
  last_success_at: string | null;
  consecutive_failures: number;
  source_health: Record<string, any>;
  last_run_at: string | null;
  last_result: Record<string, any>;
  created_at: string | null;
  updated_at: string | null;
}

export interface DiscoverySource {
  key: string;
  label: string;
  kind: string;
  note: string;
  enabled: boolean;
  disabled_reason: string;
}

export interface SearchLink {
  name: string;
  url: string;
  note: string;
}

export interface FundingSignal {
  id: number;
  company: string;
  round: string;
  amount: string;
  announced_date: string | null;
  source: string;
  url: string;
  summary: string;
  watched: boolean;
  created_at: string | null;
}

export interface WatchlistEntry {
  id: number;
  company: string;
  domain: string | null;
  ats_type: string | null;
  ats_slug: string | null;
  enabled: boolean;
  notes: string;
  created_at: string | null;
}

export interface Contact {
  id: number;
  company: string;
  name: string;
  role: string;
  email: string;
  job_id: number | null;
  source: string;
  notes: string;
  created_at: string | null;
}

export interface SMTPSettings {
  host: string;
  port: number;
  username: string;
  from_email: string;
  from_name: string;
  use_tls: boolean;
  use_ssl: boolean;
  daily_limit: number;
  has_password: boolean;
  configured: boolean;
}

export interface Outreach {
  id: number;
  job_id: number | null;
  contact_id: number | null;
  company: string;
  contact_name: string;
  contact_email: string;
  subject: string;
  body: string;
  status: string;
  provider_name: string | null;
  model: string | null;
  prompt_version: string | null;
  issues: string[];
  approved_at: string | null;
  sent_at: string | null;
  message_id: string | null;
  error: string;
  created_at: string | null;
  job_title: string | null;
}


export interface AutomationSettings {
  enabled: boolean;
  auto_shortlist: boolean;
  auto_generate_documents: boolean;
  auto_approve_clean_documents: boolean;
  min_fit: number;
  allowed_eligibility: string[];
  exclude_title_terms: string[];
  docs_per_batch: number;
  doc_kinds: string[];
  keep_discovery_running: boolean;
  interval_hours: number;
  jitter_minutes: number;
}

export interface AutomationStatus {
  settings: AutomationSettings;
  last_result: Record<string, any>;
  shortlisted_jobs: number;
  draft_documents: number;
  ready_to_apply?: number;
}


export interface AutonomySettings {
  auto_fill_applications: boolean;
  auto_attach_approved_documents: boolean;
  auto_submit_applications: boolean;
  auto_accept_legal_declarations: boolean;
  stop_on_captcha: boolean;
  require_review_for_unknown_fields: boolean;
}

export interface AutonomyResult {
  job_id: number;
  title: string;
  status: string;
  message: string;
  session_id?: string;
  unknown_required?: string[];
  unknown_optional?: string[];
  legal_blockers?: string[];
}

export interface AutonomyStatus {
  settings: AutonomySettings;
  last_result: {
    results?: AutonomyResult[];
    attempted?: number;
    submitted?: number;
    paused?: number;
    skipped?: number;
    ran_at?: string;
    settings?: AutonomySettings;
  };
  ready_to_apply: number;
  submitted: number;
  needs_human: number;
}
