/** 按表单号查询关联面板（SC-19）：合并视图（内置常量 + confirmed 自定义；Neo4j 优先、降级内存） */
import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Card, Descriptions, Input, Table, Tag, Typography } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { getSemanticRelatedForms } from '@/api/semantic';
import type { SemanticRelatedFormItem, SemanticRelationSource } from '@/types/semantic';
import {
  SEMANTIC_BACKEND_TEXT,
  SEMANTIC_RELATION_TYPE_TEXT,
  SEMANTIC_SOURCE_COLOR,
  SEMANTIC_SOURCE_TEXT,
} from '@/utils/constants';
import QueryState from '@/components/common/QueryState';

const { Text } = Typography;

/** SC-19 direction 中文映射（契约未限定枚举，常见 upstream/downstream，未知原样展示） */
const DIRECTION_TEXT: Record<string, string> = {
  upstream: '上游依赖',
  downstream: '下游引用',
};

/** SC-19 direction 颜色 */
const DIRECTION_COLOR: Record<string, string> = {
  upstream: 'orange',
  downstream: 'blue',
};

function relTypeText(value: string): string {
  return SEMANTIC_RELATION_TYPE_TEXT[value as keyof typeof SEMANTIC_RELATION_TYPE_TEXT] ?? value;
}

export default function RelatedFormsPanel() {
  const [formNo, setFormNo] = useState('');
  const [queriedFormNo, setQueriedFormNo] = useState('');

  const graphQuery = useQuery({
    queryKey: ['semantic-related-forms', queriedFormNo],
    queryFn: () => getSemanticRelatedForms(queriedFormNo),
    enabled: Boolean(queriedFormNo),
  });

  const handleSearch = (value: string) => {
    setQueriedFormNo(value.trim());
  };

  const columns: ColumnsType<SemanticRelatedFormItem> = [
    {
      title: '方向',
      dataIndex: 'direction',
      key: 'direction',
      width: 110,
      render: (value: string) => (
        <Tag bordered={false} color={DIRECTION_COLOR[value] ?? 'default'}>
          {DIRECTION_TEXT[value] ?? value}
        </Tag>
      ),
    },
    {
      title: '关系类型',
      dataIndex: 'rel_type',
      key: 'rel_type',
      width: 110,
      render: (value: string) => relTypeText(value),
    },
    { title: '关联表单号', dataIndex: 'form_no', key: 'form_no', width: 120 },
    {
      title: '表单标题',
      dataIndex: 'title',
      key: 'title',
      ellipsis: true,
      render: (value: string) => value || <Text type="secondary">-</Text>,
    },
    {
      title: '业务依据',
      dataIndex: 'rationale',
      key: 'rationale',
      ellipsis: true,
      render: (value: string | null) => value || <Text type="secondary">-</Text>,
    },
    {
      title: '来源',
      dataIndex: 'source',
      key: 'source',
      width: 100,
      render: (value: string) => (
        <Tag bordered={false} color={SEMANTIC_SOURCE_COLOR[value as SemanticRelationSource] ?? 'default'}>
          {SEMANTIC_SOURCE_TEXT[value as keyof typeof SEMANTIC_SOURCE_TEXT] ?? value}
        </Tag>
      ),
    },
  ];

  return (
    <Card size="small" title="按表单号查询关联（SC-19）">
      <Input.Search
        placeholder="输入表单号，如 D.1"
        allowClear
        enterButton
        style={{ maxWidth: 360, marginBottom: 12 }}
        value={formNo}
        onChange={(event) => setFormNo(event.target.value)}
        onSearch={handleSearch}
      />
      {queriedFormNo ? (
        <QueryState
          status={graphQuery.status}
          error={graphQuery.error}
          hasData={Boolean(graphQuery.data)}
          isEmpty={(graphQuery.data?.related ?? []).length === 0}
          onRetry={() => graphQuery.refetch()}
          emptyText={`表单 ${queriedFormNo} 暂无关联关系`}
        >
          <Descriptions
            size="small"
            column={2}
            items={[
              { key: 'form', label: '查询表单号', children: graphQuery.data?.form_no ?? queriedFormNo },
              {
                key: 'backend',
                label: '图谱后端',
                children: graphQuery.data
                  ? (SEMANTIC_BACKEND_TEXT[graphQuery.data.backend] ?? graphQuery.data.backend)
                  : '-',
              },
            ]}
          />
          <Table<SemanticRelatedFormItem>
            rowKey={(record) => `${record.direction}-${record.rel_type}-${record.form_no}`}
            columns={columns}
            dataSource={graphQuery.data?.related ?? []}
            loading={graphQuery.isFetching}
            size="small"
            scroll={{ x: 'max-content' }}
            pagination={false}
          />
        </QueryState>
      ) : (
        <Text type="secondary">输入表单号后查询其上下游关联（含 GBZ 331 内置关系与已确认自定义关系）</Text>
      )}
    </Card>
  );
}
