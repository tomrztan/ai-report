/** 提示词版本管理（PV-01~07）：列表 / 版本历史 / 对比 / 加载到会话 / 回滚 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Alert,
  Button,
  Card,
  Col,
  Descriptions,
  Drawer,
  Form,
  Input,
  List,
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
import { HistoryOutlined, PlusOutlined, ReloadOutlined, RollbackOutlined, ThunderboltOutlined } from '@ant-design/icons';
import { listAgentSessions } from '@/api/agent';
import {
  createPrompt,
  getPrompt,
  getPromptVersion,
  listPromptVersions,
  listPrompts,
  loadPromptVersion,
  rollbackPrompt,
  updatePrompt,
} from '@/api/prompt';
import { notifyError } from '@/api/http';
import type { Prompt, PromptVersion } from '@/types/prompt';
import type { PromptCategory } from '@/types/common';
import { formatDateTime } from '@/utils/format';
import PageContainer from '@/components/common/PageContainer';
import QueryState from '@/components/common/QueryState';
import { useLocalTitles } from '@/hooks/useLocalTitles';
import styles from './PromptsPage.module.css';

const { Text, Paragraph } = Typography;

const CATEGORY_OPTIONS: Array<{ value: PromptCategory; label: string }> = [
  { value: 'intent', label: '意图识别' },
  { value: 'form_fill', label: '表单填报' },
  { value: 'report_generate', label: '报告生成' },
  { value: 'audit', label: '审核' },
  { value: 'knowledge_retrieval', label: '知识检索' },
  { value: 'other', label: '其他' },
];

export default function PromptsPage() {
  const queryClient = useQueryClient();
  const [keyword, setKeyword] = useState('');
  const [category, setCategory] = useState<PromptCategory | ''>('');
  const [promptId, setPromptId] = useState<string | null>(null);
  const [leftVersion, setLeftVersion] = useState<string | null>(null);
  const [rightVersion, setRightVersion] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [editContent, setEditContent] = useState<string | null>(null);
  const [form] = Form.useForm<{
    name: string;
    category: PromptCategory;
    content: string;
    description?: string;
  }>();

  const listQuery = useQuery({
    queryKey: ['prompts', { keyword, category }],
    queryFn: () => listPrompts({ keyword: keyword || undefined, category: category || undefined, page: 1, page_size: 50 }),
  });

  const detailQuery = useQuery({
    queryKey: ['prompt', promptId],
    queryFn: () => getPrompt(promptId as string),
    enabled: Boolean(promptId),
  });

  const versionsQuery = useQuery({
    queryKey: ['prompt-versions', promptId],
    queryFn: () => listPromptVersions(promptId as string),
    enabled: Boolean(promptId),
  });

  const versionContentQuery = useQuery({
    queryKey: ['prompt-version-content', promptId, leftVersion],
    queryFn: () => getPromptVersion(promptId as string, leftVersion as string),
    enabled: Boolean(promptId && leftVersion),
  });

  const createMutation = useMutation({
    mutationFn: createPrompt,
    onSuccess: () => {
      message.success('提示词已创建，自动生成 v1.0.0');
      setCreateOpen(false);
      form.resetFields();
      queryClient.invalidateQueries({ queryKey: ['prompts'] });
    },
    onError: notifyError,
  });

  const saveMutation = useMutation({
    mutationFn: (values: { promptId: string; content: string; changelog?: string }) =>
      updatePrompt(values.promptId, { content: values.content, changelog: values.changelog }),
    onSuccess: (result) => {
      message.success(`已保存并新建版本 ${result.current_version}（保存即建版）`);
      setEditContent(null);
      queryClient.invalidateQueries({ queryKey: ['prompts'] });
      queryClient.invalidateQueries({ queryKey: ['prompt', result.prompt_id] });
      queryClient.invalidateQueries({ queryKey: ['prompt-versions', result.prompt_id] });
    },
    onError: notifyError,
  });

  const rollbackMutation = useMutation({
    mutationFn: (values: { promptId: string; version: string }) =>
      rollbackPrompt(values.promptId, values.version),
    onSuccess: (result) => {
      message.success(`已回滚：${result.current_version} 作为新版本生效，历史保留可追溯`);
      queryClient.invalidateQueries({ queryKey: ['prompts'] });
      queryClient.invalidateQueries({ queryKey: ['prompt-versions', result.prompt_id] });
    },
    onError: notifyError,
  });

  const loadMutation = useMutation({
    mutationFn: (values: { promptId: string; version: string; sessionId: string }) =>
      loadPromptVersion(values.promptId, values.version, { session_id: values.sessionId }),
    onSuccess: (result) => {
      message.success(
        `版本 ${result.version} 已加载到会话（加载即锁定，会话期间不变；重复加载返回既有记录）`,
      );
    },
    onError: notifyError,
  });

  // 提前解构，避免 TS 在回调中丢失可空收窄
  const detail = detailQuery.data;
  const versions = versionsQuery.data?.items ?? [];
  const currentVersion = detail?.current_version ?? '';
  const activePromptId = detail?.prompt_id ?? '';
  const currentContent = detail?.content ?? '';

  const columns: ColumnsType<Prompt> = [    { title: '提示词名称', dataIndex: 'name', key: 'name', ellipsis: true },
    {
      title: '分类',
      dataIndex: 'category',
      key: 'category',
      width: 130,
      render: (value: PromptCategory) => (
        <Tag bordered={false} color="geekblue">
          {CATEGORY_OPTIONS.find((option) => option.value === value)?.label ?? value}
        </Tag>
      ),
    },
    { title: '当前版本', dataIndex: 'current_version', key: 'current_version', width: 120 },
    { title: '描述', dataIndex: 'description', key: 'description', ellipsis: true, render: (v: string | null) => v || '-' },
    { title: '更新时间', dataIndex: 'updated_at', key: 'updated_at', width: 150, render: (value) => formatDateTime(value) },
    {
      title: '操作',
      key: 'action',
      width: 120,
      render: (_, record) => (
        <Button type="link" size="small" icon={<HistoryOutlined />} onClick={() => setPromptId(record.prompt_id)}>
          版本历史
        </Button>
      ),
    },
  ];

  return (
    <PageContainer
      title="提示词版本管理"
      description="版本号 主.次.修订；保存即建版；加载到会话即锁定；支持回滚（PV-01~07）"
      extra={
        <Space size={8}>
          <Button icon={<ReloadOutlined />} onClick={() => listQuery.refetch()} />
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>
            创建提示词
          </Button>
        </Space>
      }
    >
      <Space size={8} wrap>
        <Select
          placeholder="分类"
          allowClear
          style={{ width: 160 }}
          options={CATEGORY_OPTIONS}
          value={category || undefined}
          onChange={(value) => setCategory(value ?? '')}
        />
        <Input.Search
          placeholder="按名称搜索"
          allowClear
          style={{ width: 240 }}
          onSearch={(value) => setKeyword(value.trim())}
        />
      </Space>

      <QueryState
        status={listQuery.status}
        error={listQuery.error}
        hasData={Boolean(listQuery.data)}
        isEmpty={(listQuery.data?.items ?? []).length === 0}
        onRetry={() => listQuery.refetch()}
        emptyText="暂无提示词"
      >
        <Table<Prompt>
          rowKey="prompt_id"
          columns={columns}
          dataSource={listQuery.data?.items ?? []}
          loading={listQuery.isFetching}
          size="middle"
          scroll={{ x: 'max-content' }}
          pagination={false}
        />
      </QueryState>

      <Drawer
        title={detail ? `版本历史 · ${detail.name}` : '版本历史'}
        placement="right"
        width={900}
        open={Boolean(promptId)}
        onClose={() => {
          setPromptId(null);
          setLeftVersion(null);
          setRightVersion(null);
        }}
        styles={{ body: { padding: 16 } }}
        destroyOnClose
      >
        {detail ? (
          <div className={styles.detail}>
            <Descriptions
              size="small"
              bordered
              column={2}
              items={[
                { key: 'id', label: 'prompt_id', children: detail.prompt_id },
                { key: 'version', label: '当前版本', children: detail.current_version },
                { key: 'category', label: '分类', children: detail.category },
                { key: 'updated', label: '更新时间', children: formatDateTime(detail.updated_at) },
              ]}
            />

            <Card size="small" title="编辑并保存（保存即新建版本，内容未变化返回 40901）">
              <Input.TextArea
                rows={8}
                value={editContent ?? detail.content}
                onChange={(event) => setEditContent(event.target.value)}
                className={styles.code}
              />
              <Space size={8} style={{ marginTop: 8 }}>
                <Input.Search
                  placeholder="变更说明 changelog（可选）"
                  allowClear
                  style={{ width: 320 }}
                  onSearch={(value) => {
                    if (!editContent) {
                      message.warning('内容未发生变化');
                      return;
                    }
                    saveMutation.mutate({ promptId: activePromptId, content: editContent, changelog: value });
                  }}
                  enterButton="保存新版本"
                  loading={saveMutation.isPending}
                />
                <Button onClick={() => setEditContent(null)}>重置</Button>
              </Space>
            </Card>

            <Card size="small" title={`版本列表（共 ${versions.length} 个，版本倒序）`}>
              <List
                size="small"
                loading={versionsQuery.isPending}
                dataSource={versions}
                locale={{ emptyText: '暂无版本记录' }}
                renderItem={(item: PromptVersion) => (
                  <List.Item
                    actions={[
                      <Button
                        key="view"
                        type="link"
                        size="small"
                        onClick={() => setLeftVersion(item.version)}
                      >
                        查看
                      </Button>,
                      <Button
                        key="rollback"
                        type="link"
                        size="small"
                        icon={<RollbackOutlined />}
                        disabled={item.version === currentVersion}
                        onClick={() =>
                          rollbackMutation.mutate({
                            promptId: activePromptId,
                            version: item.version,
                          })
                        }
                      >
                        回滚到此版
                      </Button>,
                      <LoadButton
                        key="load"
                        loading={loadMutation.isPending}
                        onLoad={(sessionId) =>
                          loadMutation.mutate({
                            promptId: activePromptId,
                            version: item.version,
                            sessionId,
                          })
                        }
                      />,
                    ]}
                  >
                    <List.Item.Meta
                      title={
                        <Space size={6} wrap>
                          <Tag bordered={false} color={item.is_active ? 'green' : 'default'}>
                            {item.version}
                          </Tag>
                          {item.version === currentVersion ? (
                            <Tag bordered={false} color="blue">
                              当前版本
                            </Tag>
                          ) : null}
                          <Text type="secondary" style={{ fontSize: 12 }}>
                            {formatDateTime(item.created_at)}
                          </Text>
                        </Space>
                      }
                      description={item.changelog || '（无变更说明）'}
                    />
                  </List.Item>
                )}
              />
            </Card>

            <Card size="small" title="版本对比">
              <Row gutter={12}>
                <Col span={11}>
                  <Select
                    style={{ width: '100%' }}
                    placeholder="选择基准版本"
                    value={leftVersion ?? undefined}
                    options={versions.map((item) => ({ value: item.version, label: item.version }))}
                    onChange={(value) => setLeftVersion(value)}
                  />
                  <pre className={styles.codeBox}>
                    {versionContentQuery.data?.content ?? '（选择版本后展示内容）'}
                  </pre>
                </Col>
                <Col span={2} style={{ textAlign: 'center', paddingTop: 6 }}>
                  <ThunderboltOutlined style={{ color: 'rgba(0,0,0,0.25)' }} />
                </Col>
                <Col span={11}>
                  <Select
                    style={{ width: '100%' }}
                    placeholder="选择对比版本"
                    value={rightVersion ?? undefined}
                    options={versions.map((item) => ({
                      value: item.version,
                      label: `${item.version}${item.version === currentVersion ? '（当前）' : ''}`,
                    }))}
                    onChange={(value) => setRightVersion(value)}
                  />
                  <pre className={styles.codeBox}>{currentContent || '（加载中…）'}</pre>
                </Col>
              </Row>
              {leftVersion && rightVersion && leftVersion === rightVersion ? (
                <Alert type="info" showIcon style={{ marginTop: 8 }} message="两侧选择了同一版本" />
              ) : null}
            </Card>
          </div>
        ) : null}
      </Drawer>

      <Modal
        title="创建提示词"
        open={createOpen}
        onCancel={() => setCreateOpen(false)}
        onOk={() => form.submit()}
        confirmLoading={createMutation.isPending}
        okText="创建（生成 v1.0.0）"
        cancelText="取消"
        width={720}
        destroyOnClose
      >
        <Form form={form} layout="vertical" onFinish={(values) => createMutation.mutate(values)}>
          <Form.Item name="name" label="名称" rules={[{ required: true, message: '请输入名称' }]}>
            <Input maxLength={128} />
          </Form.Item>
          <Form.Item name="category" label="分类" rules={[{ required: true, message: '请选择分类' }]}>
            <Select options={CATEGORY_OPTIONS} />
          </Form.Item>
          <Form.Item name="description" label="描述">
            <Input maxLength={256} />
          </Form.Item>
          <Form.Item name="content" label="提示词内容" rules={[{ required: true, message: '请输入内容' }]}>
            <Input.TextArea rows={10} className={styles.code} />
          </Form.Item>
        </Form>
      </Modal>
    </PageContainer>
  );
}

/** 加载到会话按钮：弹出会话选择 */
function LoadButton({
  loading,
  onLoad,
}: {
  loading: boolean;
  onLoad: (sessionId: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const sessionsQuery = useQuery({
    queryKey: ['agent-sessions', 'for-load'],
    queryFn: () => listAgentSessions({ page: 1, page_size: 50 }),
    enabled: open,
  });
  const { getTitle } = useLocalTitles();

  return (
    <>
      <Button type="link" size="small" loading={loading} onClick={() => setOpen(true)}>
        加载到会话
      </Button>
      <Modal
        title="选择目标会话（加载后该版本在会话期间锁定）"
        open={open}
        onCancel={() => setOpen(false)}
        footer={null}
        width={520}
      >
        <Paragraph type="secondary" style={{ fontSize: 12 }}>
          对应 prompt_loads：released_at 为空即锁定中；重复加载同一会话返回已存在的加载记录
        </Paragraph>
        <List
          size="small"
          loading={sessionsQuery.isPending}
          dataSource={sessionsQuery.data?.items ?? []}
          locale={{ emptyText: '暂无可选会话' }}
          renderItem={(session) => (
            <List.Item
              style={{ cursor: 'pointer' }}
              onClick={() => {
                onLoad(session.session_id);
                setOpen(false);
              }}
            >
              <List.Item.Meta
                title={getTitle(session.session_id) ?? session.title}
                description={session.session_id}
              />
            </List.Item>
          )}
        />
      </Modal>
    </>
  );
}
