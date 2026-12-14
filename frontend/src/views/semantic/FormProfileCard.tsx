/** 模板表单语义编辑卡（SC-06 / SC-07）：场景 / 用途 / 检索关键词，每模板一条 upsert */
import { useEffect } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Button, Card, Descriptions, Form, Input, Select, Spin, message } from 'antd';
import { SaveOutlined } from '@ant-design/icons';
import { getSemanticProfile, upsertSemanticProfile } from '@/api/semantic';
import { notifyError } from '@/api/http';
import type { SemanticStatus } from '@/types/semantic';
import { SEMANTIC_STATUS_COLOR, SEMANTIC_STATUS_TEXT } from '@/utils/constants';
import { formatDateTime } from '@/utils/format';
import StatusTag from '@/components/common/StatusTag';

export interface FormProfileCardProps {
  templateId: string;
}

interface ProfileFormValues {
  scenario: string;
  purpose: string;
  keywords?: string[];
  status: SemanticStatus;
}

const STATUS_OPTIONS = Object.entries(SEMANTIC_STATUS_TEXT).map(([value, label]) => ({
  value,
  label,
}));

export default function FormProfileCard({ templateId }: FormProfileCardProps) {
  const queryClient = useQueryClient();
  const [form] = Form.useForm<ProfileFormValues>();

  const profileQuery = useQuery({
    queryKey: ['semantic-profile', templateId],
    queryFn: () => getSemanticProfile(templateId),
  });

  const saveMutation = useMutation({
    mutationFn: (values: ProfileFormValues) => upsertSemanticProfile(templateId, values),
    onSuccess: () => {
      message.success('表单语义已保存');
      queryClient.invalidateQueries({ queryKey: ['semantic-profile', templateId] });
    },
    onError: notifyError,
  });

  useEffect(() => {
    const profile = profileQuery.data;
    if (profile) {
      form.setFieldsValue({
        scenario: profile.scenario ?? '',
        purpose: profile.purpose ?? '',
        keywords: profile.keywords ?? [],
        status: profile.status ?? 'draft',
      });
    } else {
      form.resetFields();
    }
  }, [profileQuery.data, form]);

  const handleSave = () => {
    form
      .validateFields()
      .then(async (values: ProfileFormValues) => {
        saveMutation.mutate(values);
      })
      .catch(() => undefined);
  };

  return (
    <Card
      size="small"
      title="表单场景与用途（SC-06 / SC-07）"
      extra={
        <Button
          type="primary"
          size="small"
          icon={<SaveOutlined />}
          loading={saveMutation.isPending}
          onClick={handleSave}
        >
          保存
        </Button>
      }
    >
      {profileQuery.isLoading ? (
        <Spin tip="加载表单语义中..." />
      ) : (
        <>
          <Form form={form} layout="vertical" initialValues={{ status: 'draft' }}>
            <Form.Item
              name="scenario"
              label="表单场景（scenario）"
              rules={[{ required: true, message: '请输入表单场景' }]}
            >
              <Input placeholder="如：用人单位职业卫生基本情况调查" maxLength={200} />
            </Form.Item>
            <Form.Item
              name="purpose"
              label="用途（purpose）"
              rules={[{ required: true, message: '请输入用途' }]}
            >
              <Input.TextArea rows={2} placeholder="说明该表单在检测 / 评价流程中的用途" maxLength={500} />
            </Form.Item>
            <Form.Item name="keywords" label="检索关键词（keywords）">
              <Select
                mode="tags"
                tokenSeparators={[',']}
                placeholder="输入后回车确认，用于语义检索"
                open={false}
              />
            </Form.Item>
            <Form.Item name="status" label="状态">
              <Select options={STATUS_OPTIONS} />
            </Form.Item>
          </Form>
          <Descriptions
            size="small"
            column={2}
            items={[
              {
                key: 'status',
                label: '当前状态',
                children: (
                  <StatusTag
                    value={profileQuery.data?.status}
                    textMap={SEMANTIC_STATUS_TEXT}
                    colorMap={SEMANTIC_STATUS_COLOR}
                  />
                ),
              },
              {
                key: 'embedded',
                label: '嵌入时间',
                children: profileQuery.data?.embedded_at
                  ? formatDateTime(profileQuery.data.embedded_at)
                  : '待嵌入',
              },
              {
                key: 'updated',
                label: '更新时间',
                children: formatDateTime(profileQuery.data?.updated_at),
              },
            ]}
          />
        </>
      )}
    </Card>
  );
}
