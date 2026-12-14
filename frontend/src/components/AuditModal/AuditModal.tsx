/**
 * 置信度审核弹窗（CF-03）：
 * 置信度评分展示 → 明细展开 → 内容对照 → 通过/驳回 + 备注（驳回必填）+ 可选人工修正数据。
 */
import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Alert,
  Descriptions,
  Form,
  Input,
  Modal,
  Radio,
  Space,
  Spin,
  Tabs,
  Tag,
  Tooltip,
  Typography,
  message,
} from 'antd';
import { getAudit, reviewAudit } from '@/api/audit';
import { notifyError } from '@/api/http';
import type { AuditReviewPayload } from '@/types/audit';
import ConfidenceTag, { ConfidenceGauge } from '@/components/common/ConfidenceTag';
import SchemaRenderer, { normalizeSchema } from '@/components/FormPreview/SchemaRenderer';
import { GENERATION_TYPE_TEXT } from '@/utils/constants';
import { formatDateTime } from '@/utils/format';
import { normalizeFilledData } from '@/utils/schemaAdapter';
import { buildEvidenceIndex, buildExtractEvidenceSummary } from '@/utils/recordGuards';
import FieldLabelPanel from './FieldLabelPanel';

const { Text } = Typography;

export interface AuditModalProps {
  open: boolean;
  /** audit_id = ai_results.result_id（契约 1.6） */
  auditId: string | null;
  onClose: () => void;
  onReviewed?: () => void;
}

interface ReviewFormValues {
  decision: 'approved' | 'rejected';
  comment?: string;
  correctedData?: string;
}

export default function AuditModal({ open, auditId, onClose, onReviewed }: AuditModalProps) {
  const [form] = Form.useForm<ReviewFormValues>();
  const queryClient = useQueryClient();
  const [decision, setDecision] = useState<'approved' | 'rejected'>('approved');

  const detailQuery = useQuery({
    queryKey: ['audit', auditId],
    queryFn: () => getAudit(auditId as string),
    enabled: open && Boolean(auditId),
  });

  useEffect(() => {
    if (open) {
      form.resetFields();
      setDecision('approved');
    }
  }, [open, form, auditId]);

  const reviewMutation = useMutation({
    mutationFn: (payload: AuditReviewPayload) => reviewAudit(auditId as string, payload),
    onSuccess: (result) => {
      message.success(`审核结论已提交：${result.review_status === 'approved' ? '通过' : '驳回'}`);
      queryClient.invalidateQueries({ queryKey: ['audits'] });
      queryClient.invalidateQueries({ queryKey: ['audit-stats'] });
      onReviewed?.();
      onClose();
    },
    onError: notifyError,
  });

  const handleOk = () => {
    form.validateFields().then((values) => {
      let corrected: Record<string, unknown> | undefined;
      if (values.correctedData && values.correctedData.trim()) {
        try {
          corrected = JSON.parse(values.correctedData) as Record<string, unknown>;
        } catch {
          message.error('人工修正数据必须是合法 JSON');
          return;
        }
      }
      reviewMutation.mutate({
        approved: values.decision === 'approved',
        comment: values.comment,
        corrected_data: corrected,
      });
    });
  };

  const detail = detailQuery.data;
  const schemaNodes = detail ? normalizeSchema(detail.template_schema) : [];

  /**
   * QL-06 置信度明细联动：confidence_details.extract_evidence 存在时，
   * 在评分区旁展示 verified / unverified 计数小标签（挂点=审核弹窗评分区；
   * 旧 ai_results 无该键时不渲染，明细 JSON 原样展示不受影响）。
   */
  const extractSummary = useMemo(
    () => buildExtractEvidenceSummary(detail?.confidence_details ?? null),
    [detail],
  );

  /**
   * 字段级人工标注（真值闭环）：confidence_details.evidence 收窄后的字段证据列表，
   * 旧 ai_results 无该键时为空数组（字段标注 Tab 内展示空态说明）。
   */
  const evidenceFields = useMemo(
    () => Array.from(buildEvidenceIndex(detail?.confidence_details ?? null).values()),
    [detail],
  );

  return (
    <Modal
      title={`人工审核 · ${auditId ?? ''}`}
      open={open}
      onCancel={onClose}
      onOk={handleOk}
      okText="提交审核结论"
      cancelText="取消"
      width={880}
      confirmLoading={reviewMutation.isPending}
      okButtonProps={{ danger: decision === 'rejected' }}
      destroyOnClose
    >
      {detailQuery.isPending || !detail ? (
        <div style={{ textAlign: 'center', padding: 40 }}>
          <Spin tip="加载审核详情..." />
        </div>
      ) : (
        <div className="oh-audit-modal-body">
          <Space size={16} align="center" wrap style={{ marginBottom: 12 }}>
            <ConfidenceGauge score={detail.confidence_score} />
            <Descriptions
              size="small"
              column={1}
              style={{ minWidth: 300 }}
              items={[
                {
                  key: 'type',
                  label: '生成类型',
                  children: GENERATION_TYPE_TEXT[detail.generation_type] ?? detail.generation_type,
                },
                {
                  key: 'strategy',
                  label: '审核策略',
                  children: (
                    <Space size={6} wrap>
                      <Tag bordered={false} color="blue">
                        {detail.review_strategy}
                      </Tag>
                      <Tag bordered={false}>{detail.review_status}</Tag>
                    </Space>
                  ),
                },
                { key: 'created', label: '生成时间', children: formatDateTime(detail.created_at) },
                { key: 'task', label: '检测任务', children: detail.task_id ?? '-' },
                { key: 'trace', label: 'trace_id', children: detail.trace_id ?? '-' },
              ]}
            />
            {extractSummary ? (
              <Space size={4} wrap>
                <Tooltip title="QL-01 字段级证据核验：verified=引文与原文逐字一致">
                  <Tag bordered={false} color="green">
                    证据核验 verified {extractSummary.verified_count ?? 0}
                  </Tag>
                </Tooltip>
                <Tooltip title="QL-01 机器未能证实的字段数，建议人工核对（明细见下方置信度 JSON 与表单内警示图标）">
                  <Tag bordered={false} color={extractSummary.unverified_count ? 'warning' : 'default'}>
                    unverified {extractSummary.unverified_count ?? 0}
                  </Tag>
                </Tooltip>
              </Space>
            ) : null}
          </Space>

          <Tabs
            size="small"
            style={{ marginBottom: 12 }}
            items={[
              {
                key: 'details',
                label: '置信度明细',
                children: detail.confidence_details ? (
                  <Alert
                    type="info"
                    showIcon
                    message="置信度明细（实体识别 / 关系抽取 / 逻辑推理 / 数据完整性）"
                    description={
                      <pre style={{ margin: 0, maxHeight: 160, overflow: 'auto', fontSize: 12 }}>
                        {JSON.stringify(detail.confidence_details, null, 2)}
                      </pre>
                    }
                  />
                ) : (
                  <Text type="secondary">该结果无置信度明细数据</Text>
                ),
              },
              {
                key: 'field-labels',
                label: `字段标注（${evidenceFields.length}）`,
                children: (
                  <FieldLabelPanel open={open} auditId={auditId} evidence={evidenceFields} />
                ),
              },
            ]}
          />

          {detail.review_comment ? (
            <Alert
              type="warning"
              showIcon
              style={{ marginBottom: 12 }}
              message={`历史审核意见（${formatDateTime(detail.reviewed_at)}）`}
              description={detail.review_comment}
            />
          ) : null}

          <div style={{ marginBottom: 12 }}>
            <div style={{ marginBottom: 6 }}>
              <Text strong>填充内容对照（与模板 Schema 同构）</Text>
              <Text type="secondary" style={{ marginLeft: 8 }}>
                缺失字段保留占位，不可删除或合并
              </Text>
            </div>
            <div style={{ maxHeight: 320, overflow: 'auto', border: '1px dashed rgba(5,5,5,0.12)', borderRadius: 8, padding: 10 }}>
              <SchemaRenderer schema={schemaNodes} data={normalizeFilledData(detail.content)} />
            </div>
          </div>

          <Form form={form} layout="vertical" initialValues={{ decision: 'approved' }}>
            <Form.Item name="decision" label="审核结论" rules={[{ required: true }]}>
              <Radio.Group
                onChange={(event) => setDecision(event.target.value as 'approved' | 'rejected')}
                options={[
                  { label: '通过', value: 'approved' },
                  { label: '驳回', value: 'rejected' },
                ]}
              />
            </Form.Item>
            <Form.Item
              name="comment"
              label="审核备注"
              extra={decision === 'rejected' ? '驳回时必填' : '选填'}
              rules={[
                ({ getFieldValue }) => ({
                  validator(_, value: string | undefined) {
                    if (getFieldValue('decision') !== 'rejected' || (value && value.trim())) {
                      return Promise.resolve();
                    }
                    return Promise.reject(new Error('驳回时必须填写驳回原因'));
                  },
                }),
              ]}
            >
              <Input.TextArea rows={2} maxLength={500} showCount placeholder="请填写审核意见" />
            </Form.Item>
            <Form.Item
              name="correctedData"
              label="人工修正后的填充数据（可选，JSON）"
              extra="修正数据将回流至审核反馈（CF-04），用于提示词与模型优化"
            >
              <Input.TextArea rows={3} placeholder='{"field_key": "修正值"}' />
            </Form.Item>
          </Form>

          <div style={{ marginTop: -8 }}>
            <ConfidenceTag score={detail.confidence_score} showScore={false} />
          </div>
        </div>
      )}
    </Modal>
  );
}
