/** 嵌入与调试页签（SC-20~SC-22）：嵌入状态卡 / 嵌入知识库 / 匹配调试面板 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Alert, Button, Card, Descriptions, Typography } from 'antd';
import { CloudUploadOutlined, ReloadOutlined } from '@ant-design/icons';
import { embedSemanticKnowledge, getSemanticEmbedStatus } from '@/api/semantic';
import { notifyError } from '@/api/http';
import type { SemanticEmbedCategoryStatus, SemanticEmbedResult } from '@/types/semantic';
import { SEMANTIC_BACKEND_TEXT } from '@/utils/constants';
import QueryState from '@/components/common/QueryState';
import MatchPreviewPanel from './MatchPreviewPanel';
import styles from '../SemanticCoordinatePage.module.css';

const { Text } = Typography;

/** 单类条目统计描述「已确认 n · 已嵌入 m」 */
function categoryText(status: SemanticEmbedCategoryStatus | undefined): string {
  if (!status) return '-';
  return `已确认 ${status.confirmed} · 已嵌入 ${status.embedded}`;
}

export default function SemanticEmbedTab() {
  const queryClient = useQueryClient();
  const [embedResult, setEmbedResult] = useState<SemanticEmbedResult | null>(null);

  const statusQuery = useQuery({
    queryKey: ['semantic-embed-status'],
    queryFn: getSemanticEmbedStatus,
  });

  /** SC-20：把全部 confirmed 条目嵌入向量知识库（upsert 幂等，刷新 embedded_at） */
  const embedMutation = useMutation({
    mutationFn: embedSemanticKnowledge,
    onSuccess: (result) => {
      setEmbedResult(result);
      queryClient.invalidateQueries({ queryKey: ['semantic-embed-status'] });
      queryClient.invalidateQueries({ queryKey: ['semantic-terms'] });
    },
    onError: notifyError,
  });

  return (
    <div className={styles.section}>
      <Card
        size="small"
        title="嵌入状态（SC-21）"
        extra={
          <Button
            type="primary"
            icon={<CloudUploadOutlined />}
            loading={embedMutation.isPending}
            onClick={() => embedMutation.mutate()}
          >
            嵌入知识库
          </Button>
        }
      >
        <QueryState
          status={statusQuery.status}
          error={statusQuery.error}
          hasData={Boolean(statusQuery.data)}
          isEmpty={false}
          onRetry={() => statusQuery.refetch()}
        >
          <Descriptions
            size="small"
            bordered
            column={2}
            items={[
              {
                key: 'backend',
                label: '向量后端',
                children: statusQuery.data
                  ? (SEMANTIC_BACKEND_TEXT[statusQuery.data.backend] ?? statusQuery.data.backend)
                  : '-',
              },
              { key: 'terms', label: '领域语义条目', children: categoryText(statusQuery.data?.terms) },
              {
                key: 'field_rules',
                label: '字段填写规则',
                children: categoryText(statusQuery.data?.field_rules),
              },
              {
                key: 'form_profiles',
                label: '表单语义',
                children: categoryText(statusQuery.data?.form_profiles),
              },
            ]}
          />
          <Typography.Text type="secondary" style={{ display: 'block', marginTop: 8 }}>
            仅「已确认」条目参与嵌入与运行时匹配；编辑后条目嵌入时间被重置，需重新嵌入。
          </Typography.Text>
        </QueryState>
        <Button
          size="small"
          type="text"
          icon={<ReloadOutlined />}
          onClick={() => statusQuery.refetch()}
          style={{ marginTop: 8 }}
        >
          刷新状态
        </Button>
      </Card>

      {embedResult ? (
        <Alert
          type="success"
          showIcon
          message={
            <Text>
              嵌入完成（{SEMANTIC_BACKEND_TEXT[embedResult.backend] ?? embedResult.backend}）：
              语义条目 {embedResult.terms} 条 · 字段规则 {embedResult.field_rules} 条 · 表单语义{' '}
              {embedResult.form_profiles} 条
            </Text>
          }
        />
      ) : null}

      <MatchPreviewPanel />
    </div>
  );
}
