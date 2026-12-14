/**
 * 对话内资料挂载抽屉（双页签）：
 * - 「本会话上传」：上传/解析/轮询复用 useMaterialUpload（LIM-01 单次 ≤10）；
 *   行移除/清空同步解除挂载并删除后端资料（级联删拆分片段，deleteOnRemove）。
 * - 「已解析资料」：引用「资料智能处理」预解析成果，勾选仅建立挂载、
 *   取消勾选仅解除挂载——**绝不删除后端资料**（与上传页签严格区分）。
 * 挂载语义：仅勾选的「已解析」资料随下一条消息进入会话填报上下文。
 */
import { useRef, useState } from 'react';
import { Alert, Badge, Button, Checkbox, Drawer, List, Popconfirm, Progress, Space, Tabs, Tag, Typography, Upload, message } from 'antd';
import { InboxOutlined, CloudUploadOutlined, DeleteOutlined, ReloadOutlined } from '@ant-design/icons';
import { useQueryClient } from '@tanstack/react-query';
import { useMaterialUpload } from '@/hooks/useMaterialUpload';
import { UPLOAD_STATUS_TEXT, type UploadItem } from '@/stores/uploadStore';
import { useSessionStore } from '@/stores/sessionStore';
import { formatFileSize } from '@/utils/format';
import { MATERIAL_FILE_TYPE_TEXT, PROCESSING_STATUS_COLOR, PROCESSING_STATUS_TEXT } from '@/utils/constants';
import type { MaterialFileType, ProcessingStatus } from '@/types/common';
import { newLocalId } from '@/utils/trace';
import ParsedMaterialPicker from './ParsedMaterialPicker';
import styles from './AgentChat.module.css';

const { Text } = Typography;
const { Dragger } = Upload;

export interface ChatFileUploadProps {
  open: boolean;
  onClose: () => void;
  sessionId: string | null;
}

export default function ChatFileUpload({ open, onClose, sessionId }: ChatFileUploadProps) {
  const attachedMaterialIds = useSessionStore((state) => state.attachedMaterialIds);
  const addAttachedMaterialId = useSessionStore((state) => state.addAttachedMaterialId);
  const removeAttachedMaterialId = useSessionStore((state) => state.removeAttachedMaterialId);
  /**
   * 会话尚未创建时（首条消息发送前上传），以本地临时 session_id 满足契约 B1
   * 的 task_id/session_id 至少其一约束；`pending_` 前缀使 useAgentChat 不会把它
   * 作为 session_id 发给 /api/agent/chat，真实会话 ID 仍由 session 帧下发。
   */
  const queryClient = useQueryClient();
  const [tempSessionId] = useState<string>(() => `pending_${newLocalId('sess')}`);
  const uploadSessionId = sessionId ?? tempSessionId;
  /** 已交给 handleUpload 的 antd 文件 uid（onChange 携带累计清单，按此增量去重） */
  const handledUids = useRef(new Set<string>());

  const {
    items,
    count,
    uploading,
    limitReached,
    maxFiles,
    handleUpload,
    pollParseStatus,
    removeItem,
    clearItems,
  } = useMaterialUpload({
    sessionId: uploadSessionId,
    onParsed: (materialId, filename) => {
      message.success(`${filename} 解析完成，勾选后随下一条消息进入填报`);
    },
    // 行移除/清空：同步解除会话上下文挂载（输入框「上传资料」角标随之归零）
    onRemoved: removeAttachedMaterialId,
    // 同时删除后端资料（级联删拆分片段，已触发的解析不再产出内容）——仅限本会话上传页签
    deleteOnRemove: true,
  });

  /** 勾选/取消勾选：仅勾选的「已解析」资料随消息进入填报上下文 */
  const toggleAttach = (materialId: string, checked: boolean) => {
    if (checked) addAttachedMaterialId(materialId);
    else removeAttachedMaterialId(materialId);
  };

  const uploadPane = (
    <>
      {!sessionId ? (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="会话尚未创建"
          description={`本次上传的资料将先以临时会话 ${uploadSessionId} 关联，发送首条消息后仍会自动挂载到当前对话上下文`}
        />
      ) : null}

      <Dragger
        multiple
        disabled={limitReached || uploading}
        showUploadList={false}
        customRequest={() => undefined}
        beforeUpload={() => false}
        onChange={({ fileList }) => {
          // antd onChange 在每个文件状态变化时触发且 fileList 为累计清单——
          // 只把尚未处理过的 uid 增量交给 handleUpload，防同一文件重复入列
          //（2026-10-25 用户报障：传 2 份列出 4 份）
          const fresh = fileList.filter((item) => !handledUids.current.has(item.uid));
          if (fresh.length === 0) return;
          fresh.forEach((item) => handledUids.current.add(item.uid));
          const files = fresh.flatMap((item) =>
            item.originFileObj ? [item.originFileObj] : [],
          );
          if (files.length > 0) {
            void handleUpload(files);
          }
        }}
        accept=".pdf,.doc,.docx,.xls,.xlsx,.csv,.png,.jpg,.jpeg,.mp3,.wav,.mp4,.mov"
      >
        <p className="ant-upload-drag-icon">
          <InboxOutlined />
        </p>
        <p className="ant-upload-text">点击或拖拽文件到此处上传</p>
        <p className="ant-upload-hint">
          支持 PDF / Word / Excel / 图片 / 音频 / 视频，单次最多 {maxFiles} 个；
          解析完成后需勾选资料，才会随下一条消息进入填报上下文
        </p>
      </Dragger>

      {limitReached ? (
        <div className={styles.uploadLimitTip}>
          已达单次上传上限（{maxFiles} 个），请先提交对话或清理列表后再上传
        </div>
      ) : null}

      <List
        style={{ marginTop: 16 }}
        dataSource={items}
        locale={{ emptyText: '尚未上传资料' }}
        renderItem={(item) => (
          <UploadRow
            item={item}
            attached={item.materialId ? attachedMaterialIds.includes(item.materialId) : false}
            onToggleAttach={toggleAttach}
            onRemove={removeItem}
            onRetry={pollParseStatus}
          />
        )}
      />
    </>
  );

  return (
    <Drawer
      title={
        <Space size={8}>
          <CloudUploadOutlined />
          <span>资料挂载</span>
          <Badge
            count={`${count}/${maxFiles}`}
            style={{ backgroundColor: limitReached ? '#faad14' : '#1677ff' }}
          />
        </Space>
      }
      placement="right"
      width={440}
      open={open}
      onClose={onClose}
      afterOpenChange={(visible) => {
        // 打开抽屉时失效已解析资料缓存（兜住任务详情/资料页在抽屉关闭期间完成解析的场景）
        if (visible) {
          void queryClient.invalidateQueries({ queryKey: ['chat-parsed-materials'] });
        }
      }}
      styles={{ body: { padding: 16 } }}
      extra={
        <Button size="small" onClick={clearItems} disabled={count === 0}>
          清空上传列表
        </Button>
      }
    >
      <Tabs
        size="small"
        items={[
          { key: 'upload', label: '本会话上传', children: uploadPane },
          { key: 'parsed', label: '已解析资料', children: <ParsedMaterialPicker /> },
        ]}
      />
    </Drawer>
  );
}

interface UploadRowProps {
  item: UploadItem;
  /** 该资料是否已挂载进会话填报上下文（勾选框受控值） */
  attached: boolean;
  onToggleAttach: (materialId: string, checked: boolean) => void;
  onRemove: (uid: string) => void;
  onRetry: (materialId: string, uid: string) => void;
}

function UploadRow({ item, attached, onToggleAttach, onRemove, onRetry }: UploadRowProps) {
  // 仅「已解析」资料可勾选（未解析/失败的资料暂无可供填报的内容）；
  // 解析成功前勾选框置灰，勾选语义 = 随下一条消息进入填报上下文
  const checkable = item.status === 'parsed' && Boolean(item.materialId);
  const statusTag =
    item.status === 'failed' ? (
      <Tag bordered={false} color="error">
        {UPLOAD_STATUS_TEXT[item.status]}
      </Tag>
    ) : (
      <Tag bordered={false} color={PROCESSING_STATUS_COLOR[item.status as ProcessingStatus]}>
        {UPLOAD_STATUS_TEXT[item.status]}
      </Tag>
    );

  return (
    <List.Item
      actions={[
        // 已有 materialId 的行（解析中/已解析/解析失败）均可移除：解析中移除将取消
        // 轮询并删除后端资料（不再解析）；上传进行中的行不提供移除（避免与在途请求竞争）
        item.materialId ? (
          <Popconfirm key="remove" title="确认移除该资料？将同步删除并停止解析" onConfirm={() => onRemove(item.uid)}>
            <Button type="text" size="small" icon={<DeleteOutlined />} />
          </Popconfirm>
        ) : null,
      ]}
    >
      <div className={styles.uploadRow}>
        <div className={styles.uploadRowMain}>
          <div className={styles.uploadRowTitle}>
            <Checkbox
              checked={attached}
              disabled={!checkable}
              onChange={(event) => item.materialId && onToggleAttach(item.materialId, event.target.checked)}
            />
            <Text strong ellipsis style={{ maxWidth: 200 }}>
              {item.filename}
            </Text>
          </div>
          <Text type="secondary" style={{ fontSize: 12 }}>
            {MATERIAL_FILE_TYPE_TEXT[item.fileType as MaterialFileType] ?? item.fileType} ·{' '}
            {formatFileSize(item.size)}
          </Text>
        </div>
        <Space size={6} wrap>
          {item.status === 'uploading' ? (
            <Progress type="circle" size={26} percent={item.percent} />
          ) : null}
          {item.status === 'failed' && item.materialId ? (
            <Button
              type="text"
              size="small"
              icon={<ReloadOutlined />}
              onClick={() => onRetry(item.materialId as string, item.uid)}
            >
              重新解析
            </Button>
          ) : null}
          {statusTag}
        </Space>
        {item.errorMessage ? (
          <Text type="danger" style={{ fontSize: 12 }}>
            {item.errorMessage}
          </Text>
        ) : null}
        {item.status === 'parsing' ? (
          <Text type="secondary" style={{ fontSize: 12 }}>
            {PROCESSING_STATUS_TEXT.parsing}：解析 → 拆分 → 提取 → 格式转换
          </Text>
        ) : null}
      </div>
    </List.Item>
  );
}
