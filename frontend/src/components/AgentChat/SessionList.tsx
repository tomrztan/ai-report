/**
 * 会话列表（交互参照 Open WebUI）：新建 / 重命名 / 删除 / 按时间分组。
 * 注：P0 契约（C2~C4）未提供会话重命名接口，重命名结果仅保存在浏览器本地。
 */
import { useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Button, Dropdown, Empty, Input, List, Modal, Skeleton, Typography, message } from 'antd';
import type { MenuProps } from 'antd';
import {
  DeleteOutlined,
  EditOutlined,
  EllipsisOutlined,
  PlusOutlined,
  SearchOutlined,
} from '@ant-design/icons';
import { deleteAgentSession, listAgentSessions } from '@/api/agent';
import { notifyError } from '@/api/http';
import type { AgentSession } from '@/types/agent';
import { formatRelative } from '@/utils/format';
import { useLocalTitles } from '@/hooks/useLocalTitles';
import styles from './AgentChat.module.css';

const { Text } = Typography;

/** Open WebUI 风格的时间分组 */
function groupLabel(iso: string): string {
  const date = new Date(iso);
  const now = new Date();
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const time = date.getTime();
  const dayMs = 86_400_000;
  if (time >= startOfToday) return '今天';
  if (time >= startOfToday - dayMs) return '昨天';
  if (time >= startOfToday - dayMs * 7) return '近 7 天';
  if (time >= startOfToday - dayMs * 30) return '近 30 天';
  return '更早';
}

export interface SessionListProps {
  currentSessionId: string | null;
  onSelect: (sessionId: string) => void;
  onNewSession: () => void;
}

export default function SessionList({ currentSessionId, onSelect, onNewSession }: SessionListProps) {
  const [keyword, setKeyword] = useState('');
  const [renaming, setRenaming] = useState<AgentSession | null>(null);
  const [renameValue, setRenameValue] = useState('');
  const queryClient = useQueryClient();
  const { getTitle, setTitle } = useLocalTitles();

  const query = useQuery({
    queryKey: ['agent-sessions'],
    queryFn: () => listAgentSessions({ page: 1, page_size: 100 }),
  });

  const groups = useMemo(() => {
    const items = (query.data?.items ?? []).filter((item) => {
      if (!keyword.trim()) return true;
      const title = getTitle(item.session_id) ?? item.title;
      return (
        title.toLowerCase().includes(keyword.toLowerCase()) ||
        (item.last_message_preview ?? '').toLowerCase().includes(keyword.toLowerCase())
      );
    });
    const sorted = [...items].sort((a, b) => (a.updated_at < b.updated_at ? 1 : -1));
    const map = new Map<string, AgentSession[]>();
    sorted.forEach((item) => {
      const key = groupLabel(item.updated_at);
      const bucket = map.get(key);
      if (bucket) bucket.push(item);
      else map.set(key, [item]);
    });
    return Array.from(map.entries());
  }, [query.data, keyword, getTitle]);

  const handleDelete = async (sessionId: string) => {
    try {
      await deleteAgentSession(sessionId);
      message.success('会话已删除');
      setTitle(sessionId, null);
      queryClient.invalidateQueries({ queryKey: ['agent-sessions'] });
      if (sessionId === currentSessionId) onNewSession();
    } catch (error) {
      notifyError(error);
    }
  };

  const handleRenameSubmit = () => {
    if (!renaming) return;
    const value = renameValue.trim();
    if (!value) {
      message.warning('会话名称不能为空');
      return;
    }
    setTitle(renaming.session_id, value);
    setRenaming(null);
    // 触发列表重渲染（标题来自本地映射）
    queryClient.invalidateQueries({ queryKey: ['agent-sessions'] });
  };

  const buildMenu = (item: AgentSession): MenuProps => ({
    items: [
      { key: 'rename', icon: <EditOutlined />, label: '重命名' },
      { key: 'delete', icon: <DeleteOutlined />, label: '删除会话', danger: true },
    ],
    onClick: ({ key }) => {
      if (key === 'rename') {
        setRenaming(item);
        setRenameValue(getTitle(item.session_id) ?? item.title);
      }
      if (key === 'delete') handleDelete(item.session_id);
    },
  });

  return (
    <div className={styles.sessionList}>
      <div className={styles.sessionListToolbar}>
        {/* 新建会话按钮：缩窄为内容宽度（原 block 通栏），与历史会话抽屉交互对齐 */}
        <Button type="primary" icon={<PlusOutlined />} onClick={onNewSession}>
          新建会话
        </Button>
        <Input
          prefix={<SearchOutlined />}
          placeholder="搜索会话"
          allowClear
          size="small"
          value={keyword}
          onChange={(event) => setKeyword(event.target.value)}
        />
      </div>

      {
        <div className={styles.sessionListBody}>
          {query.isPending ? (
            <Skeleton active paragraph={{ rows: 4 }} style={{ padding: 12 }} />
          ) : groups.length === 0 ? (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description="暂无会话，点击「新建会话」开始填报"
              style={{ marginTop: 32 }}
            />
          ) : (
          groups.map(([label, items]) => (
            <div key={label} className={styles.sessionGroup}>
              <div className={styles.sessionGroupLabel}>{label}</div>
              <List
                dataSource={items}
                split={false}
                renderItem={(item) => {
                  const active = item.session_id === currentSessionId;
                  return (
                    <List.Item
                      className={`${styles.sessionItem} ${active ? styles.sessionItemActive : ''}`}
                      onClick={() => onSelect(item.session_id)}
                    >
                      <div className={styles.sessionItemMain}>
                        <Text strong={active} ellipsis>
                          {(getTitle(item.session_id) ?? item.title) || '未命名会话'}
                        </Text>
                        <Text type="secondary" className={styles.sessionItemPreview} ellipsis>
                          {item.last_message_preview || `${item.message_count} 条消息`}
                        </Text>
                      </div>
                      <span className={styles.sessionItemTime}>{formatRelative(item.updated_at)}</span>
                      <Dropdown menu={buildMenu(item)} trigger={['click']}>
                        <Button
                          type="text"
                          size="small"
                          icon={<EllipsisOutlined />}
                          className={styles.sessionItemMore}
                          onClick={(event) => event.stopPropagation()}
                        />
                      </Dropdown>
                    </List.Item>
                  );
                }}
              />
            </div>
          ))
        )}
      </div>
      }

      <Modal
        title="重命名会话"
        open={Boolean(renaming)}
        onOk={handleRenameSubmit}
        onCancel={() => setRenaming(null)}
        okText="保存"
        cancelText="取消"
        destroyOnClose
      >
        <Input
          value={renameValue}
          maxLength={64}
          onChange={(event) => setRenameValue(event.target.value)}
          onPressEnter={handleRenameSubmit}
          placeholder="请输入会话名称"
        />
      </Modal>
    </div>
  );
}
