/**
 * 填报结果统计面板：总字段 / 已填 / 低置信（<0.85，对齐审核口径）/ 未填 + 字段名单；
 * 未填必填字段时提供「上传补充资料 → 补充填报」（C9 保守合并：人工编辑不被覆盖）。
 */
import { useRef, useState } from 'react';
import {
  Alert,
  Button,
  Checkbox,
  Collapse,
  Space,
  Spin,
  Tag,
  Typography,
  Upload,
  message,
} from 'antd';
import type { UploadFile } from 'antd';
import { CloudUploadOutlined, InboxOutlined, ReloadOutlined } from '@ant-design/icons';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { refillAiResult } from '@/api/agent';
import { notifyError } from '@/api/http';
import { useMaterialUpload } from '@/hooks/useMaterialUpload';
import type { AiResult, FillStats } from '@/types/agent';
import { formatConfidence } from '@/utils/format';
import styles from './FormPreview.module.css';

const { Text } = Typography;
const { Dragger } = Upload;

export interface FillResultPanelProps {
  result: AiResult;
  stats: FillStats;
  /** 补充填报成功后回传更新后的结果（同步气泡与统计） */
  onRefilled: (updated: AiResult) => void;
}

export default function FillResultPanel({ result, stats, onRefilled }: FillResultPanelProps) {
  const [uploadOpen, setUploadOpen] = useState(false);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  /** 已处理的 antd 文件 uid（onChange 携带累计清单，按此增量去重防重复入列） */
  const handledUids = useRef(new Set<string>());
  const queryClient = useQueryClient();

  const refillMutation = useMutation({
    mutationFn: (materialIds: string[]) =>
      refillAiResult(result.result_id, { material_ids: materialIds }),
    onSuccess: (data) => {
      message.success(
        `补充填报完成：回填 ${data.refill_summary?.filled_fields.length ?? 0} 个字段，新增 ${data.refill_summary?.appended_rows ?? 0} 行`,
      );
      void queryClient.invalidateQueries({ queryKey: ['ai-result', result.result_id] });
      onRefilled(data);
    },
    onError: notifyError,
  });

  const upload = useMaterialUpload({
    sessionId: result.session_id ?? '',
    onParsed: (materialId) => {
      setSelectedIds((prev) => (prev.includes(materialId) ? prev : [...prev, materialId]));
    },
  });

  const checkedIds = selectedIds.filter((id) =>
    upload.items.some((item) => item.materialId === id && item.status === 'parsed'),
  );
  const refilling = refillMutation.isPending;
  const requiredMissing = stats.missing_fields.some((item) => item.required);

  return (
    <div className={styles.fillPanel}>
      <Space size={6} wrap>
        <Tag bordered={false}>总字段 {stats.total_fields}</Tag>
        <Tag bordered={false} color="processing">已填 {stats.filled_count}</Tag>
        <Tag bordered={false} color={stats.low_confidence_fields.length > 0 ? 'warning' : 'success'}>
          低置信 {stats.low_confidence_fields.length}
        </Tag>
        <Tag bordered={false} color={stats.missing_fields.length > 0 ? 'error' : 'success'}>
          未填 {stats.missing_fields.length}
        </Tag>
        {stats.table_summary.map((table) => (
          <Tag key={table.section_key} bordered={false}>
            表格 {table.section_key}：{table.row_count} 行
          </Tag>
        ))}
      </Space>

      <Collapse
        ghost
        size="small"
        // 有未填字段时默认展开名单（警示框在名单末尾，保证可见）
        defaultActiveKey={stats.missing_fields.length > 0 ? ['missing'] : []}
        items={[
          {
            key: 'low',
            label: `低置信字段名单（${stats.low_confidence_fields.length}）`,
            children:
              stats.low_confidence_fields.length === 0 ? (
                <Text type="secondary">无（全部字段置信度 ≥0.85）</Text>
              ) : (
                <ul className={styles.fillList}>
                  {stats.low_confidence_fields.map((item) => (
                    <li key={item.field}>
                      <Text>{item.label}</Text>
                      <Text type="secondary" code style={{ marginLeft: 6 }}>{item.field}</Text>
                      <Tag bordered={false} color="warning" style={{ marginLeft: 6 }}>
                        置信度 {formatConfidence(item.confidence)}
                      </Tag>
                      {item.source ? (
                        <Text type="secondary" style={{ fontSize: 12 }}>来源 {item.source}</Text>
                      ) : null}
                    </li>
                  ))}
                </ul>
              ),
          },
          {
            key: 'missing',
            label: `未填字段名单（${stats.missing_fields.length}）`,
            children:
              stats.missing_fields.length === 0 ? (
                <Text type="secondary">无（全部字段已填写）</Text>
              ) : (
                /* 「仍有必填字段未填写」警示 + 上传补充资料入口固定在名单末尾
                   （2026-10-25 用户需求：看完名单紧接操作入口） */
                <>
                  <ul className={styles.fillList}>
                    {stats.missing_fields.map((item) => (
                      <li key={item.field}>
                        <Text>{item.label}</Text>
                        <Text type="secondary" code style={{ marginLeft: 6 }}>{item.field}</Text>
                        {item.required ? (
                          <Tag bordered={false} color="error" style={{ marginLeft: 6 }}>必填</Tag>
                        ) : null}
                      </li>
                    ))}
                  </ul>
                  {requiredMissing ? (
                    <Alert
                      type="warning"
                      showIcon
                      style={{ marginTop: 8 }}
                      message="仍有必填字段未填写"
                      description="为保证填报完整，请补充上传相关资料后执行补充填报（人工已编辑的字段不会被覆盖）。"
                      action={
                        <Button
                          size="small"
                          type="primary"
                          icon={<CloudUploadOutlined />}
                          onClick={() => setUploadOpen((open) => !open)}
                        >
                          {uploadOpen ? '收起上传区' : '上传补充资料'}
                        </Button>
                      }
                    />
                  ) : null}
                </>
              ),
          },
        ]}
      />

      {uploadOpen ? (
        result.session_id ? (
          <div className={styles.fillUploadArea}>
            <Dragger
              multiple
              disabled={upload.limitReached || upload.uploading}
              showUploadList={false}
              customRequest={() => undefined}
              beforeUpload={() => false}
              onChange={({ fileList }: { fileList: UploadFile[] }) => {
                // 只把尚未处理过的 uid 增量交给上传流程（防累计清单重复入列）
                const fresh = fileList.filter((item) => !handledUids.current.has(item.uid));
                if (fresh.length === 0) return;
                fresh.forEach((item) => handledUids.current.add(item.uid));
                void upload.handleUpload(fresh);
              }}
              accept=".pdf,.doc,.docx,.xls,.xlsx,.csv,.png,.jpg,.jpeg,.mp3,.wav,.mp4,.mov"
            >
              <p className="ant-upload-drag-icon">
                <InboxOutlined />
              </p>
              <p className="ant-upload-text">点击或拖拽补充资料到此处</p>
              <p className="ant-upload-hint">
                解析完成后自动勾选，单次最多 {upload.maxFiles} 个；补充填报仅回填空字段
              </p>
            </Dragger>

            <div className={styles.fillMaterialList}>
              {upload.items.length === 0 ? (
                <Text type="secondary" style={{ fontSize: 12 }}>尚未上传补充资料</Text>
              ) : (
                upload.items.map((item) => (
                  <div key={item.uid} className={styles.fillMaterialRow}>
                    <Checkbox
                      disabled={item.status !== 'parsed' || !item.materialId}
                      checked={item.materialId ? selectedIds.includes(item.materialId) : false}
                      onChange={(event) => {
                        const { checked } = event.target;
                        const id = item.materialId;
                        if (!id) return;
                        setSelectedIds((prev) =>
                          checked
                            ? [...new Set([...prev, id])]
                            : prev.filter((current) => current !== id),
                        );
                      }}
                    >
                      <Text style={{ fontSize: 12 }}>{item.filename}</Text>
                    </Checkbox>
                    {item.status === 'parsing' || item.status === 'uploading' ? (
                      <Spin size="small" />
                    ) : item.status === 'failed' ? (
                      <Button
                        type="text"
                        size="small"
                        icon={<ReloadOutlined />}
                        onClick={() =>
                          item.materialId && upload.pollParseStatus(item.materialId, item.uid)
                        }
                      >
                        重新解析
                      </Button>
                    ) : (
                      <Tag bordered={false} style={{ fontSize: 12 }}>{item.status}</Tag>
                    )}
                  </div>
                ))
              )}
            </div>

            <Button
              type="primary"
              size="small"
              loading={refilling}
              disabled={checkedIds.length === 0}
              onClick={() => refillMutation.mutate(checkedIds)}
            >
              补充填报（已选 {checkedIds.length} 项）
            </Button>
          </div>
        ) : (
          <Alert type="info" showIcon message="该结果未关联会话，无法上传补充资料（请在对话中操作）" />
        )
      ) : null}
    </div>
  );
}
