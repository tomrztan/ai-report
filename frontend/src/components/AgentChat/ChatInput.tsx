/** 输入区：文本输入 + 资料上传入口 + 模板选择入口 + 思考开关 + 发送/停止 */
import { useEffect, useRef, useState } from 'react';
import { Badge, Button, Input, Space, Switch, Tag, Tooltip, Typography, message } from 'antd';
import {
  CloudUploadOutlined,
  InfoCircleOutlined,
  SendOutlined,
  SelectOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons';
import { BATCH_LIMITS } from '@/types/common';
import { useSessionStore } from '@/stores/sessionStore';
import { useThinkingStore } from '@/stores/thinkingStore';
import styles from './AgentChat.module.css';

const { Text } = Typography;
const { TextArea } = Input;

/** 输入框最大长度（与 TextArea maxLength 一致，追问草稿追加时同步截断） */
const INPUT_MAX_LENGTH = 4000;

export interface ChatInputProps {
  disabled: boolean;
  isStreaming: boolean;
  onSend: (text: string) => void;
  onStop: () => void;
  onOpenTemplates: () => void;
  onOpenUpload: () => void;
}

export default function ChatInput({
  disabled,
  isStreaming,
  onSend,
  onStop,
  onOpenTemplates,
  onOpenUpload,
}: ChatInputProps) {
  const [text, setText] = useState('');
  const selectedTemplateIds = useSessionStore((state) => state.selectedTemplateIds);
  const attachedMaterialIds = useSessionStore((state) => state.attachedMaterialIds);
  const thinkingEnabled = useThinkingStore((state) => state.enabled);
  const setThinkingEnabled = useThinkingStore((state) => state.setEnabled);

  // QL-06 追问通路：待补面板「生成追问」写入 chatDraft（seq 自增），此处追加到输入框
  //（保留已输入内容，换行拼接；seq 门闩防重复消费，草稿不通清输入框）。
  // Q4：门闩以「挂载时」的 chatDraftSeq 初始化——只消费本组件挂载之后新写入的草稿，
  // 避免重挂载时把 store 里上一轮遗留的旧草稿重放进输入框。
  const chatDraft = useSessionStore((state) => state.chatDraft);
  const chatDraftSeq = useSessionStore((state) => state.chatDraftSeq);
  const consumedSeqRef = useRef(chatDraftSeq);

  useEffect(() => {
    if (chatDraftSeq === 0 || consumedSeqRef.current === chatDraftSeq) return;
    consumedSeqRef.current = chatDraftSeq;
    // Q5：合并结果超输入框上限时明确提示「已截断」（不静默丢弃）。
    // text 取自本次渲染闭包（seq 变化触发的渲染必含最新已提交 text），避免在
    // setState updater 内产生副作用（StrictMode 双调用会重复弹提示）。
    const merged = text.trim() === '' ? chatDraft : `${text}\n${chatDraft}`;
    if (merged.length > INPUT_MAX_LENGTH) {
      message.info('已按输入框上限截断');
      setText(merged.slice(0, INPUT_MAX_LENGTH));
    } else {
      setText(merged);
    }
  }, [chatDraftSeq, chatDraft, text]);

  const canSend = !disabled && !isStreaming && (text.trim().length > 0 || attachedMaterialIds.length > 0);

  const handleSend = () => {
    if (!canSend) return;
    onSend(text);
    setText('');
  };

  /** 已选模板但未挂载任何资料：轻提示引导引用「资料智能处理」的预解析成果 */
  const showMaterialHint = selectedTemplateIds.length > 0 && attachedMaterialIds.length === 0;

  return (
    <div className={styles.inputArea}>
      {showMaterialHint ? (
        <div className={styles.inputHint}>
          <InfoCircleOutlined />
          <span>
            已选填报模板但未挂载资料：可先在「资料智能处理」完成解析，再在此引用已解析资料提升填报效率
          </span>
          <Button size="small" type="link" onClick={onOpenUpload}>
            选择资料
          </Button>
        </div>
      ) : null}
      <div className={styles.inputMeta}>
        <Space size={8} wrap>
          <Tooltip
            title={
              selectedTemplateIds.length >= BATCH_LIMITS.MAX_TEMPLATES_PER_BATCH
                ? `已达批量上限 ${BATCH_LIMITS.MAX_TEMPLATES_PER_BATCH} 个模板（LIM-02）`
                : '选择填报模板（可多选，单次 ≤20 个）'
            }
          >
            <Badge
              count={selectedTemplateIds.length}
              color={selectedTemplateIds.length >= BATCH_LIMITS.MAX_TEMPLATES_PER_BATCH ? '#faad14' : '#1677ff'}
            >
              <Button size="small" icon={<SelectOutlined />} onClick={onOpenTemplates}>
                选择模板
              </Button>
            </Badge>
          </Tooltip>
          <Tooltip title="上传资料（单次 ≤10 个，支持 PDF/Word/Excel/图片/音视频）">
            <Badge count={attachedMaterialIds.length} color="#52c41a">
              <Button size="small" icon={<CloudUploadOutlined />} onClick={onOpenUpload}>
                上传资料
              </Button>
            </Badge>
          </Tooltip>
          {selectedTemplateIds.length > 0 ? (
            <Tag bordered={false} color="blue">
              已选模板 {selectedTemplateIds.length}/{BATCH_LIMITS.MAX_TEMPLATES_PER_BATCH}
            </Tag>
          ) : null}
        </Space>
        <Space size={6}>
          <Text type="secondary" style={{ fontSize: 12 }}>
            <ThunderboltOutlined /> 思考过程
          </Text>
          <Switch
            size="small"
            checked={thinkingEnabled}
            onChange={setThinkingEnabled}
            checkedChildren="开"
            unCheckedChildren="关"
          />
        </Space>
      </div>

      <div className={styles.inputRow}>
        <TextArea
          value={text}
          onChange={(event) => setText(event.target.value)}
          onPressEnter={(event) => {
            if (!event.shiftKey) {
              event.preventDefault();
              handleSend();
            }
          }}
          placeholder="描述检测任务现场信息，例如：某机械加工厂委托检测，车间包含焊接、打磨、喷涂 3 个工位，接触噪声与电焊烟尘……（Shift+Enter 换行）"
          autoSize={{ minRows: 2, maxRows: 6 }}
          maxLength={INPUT_MAX_LENGTH}
          disabled={disabled}
        />
        {isStreaming ? (
          <Button danger type="default" onClick={onStop} className={styles.sendBtn}>
            停止
          </Button>
        ) : (
          <Button
            type="primary"
            icon={<SendOutlined />}
            disabled={!canSend}
            onClick={handleSend}
            className={styles.sendBtn}
          >
            发送
          </Button>
        )}
      </div>
    </div>
  );
}
