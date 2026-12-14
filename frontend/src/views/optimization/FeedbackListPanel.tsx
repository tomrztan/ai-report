/** 审核反馈列表面板（CF-04 S3/S5）：多维过滤 / original → corrected 对比 / 闭环处理 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Alert,
  Button,
  Card,
  Col,
  Input,
  Modal,
  Row,
  Select,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { CheckOutlined, CloseOutlined, ReloadOutlined } from '@ant-design/icons';
import { Link } from 'react-router-dom';
import { handleFeedback, listFeedbacks } from '@/api/optimization';
import { suggestResultIds } from '@/api/log';
import { notifyError } from '@/api/http';
import IdSelect from '@/components/common/IdSelect';
import TaskIdSelect from '@/components/common/TaskIdSelect';
import type { AuditFeedback, FeedbackListQuery } from '@/types/optimization';
import type { FeedbackStatus, FeedbackType } from '@/types/common';
import {
  FEEDBACK_STATUS_COLOR,
  FEEDBACK_STATUS_TEXT,
  FEEDBACK_TYPE_COLOR,
  FEEDBACK_TYPE_TEXT,
  GENERATION_TYPE_TEXT,
} from '@/utils/constants';
import { formatDateTime } from '@/utils/format';
import QueryState from '@/components/common/QueryState';
import StatusTag from '@/components/common/StatusTag';

const { Text, Paragraph } = Typography;

/** 值 → 展示文本（original / corrected 可能是标量或对象） */
function renderValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return '（空）';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

export default function FeedbackListPanel() {
  const queryClient = useQueryClient();
  const [query, setQuery] = useState<FeedbackListQuery>({ page: 1, page_size: 20 });
  const [detail, setDetail] = useState<AuditFeedback | null>(null);
  const [handleNote, setHandleNote] = useState('');

  const listQuery = useQuery({
    queryKey: ['audit-feedbacks', query],
    queryFn: () => listFeedbacks(query),
  });

  const handleMutation = useMutation({
    mutationFn: (values: { feedbackId: string; status: 'applied' | 'dismissed' }) =>
      handleFeedback(values.feedbackId, {
        status: values.status,
        handled_note: handleNote.trim() || undefined,
      }),
    onSuccess: (result) => {
      message.success(`反馈已${result.status === 'applied' ? '采纳（可同步创建优化任务）' : '忽略'}`);
      setDetail(null);
      setHandleNote('');
      queryClient.invalidateQueries({ queryKey: ['audit-feedbacks'] });
      queryClient.invalidateQueries({ queryKey: ['feedback-stats'] });
    },
    onError: notifyError,
  });

  const columns: ColumnsType<AuditFeedback> = [
    {
      title: '反馈类型',
      dataIndex: 'feedback_type',
      key: 'feedback_type',
      width: 130,
      render: (value: FeedbackType) => (
        <StatusTag value={value} textMap={FEEDBACK_TYPE_TEXT} colorMap={FEEDBACK_TYPE_COLOR} />
      ),
    },
    { title: '错误字段', dataIndex: 'error_field', key: 'error_field', ellipsis: true, render: (v: string | null) => v || '-' },
    {
      title: '严重度',
      dataIndex: 'error_severity',
      key: 'error_severity',
      width: 90,
      render: (value: string) => (
        <Tag bordered={false} color={value === 'error' ? 'red' : value === 'warning' ? 'orange' : 'blue'}>
          {value}
        </Tag>
      ),
    },
    {
      title: '生成类型',
      dataIndex: 'generation_type',
      key: 'generation_type',
      width: 130,
      render: (value: string | null) =>
        value ? GENERATION_TYPE_TEXT[value as keyof typeof GENERATION_TYPE_TEXT] ?? value : '-',
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 100,
      render: (value: FeedbackStatus) => (
        <StatusTag value={value} textMap={FEEDBACK_STATUS_TEXT} colorMap={FEEDBACK_STATUS_COLOR} />
      ),
    },
    {
      title: '来源结果',
      dataIndex: 'result_id',
      key: 'result_id',
      width: 140,
      render: (value: string) => <Link to="/audits">{value.slice(0, 10)}…</Link>,
    },
    { title: '反馈人', dataIndex: 'reviewer_id', key: 'reviewer_id', width: 110, render: (v: string | null) => v || '-' },
    { title: '时间', dataIndex: 'created_at', key: 'created_at', width: 150, render: (value) => formatDateTime(value) },
    {
      title: '操作',
      key: 'action',
      width: 90,
      render: (_, record) => (
        <Button
          type="link"
          size="small"
          onClick={() => {
            setDetail(record);
            setHandleNote('');
          }}
        >
          处理
        </Button>
      ),
    },
  ];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <Space size={8} wrap>
        <IdSelect
          placeholder="按 AI 结果筛选（可输入模糊匹配）"
          loadOptions={async (keyword) =>
            (await suggestResultIds(keyword)).map((id) => ({ value: id, label: id }))
          }
          onChange={(value) => setQuery((prev) => ({ ...prev, result_id: value, page: 1 }))}
          width={240}
        />
        <TaskIdSelect
          value={query.task_id}
          placeholder="按检测任务筛选（可输入委托单位模糊匹配）"
          width={240}
          onChange={(value) => setQuery((prev) => ({ ...prev, task_id: value, page: 1 }))}
        />
        <Select
          placeholder="反馈类型"
          allowClear
          style={{ width: 150 }}
          options={Object.entries(FEEDBACK_TYPE_TEXT).map(([value, label]) => ({ value, label }))}
          onChange={(value) => setQuery((prev) => ({ ...prev, feedback_type: value, page: 1 }))}
        />
        <Select
          placeholder="状态"
          allowClear
          style={{ width: 130 }}
          options={Object.entries(FEEDBACK_STATUS_TEXT).map(([value, label]) => ({ value, label }))}
          onChange={(value) => setQuery((prev) => ({ ...prev, status: value, page: 1 }))}
        />
        <Input.Search
          placeholder="按错误标签过滤"
          allowClear
          style={{ width: 180 }}
          onSearch={(value) => setQuery((prev) => ({ ...prev, error_tag: value.trim() || undefined, page: 1 }))}
        />
        <Button icon={<ReloadOutlined />} onClick={() => listQuery.refetch()} />
      </Space>

      <QueryState
        status={listQuery.status}
        error={listQuery.error}
        hasData={Boolean(listQuery.data)}
        isEmpty={(listQuery.data?.items ?? []).length === 0}
        onRetry={() => listQuery.refetch()}
        emptyText="暂无反馈记录（可在置信度审核弹窗提交反馈）"
      >
        <Table<AuditFeedback>
          rowKey="feedback_id"
          columns={columns}
          dataSource={listQuery.data?.items ?? []}
          loading={listQuery.isFetching}
          size="middle"
          scroll={{ x: 'max-content' }}
          pagination={{
            current: listQuery.data?.page ?? 1,
            pageSize: listQuery.data?.page_size ?? 20,
            total: listQuery.data?.total ?? 0,
            showSizeChanger: true,
            showTotal: (total) => <Text type="secondary">共 {total} 条</Text>,
            onChange: (page, pageSize) => setQuery((prev) => ({ ...prev, page, page_size: pageSize })),
          }}
        />
      </QueryState>

      <Modal
        title={detail ? `反馈处理 · ${FEEDBACK_TYPE_TEXT[detail.feedback_type]}` : '反馈处理'}
        open={Boolean(detail)}
        onCancel={() => setDetail(null)}
        footer={
          detail ? (
            <Space>
              <Button
                type="primary"
                icon={<CheckOutlined />}
                loading={handleMutation.isPending}
                disabled={detail.status !== 'open'}
                onClick={() => handleMutation.mutate({ feedbackId: detail.feedback_id, status: 'applied' })}
              >
                采纳（applied）
              </Button>
              <Button
                icon={<CloseOutlined />}
                loading={handleMutation.isPending}
                disabled={detail.status !== 'open'}
                onClick={() => handleMutation.mutate({ feedbackId: detail.feedback_id, status: 'dismissed' })}
              >
                忽略（dismissed）
              </Button>
              <Button onClick={() => setDetail(null)}>关闭</Button>
            </Space>
          ) : null
        }
        destroyOnClose
      >
        {detail ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <Row gutter={12}>
              <Col span={12}>
                <Card size="small" title="原值（AI 输出）">
                  <Text type="secondary" style={{ fontSize: 12 }}>{renderValue(detail.original_value)}</Text>
                </Card>
              </Col>
              <Col span={12}>
                <Card size="small" title="修正值（人工）">
                  <Text style={{ fontSize: 12 }}>{renderValue(detail.corrected_value)}</Text>
                </Card>
              </Col>
            </Row>
            <Space size={6} wrap>
              {(detail.error_tags ?? []).map((tag) => (
                <Tag key={tag} bordered={false} color="volcano">{tag}</Tag>
              ))}
            </Space>
            {detail.feedback_comment ? <Paragraph>{detail.feedback_comment}</Paragraph> : null}
            {detail.optimization_suggestion ? (
              <Alert type="info" showIcon message={`优化建议：${detail.optimization_suggestion}`} />
            ) : null}
            <Input.TextArea
              rows={2}
              value={handleNote}
              placeholder="处理备注（可选）"
              onChange={(event) => setHandleNote(event.target.value)}
            />
            <Paragraph type="secondary" style={{ fontSize: 12, marginBottom: 0 }}>
              已处理的反馈不可重复闭环；采纳后建议在「优化任务」中登记对应任务或提示词新版本。
            </Paragraph>
          </div>
        ) : null}
      </Modal>
    </div>
  );
}
