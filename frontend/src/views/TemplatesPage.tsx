/** 模板管理（RT-01~07）：标准模板 / .docx/.xlsx 导入 / Schema 查看 / 在线编辑（RT-03）/ 版本管理（RT-04） */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Button,
  Card,
  Descriptions,
  Drawer,
  Empty,
  Input,
  Popconfirm,
  Radio,
  Space,
  Table,
  Tag,
  Tooltip,
  Typography,
  Upload,
  message,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import {
  CloudUploadOutlined,
  DeleteOutlined,
  EditOutlined,
  HistoryOutlined,
  PlusOutlined,
  ReloadOutlined,
} from '@ant-design/icons';
import { deleteTemplate, getTemplate, importTemplate, listTemplates } from '@/api/template';
import { notifyError } from '@/api/http';
import type { Template } from '@/types/template';
import type { StandardType } from '@/types/common';
import { STANDARD_TYPE_COLOR, STANDARD_TYPE_TEXT } from '@/utils/constants';
import { formatDateTime } from '@/utils/format';
import PageContainer from '@/components/common/PageContainer';
import StatusTag from '@/components/common/StatusTag';
import QueryState from '@/components/common/QueryState';
import SchemaRenderer, { normalizeSchema } from '@/components/FormPreview/SchemaRenderer';
import TemplateEditDrawer from '@/components/TemplateEdit/TemplateEditDrawer';
import TemplateVersionPanel from '@/components/TemplateEdit/TemplateVersionPanel';
import CreateTemplateModal from './templates/CreateTemplateModal';
import styles from './TemplatesPage.module.css';

const { Text } = Typography;

interface TemplateQuery {
  standard_type?: StandardType;
  keyword?: string;
  page: number;
  page_size: number;
}

export default function TemplatesPage() {
  const queryClient = useQueryClient();
  const [query, setQuery] = useState<TemplateQuery>({ page: 1, page_size: 20 });
  const [detailId, setDetailId] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  /** RT-03 在线编辑：仅存 template_id，详情（含 schema_json）经 editQuery 加载后再进抽屉
   *  ——列表接口不返回 schema_json，直接把列表行传给编辑器会把空 Schema 提交给 D4 校验（42201） */
  const [editingId, setEditingId] = useState<string | null>(null);
  /** RT-04 版本管理面板 */
  const [versionOpen, setVersionOpen] = useState(false);
  const [versionTemplate, setVersionTemplate] = useState<Template | null>(null);

  const listQuery = useQuery({
    queryKey: ['templates', query],
    queryFn: () => listTemplates(query),
  });

  const detailQuery = useQuery({
    queryKey: ['template', detailId],
    queryFn: () => getTemplate(detailId as string),
    enabled: Boolean(detailId),
  });

  /** 编辑抽屉的完整模板（列表行缺 schema_json，必须取详情） */
  const editQuery = useQuery({
    queryKey: ['template', editingId],
    queryFn: () => getTemplate(editingId as string),
    enabled: Boolean(editingId),
  });

  const importMutation = useMutation({
    /** standard_type：当前页签类型（GBZ 331 标准模板页签上传 → 按该类型入库；全部/自定义页签走默认 custom） */
    mutationFn: ({ file, standardType }: { file: File; standardType?: StandardType }) =>
      importTemplate(file, { standard_type: standardType }),
    onSuccess: (result) => {
      const typeText = result.standard_type
        ? `（${STANDARD_TYPE_TEXT[result.standard_type] ?? result.standard_type}${result.category ? ` · ${result.category}` : ''}）`
        : '';
      message.success(`模板「${result.name}」导入成功${typeText}，已解析为 Schema`);
      if (result.parse_warnings?.length > 0) {
        message.warning(`解析告警：${result.parse_warnings.join('；')}`);
      }
      queryClient.invalidateQueries({ queryKey: ['templates'] });
    },
    onError: notifyError,
  });

  const deleteMutation = useMutation({
    mutationFn: (templateId: string) => deleteTemplate(templateId),
    onSuccess: () => {
      message.success('模板已删除');
      queryClient.invalidateQueries({ queryKey: ['templates'] });
    },
    onError: notifyError,
  });

  const openCreate = () => {
    setCreateOpen(true);
  };

  const columns: ColumnsType<Template> = [
    { title: '模板名称', dataIndex: 'name', key: 'name', ellipsis: true },
    {
      title: '模板类型',
      dataIndex: 'standard_type',
      key: 'standard_type',
      width: 160,
      render: (value: string) => <StatusTag value={value} textMap={STANDARD_TYPE_TEXT} colorMap={STANDARD_TYPE_COLOR} />,
    },
    { title: '分类', dataIndex: 'category', key: 'category', width: 120, render: (v: string | null) => v || '-' },
    { title: '版本', dataIndex: 'version', key: 'version', width: 80 },
    {
      title: '公开',
      dataIndex: 'is_public',
      key: 'is_public',
      width: 80,
      render: (value: boolean) => (value ? <Tag bordered={false} color="green">公开</Tag> : <Tag bordered={false}>私有</Tag>),
    },
    {
      title: '状态',
      dataIndex: 'is_active',
      key: 'is_active',
      width: 90,
      render: (value: boolean) =>
        value ? <Tag bordered={false} color="blue">启用</Tag> : <Tag bordered={false} color="default">停用</Tag>,
    },
    { title: '更新时间', dataIndex: 'updated_at', key: 'updated_at', width: 150, render: (value) => formatDateTime(value) },
    {
      title: '操作',
      key: 'action',
      width: 280,
      render: (_, record) => (
        <Space size={4}>
          <Button type="link" size="small" onClick={() => setDetailId(record.template_id)}>
            Schema
          </Button>
          <Button
            type="link"
            size="small"
            icon={<EditOutlined />}
            onClick={() => setEditingId(record.template_id)}
          >
            编辑
          </Button>
          <Button
            type="link"
            size="small"
            icon={<HistoryOutlined />}
            onClick={() => {
              setVersionTemplate(record);
              setVersionOpen(true);
            }}
          >
            版本
          </Button>
          <Popconfirm
            title="确认删除该模板？"
            description="删除后不再出现在列表与模板选择器；被报告或 AI 结果引用时将拒绝删除（40901）"
            onConfirm={() => deleteMutation.mutate(record.template_id)}
          >
            <Button type="link" size="small" danger icon={<DeleteOutlined />}>
              删除
            </Button>
          </Popconfirm>
        </Space>
      ),
    },
  ];

  return (
    <PageContainer
      title="模板管理"
      description="标准模板 / 自定义模板 / 在线结构化编辑（RT-03）/ 版本历史与回滚（RT-04）"
      extra={
        <Space size={8} wrap>
          <Tooltip title="在「GBZ 331 标准模板 / 国家专项模板」页签下上传时，模板按页签类型入库并自动推导分类；「全部 / 自定义模板」页签下按自定义模板入库">
            <Upload
              accept=".docx,.xlsx"
              showUploadList={false}
              maxCount={1}
              customRequest={() => undefined}
              beforeUpload={(file) => {
                const lower = file.name.toLowerCase();
                if (!lower.endsWith('.docx') && !lower.endsWith('.xlsx')) {
                  message.error('仅支持 .docx / .xlsx 模板文件（.doc / .xls 请先用 Office 另存为新格式）');
                  return false;
                }
                importMutation.mutate({ file, standardType: query.standard_type || undefined });
                return false;
              }}
            >
              <Button icon={<CloudUploadOutlined />} loading={importMutation.isPending}>
                上传模板（.docx / .xlsx）
              </Button>
            </Upload>
          </Tooltip>
          <Button icon={<ReloadOutlined />} onClick={() => listQuery.refetch()} />
          <Button type="primary" icon={<PlusOutlined />} onClick={openCreate}>
            创建模板
          </Button>
        </Space>
      }
    >
      <Space size={8} wrap>
        <Radio.Group
          optionType="button"
          value={query.standard_type ?? ''}
          options={[
            { label: '全部', value: '' },
            ...Object.entries(STANDARD_TYPE_TEXT).map(([value, label]) => ({ value, label })),
          ]}
          onChange={(event) => setQuery((prev) => ({ ...prev, standard_type: event.target.value || undefined, page: 1 }))}
        />
        <Input.Search
          placeholder="按模板名称搜索"
          allowClear
          style={{ width: 240 }}
          onSearch={(value) => setQuery((prev) => ({ ...prev, keyword: value || undefined, page: 1 }))}
        />
      </Space>

      <QueryState
        status={listQuery.status}
        error={listQuery.error}
        hasData={Boolean(listQuery.data)}
        isEmpty={(listQuery.data?.items ?? []).length === 0}
        onRetry={() => listQuery.refetch()}
        emptyText="暂无模板"
      >
        <Table<Template>
          rowKey="template_id"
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

      <Drawer
        title={detailQuery.data ? `模板 Schema · ${detailQuery.data.name}` : '模板 Schema'}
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
                { key: 'id', label: 'template_id', children: detailQuery.data.template_id },
                { key: 'version', label: '版本', children: `v${detailQuery.data.version}` },
                {
                  key: 'type',
                  label: '类型',
                  children: STANDARD_TYPE_TEXT[detailQuery.data.standard_type],
                },
                { key: 'category', label: '分类', children: detailQuery.data.category ?? '-' },
                { key: 'creator', label: '创建人', children: detailQuery.data.created_by ?? '-' },
                { key: 'created', label: '创建时间', children: formatDateTime(detailQuery.data.created_at) },
                {
                  key: 'desc',
                  label: '描述',
                  children: detailQuery.data.description || '-',
                  span: 2,
                },
              ]}
            />
            <Card size="small" title="Schema 结构（字段名称 / 顺序 / 类型 / 表格列头 / 章节结构）">
              <SchemaRenderer
                schema={normalizeSchema(detailQuery.data.schema_json)}
                data={{}}
              />
            </Card>
            <Card size="small" title="原始 schema_json">
              <pre className={styles.pre}>{JSON.stringify(detailQuery.data.schema_json, null, 2)}</pre>
            </Card>
          </div>
        ) : (
          <Empty description="加载中..." />
        )}
      </Drawer>

      <CreateTemplateModal open={createOpen} onClose={() => setCreateOpen(false)} />

      <TemplateEditDrawer
        open={Boolean(editingId)}
        template={editQuery.data ?? null}
        loadError={editQuery.error}
        onClose={() => setEditingId(null)}
        onSaved={() => {
          queryClient.invalidateQueries({ queryKey: ['templates'] });
          if (detailId) queryClient.invalidateQueries({ queryKey: ['template', detailId] });
        }}
      />

      <TemplateVersionPanel
        open={versionOpen && Boolean(versionTemplate)}
        templateId={versionTemplate?.template_id ?? null}
        templateName={versionTemplate?.name}
        onClose={() => {
          setVersionOpen(false);
          setVersionTemplate(null);
        }}
        onChanged={() => {
          queryClient.invalidateQueries({ queryKey: ['templates'] });
          if (detailId) queryClient.invalidateQueries({ queryKey: ['template', detailId] });
        }}
      />
    </PageContainer>
  );
}
