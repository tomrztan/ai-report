/** 模板版本管理面板（RT-04）：版本历史时间线 / 回滚 / 两版本 Schema 差异对比 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Alert,
  Button,
  Card,
  Collapse,
  Descriptions,
  Drawer,
  Empty,
  Input,
  Modal,
  Select,
  Space,
  Tag,
  Timeline,
  Typography,
  message,
} from 'antd';
import { ReloadOutlined, RollbackOutlined, SwapOutlined } from '@ant-design/icons';
import {
  compareTemplateVersions,
  getTemplateVersion,
  listTemplateVersions,
  rollbackTemplate,
} from '@/api/template';
import { notifyError } from '@/api/http';
import type {
  TemplateVersionCompareResult,
  TemplateVersionDetail,
  TemplateVersionItem,
} from '@/types/template';
import { TEMPLATE_CHANGE_TYPE_COLOR, TEMPLATE_CHANGE_TYPE_TEXT } from '@/utils/constants';
import { formatDateTime } from '@/utils/format';
import QueryState from '@/components/common/QueryState';
import StatusTag from '@/components/common/StatusTag';

const { Text, Paragraph } = Typography;

export interface TemplateVersionPanelProps {
  open: boolean;
  templateId: string | null;
  templateName?: string;
  onClose: () => void;
  /** 版本变化（回滚成功）后回调 */
  onChanged: () => void;
}

/** 差异区块标题 */
function diffTitle(label: string, count: number): string {
  return `${label}（${count}）`;
}

/** 单个版本的时间线内容 */
function VersionItem({
  item,
  onRollback,
  onPreview,
}: {
  item: TemplateVersionItem;
  onRollback: (item: TemplateVersionItem) => void;
  onPreview: (item: TemplateVersionItem) => void;
}) {
  return (
    <div>
      <Space size={6} wrap>
        <Text strong>v{item.version}</Text>
        <StatusTag
          value={item.change_type}
          textMap={TEMPLATE_CHANGE_TYPE_TEXT}
          colorMap={TEMPLATE_CHANGE_TYPE_COLOR}
        />
        {item.is_active ? <Tag bordered={false} color="blue">当前生效</Tag> : null}
        {item.base_version !== null && item.base_version !== undefined ? (
          <Tag bordered={false}>基准 v{item.base_version}</Tag>
        ) : null}
      </Space>
      <div style={{ fontSize: 12, color: 'rgba(0,0,0,0.45)' }}>
        {formatDateTime(item.created_at)} · 操作人 {item.edited_by ?? '-'}
      </div>
      {item.changelog ? (
        <Paragraph style={{ fontSize: 12, marginBottom: 4 }}>{item.changelog}</Paragraph>
      ) : null}
      <Space size={4} wrap>
        <Button size="small" type="link" style={{ paddingInlineStart: 0 }} onClick={() => onPreview(item)}>
          查看 Schema
        </Button>
        {!item.is_active ? (
          <Button size="small" type="link" icon={<RollbackOutlined />} onClick={() => onRollback(item)}>
            回滚到此版本
          </Button>
        ) : null}
      </Space>
    </div>
  );
}

export default function TemplateVersionPanel({
  open,
  templateId,
  templateName,
  onClose,
  onChanged,
}: TemplateVersionPanelProps) {
  const queryClient = useQueryClient();
  const [rollbackTarget, setRollbackTarget] = useState<TemplateVersionItem | null>(null);
  const [rollbackNote, setRollbackNote] = useState('');
  const [preview, setPreview] = useState<TemplateVersionDetail | null>(null);
  const [sourceVersion, setSourceVersion] = useState<number | 'latest'>('latest');
  const [targetVersion, setTargetVersion] = useState<number | 'latest'>('latest');
  const [diff, setDiff] = useState<TemplateVersionCompareResult | null>(null);

  const versionsQuery = useQuery({
    queryKey: ['template-versions', templateId],
    queryFn: () => listTemplateVersions(templateId as string, { page: 1, page_size: 50 }),
    enabled: open && Boolean(templateId),
  });

  const rollbackMutation = useMutation({
    mutationFn: (target: TemplateVersionItem) =>
      rollbackTemplate(templateId as string, {
        version: target.version,
        changelog: rollbackNote.trim() || undefined,
      }),
    onSuccess: (result) => {
      message.success(
        `已回滚：历史 v${result.rollback_from} 写回为新版本 v${result.current_version}（历史未删除）`,
      );
      setRollbackTarget(null);
      setRollbackNote('');
      setDiff(null);
      queryClient.invalidateQueries({ queryKey: ['template-versions', templateId] });
      onChanged();
    },
    onError: notifyError,
  });

  const compareMutation = useMutation({
    mutationFn: () =>
      compareTemplateVersions(templateId as string, {
        source_version: String(sourceVersion),
        target_version: String(targetVersion),
      }),
    onSuccess: (result) => setDiff(result),
    onError: notifyError,
  });

  const items = versionsQuery.data?.items ?? [];
  const versionOptions = [
    { value: 'latest' as const, label: 'latest（当前生效版本）' },
    ...items.map((item) => ({ value: item.version, label: `v${item.version}` })),
  ];

  const handleRollbackOk = () => {
    if (!rollbackTarget) return;
    rollbackMutation.mutate(rollbackTarget);
  };

  return (
    <Drawer
      title={templateName ? `模板版本管理 · ${templateName}` : '模板版本管理（RT-04）'}
      placement="right"
      width={760}
      open={open}
      onClose={onClose}
      styles={{ body: { padding: 16 } }}
      destroyOnClose
    >
      <Card
        size="small"
        title="版本历史"
        extra={<Button size="small" icon={<ReloadOutlined />} onClick={() => versionsQuery.refetch()} />}
      >
        <QueryState
          status={versionsQuery.status}
          error={versionsQuery.error}
          hasData={Boolean(versionsQuery.data)}
          isEmpty={items.length === 0}
          onRetry={() => versionsQuery.refetch()}
          emptyText="暂无版本记录（存量模板需执行 seeds 迁移补建 v1）"
        >
          <Timeline
            items={items.map((item) => ({
              key: item.version_id,
              color: item.is_active ? 'green' : 'gray',
              children: (
                <VersionItem
                  item={item}
                  onRollback={setRollbackTarget}
                  onPreview={(target) =>
                    getTemplateVersion(templateId as string, target.version)
                      .then(setPreview)
                      .catch(notifyError)
                  }
                />
              ),
            }))}
          />
        </QueryState>
      </Card>

      <Card size="small" title="版本差异对比（O4）" style={{ marginTop: 12 }}>
        <Space size={8} wrap>
          <Select
            style={{ width: 230 }}
            value={sourceVersion}
            options={versionOptions}
            onChange={(value) => setSourceVersion(value as number | 'latest')}
          />
          <SwapOutlined />
          <Select
            style={{ width: 230 }}
            value={targetVersion}
            options={versionOptions}
            onChange={(value) => setTargetVersion(value as number | 'latest')}
          />
          <Button
            type="primary"
            loading={compareMutation.isPending}
            disabled={!templateId}
            onClick={() => compareMutation.mutate()}
          >
            对比
          </Button>
        </Space>

        {diff ? (
          <div style={{ marginTop: 12 }}>
            <Alert
              type={diff.summary ? 'info' : 'success'}
              showIcon
              message={diff.summary || '两个版本结构一致'}
            />
            <Collapse
              ghost
              size="small"
              style={{ marginTop: 8 }}
              items={[
                {
                  key: 'fields',
                  label: diffTitle('字段变更', diff.added_fields.length + diff.removed_fields.length + diff.changed_fields.length),
                  children: (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                      {diff.added_fields.map((path) => (
                        <Tag key={`add_${path}`} bordered={false} color="green">+ {path}</Tag>
                      ))}
                      {diff.removed_fields.map((path) => (
                        <Tag key={`del_${path}`} bordered={false} color="red">- {path}</Tag>
                      ))}
                      {diff.changed_fields.map((change) => (
                        <div key={`chg_${change.path}`}>
                          <Text type="warning" style={{ fontSize: 12 }}>~ {change.path}</Text>
                          <div style={{ fontSize: 12, color: 'rgba(0,0,0,0.45)' }}>
                            {JSON.stringify(change.source)} → {JSON.stringify(change.target)}
                          </div>
                        </div>
                      ))}
                    </div>
                  ),
                },
                {
                  key: 'tables',
                  label: diffTitle('表格列头变更', diff.table_changes.length),
                  children: (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                      {diff.table_changes.map((change) => (
                        <Descriptions
                          key={change.table_path}
                          size="small"
                          bordered
                          column={1}
                          title={change.table_path}
                          items={[
                            { key: 'src', label: '源列头', children: change.source_columns.join(' | ') || '-' },
                            { key: 'dst', label: '目标列头', children: change.target_columns.join(' | ') || '-' },
                          ]}
                        />
                      ))}
                    </div>
                  ),
                },
                {
                  key: 'sections',
                  label: diffTitle('章节结构变更', diff.section_changes.length),
                  children: (
                    <Space size={6} wrap>
                      {diff.section_changes.map((change) => (
                        <Tag
                          key={`${change.path}_${change.type}`}
                          bordered={false}
                          color={change.type === 'added' ? 'green' : change.type === 'removed' ? 'red' : 'gold'}
                        >
                          {change.type === 'added' ? '+' : change.type === 'removed' ? '-' : '~'} {change.path}
                          （{change.type}）
                        </Tag>
                      ))}
                    </Space>
                  ),
                },
              ]}
            />
          </div>
        ) : null}
      </Card>

      <Modal
        title={rollbackTarget ? `回滚到 v${rollbackTarget.version}` : '回滚确认'}
        open={Boolean(rollbackTarget)}
        onOk={handleRollbackOk}
        onCancel={() => setRollbackTarget(null)}
        confirmLoading={rollbackMutation.isPending}
        okText="确认回滚"
        cancelText="取消"
        destroyOnClose
      >
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 12 }}
          message="回滚以新版本写回（change_type=rollback），不删除任何历史版本"
          description={rollbackTarget ? `目标版本 v${rollbackTarget.version} · ${TEMPLATE_CHANGE_TYPE_TEXT[rollbackTarget.change_type] ?? rollbackTarget.change_type}` : ''}
        />
        <Input.TextArea
          rows={3}
          value={rollbackNote}
          placeholder="回滚原因（可选，写入 changelog）"
          onChange={(event) => setRollbackNote(event.target.value)}
        />
      </Modal>

      <Drawer
        title={preview ? `v${preview.version} Schema` : '版本 Schema'}
        placement="right"
        width={640}
        open={Boolean(preview)}
        onClose={() => setPreview(null)}
        styles={{ body: { padding: 16 } }}
        destroyOnClose
      >
        {preview ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <Descriptions
              size="small"
              bordered
              column={2}
              items={[
                { key: 'version', label: '版本', children: `v${preview.version}` },
                { key: 'type', label: '变更类型', children: TEMPLATE_CHANGE_TYPE_TEXT[preview.change_type] },
                { key: 'name', label: '模板名称', children: preview.name },
                { key: 'editor', label: '操作人', children: preview.edited_by ?? '-' },
                { key: 'changelog', label: '变更说明', children: preview.changelog ?? '-', span: 2 },
              ]}
            />
            <pre style={{ maxHeight: 480, overflow: 'auto', fontSize: 12, background: '#fafafa', padding: 12 }}>
              {JSON.stringify(preview.schema_json, null, 2)}
            </pre>
          </div>
        ) : (
          <Empty description="加载中..." />
        )}
      </Drawer>
    </Drawer>
  );
}
