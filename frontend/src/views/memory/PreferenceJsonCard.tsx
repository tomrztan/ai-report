/** 用户偏好 JSON 卡（MC-01 展示 + M2 PUT /api/preferences 保存） */
import { useEffect, useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { Alert, Button, Card, Input, Space, Typography, message } from 'antd';
import { SaveOutlined } from '@ant-design/icons';
import { saveUserPreferencesJson } from '@/api/memory';
import { notifyError } from '@/api/http';
import type { MemoryOverview } from '@/types/memory';

const { Text } = Typography;

export interface PreferenceJsonCardProps {
  overview: MemoryOverview | null;
  /** 保存成功后刷新 overview */
  onChanged: () => void;
}

/** 校验并解析偏好 JSON 文本；非法时返回 null 并提示 */
function parsePreferences(text: string): Record<string, unknown> | null {
  try {
    const parsed: unknown = JSON.parse(text);
    if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
      message.error('偏好 JSON 必须是对象（{...}）');
      return null;
    }
    return parsed as Record<string, unknown>;
  } catch {
    message.error('JSON 格式不合法，请检查后重试');
    return null;
  }
}

export default function PreferenceJsonCard({ overview, onChanged }: PreferenceJsonCardProps) {
  const preferences = overview?.preferences ?? null;
  const [jsonText, setJsonText] = useState('{}');

  useEffect(() => {
    const json = preferences?.preferences_json ?? {};
    setJsonText(JSON.stringify(json, null, 2));
  }, [preferences]);

  const saveMutation = useMutation({
    mutationFn: (preferencesJson: Record<string, unknown>) =>
      saveUserPreferencesJson({ preferences_json: preferencesJson }),
    onSuccess: () => {
      message.success('偏好已保存');
      onChanged();
    },
    onError: notifyError,
  });

  const handleSave = () => {
    const parsed = parsePreferences(jsonText);
    if (parsed) saveMutation.mutate(parsed);
  };

  return (
    <Card size="small" title="偏好 JSON（MC-01 / M2）">
      <Space direction="vertical" size={8} style={{ width: '100%' }}>
        <Text type="secondary">
          查询用户：{preferences?.user_id ?? '-'}
          ；保存经 M2 写入当前账号偏好（preferences_json 为开放 JSON 键值）
        </Text>
        <Input.TextArea
          value={jsonText}
          onChange={(event) => setJsonText(event.target.value)}
          rows={8}
          styles={{ textarea: { fontFamily: 'JetBrains Mono, Consolas, monospace', fontSize: 12 } }}
        />
        <Space>
          <Button
            type="primary"
            icon={<SaveOutlined />}
            loading={saveMutation.isPending}
            onClick={handleSave}
          >
            保存偏好
          </Button>
          {preferences?.updated_at ? (
            <Text type="secondary">最近更新：{preferences.updated_at}</Text>
          ) : null}
        </Space>
        {!overview ? (
          <Alert type="info" showIcon message="输入 user_id 并查询后展示偏好内容" />
        ) : null}
      </Space>
    </Card>
  );
}
