/** 检测任务列表（DT-01~02）：查询 / 筛选 / 分页 / 新建任务 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Button,
  Form,
  Input,
  Modal,
  Select,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { PlusOutlined, ReloadOutlined } from '@ant-design/icons';
import { Link, useNavigate } from 'react-router-dom';
import { createDetectionTask, listDetectionTasks } from '@/api/task';
import styles from './TaskListPage.module.css';
import { notifyError } from '@/api/http';
import type { DetectionTask } from '@/types/task';
import type { DetectionType, TaskStatus } from '@/types/common';
import { DETECTION_TYPE_TEXT, TASK_STATUS_COLOR, TASK_STATUS_TEXT } from '@/utils/constants';
import { formatDateTime } from '@/utils/format';
import PageContainer from '@/components/common/PageContainer';
import StatusTag from '@/components/common/StatusTag';
import QueryState from '@/components/common/QueryState';

const { Text } = Typography;

interface TaskQuery {
  keyword?: string;
  status?: string;
  industry_type?: string;
  page: number;
  page_size: number;
}

export default function TaskListPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [query, setQuery] = useState<TaskQuery>({ page: 1, page_size: 20 });
  const [createOpen, setCreateOpen] = useState(false);
  const [form] = Form.useForm<{ client_name: string; detection_type: string; industry_type?: string; process_desc?: string }>();

  const listQuery = useQuery({
    queryKey: ['tasks', query],
    queryFn: () => listDetectionTasks({ ...query, status: query.status as TaskStatus | undefined }),
  });

  const createMutation = useMutation({
    mutationFn: createDetectionTask,
    onSuccess: (result) => {
      message.success(`任务已创建，业务编号 ${result.task_no}`);
      setCreateOpen(false);
      form.resetFields();
      queryClient.invalidateQueries({ queryKey: ['tasks'] });
      navigate(`/tasks/${result.task_id}`);
    },
    onError: notifyError,
  });

  const columns: ColumnsType<DetectionTask> = [
    {
      title: '业务编号',
      dataIndex: 'task_no',
      key: 'task_no',
      width: 150,
      render: (value: string, record) => (
        <Link to={`/tasks/${record.task_id}`}>{value}</Link>
      ),
    },
    { title: '委托单位', dataIndex: 'client_name', key: 'client_name', ellipsis: true },
    {
      title: '检测类型',
      dataIndex: 'detection_type',
      key: 'detection_type',
      width: 110,
      render: (value: keyof typeof DETECTION_TYPE_TEXT) => DETECTION_TYPE_TEXT[value] ?? value,
    },
    { title: '行业类型', dataIndex: 'industry_type', key: 'industry_type', width: 130, render: (v: string | null) => v || '-' },
    {
      title: '状态',
      dataIndex: 'task_status',
      key: 'task_status',
      width: 100,
      render: (value: string) => <StatusTag value={value} textMap={TASK_STATUS_TEXT} colorMap={TASK_STATUS_COLOR} />,
    },
    { title: '创建时间', dataIndex: 'created_at', key: 'created_at', width: 150, render: (value) => formatDateTime(value) },
    {
      title: '操作',
      key: 'action',
      width: 90,
      render: (_, record) => (
        <Link to={`/tasks/${record.task_id}`}>详情</Link>
      ),
    },
  ];

  const handleSearch = (patch: Partial<TaskQuery>) => {
    setQuery((prev) => ({ ...prev, ...patch, page: 1 }));
  };

  return (
    <PageContainer
      title="检测任务"
      description="委托检测 / 定期检测 / 评价检测任务全流程管理（DT-01~06）"
      extra={
        <Space size={8}>
          <Button icon={<ReloadOutlined />} onClick={() => queryClient.invalidateQueries({ queryKey: ['tasks'] })}>
            刷新
          </Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>
            新建任务
          </Button>
        </Space>
      }
    >
      <div className={styles.filters}>
        <Input.Search
          className={styles.search}
          placeholder="按委托单位搜索"
          allowClear
          onSearch={(value) => handleSearch({ keyword: value || undefined })}
        />
        <Select
          className={styles.select}
          placeholder="任务状态"
          allowClear
          options={Object.entries(TASK_STATUS_TEXT).map(([value, label]) => ({ value, label }))}
          onChange={(value) => handleSearch({ status: value })}
        />
        <Input
          className={styles.industry}
          placeholder="行业类型"
          allowClear
          onChange={(event) => handleSearch({ industry_type: event.target.value || undefined })}
        />
      </div>

      <QueryState
        status={listQuery.status}
        error={listQuery.error}
        hasData={Boolean(listQuery.data)}
        isEmpty={(listQuery.data?.items ?? []).length === 0}
        onRetry={() => listQuery.refetch()}
        emptyText="暂无检测任务"
      >
        <Table<DetectionTask>
          rowKey="task_id"
          columns={columns}
          dataSource={listQuery.data?.items ?? []}
          loading={listQuery.isFetching}
          size="middle"
          scroll={{ x: 'max-content' }}
          pagination={{
            current: listQuery.data?.page ?? query.page,
            pageSize: listQuery.data?.page_size ?? query.page_size,
            total: listQuery.data?.total ?? 0,
            showSizeChanger: true,
            showTotal: (total) => <Text type="secondary">共 {total} 条</Text>,
            onChange: (page, pageSize) => setQuery((prev) => ({ ...prev, page, page_size: pageSize })),
          }}
        />
      </QueryState>

      <Modal
        title="新建检测任务"
        open={createOpen}
        onCancel={() => setCreateOpen(false)}
        onOk={() => form.submit()}
        confirmLoading={createMutation.isPending}
        okText="创建"
        cancelText="取消"
        destroyOnClose
      >
        <Form
          form={form}
          layout="vertical"
          onFinish={(values) => createMutation.mutate({ ...values, detection_type: values.detection_type as DetectionType | undefined })}
          initialValues={{ detection_type: 'commission' }}
        >
          <Form.Item
            name="client_name"
            label="委托单位"
            rules={[{ required: true, message: '请输入委托单位名称' }, { max: 256 }]}
          >
            <Input placeholder="如：某某机械制造有限公司" />
          </Form.Item>
          <Form.Item name="detection_type" label="检测类型">
            <Select
              options={Object.entries(DETECTION_TYPE_TEXT).map(([value, label]) => ({ value, label }))}
            />
          </Form.Item>
          <Form.Item name="industry_type" label="行业类型">
            <Input placeholder="如：通用设备制造" maxLength={64} />
          </Form.Item>
          <Form.Item name="process_desc" label="工艺描述">
            <Input.TextArea rows={3} placeholder="简述主要工艺、工位与接触的危害因素" />
          </Form.Item>
        </Form>
        <Tag bordered={false} color="blue">
          创建后系统自动生成业务编号 task_no
        </Tag>
      </Modal>
    </PageContainer>
  );
}
