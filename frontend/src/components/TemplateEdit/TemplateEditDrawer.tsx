/** 模板在线编辑抽屉（RT-03）：模板元信息 + Schema 结构化编辑（节点编辑器见 SchemaNodeEditors）+ base_version 乐观锁 */
import { useEffect, useState } from 'react';
import { Alert, Button, Drawer, Input, Space, Spin, Switch, Typography, message } from 'antd';
import { PlusOutlined } from '@ant-design/icons';
import { ApiErrorCode } from '@/types/common';
import { notifyError, resolveErrorCode } from '@/api/http';
import { updateTemplate } from '@/api/template';
import type { Template, TemplateSchemaNode } from '@/types/template';
import { normalizeSchema } from '@/components/FormPreview/SchemaRenderer';
import { sectionsSchemaFromNodes } from '@/utils/schemaAdapter';
import { cloneNodes, newNode, SchemaNodeEditor } from './SchemaNodeEditors';

const { Text, Paragraph } = Typography;

export interface TemplateEditDrawerProps {
  open: boolean;
  /** 必须传入含 schema_json 的完整模板（详情接口）；列表行缺 schema_json，直接传会导致空 Schema 提交 42201 */
  template: Template | null;
  onClose: () => void;
  /** 保存成功后回调（父组件负责刷新列表与详情） */
  onSaved: () => void;
  /** 详情加载失败信息（template 为 null 时展示错误而非无限加载） */
  loadError?: unknown;
}

export default function TemplateEditDrawer({ open, template, onClose, onSaved, loadError }: TemplateEditDrawerProps) {
  const [meta, setMeta] = useState<{
    name: string;
    category: string;
    description: string;
    is_public: boolean;
  }>({ name: '', category: '', description: '', is_public: true });
  const [nodes, setNodes] = useState<TemplateSchemaNode[]>([]);
  /** 原始 schema_json 顶层属性（schema_version / template_no / title 等，保存时回写） */
  const [originalSchema, setOriginalSchema] = useState<unknown>(null);
  const [saving, setSaving] = useState(false);
  const [conflict, setConflict] = useState(false);

  // 打开或切换模板时重置编辑区（不残留上一份模板状态）
  useEffect(() => {
    if (!open || !template) return;
    setMeta({
      name: template.name,
      category: template.category ?? '',
      description: template.description ?? '',
      is_public: template.is_public,
    });
    setOriginalSchema(template.schema_json);
    setNodes(cloneNodes(normalizeSchema(template.schema_json)));
    setConflict(false);
  }, [open, template]);

  const handleSave = async () => {
    if (!template?.schema_json) {
      message.error('模板 Schema 未加载完成，无法保存');
      return;
    }
    setSaving(true);
    setConflict(false);
    try {
      await updateTemplate(template.template_id, {
        name: meta.name || undefined,
        category: meta.category || undefined,
        description: meta.description || undefined,
        is_public: meta.is_public,
        // 节点模型 → 后端 canonical sections 字典（保存 400 修复：数组不被后端接受）
        schema_json: sectionsSchemaFromNodes(nodes, originalSchema, template.name),
        // 乐观锁：保存即建版（change_type=edit），基准不一致返回 40901
        base_version: template.version,
      });
      message.success(`模板已保存并生成新版本 v${template.version + 1}`);
      onSaved();
      onClose();
    } catch (error) {
      if (resolveErrorCode(error) === ApiErrorCode.STATE_CONFLICT) {
        setConflict(true);
        message.error('保存冲突（40901）：服务端版本已前进，请刷新对比后重试');
      } else {
        notifyError(error);
      }
    } finally {
      setSaving(false);
    }
  };

  return (
    <Drawer
      title={template ? `在线编辑模板 · ${template.name}（当前 v${template.version}）` : '在线编辑模板'}
      placement="right"
      width={860}
      open={open}
      onClose={onClose}
      styles={{ body: { padding: 16 } }}
      destroyOnClose
      footer={
        <Space size={8}>
          <Button type="primary" loading={saving} onClick={handleSave} disabled={!template}>
            保存（生成新版本）
          </Button>
          <Button onClick={onClose}>取消</Button>
        </Space>
      }
    >
      {conflict ? (
        <Alert
          type="error"
          showIcon
          style={{ marginBottom: 12 }}
          message="并发编辑冲突（40901）"
          description={
            <Space direction="vertical" size={4}>
              <span>
                服务端版本号与本编辑基准不一致，直接保存会覆盖他人修改。可重新加载服务端当前内容，或在「版本」中执行两版本差异对比（O4）。
              </span>
              <Button
                size="small"
                onClick={() => {
                  if (!template) return;
                  setOriginalSchema(template.schema_json);
                  setNodes(cloneNodes(normalizeSchema(template.schema_json)));
                  setConflict(false);
                  message.info('已加载服务端当前版本内容');
                }}
              >
                加载服务端最新内容
              </Button>
            </Space>
          }
        />
      ) : null}

      {!template ? (
        loadError ? (
          <Alert
            type="error"
            showIcon
            message="模板详情加载失败"
            description={String(loadError)}
          />
        ) : (
          <div style={{ textAlign: 'center', padding: 48 }}>
            <Spin tip="模板详情加载中…" />
          </div>
        )
      ) : (
      <>
      <Space size={8} wrap style={{ marginBottom: 8 }}>
        <Input
          style={{ width: 240 }}
          value={meta.name}
          placeholder="模板名称"
          onChange={(event) => setMeta((prev) => ({ ...prev, name: event.target.value }))}
        />
        <Input
          style={{ width: 160 }}
          value={meta.category}
          placeholder="分类"
          onChange={(event) => setMeta((prev) => ({ ...prev, category: event.target.value }))}
        />
        <Space size={4}>
          <Text type="secondary" style={{ fontSize: 12 }}>公开</Text>
          <Switch
            checked={meta.is_public}
            onChange={(checked) => setMeta((prev) => ({ ...prev, is_public: checked }))}
          />
        </Space>
      </Space>
      <Input.TextArea
        rows={2}
        value={meta.description}
        placeholder="模板描述"
        onChange={(event) => setMeta((prev) => ({ ...prev, description: event.target.value }))}
      />

      <Paragraph type="secondary" style={{ fontSize: 12, marginTop: 8 }}>
        结构化编辑仅修改 schema_json（章节 / 字段 / 表格列头三层，字段顺序是契约的一部分）；空字段保留占位，
        结构不完整由服务端校验（42201）。
      </Paragraph>

      {nodes.map((node, index) => (
        <SchemaNodeEditor
          key={`${node.key}_${index}`}
          node={node}
          depth={0}
          onChange={(next) => {
            const list = [...nodes];
            list[index] = next;
            setNodes(list);
          }}
          onRemove={() => {
            const list = [...nodes];
            list.splice(index, 1);
            setNodes(list);
          }}
          onMove={(direction) => {
            const list = [...nodes];
            const target = index + direction;
            if (target < 0 || target >= list.length) return;
            [list[index], list[target]] = [list[target], list[index]];
            setNodes(list);
          }}
        />
      ))}

      <Space size={6} wrap style={{ marginTop: 12 }}>
        <Button
          size="small"
          icon={<PlusOutlined />}
          onClick={() => setNodes([...nodes, newNode('section', nodes.length + 1)])}
        >
          加章节
        </Button>
        <Button
          size="small"
          icon={<PlusOutlined />}
          onClick={() => setNodes([...nodes, newNode('table', nodes.length + 1)])}
        >
          加表格
        </Button>
        <Button
          size="small"
          icon={<PlusOutlined />}
          onClick={() => setNodes([...nodes, newNode('field', nodes.length + 1)])}
        >
          加字段
        </Button>
      </Space>
      </>
      )}
    </Drawer>
  );
}
