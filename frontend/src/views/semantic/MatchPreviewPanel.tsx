/** 匹配调试面板（SC-22）：选模板 + 键值对动态编辑 → 匹配预览两列展示（直接填写 / 转 LLM） */
import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { Alert, Button, Card, Input, Space, Table, Tag, Typography } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { CaretRightOutlined, DeleteOutlined, PlusOutlined } from '@ant-design/icons';
import { previewSemanticMatch } from '@/api/semantic';
import { notifyError } from '@/api/http';
import type {
  SemanticMatchDirectItem,
  SemanticMatchLlmPendingItem,
  SemanticMatchPair,
  SemanticMatchPreviewResult,
} from '@/types/semantic';
import TemplateSelect from './TemplateSelect';
import styles from '../SemanticCoordinatePage.module.css';

const { Text } = Typography;

export default function MatchPreviewPanel() {
  const [templateId, setTemplateId] = useState<string | undefined>(undefined);
  const [pairs, setPairs] = useState<SemanticMatchPair[]>([{ key: '', value: '' }]);
  const [result, setResult] = useState<SemanticMatchPreviewResult | null>(null);

  const runMutation = useMutation({
    mutationFn: (payload: { template_id: string; pairs: SemanticMatchPair[] }) =>
      previewSemanticMatch(payload),
    onSuccess: (data) => setResult(data),
    onError: notifyError,
  });

  const handlePairChange = (index: number, field: keyof SemanticMatchPair, value: string) => {
    setPairs((prev) => prev.map((pair, i) => (i === index ? { ...pair, [field]: value } : pair)));
  };

  const handleAddPair = () => setPairs((prev) => [...prev, { key: '', value: '' }]);

  const handleRemovePair = (index: number) => {
    setPairs((prev) => (prev.length > 1 ? prev.filter((_, i) => i !== index) : prev));
  };

  const handleRun = () => {
    if (!templateId) return;
    const validPairs = pairs.filter((pair) => pair.key.trim() !== '');
    if (validPairs.length === 0) return;
    runMutation.mutate({
      template_id: templateId,
      pairs: validPairs.map((pair) => ({ key: pair.key.trim(), value: pair.value })),
    });
  };

  const directColumns: ColumnsType<SemanticMatchDirectItem> = [
    { title: '字段 Key', dataIndex: 'field_key', key: 'field_key', width: 130, ellipsis: true, render: (v: string) => <Text code>{v}</Text> },
    { title: '字段名', dataIndex: 'field_label', key: 'field_label', width: 130, ellipsis: true },
    { title: '填写值', dataIndex: 'value', key: 'value', ellipsis: true },
    {
      title: '命中依据',
      dataIndex: 'matched_by',
      key: 'matched_by',
      width: 130,
      render: (value: string) => <Tag bordered={false} color="green">{value}</Tag>,
    },
  ];

  const llmColumns: ColumnsType<SemanticMatchLlmPendingItem> = [
    { title: '字段 Key', dataIndex: 'field_key', key: 'field_key', width: 130, ellipsis: true, render: (v: string) => <Text code>{v}</Text> },
    { title: '字段名', dataIndex: 'field_label', key: 'field_label', width: 130, ellipsis: true },
    {
      title: '规则摘要',
      dataIndex: 'rule_summary',
      key: 'rule_summary',
      ellipsis: true,
      render: (value: string) => value || <Text type="secondary">-</Text>,
    },
  ];

  return (
    <Card size="small" title="匹配调试（SC-22）">
      <Space direction="vertical" size={12} style={{ width: '100%' }}>
        <Space wrap>
          <TemplateSelect
            value={templateId}
            onChange={(value) => setTemplateId(value)}
            placeholder="选择待调试模板"
          />
          <Button
            type="primary"
            icon={<CaretRightOutlined />}
            disabled={!templateId}
            loading={runMutation.isPending}
            onClick={handleRun}
          >
            执行匹配预览
          </Button>
        </Space>

        <div>
          <Text type="secondary">键值对（模拟资料提供的字段值；key 可为模板字段 key 或资料侧名称）</Text>
          <div className={styles.pairs}>
            {pairs.map((pair, index) => (
              <div key={index} className={styles.pairRow}>
                <Input
                  placeholder="key"
                  value={pair.key}
                  style={{ maxWidth: 280 }}
                  onChange={(event) => handlePairChange(index, 'key', event.target.value)}
                />
                <Input
                  placeholder="value"
                  value={pair.value}
                  onChange={(event) => handlePairChange(index, 'value', event.target.value)}
                />
                <Button
                  type="text"
                  danger
                  icon={<DeleteOutlined />}
                  disabled={pairs.length <= 1}
                  onClick={() => handleRemovePair(index)}
                />
              </div>
            ))}
            <Button type="dashed" icon={<PlusOutlined />} onClick={handleAddPair} style={{ alignSelf: 'flex-start' }}>
              添加键值对
            </Button>
          </div>
        </div>

        {result ? (
          <>
            <Alert
              type="info"
              showIcon
              message={`直接填写阈值：${result.threshold}（≥ 阈值直接填写且置信 1.0；低于阈值转 LLM 填报）`}
            />
            <div className={styles.twoCol}>
              <Card
                size="small"
                type="inner"
                title={`直接填写（${result.direct.length}）`}
              >
                <Table<SemanticMatchDirectItem>
                  rowKey={(record) => `direct-${record.field_key}`}
                  columns={directColumns}
                  dataSource={result.direct}
                  size="small"
                  scroll={{ x: 'max-content' }}
                  pagination={false}
                />
              </Card>
              <Card
                size="small"
                type="inner"
                title={`转 LLM 填报（${result.llm_pending.length}）`}
              >
                <Table<SemanticMatchLlmPendingItem>
                  rowKey={(record) => `llm-${record.field_key}`}
                  columns={llmColumns}
                  dataSource={result.llm_pending}
                  size="small"
                  scroll={{ x: 'max-content' }}
                  pagination={false}
                />
              </Card>
            </div>
          </>
        ) : null}
      </Space>
    </Card>
  );
}
