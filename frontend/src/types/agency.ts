/** 机构资质管理类型 —— 契约 T1~T17（SP-01/02/03） */
import type {
  ArchiveStatus,
  CertStatus,
  PersonType,
  ServiceType,
  VerifyStatus,
} from './common';

/** 资质核验明细项 */
export interface CredentialCheckItem {
  item: string;
  passed: boolean;
  evidence: string;
}

/** T6/T12 核验结果（verify_result） */
export interface CredentialVerifyResult {
  checked_items: CredentialCheckItem[];
  fail_reason: string | null;
  source: 'manual' | 'external';
}

/** T2 items 元素（org_credentials） */
export interface OrgCredential {
  credential_id: string;
  org_name: string;
  org_code: string | null;
  qualification_no: string | null;
  qualification_level: string | null;
  expiry_date: string | null;
  verify_status: VerifyStatus;
  /** 服务端即时计算：expiry_date 与当前日期比较 */
  cert_status_effective: CertStatus;
}

/** T3 响应 data */
export interface OrgCredentialDetail extends OrgCredential {
  business_scope: string[];
  issued_by: string | null;
  issue_date: string | null;
  legal_rep: string | null;
  verified_at: string | null;
  verify_result: CredentialVerifyResult | null;
  cert_file_path: string | null;
  remark: string | null;
  personnel_count: number;
  created_by: string | null;
  created_at: string;
  updated_at: string | null;
}

/** T1/T4 请求体 */
export interface OrgCredentialPayload {
  org_name?: string;
  org_code?: string;
  qualification_no?: string;
  qualification_level?: 'grade_a' | 'grade_b' | 'grade_c' | 'other';
  business_scope?: string[];
  issued_by?: string;
  issue_date?: string;
  expiry_date?: string;
  legal_rep?: string;
  remark?: string;
}

/** T2 查询参数 */
export interface OrgCredentialListQuery {
  org_name?: string;
  org_code?: string;
  qualification_level?: string;
  verify_status?: VerifyStatus;
  /** 到期预警窗口（天），默认 60 */
  expiring_within_days?: number;
  page?: number;
  page_size?: number;
}

/** T1 响应 data */
export interface OrgCredentialCreateResult {
  credential_id: string;
  org_name: string;
  verify_status: VerifyStatus;
  created_at: string;
}

/** T5 响应 data（级联删人员资质；服务记录保留并置空） */
export interface OrgCredentialDeleteResult {
  credential_id: string;
  deleted: boolean;
  cascaded: { personnel: number };
  retained: { service_records: number };
}

/** T6/T12 请求体 */
export interface CredentialVerifyPayload {
  credential_id?: string;
  check_items?: string[];
  source?: 'manual' | 'external';
}

/** T6/T12 响应 data */
export interface CredentialVerifyResultResponse {
  credential_id?: string;
  person_id?: string;
  verify_status: VerifyStatus;
  passed: boolean;
  verify_result: CredentialVerifyResult;
  verified_at: string;
  trace_id: string;
}

/** T8 items 元素（personnel_credentials；身份证号仅脱敏值） */
export interface PersonnelCredential {
  person_id: string;
  org_credential_id: string | null;
  org_name?: string;
  person_name: string;
  /** 响应中永远只有脱敏身份证号 */
  id_card_masked?: string;
  person_type: PersonType;
  cert_name: string | null;
  cert_no: string | null;
  cert_level: string | null;
  specialty: string | null;
  issue_date: string | null;
  expiry_date: string | null;
  cert_status: CertStatus;
  verify_status: VerifyStatus;
}

/** T7/T10 请求体（id_card_no 明文仅用于请求，服务端脱敏后存储） */
export interface PersonnelCredentialPayload {
  org_credential_id?: string;
  person_name?: string;
  id_card_no?: string;
  person_type?: PersonType;
  cert_name?: string;
  cert_no?: string;
  cert_level?: string;
  specialty?: string;
  issue_date?: string;
  expiry_date?: string;
  remark?: string;
}

/** T8 查询参数 */
export interface PersonnelListQuery {
  org_credential_id?: string;
  person_type?: PersonType;
  person_name?: string;
  cert_status?: CertStatus;
  verify_status?: VerifyStatus;
  expiring_within_days?: number;
  page?: number;
  page_size?: number;
}

/** T7 响应 data */
export interface PersonnelCreateResult {
  person_id: string;
  person_name: string;
  person_type: PersonType;
  cert_status: CertStatus;
  verify_status: VerifyStatus;
}

/** T14 items 元素（service_records） */
export interface ServiceRecord {
  record_id: string;
  service_no: string;
  task_id: string | null;
  task_no: string | null;
  service_type: ServiceType;
  client_name: string;
  service_date: string | null;
  report_issued_at: string | null;
  archive_deadline: string | null;
  archive_status: ArchiveStatus;
  /** 负值表示已超期 */
  days_remaining: number | null;
  overdue_days: number | null;
  archived_at: string | null;
}

/** T13/T16 请求体 */
export interface ServiceRecordPayload {
  service_no?: string;
  task_id?: string;
  org_credential_id?: string;
  service_type?: ServiceType;
  client_name?: string;
  service_date?: string;
  report_issued_at?: string;
  archive_location?: string;
  materials_count?: number;
  remark?: string;
  /** 仅允许 pending_archiving → archived，非法流转 40901 */
  archive_status?: ArchiveStatus;
  archived_at?: string;
}

/** T14 查询参数 */
export interface ServiceRecordListQuery {
  task_id?: string;
  client_name?: string;
  service_type?: ServiceType;
  archive_status?: ArchiveStatus;
  deadline_within_days?: number;
  overdue_only?: boolean;
  start_date?: string;
  end_date?: string;
  page?: number;
  page_size?: number;
}

/** T13 响应 data */
export interface ServiceRecordCreateResult {
  record_id: string;
  service_no: string;
  archive_status: ArchiveStatus;
  archive_deadline: string | null;
  workdays_limit: number;
  trace_id: string;
}
