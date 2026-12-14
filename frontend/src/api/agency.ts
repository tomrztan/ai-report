/** 机构资质管理 API —— 契约 T1~T17（SP-01/02/03） */
import { deleteRequest, getRequest, postRequest, putRequest } from './http';
import type { PageResult } from '@/types/common';
import type {
  CredentialVerifyPayload,
  CredentialVerifyResultResponse,
  OrgCredential,
  OrgCredentialCreateResult,
  OrgCredentialDeleteResult,
  OrgCredentialDetail,
  OrgCredentialListQuery,
  OrgCredentialPayload,
  PersonnelCreateResult,
  PersonnelCredential,
  PersonnelCredentialPayload,
  PersonnelListQuery,
  ServiceRecord,
  ServiceRecordCreateResult,
  ServiceRecordListQuery,
  ServiceRecordPayload,
} from '@/types/agency';

const BASE = '/api/org-credentials';

/** T1 登记机构资质（SP-01） */
export function createOrgCredential(body: OrgCredentialPayload) {
  return postRequest<OrgCredentialCreateResult>(BASE, body);
}

/** T2 机构资质分页列表 */
export function listOrgCredentials(query: OrgCredentialListQuery) {
  return getRequest<PageResult<OrgCredential>>(BASE, query);
}

/** T3 机构资质详情 */
export function getOrgCredential(credentialId: string) {
  return getRequest<OrgCredentialDetail>(`${BASE}/${encodeURIComponent(credentialId)}`);
}

/** T4 更新机构资质 */
export function updateOrgCredential(credentialId: string, body: OrgCredentialPayload) {
  return putRequest<OrgCredentialDetail>(`${BASE}/${encodeURIComponent(credentialId)}`, body);
}

/** T5 删除机构资质（级联删人员资质；服务记录保留并置空） */
export function deleteOrgCredential(credentialId: string) {
  return deleteRequest<OrgCredentialDeleteResult>(`${BASE}/${encodeURIComponent(credentialId)}`);
}

/** T6 机构资质核验（规则核验 + 人工确认，不依赖外部数据源） */
export function verifyOrgCredential(
  credentialId: string,
  body: Omit<CredentialVerifyPayload, 'credential_id'> = {},
) {
  return postRequest<CredentialVerifyResultResponse>(`${BASE}/verify`, {
    credential_id: credentialId,
    ...body,
  });
}

/** T7 新增人员资质（SP-02，身份证号明文仅用于请求） */
export function createPersonnel(body: PersonnelCredentialPayload) {
  return postRequest<PersonnelCreateResult>(`${BASE}/personnel`, body);
}

/** T8 人员资质分页列表 */
export function listPersonnel(query: PersonnelListQuery) {
  return getRequest<PageResult<PersonnelCredential>>(`${BASE}/personnel`, query);
}

/** T9 人员资质详情 */
export function getPersonnel(personId: string) {
  return getRequest<PersonnelCredential>(`${BASE}/personnel/${encodeURIComponent(personId)}`);
}

/** T10 更新人员资质 */
export function updatePersonnel(personId: string, body: PersonnelCredentialPayload) {
  return putRequest<PersonnelCredential>(
    `${BASE}/personnel/${encodeURIComponent(personId)}`,
    body,
  );
}

/** T11 删除人员资质 */
export function deletePersonnel(personId: string) {
  return deleteRequest<{ person_id: string; deleted: boolean }>(
    `${BASE}/personnel/${encodeURIComponent(personId)}`,
  );
}

/** T12 人员资质核验 */
export function verifyPersonnel(
  personId: string,
  body: Omit<CredentialVerifyPayload, 'credential_id'> = {},
) {
  return postRequest<CredentialVerifyResultResponse>(
    `${BASE}/personnel/${encodeURIComponent(personId)}/verify`,
    body,
  );
}

/** T13 登记技术服务记录（SP-03，archive_deadline 由服务端按工作日计算） */
export function createServiceRecord(body: ServiceRecordPayload) {
  return postRequest<ServiceRecordCreateResult>(`${BASE}/service-records`, body);
}

/** T14 服务记录分页列表（含归档时限过滤） */
export function listServiceRecords(query: ServiceRecordListQuery) {
  return getRequest<PageResult<ServiceRecord>>(`${BASE}/service-records`, query);
}

/** T15 服务记录详情 */
export function getServiceRecord(recordId: string) {
  return getRequest<ServiceRecord>(`${BASE}/service-records/${encodeURIComponent(recordId)}`);
}

/** T16 更新服务记录（含归档登记；资质未核验时 40903） */
export function updateServiceRecord(recordId: string, body: ServiceRecordPayload) {
  return putRequest<ServiceRecord>(
    `${BASE}/service-records/${encodeURIComponent(recordId)}`,
    body,
  );
}

/** T17 删除服务记录 */
export function deleteServiceRecord(recordId: string) {
  return deleteRequest<{ record_id: string; deleted: boolean }>(
    `${BASE}/service-records/${encodeURIComponent(recordId)}`,
  );
}
