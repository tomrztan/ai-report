/**
 * 「已解析资料」选择器（对接「资料智能处理」预解析成果）：
 * 拉取当前租户解析完成（processing_status=parsed）的资料列表，
 * 勾选后并入会话挂载（sessionStore.attachedMaterialIds，随下一条消息 files 发出）。
 * 关键语义：取消勾选 / 移除**仅解除挂载，绝不删除后端资料**（与上传页签
 * deleteOnRemove 严格区分）；列表分页与关键词过滤在前端完成（B2 无 keyword 参数）。
 */
import { useMemo, useState } from 'react';
import { Button, Checkbox, Empty, Input, List, Pagination, Space, Tag, Typography } from 'antd';
import { FileDoneOutlined, SearchOutlined } from '@ant-design/icons';
import { useQuery } from '@tanstack/react-query';
import { listMaterials } from '@/api/material';
import type { Material } from '@/types/material';
import type { MaterialFileType } from '@/types/common';
import { useSessionStore } from '@/stores/sessionStore';
import { MATERIAL_FILE_TYPE_TEXT } from '@/utils/constants';
import styles from './AgentChat.module.css';

const { Text } = Typography;

/** 单页拉取上限（前端过滤 + 分页口径；超出部分翻页查询按钮触达） */
const FETCH_PAGE_SIZE = 50;
/** 前端分页每页条数 */
const PAGE_SIZE = 8;

export default function ParsedMaterialPicker() {
  const attachedMaterialIds = useSessionStore((state) => state.attachedMaterialIds);
  const addAttachedMaterialId = useSessionStore((state) => state.addAttachedMaterialId);
  const removeAttachedMaterialId = useSessionStore((state) => state.removeAttachedMaterialId);
  const [keyword, setKeyword] = useState('');
  const [page, setPage] = useState(1);

  const materialsQuery = useQuery({
    queryKey: ['chat-parsed-materials'],
    queryFn: () =>
      listMaterials({ processing_status: 'parsed', page: 1, page_size: FETCH_PAGE_SIZE }),
    // 挂载即重拉（抽屉/页签重开时缓存可能已落后：其他页面刚解析完成的资料立即可见）
    refetchOnMount: 'always',
  });

  /** 关键词前端过滤（文件名包含匹配，忽略大小写）+ 前端分页 */
  const filtered = useMemo<Material[]>(() => {
    const items = materialsQuery.data?.items ?? [];
    const kw = keyword.trim().toLowerCase();
    const matched = kw === '' ? items : items.filter((item) => item.filename.toLowerCase().includes(kw));
    return matched;
  }, [materialsQuery.data, keyword]);

  const pageItems = useMemo(
    () => filtered.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE),
    [filtered, page],
  );

  const handleToggle = (materialId: string, checked: boolean) => {
    // 仅解除挂载 / 建立挂载：不触碰后端资料
    if (checked) addAttachedMaterialId(materialId);
    else removeAttachedMaterialId(materialId);
  };

  if (materialsQuery.isLoading) {
    return <List loading />;
  }
  if (materialsQuery.isError) {
    return (
      <Empty
        image={Empty.PRESENTED_IMAGE_SIMPLE}
        description="已解析资料加载失败，请稍后重试"
      />
    );
  }

  return (
    <div className={styles.parsedPicker}>
      <Space size={8} className={styles.parsedPickerToolbar}>
        <Input
          size="small"
          allowClear
          prefix={<SearchOutlined />}
          placeholder="按文件名搜索"
          value={keyword}
          onChange={(event) => {
            setKeyword(event.target.value);
            setPage(1);
          }}
        />
        <Button size="small" icon={<FileDoneOutlined />} onClick={() => void materialsQuery.refetch()}>
          刷新
        </Button>
      </Space>
      {filtered.length === 0 ? (
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description={
            keyword.trim() === ''
              ? '暂无已解析资料，可先在「资料智能处理」上传并完成解析'
              : '未找到匹配的资料'
          }
        />
      ) : (
        <>
          <List
            size="small"
            dataSource={pageItems}
            renderItem={(item) => {
              const attached = attachedMaterialIds.includes(item.material_id);
              return (
                <List.Item
                  className={styles.parsedRow}
                  actions={[
                    <Checkbox
                      key="attach"
                      checked={attached}
                      onChange={(event) => handleToggle(item.material_id, event.target.checked)}
                    />,
                  ]}
                >
                  <div className={styles.parsedRowMain}>
                    <Text ellipsis className={styles.parsedRowTitle} title={item.filename}>
                      {item.filename}
                    </Text>
                    <Space size={6} wrap>
                      <Tag bordered={false} color="success">
                        已解析
                      </Tag>
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        {MATERIAL_FILE_TYPE_TEXT[item.file_type as MaterialFileType] ?? item.file_type}
                        {item.uploaded_at ? ` · ${item.uploaded_at.slice(0, 16).replace('T', ' ')}` : ''}
                      </Text>
                    </Space>
                  </div>
                </List.Item>
              );
            }}
          />
          <div className={styles.parsedPager}>
            <Pagination
              size="small"
              current={page}
              pageSize={PAGE_SIZE}
              total={filtered.length}
              onChange={(next) => setPage(next)}
              showSizeChanger={false}
              hideOnSinglePage
            />
          </div>
        </>
      )}
      <Text type="secondary" className={styles.parsedTip}>
        勾选后随下一条消息进入填报上下文；取消勾选仅解除引用，不会删除已解析资料
      </Text>
    </div>
  );
}
