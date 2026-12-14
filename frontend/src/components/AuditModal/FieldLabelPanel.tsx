/**
 * 字段级人工标注面板（准确率真值闭环）：
 * 列出 confidence_details.evidence 中的字段（字段名 / 来源 / 置信度 / 证据状态），
 * 逐字段标注 正确/错误/无法判断 + 备注（错误时填写正确值或说明）；
 * 打开时回显已有标注（GET），保存时整量替换（PUT，幂等）。
 */
import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Button,
  Empty,
  Input,
  Segmented,
  Space,
  Spin,
  Table,
  Tag,
  Tooltip,
  Typography,
  message,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { SaveOutlined } from '@ant-design/icons';
import { getFieldLabels, replaceFieldLabels } from '@/api/audit';
import { notifyError } from '@/api/http';
import type { EvidenceState, FieldEvidence } from '@/types/agent';
import type { FieldLabelEntry, FieldLabelValue } from '@/types/audit';
import { formatConfidence } from '@/utils/format';

const { Text } = Typography;

/** 标注取值 → 中文文案 */
const FIELD_LABEL_TEXT: Record<FieldLabelValue, string> = {
  correct: '正确',
  wrong: '错误',
  unknown: '无法判断',
};

/** 证据状态（QL-01）→ 展示文案 */
const EVIDENCE_STATE_TEXT: Record<EvidenceState, string> = {
  verified: '已证实',
  unverified: '未证实',
  no_evidence: '无证据',
};

/** 证据状态 → Tag 色 */
const EVIDENCE_STATE_COLOR: Record<EvidenceState, string> = {
  verified: 'green',
  unverified: 'orange',
  no_evidence: 'default',
};

/** 标注选项（Segmented 用） */
const LABEL_OPTIONS = (Object.keys(FIELD_LABEL_TEXT) as FieldLabelValue[]).map((value) => ({
  value,
  label: FIELD_LABEL_TEXT[value],
}));

/** 单行标注编辑草稿（label 为 null 表示尚未标注） */
interface LabelDraft {
  label: FieldLabelValue | null;
  note: string;
}

export interface FieldLabelPanelProps {
  open: boolean;
  /** audit_id = ai_results.result_id */
  auditId: string | null;
  /** confidence_details.evidence 收窄后的字段证据列表 */
  evidence: FieldEvidence[];
}

/**
 * 字段标注面板：与置信度明细并列的 Tab 内容，独立于审核结论提交，
 * 由底部「保存标注」按钮整量提交（PUT 整结果替换语义）。
 */
export default function FieldLabelPanel({ open, auditId, evidence }: FieldLabelPanelProps) {
  const queryClient = useQueryClient();
  const [drafts, setDrafts] = useState<Record<string, LabelDraft>>({});

  const labelsQuery = useQuery({
    queryKey: ['field-labels', auditId],
    queryFn: () => getFieldLabels(auditId as string),
    enabled: open && Boolean(auditId),
  });

  /** 已保存标注 → field_key 索引（回显用） */
  const savedIndex = useMemo(() => {
    const index = new Map<string, FieldLabelEntry>();
    for (const item of labelsQuery.data?.labels ?? []) {
      index.set(item.field_key, item);
    }
    return index;
  }, [labelsQuery.data]);

  // 打开 / 已保存标注到达 / 字段集变化：重建草稿（已有标注回显，未标注字段留空待选）
  useEffect(() => {
    if (!open) return;
    const next: Record<string, LabelDraft> = {};
    for (const item of evidence) {
      const saved = savedIndex.get(item.key);
      next[item.key] = {
        label: saved?.label ?? null,
        note: typeof saved?.note === 'string' ? saved.note : '',
      };
    }
    setDrafts(next);
  }, [open, evidence, savedIndex]);

  const saveMutation = useMutation({
    mutationFn: (labels: { field_key: string; label: FieldLabelValue; note?: string }[]) =>
      replaceFieldLabels(auditId as string, labels),
    onSuccess: () => {
      message.success('字段标注已保存');
      queryClient.invalidateQueries({ queryKey: ['field-labels', auditId] });
      queryClient.invalidateQueries({ queryKey: ['field-label-stats'] });
    },
    onError: notifyError,
  });

  const handleLabelChange = (fieldKey: string, label: FieldLabelValue) => {
    setDrafts((prev) => ({
      ...prev,
      // 非「错误」清空备注（备注仅错误语义下有意义）
      [fieldKey]: { label, note: label === 'wrong' ? (prev[fieldKey]?.note ?? '') : '' },
    }));
  };

  const handleNoteChange = (fieldKey: string, note: string) => {
    setDrafts((prev) => ({
      ...prev,
      [fieldKey]: { label: prev[fieldKey]?.label ?? null, note },
    }));
  };

  const handleSave = () => {
    const unlabeled = evidence.filter((item) => !drafts[item.key]?.label);
    if (unlabeled.length > 0) {
      message.warning(`还有 ${unlabeled.length} 个字段未标注，请完成全部字段标注后再保存`);
      return;
    }
    saveMutation.mutate(
      evidence.map((item) => {
        const draft = drafts[item.key];
        const label = draft.label as FieldLabelValue;
        const trimmed = draft.note.trim();
        return label === 'wrong' && trimmed
          ? { field_key: item.key, label, note: trimmed }
          : { field_key: item.key, label };
      }),
    );
  };

  const columns: ColumnsType<FieldEvidence> = [
    {
      title: '字段',
      dataIndex: 'key',
      key: 'key',
      width: 220,
      render: (_, record) => (
        <Space direction="vertical" size={0}>
          <Text code>{record.key}</Text>
          {record.evidence ? (
            <Tooltip title={record.evidence}>
              <Text type="secondary" style={{ fontSize: 12 }} ellipsis>
                {record.evidence}
              </Text>
            </Tooltip>
          ) : null}
        </Space>
      ),
    },
    {
      title: '来源',
      dataIndex: 'source',
      key: 'source',
      width: 120,
      render: (value: string | null | undefined) => value ?? '-',
    },
    {
      title: '字段置信度',
      dataIndex: 'confidence',
      key: 'confidence',
      width: 100,
      render: (value: number | null | undefined) => formatConfidence(value ?? null),
    },
    {
      title: '证据状态',
      dataIndex: 'evidence_state',
      key: 'evidence_state',
      width: 100,
      render: (value: EvidenceState | null | undefined) =>
        value ? (
          <Tag bordered={false} color={EVIDENCE_STATE_COLOR[value]}>
            {EVIDENCE_STATE_TEXT[value]}
          </Tag>
        ) : (
          '-'
        ),
    },
    {
      title: '人工标注',
      key: 'label',
      width: 240,
      render: (_, record) => (
        <Segmented
          size="small"
          options={LABEL_OPTIONS}
          value={drafts[record.key]?.label ?? ''}
          onChange={(value) => handleLabelChange(record.key, value as FieldLabelValue)}
        />
      ),
    },
    {
      title: '备注',
      key: 'note',
      render: (_, record) =>
        drafts[record.key]?.label === 'wrong' ? (
          <Input
            size="small"
            placeholder="正确值或说明"
            maxLength={500}
            value={drafts[record.key]?.note ?? ''}
            onChange={(event) => handleNoteChange(record.key, event.target.value)}
          />
        ) : null,
    },
  ];

  if (evidence.length === 0) {
    return (
      <Empty
        image={Empty.PRESENTED_IMAGE_SIMPLE}
        description="该结果无字段级证据明细（confidence_details.evidence），暂不支持字段标注"
      />
    );
  }

  const savedCount = labelsQuery.data?.count ?? 0;

  return (
    <div>
      {labelsQuery.isFetching ? (
        <div style={{ textAlign: 'center', padding: 24 }}>
          <Spin tip="加载已有标注..." />
        </div>
      ) : (
        <>
          <Table<FieldEvidence>
            rowKey="key"
            columns={columns}
            dataSource={evidence}
            size="small"
            pagination={false}
            scroll={{ x: 'max-content' }}
          />
          <Space size={12} style={{ marginTop: 12 }} align="center">
            <Button
              type="primary"
              icon={<SaveOutlined />}
              loading={saveMutation.isPending}
              onClick={handleSave}
            >
              保存标注
            </Button>
            <Text type="secondary">
              {savedCount > 0
                ? `已保存 ${savedCount} 条标注（整量替换，保存后真值进入准确率统计）`
                : '标注保存后进入真值准确率统计（field-label-stats）'}
            </Text>
          </Space>
        </>
      )}
    </div>
  );
}
