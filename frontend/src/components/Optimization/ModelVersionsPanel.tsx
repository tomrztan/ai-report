/** 模型 / 数据集 / 提示词版本登记面板（CF-05 S10/S11）：列表 / 类型筛选 / 激活 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Button, Card, Select, Space, Table, Tag, message } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { activateModelVersion, listModelVersions } from '@/api/optimization';
import { notifyError } from '@/api/http';
import type { ModelVersion } from '@/types/optimization';
import type { ModelVersionType } from '@/types/common';
import { MODEL_VERSION_TYPE_COLOR, MODEL_VERSION_TYPE_TEXT } from '@/utils/constants';
import { formatDateTime } from '@/utils/format';
import QueryState from '@/components/common/QueryState';
import StatusTag from '@/components/common/StatusTag';

export interface ModelVersionTableProps {
  versions: ModelVersion[];
  loading?: boolean;
  onActivate?: (modelVersionId: string) => void;
}

/** 版本表（任务详情的关联版本复用） */
export function ModelVersionTable({ versions, loading = false, onActivate }: ModelVersionTableProps) {
  const columns: ColumnsType<ModelVersion> = [
    {
      title: '类型',
      dataIndex: 'version_type',
      key: 'version_type',
      width: 110,
      render: (value: ModelVersionType) => (
        <StatusTag value={value} textMap={MODEL_VERSION_TYPE_TEXT} colorMap={MODEL_VERSION_TYPE_COLOR} />
      ),
    },
    { title: '目标对象', dataIndex: 'target', key: 'target', ellipsis: true },
    { title: '版本', dataIndex: 'version', key: 'version', width: 100 },
    { title: '变更说明', dataIndex: 'changelog', key: 'changelog', ellipsis: true, render: (v: string | null) => v || '-' },
    { title: '产物路径', dataIndex: 'artifact_path', key: 'artifact_path', ellipsis: true, render: (v: string | null) => v || '-' },
    {
      title: '生效',
      dataIndex: 'is_active',
      key: 'is_active',
      width: 120,
      render: (value: boolean, record) =>
        value ? (
          <Tag bordered={false} color="green">当前生效</Tag>
        ) : onActivate ? (
          <Button type="link" size="small" onClick={() => onActivate(record.model_version_id)}>
            激活
          </Button>
        ) : (
          <Tag bordered={false}>历史</Tag>
        ),
    },
    { title: '登记时间', dataIndex: 'created_at', key: 'created_at', width: 150, render: (value) => formatDateTime(value) },
  ];

  return (
    <Table<ModelVersion>
      rowKey="model_version_id"
      size="small"
      columns={columns}
      dataSource={versions}
      loading={loading}
      pagination={false}
      scroll={{ x: 'max-content' }}
    />
  );
}

export default function ModelVersionsPanel() {
  const queryClient = useQueryClient();
  const [versionQuery, setVersionQuery] = useState<{ version_type?: ModelVersionType }>({});

  const versionsQuery = useQuery({
    queryKey: ['model-versions', versionQuery],
    queryFn: () => listModelVersions({ page: 1, page_size: 50, ...versionQuery }),
  });

  const activateMutation = useMutation({
    mutationFn: (modelVersionId: string) => activateModelVersion(modelVersionId),
    onSuccess: (result) => {
      message.success(`已激活 ${result.version_type} 版本 ${result.version}（同对象原 active 自动置为失效）`);
      queryClient.invalidateQueries({ queryKey: ['model-versions'] });
    },
    onError: notifyError,
  });

  return (
    <Card
      size="small"
      title="版本登记（提示词 / 数据集 / 模型）"
      extra={
        <Space size={6}>
          <Select
            placeholder="版本类型"
            allowClear
            style={{ width: 160 }}
            options={Object.entries(MODEL_VERSION_TYPE_TEXT).map(([value, label]) => ({ value, label }))}
            onChange={(value) => setVersionQuery({ version_type: value })}
          />
        </Space>
      }
    >
      <QueryState
        status={versionsQuery.status}
        error={versionsQuery.error}
        hasData={Boolean(versionsQuery.data)}
        isEmpty={(versionsQuery.data?.items ?? []).length === 0}
        onRetry={() => versionsQuery.refetch()}
        emptyText="暂无版本登记"
      >
        <ModelVersionTable
          versions={versionsQuery.data?.items ?? []}
          loading={versionsQuery.isFetching}
          onActivate={(id) => activateMutation.mutate(id)}
        />
      </QueryState>
    </Card>
  );
}
