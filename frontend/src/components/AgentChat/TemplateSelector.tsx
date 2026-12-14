/** 模板选择器：对话填报前选择模板，支持批量（≤20，超限禁用并提示 LIM-02） */
import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Badge, Button, Drawer, Input, List, Radio, Space, Tag, Typography, message } from 'antd';
import { ReloadOutlined, SelectOutlined } from '@ant-design/icons';
import { listTemplates } from '@/api/template';
import { BATCH_LIMITS, type StandardType } from '@/types/common';
import { STANDARD_TYPE_TEXT } from '@/utils/constants';
import { useSessionStore } from '@/stores/sessionStore';
import styles from './AgentChat.module.css';

const { Text, Paragraph } = Typography;

/** 客户端分页页大小（全量拉取后本地切片） */
const PAGE_SIZE = 20;

export interface TemplateSelectorProps {
  open: boolean;
  onClose: () => void;
}

export default function TemplateSelector({ open, onClose }: TemplateSelectorProps) {
  const [keyword, setKeyword] = useState('');
  // 默认落在 GBZ 331 模板表单（2026-10-25 用户需求：去掉「全部」页签）
  const [standardType, setStandardType] = useState<StandardType | ''>('gbz331');
  const [page, setPage] = useState(1);
  const selected = useSessionStore((state) => state.selectedTemplateIds);
  const toggleTemplate = useSessionStore((state) => state.toggleTemplate);
  const setSelectedTemplateIds = useSessionStore((state) => state.setSelectedTemplateIds);
  const limitReached = selected.length >= BATCH_LIMITS.MAX_TEMPLATES_PER_BATCH;

  // 一次性拉全量（当前 116 模板 ≤2 页，防御性上限 10 页），前端统一过滤 + 排序 + 分页：
  // 后端列表固定 created_at desc 且无排序参数，分页内排序会造成跨页乱序，故收口在客户端
  const query = useQuery({
    queryKey: ['templates', 'selector-all'],
    queryFn: async () => {
      const first = await listTemplates({ is_public: true, page: 1, page_size: 100 });
      const all = [...first.items];
      const totalPages = Math.min(first.total_pages ?? 1, 10);
      for (let p = 2; p <= totalPages; p += 1) {
        const next = await listTemplates({ is_public: true, page: p, page_size: 100 });
        all.push(...next.items);
      }
      return all;
    },
    enabled: open,
    throwOnError: false,
    meta: { silent: true },
  });

  // 过滤（关键字 + 标准类型）后按模板名称稳定排序（zh-CN + numeric：表 C.1 → 表 C.2 → 表 C.10）
  const filtered = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    return (query.data ?? [])
      .filter((item) =>
        (standardType ? item.standard_type === standardType : true) &&
        (!kw || item.name.toLowerCase().includes(kw)),
      )
      .sort((a, b) => a.name.localeCompare(b.name, 'zh-CN', { numeric: true }));
  }, [query.data, keyword, standardType]);

  const total = filtered.length;
  const items = useMemo(
    () => filtered.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE),
    [filtered, page],
  );

  const options = useMemo(
    () => [
      { label: STANDARD_TYPE_TEXT.gbz331, value: 'gbz331' },
      { label: STANDARD_TYPE_TEXT.national_special, value: 'national_special' },
      { label: STANDARD_TYPE_TEXT.custom, value: 'custom' },
    ],
    [],
  );

  const handleToggle = (templateId: string) => {
    if (!selected.includes(templateId) && limitReached) {
      message.warning(`单次最多填报 ${BATCH_LIMITS.MAX_TEMPLATES_PER_BATCH} 个模板（LIM-02）`);
      return;
    }
    toggleTemplate(templateId);
  };

  return (
    <Drawer
      title={
        <Space size={8} wrap>
          <SelectOutlined />
          <span>选择填报模板</span>
          <Badge
            count={`${selected.length}/${BATCH_LIMITS.MAX_TEMPLATES_PER_BATCH}`}
            style={{ backgroundColor: limitReached ? '#faad14' : '#1677ff' }}
          />
        </Space>
      }
      placement="right"
      width={460}
      open={open}
      onClose={onClose}
      styles={{ body: { padding: 0, overflow: 'hidden' } }}
      extra={
        <Space>
          <Button size="small" onClick={() => setSelectedTemplateIds([])} disabled={selected.length === 0}>
            清空
          </Button>
          <Button type="primary" size="small" onClick={onClose}>
            确定
          </Button>
        </Space>
      }
    >
      <div className={styles.selectorBody}>
        {/* 工具栏（搜索 + 分类页签）固定不滚动，纵向滚动仅作用于下方模板列表 */}
        <div className={styles.selectorToolbar}>
          <Input.Search
            placeholder="按模板名称搜索"
            allowClear
            onSearch={(value) => {
              setPage(1);
              setKeyword(value);
            }}
          />
          <Radio.Group
            size="small"
            optionType="button"
            options={options}
            value={standardType}
            onChange={(event) => {
              setPage(1);
              setStandardType(event.target.value as StandardType | '');
            }}
          />
        </div>

        <div className={styles.selectorList}>
          <List
            loading={query.isPending}
            dataSource={items}
            pagination={{
              size: 'small',
              current: page,
              pageSize: PAGE_SIZE,
              total,
              onChange: setPage,
              showSizeChanger: false,
            }}
            locale={{ emptyText: '暂无可选模板' }}
            renderItem={(item) => {
              const checked = selected.includes(item.template_id);
              return (
                <List.Item
                  className={`${styles.templateItem} ${checked ? styles.templateItemActive : ''}`}
                  onClick={() => handleToggle(item.template_id)}
                >
                  <div className={styles.templateItemMain}>
                    <Text strong>{item.name}</Text>
                    <Paragraph type="secondary" style={{ marginBottom: 0 }} ellipsis={{ rows: 1 }}>
                      {item.description || '暂无描述'}
                    </Paragraph>
                  </div>
                  <div className={styles.templateItemSide}>
                    <Tag bordered={false} color="blue">
                      {STANDARD_TYPE_TEXT[item.standard_type] ?? item.standard_type}
                    </Tag>
                    {checked ? <Tag bordered={false} color="success">已选</Tag> : null}
                  </div>
                </List.Item>
              );
            }}
          />

          {query.isError ? (
            <div className={styles.selectorError}>
              模板加载失败：
              <Button type="link" size="small" icon={<ReloadOutlined />} onClick={() => query.refetch()}>
                重试
              </Button>
            </div>
          ) : null}
        </div>
      </div>
    </Drawer>
  );
}
