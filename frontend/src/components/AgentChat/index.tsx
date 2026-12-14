/**
 * Agent 对话填报主组件（AG-01~09）：
 * 左侧会话列表（Open WebUI 风格）+ 右侧消息流与输入区 + 思考过程抽屉（Web 右侧 / H5 底部）。
 * SSE 六类事件帧（session/thinking/message/result/error/done）由 useAgentChat 编排。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { Button, Drawer, Modal, Select, Space, Tooltip, Typography } from 'antd';
import { AimOutlined, HistoryOutlined, ReloadOutlined, ThunderboltOutlined } from '@ant-design/icons';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { ChatMessageView } from '@/types/agent';
import SessionList from './SessionList';
import MessageList from './MessageList';
import ChatInput from './ChatInput';
import TemplateSelector from './TemplateSelector';
import ChatFileUpload from './ChatFileUpload';
import ResultDetailModal from './ResultDetailModal';
import ThinkingPanel from '@/components/ThinkingPanel/ThinkingPanel';
import { useAgentChat } from '@/hooks/useAgentChat';
import { useIsMobile } from '@/hooks/useIsMobile';
import { useLocalTitles } from '@/hooks/useLocalTitles';
import { useSessionStore } from '@/stores/sessionStore';
import { useThinkingStore } from '@/stores/thinkingStore';
import { useLlmStore } from '@/stores/llmStore';
import { getLlmProviders } from '@/api/system';
import styles from './AgentChat.module.css';

const { Text } = Typography;

export default function AgentChat() {
  const isMobile = useIsMobile();
  const queryClient = useQueryClient();
  const { getTitle } = useLocalTitles();

  const currentSessionId = useSessionStore((state) => state.currentSessionId);
  const setCurrentSession = useSessionStore((state) => state.setCurrentSession);
  const resetConversation = useSessionStore((state) => state.resetConversation);
  const thinkingEnabled = useThinkingStore((state) => state.enabled);
  const panelOpen = useThinkingStore((state) => state.panelOpen);
  const setPanelOpen = useThinkingStore((state) => state.setPanelOpen);
  const llmProvider = useLlmStore((state) => state.provider);
  const setLlmProvider = useLlmStore((state) => state.setProvider);

  // 可选 LLM 供应商列表（多模型选择；展示配置状态，不含密钥）
  const providersQuery = useQuery({
    queryKey: ['llm-providers'],
    queryFn: getLlmProviders,
    staleTime: 5 * 60 * 1000,
  });
  const providerOptions = (providersQuery.data?.providers ?? []).map((item) => ({
    value: item.provider,
    label: item.configured ? item.label : `${item.label}（未配置密钥）`,
    disabled: false,
  }));

  const [templateOpen, setTemplateOpen] = useState(false);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(false);
  // 历史会话抽屉（DeepSeek 式）：默认收起，点击「历史会话」按钮拉出（Web / 桌面 / H5 统一）
  const [historyOpen, setHistoryOpen] = useState(false);
  /** 结果预览弹窗目标（页面级，sessionStore 持有） */
  const resultPreview = useSessionStore((state) => state.resultPreview);
  const setResultPreview = useSessionStore((state) => state.setResultPreview);

  const { messages, isStreaming, send, stop, loadSession, loadThinkingHistory } = useAgentChat();

  const handleSelectSession = useCallback(
    (sessionId: string) => {
      if (isStreaming) return;
      setHistoryOpen(false);
      void loadSession(sessionId);
    },
    [isStreaming, loadSession],
  );

  const handleNewSession = useCallback(() => {
    stop();
    if (currentSessionId) resetConversation(currentSessionId);
    setCurrentSession(null);
    queryClient.invalidateQueries({ queryKey: ['agent-sessions'] });
  }, [currentSessionId, queryClient, resetConversation, setCurrentSession, stop]);

  // 首次进入自动加载最近会话（仅挂载后执行一次）。
  // 不得依赖 currentSessionId 触发：新建会话会把 currentSessionId 置空，若 effect
  // 随之重跑，会从 react-query 缓存取最近会话回载，表现为「新建会话仍显示旧会话窗口」
  const autoLoadDoneRef = useRef(false);
  useEffect(() => {
    if (autoLoadDoneRef.current) return;
    autoLoadDoneRef.current = true;
    // 桌面壳侧栏「新会话」跳转而来：保持空会话，不自动回载最近会话（仅桌面端置位）
    if (window.sessionStorage.getItem('ohs-new-session-pending')) {
      window.sessionStorage.removeItem('ohs-new-session-pending');
      return;
    }
    if (currentSessionId) return;
    const cached = queryClient.getQueryData<{ items: Array<{ session_id: string }> }>([
      'agent-sessions',
    ]);
    const first = cached?.items?.[0]?.session_id;
    if (first) void loadSession(first);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 仅挂载执行一次，依赖读取为快照
  }, []);

  // 桌面壳侧栏「新会话」联动（仅桌面端派发事件；Web 无派发方，零影响）
  useEffect(() => {
    const onNewSession = () => handleNewSession();
    window.addEventListener('ohs-new-session', onNewSession);
    return () => window.removeEventListener('ohs-new-session', onNewSession);
  }, [handleNewSession]);

  const handleRefreshSessions = () => {
    queryClient.invalidateQueries({ queryKey: ['agent-sessions'] });
  };

  /** C5 编辑保存 / C9 补充填报成功后，把最新结果同步回气泡（store 单一数据源） */
  const handleResultUpdated = useCallback(
    (messageId: string, result: ChatMessageView['result']) => {
      const sessionId = useSessionStore.getState().currentSessionId;
      if (!sessionId || !result) return;
      const message = (useSessionStore.getState().messages[sessionId] ?? []).find(
        (item) => item.id === messageId,
      );
      const patch: Partial<ChatMessageView> = { result };
      // 多模板批量：results 中同 result_id 的汇总行一并替换，保证表格内置信度/审核状态同步刷新
      if (message?.results?.some((item) => item.result_id === result.result_id)) {
        patch.results = message.results.map((item) =>
          item.result_id === result.result_id ? result : item,
        );
      }
      useSessionStore.getState().updateMessage(sessionId, messageId, patch);
    },
    [],
  );

  const sessionTitle = currentSessionId
    ? getTitle(currentSessionId) || '当前会话'
    : '新会话（发送首条消息后自动创建）';

  const thinkingPanel = (
    <ThinkingPanel
      steps={messages.length > 0 ? messages[messages.length - 1].thinking : []}
      streaming={isStreaming}
      traceId={messages.length > 0 ? messages[messages.length - 1].traceId : undefined}
      onLoadHistory={
        currentSessionId
          ? () => {
              setHistoryLoading(true);
              void loadThinkingHistory(
                currentSessionId,
                messages.length > 0 ? messages[messages.length - 1].id : '',
              ).finally(() => setHistoryLoading(false));
            }
          : undefined
      }
      historyLoading={historyLoading}
    />
  );

  return (
    <div className={`${styles.chatShell} ${isMobile ? styles.chatShellMobile : ''}`}>
      {/* 历史会话抽屉（DeepSeek 式）：常驻侧栏移除，默认收起、按钮拉出；Web / 桌面 / H5 统一交互 */}
      <Drawer
        title={
          <Space size={6}>
            <HistoryOutlined />
            <span>历史会话</span>
          </Space>
        }
        placement="left"
        width={300}
        open={historyOpen}
        onClose={() => setHistoryOpen(false)}
        styles={{ body: { padding: 0 } }}
      >
        <SessionList
          currentSessionId={currentSessionId}
          onSelect={handleSelectSession}
          onNewSession={handleNewSession}
        />
      </Drawer>

      <section className={styles.chatPanel}>
        <header className={styles.chatHeader}>
          <div className={styles.chatHeaderMain}>
            <Button
              size="small"
              type="text"
              icon={<HistoryOutlined />}
              onClick={() => setHistoryOpen(true)}
            >
              历史会话
            </Button>
            {isMobile ? (
              <Button size="small" type="text" icon={<AimOutlined />} onClick={() => setTemplateOpen(true)}>
                模板
              </Button>
            ) : null}
            <div className={styles.chatHeaderTitle}>
              <Text strong ellipsis>
                {sessionTitle}
              </Text>
              <Text type="secondary" style={{ fontSize: 12 }}>
                {currentSessionId ? `session_id: ${currentSessionId}` : '尚未创建会话'}
                {thinkingEnabled ? ' · 思考过程已开启' : ''}
              </Text>
            </div>
          </div>
          <Space size={4}>
            <Tooltip title="选择对话使用的 LLM 模型（默认 DeepSeek V4 Pro；未配置密钥的供应商自动降级到已配置供应商）">
              <Select
                size="small"
                style={{ minWidth: 150 }}
                value={llmProvider}
                options={providerOptions}
                loading={providersQuery.isLoading}
                onChange={(value) => setLlmProvider(value)}
              />
            </Tooltip>
            <Tooltip title="刷新会话列表">
              <Button size="small" type="text" icon={<ReloadOutlined />} onClick={handleRefreshSessions} />
            </Tooltip>
            <Tooltip
              title={
                thinkingEnabled
                  ? panelOpen
                    ? '关闭思考过程面板'
                    : '查看 Agent 思考过程（可加载历史推理链）'
                  : '思考模式未开启，点击将开启（对下次填报生效）并查看推理链'
              }
            >
              <Button
                size="small"
                type={panelOpen ? 'primary' : 'default'}
                icon={<ThunderboltOutlined />}
                onClick={() => {
                  if (!thinkingEnabled) useThinkingStore.getState().setEnabled(true);
                  setPanelOpen(!panelOpen);
                }}
              >
                思考过程
              </Button>
            </Tooltip>
          </Space>
        </header>

        <MessageList
          messages={messages}
          thinkingEnabled={thinkingEnabled}
          panelOpen={panelOpen}
          onOpenPanel={() => setPanelOpen(true)}
          onLoadThinkingHistory={(messageId) => {
            if (!currentSessionId) return;
            setHistoryLoading(true);
            void loadThinkingHistory(currentSessionId, messageId).finally(() => setHistoryLoading(false));
          }}
          historyLoading={historyLoading}
          loadingHistory={false}
          onResultUpdated={handleResultUpdated}
        />

        <ChatInput
          disabled={false}
          isStreaming={isStreaming}
          onSend={(text) => void send(text)}
          onStop={stop}
          onOpenTemplates={() => setTemplateOpen(true)}
          onOpenUpload={() => setUploadOpen(true)}
        />
      </section>

      <TemplateSelector open={templateOpen} onClose={() => setTemplateOpen(false)} />
      <ChatFileUpload open={uploadOpen} onClose={() => setUploadOpen(false)} sessionId={currentSessionId} />

      {/* 结果详情弹窗（页面级）：目标存 sessionStore.resultPreview，不随消息气泡子树
          重挂载/重渲染而关闭（2026-10-25 用户反馈：点「生成追问」弹窗自动关闭）。
          2026-12-10 用户需求：明细统一经本弹窗查看，气泡内仅保留紧凑结果摘要；
          弹窗内容由 ResultDetailModal 承载（头部突出置信度/统计，内容复用 FormPreview detail 形态） */}
      <Modal
        title="填报结果详情"
        open={resultPreview !== null}
        onCancel={() => setResultPreview(null)}
        footer={null}
        width={960}
        destroyOnClose
        styles={{ body: { maxHeight: '72vh', overflowY: 'auto', paddingRight: 4 } }}
      >
        {resultPreview ? (
          <ResultDetailModal
            result={resultPreview}
            onClose={() => setResultPreview(null)}
            onResultUpdated={(result) => {
              const state = useSessionStore.getState();
              const sessionId = state.currentSessionId;
              const message = sessionId
                ? (state.messages[sessionId] ?? []).find(
                    (item) =>
                      item.result?.result_id === result.result_id ||
                      item.results?.some((row) => row.result_id === result.result_id),
                  )
                : undefined;
              if (message && handleResultUpdated) {
                handleResultUpdated(message.id, result);
              } else {
                setResultPreview(result); // 无气泡归属（历史结果等）：仅同步弹窗内容
              }
            }}
          />
        ) : null}
      </Modal>

      <Drawer
        title={
          <Space size={6}>
            <ThunderboltOutlined />
            <span>Agent 思考过程</span>
          </Space>
        }
        placement={isMobile ? 'bottom' : 'right'}
        height={isMobile ? '62%' : undefined}
        width={isMobile ? undefined : 420}
        open={panelOpen}
        onClose={() => setPanelOpen(false)}
        styles={{ body: { padding: 12, overflow: 'hidden' } }}
        destroyOnClose
      >
        {thinkingPanel}
      </Drawer>
    </div>
  );
}
