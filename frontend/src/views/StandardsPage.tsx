/** 知识库标准管理（DR-01~05）：检索 / 导入 / 版本历史 / 更新追踪 / 多标准对比 / 限值参考数据 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Button,
  Card,
  Descriptions,
  Drawer,
  Input,
  Segmented,
  Select,
  Space,
  Table,
  Tag,
  Typography,
  Upload,
  message,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { ImportOutlined, PlusOutlined, ReloadOutlined } from '@ant-design/icons';
import {
  getStandard,
  importStandards,
  listStandardUpdates,
  listStandardVersions,
  listStandards,
} from '@/api/standard';
import { notifyError } from '@/api/http';
import type { Standard, StandardUpdateItem, StandardVersionItem } from '@/types/standard';
import type { StandardStatus, StandardSystem } from '@/types/common';
import { BATCH_LIMITS } from '@/types/common';
import { STANDARD_STATUS_TEXT, STANDARD_SYSTEM_TEXT } from '@/utils/constants';
import { formatDateTime } from '@/utils/format';
import PageContainer from '@/components/common/PageContainer';
import QueryState from '@/components/common/QueryState';
import StandardComparePanel from '@/components/StandardsCompare/StandardComparePanel';
import StandardLimitsPanel from '@/components/StandardsCompare/StandardLimitsPanel';
import StandardImportModal from './standards/StandardImportModal';
import styles from './StandardsPage.module.css';

const { Text, Paragraph } = Typography;

type StandardsTab = 'list' | 'updates' | 'compare' | 'limits';

interface StandardQuery {
  standard_no?: string;
  keyword?: string;
  standard_system?: StandardSystem;
  status?: StandardStatus;
  page: number;
  page_size: number;
}

export default function StandardsPage() {
  const queryClient = useQueryClient();
  const [query, setQuery] = useState<StandardQuery>({ page: 1, page_size: 20 });
  const [tab, setTab] = useState<StandardsTab>('list');
  const [detailId, setDetailId] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);

  const listQuery = useQuery({
    queryKey: ['standards', query],
    queryFn: () => listStandards(query),
    enabled: tab === 'list',
  });

  const updatesQuery = useQuery({
    queryKey: ['standard-updates'],
    queryFn: () => listStandardUpdates(1, 50),
    enabled: tab === 'updates',
  });

  const handleTabChange = (value: unknown) => setTab(value as StandardsTab);

  const detailQuery = useQuery({
    queryKey: ['standard', detailId],
    queryFn: () => getStandard(detailId as string),
    enabled: Boolean(detailId),
  });

  const versionsQuery = useQuery({
    queryKey: ['standard-versions', detailId],
    queryFn: () => listStandardVersions(detailId as string),
    enabled: Boolean(detailId),
  });

  const importMutation = useMutation({
    mutationFn: (files: File[]) => importStandards(files),
    onSuccess: (result) => {
      message.success(`批量导入完成：成功 ${result.items.length} 个，失败 ${result.failed.length} 个`);
      if (result.failed.length > 0) {
        message.warning(result.failed.map((item) => `${item.filename}：${item.message}`).join('；'));
      }
      queryClient.invalidateQueries({ queryKey: ['standards'] });
    },
    onError: notifyError,
  });

  const columns: ColumnsType<Standard> = [
    { title: '标准编号', dataIndex: 'standard_no', key: 'standard_no', width: 200 },
    { title: '标准名称', dataIndex: 'name', key: 'name', ellipsis: true },
    {
      title: '体系',
      dataIndex: 'standard_system',
      key: 'standard_system',
      width: 140,
      render: (value: StandardSystem) => <Tag bordered={false} color="geekblue">{STANDARD_SYSTEM_TEXT[value] ?? value}</Tag>,
    },
    { title: '版本', dataIndex: 'version', key: 'version', width: 90 },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 100,
      render: (value: StandardStatus) => (
        <Tag
          bordered={false}
          color={value === 'active' ? 'green' : value === 'superseded' ? 'orange' : 'red'}
        >
          {STANDARD_STATUS_TEXT[value]}
        </Tag>
      ),
    },
    {
      title: '操作',
      key: 'action',
      width: 100,
      render: (_, record) => (
        <Button type="link" size="small" onClick={() => setDetailId(record.standard_id)}>
          详情 / 版本
        </Button>
      ),
    },
  ];

  const updateColumns: ColumnsType<StandardUpdateItem> = [
    { title: '标准编号', dataIndex: 'standard_no', key: 'standard_no', width: 200 },
    { title: '标准名称', dataIndex: 'name', key: 'name', ellipsis: true },
    {
      title: '是否有更新',
      dataIndex: 'has_update',
      key: 'has_update',
      width: 110,
      render: (value: boolean) =>
        value ? <Tag bordered={false} color="warning">有更新</Tag> : <Tag bordered={false} color="default">无更新</Tag>,
    },
    { title: '最新版本', dataIndex: 'new_version', key: 'new_version', width: 110, render: (v?: string | null) => v || '-' },
    { title: '最近检查时间', dataIndex: 'last_checked_at', key: 'last_checked_at', width: 160, render: (value) => formatDateTime(value) },
    {
      title: '检查结果',
      dataIndex: 'last_checked_result',
      key: 'last_checked_result',
      ellipsis: true,
      render: (v: string | null) => v || '-',
    },
  ];

  return (
    <PageContainer
      title="知识库标准"
      description="标准导入 / 更新追踪 / 版本管理 / 语义检索 / 多标准限值对比（DR-01~05）"
      extra={
        <Space size={8} wrap>
          <Upload
            multiple
            maxCount={BATCH_LIMITS.MAX_UPLOAD_FILES_PER_BATCH}
            showUploadList={false}
            customRequest={() => undefined}
            beforeUpload={(_, fileList) => {
              const files = fileList as unknown as File[];
              if (files.length > BATCH_LIMITS.MAX_UPLOAD_FILES_PER_BATCH) {
                message.error(`单次最多导入 ${BATCH_LIMITS.MAX_UPLOAD_FILES_PER_BATCH} 个文件`);
                return Upload.LIST_IGNORE;
              }
              importMutation.mutate(files);
              return Upload.LIST_IGNORE;
            }}
          >
            <Button icon={<ImportOutlined />} loading={importMutation.isPending}>
              批量导入（≤{BATCH_LIMITS.MAX_UPLOAD_FILES_PER_BATCH}）
            </Button>
          </Upload>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>
            导入单个标准
          </Button>
        </Space>
      }
    >
      <Card size="small" styles={{ body: { padding: 16 } }}>
        <Segmented
          value={tab}
          options={[
            { label: '标准检索', value: 'list' },
            { label: '更新追踪', value: 'updates' },
            { label: '多标准对比（DR-05）', value: 'compare' },
            { label: '限值参考数据', value: 'limits' },
          ]}
          onChange={handleTabChange}
        />
      </Card>

      {tab === 'compare' ? <StandardComparePanel /> : null}
      {tab === 'limits' ? <StandardLimitsPanel /> : null}

      {tab === 'list' ? (
        <>
          <Space size={8} wrap>
            <Input.Search
              placeholder="关键词（编号/名称/分类，支持语义检索）"
              allowClear
              style={{ width: 300 }}
              onSearch={(value) => setQuery((prev) => ({ ...prev, keyword: value.trim() || undefined, page: 1 }))}
            />
            <Input.Search
              placeholder="按标准编号"
              allowClear
              style={{ width: 200 }}
              onSearch={(value) => setQuery((prev) => ({ ...prev, standard_no: value.trim() || undefined, page: 1 }))}
            />
            <Select
              placeholder="标准体系"
              allowClear
              style={{ width: 180 }}
              options={Object.entries(STANDARD_SYSTEM_TEXT).map(([value, label]) => ({ value, label }))}
              onChange={(value) => setQuery((prev) => ({ ...prev, standard_system: value, page: 1 }))}
            />
            <Select
              placeholder="状态"
              allowClear
              style={{ width: 120 }}
              options={Object.entries(STANDARD_STATUS_TEXT).map(([value, label]) => ({ value, label }))}
              onChange={(value) => setQuery((prev) => ({ ...prev, status: value, page: 1 }))}
            />
            <Button icon={<ReloadOutlined />} onClick={() => listQuery.refetch()} />
          </Space>

          <QueryState
            status={listQuery.status}
            error={listQuery.error}
            hasData={Boolean(listQuery.data)}
            isEmpty={(listQuery.data?.items ?? []).length === 0}
            onRetry={() => listQuery.refetch()}
            emptyText="未检索到标准"
          >
            <Table<Standard>
              rowKey="standard_id"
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
        </>
      ) : (
        <QueryState
          status={updatesQuery.status}
          error={updatesQuery.error}
          hasData={Boolean(updatesQuery.data)}
          isEmpty={(updatesQuery.data?.items ?? []).length === 0}
          onRetry={() => updatesQuery.refetch()}
          emptyText="暂无更新追踪记录"
        >
          <Table<StandardUpdateItem>
            rowKey="standard_id"
            columns={updateColumns}
            dataSource={updatesQuery.data?.items ?? []}
            loading={updatesQuery.isFetching}
            size="middle"
            scroll={{ x: 'max-content' }}
            pagination={false}
          />
        </QueryState>
      )}

      <Drawer
        title={detailQuery.data ? `${detailQuery.data.standard_no} ${detailQuery.data.name}` : '标准详情'}
        placement="right"
        width={760}
        open={Boolean(detailId)}
        onClose={() => setDetailId(null)}
        styles={{ body: { padding: 16 } }}
        destroyOnClose
      >
        {detailQuery.data ? (
          <div className={styles.detail}>
            <Descriptions
              size="small"
              bordered
              column={2}
              items={[
                { key: 'id', label: 'standard_id', children: detailQuery.data.standard_id },
                { key: 'version', label: '版本', children: detailQuery.data.version },
                { key: 'status', label: '状态', children: STANDARD_STATUS_TEXT[detailQuery.data.status] },
                { key: 'effective', label: '实施日期', children: detailQuery.data.effective_date ?? '-' },
                { key: 'system', label: '体系', children: STANDARD_SYSTEM_TEXT[detailQuery.data.standard_system] },
                { key: 'category', label: '分类', children: detailQuery.data.category ?? '-' },
                { key: 'vector', label: '向量集合', children: detailQuery.data.vector_collection ?? '-' },
                { key: 'checked', label: '最近检查', children: formatDateTime(detailQuery.data.last_checked_at) },
              ]}
            />
            <Card size="small" title="标准原文内容">
              <Paragraph className={styles.content}>{detailQuery.data.content || '（未上传原文）'}</Paragraph>
            </Card>
            <Card size="small" title={`版本历史（共 ${versionsQuery.data?.items.length ?? 0} 个，同编号多版本并存）`}>
              <Table<StandardVersionItem>
                rowKey={(record) => `${record.standard_id}_${record.version}`}
                size="small"
                pagination={false}
                dataSource={versionsQuery.data?.items ?? []}
                columns={[
                  { title: '版本', dataIndex: 'version', key: 'version', width: 100 },
                  {
                    title: '状态',
                    dataIndex: 'status',
                    key: 'status',
                    width: 110,
                    render: (value: StandardStatus) => STANDARD_STATUS_TEXT[value],
                  },
                  { title: '实施日期', dataIndex: 'effective_date', key: 'effective_date', width: 130, render: (v: string | null) => v || '-' },
                  { title: '入库时间', dataIndex: 'created_at', key: 'created_at', render: (value) => formatDateTime(value) },
                ]}
              />
            </Card>
          </div>
        ) : null}
      </Drawer>

      <StandardImportModal open={createOpen} onClose={() => setCreateOpen(false)} />
    </PageContainer>
  );
}
