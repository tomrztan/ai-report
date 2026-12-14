/** 偏好语句提取卡（MC-06）：规则式提取「记住…/以后…」偏好语句，可选择性并入偏好 */
import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { Button, Card, Input, List, Space, Switch, Tag, Typography, message } from 'antd';
import { HighlightOutlined } from '@ant-design/icons';
import { extractMemoryPreferences } from '@/api/memory';
import { notifyError } from '@/api/http';
import type { ExtractedPreference } from '@/types/memory';

const { Text } = Typography;

export interface PreferenceExtractCardProps {
  userId: string;
  /** 提取并应用成功后刷新 overview */
  onChanged: () => void;
}

export default function PreferenceExtractCard({ userId, onChanged }: PreferenceExtractCardProps) {
  const [text, setText] = useState('');
  const [apply, setApply] = useState(false);
  const [extracted, setExtracted] = useState<ExtractedPreference[]>([]);
  const [applied, setApplied] = useState<boolean | null>(null);

  const extractMutation = useMutation({
    mutationFn: () => extractMemoryPreferences({ user_id: userId, text: text.trim(), apply }),
    onSuccess: (result) => {
      setExtracted(result.extracted);
      setApplied(result.applied);
      if (result.extracted.length === 0) {
        message.info('未从文本中提取到偏好语句（规则式：记住…/以后…）');
      } else if (result.applied) {
        message.success(`已提取 ${result.extracted.length} 条偏好并写入偏好 JSON`);
        onChanged();
      } else {
        message.success(`已提取 ${result.extracted.length} 条偏好（未应用）`);
      }
    },
    onError: notifyError,
  });

  const handleExtract = () => {
    if (!text.trim()) {
      message.warning('请输入包含偏好语句的文本');
      return;
    }
    extractMutation.mutate();
  };

  return (
    <Card size="small" title="偏好语句提取（MC-06）">
      <Space direction="vertical" size={8} style={{ width: '100%' }}>
        <Input.TextArea
          value={text}
          onChange={(event) => setText(event.target.value)}
          rows={3}
          placeholder="示例：记住我们单位的采样点编号规则是「岗位代码+序号」，以后生成采样计划时按这个规则编号"
        />
        <Space wrap>
          <Button
            type="primary"
            icon={<HighlightOutlined />}
            loading={extractMutation.isPending}
            onClick={handleExtract}
          >
            提取偏好
          </Button>
          <Space size={4}>
            <Text type="secondary">提取后直接应用：</Text>
            <Switch checked={apply} onChange={setApply} checkedChildren="应用" unCheckedChildren="仅预览" />
          </Space>
        </Space>
        {extracted.length > 0 ? (
          <List
            size="small"
            bordered
            dataSource={extracted}
            renderItem={(item) => (
              <List.Item>
                <Text code>{item.key}</Text>
                <span>：</span>
                <Text>{item.value}</Text>
              </List.Item>
            )}
            footer={
              applied !== null ? (
                applied ? (
                  <Tag bordered={false} color="green">
                    已并入偏好 JSON
                  </Tag>
                ) : (
                  <Tag bordered={false}>仅预览，未应用</Tag>
                )
              ) : null
            }
          />
        ) : null}
      </Space>
    </Card>
  );
}
