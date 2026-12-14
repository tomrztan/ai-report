/** 模板 Schema 节点编辑器（RT-03）：字段 / 表格列头 / 章节三层递归编辑（供编辑抽屉复用） */
/* eslint-disable react-refresh/only-export-components --
 * 文件内与组件共存导出的常量与工具函数（FIELD_TYPE_OPTIONS/cloneNodes/is*Node/newNode）
 * 为编辑抽屉共享的纯工具，拆分独立文件收益低 */
import { Button, Input, Popconfirm, Select, Space, Switch, Tag, Typography } from 'antd';
import { ArrowDownOutlined, ArrowUpOutlined, DeleteOutlined, PlusOutlined } from '@ant-design/icons';
import type {
  TemplateSchemaField,
  TemplateSchemaNode,
  TemplateSchemaSection,
  TemplateSchemaTable,
} from '@/types/template';

const { Text } = Typography;

/** 字段类型候选项 */
export const FIELD_TYPE_OPTIONS = ['string', 'number', 'date', 'boolean', 'text', 'enum'].map((value) => ({
  value,
  label: value,
}));

/** 深拷贝（结构化编辑不改动原对象） */
export function cloneNodes(nodes: TemplateSchemaNode[]): TemplateSchemaNode[] {
  return JSON.parse(JSON.stringify(nodes)) as TemplateSchemaNode[];
}

/** 是否为章节节点 */
export function isSectionNode(node: TemplateSchemaNode): node is TemplateSchemaSection {
  return node.type === 'section';
}

/** 是否为表格节点 */
export function isTableNode(node: TemplateSchemaNode): node is TemplateSchemaTable {
  return node.type === 'table';
}

/** 是否为字段节点（table / section 之外） */
export function isFieldNode(node: TemplateSchemaNode): node is TemplateSchemaField {
  return node.type !== 'section' && node.type !== 'table';
}

/** 新建节点工厂（保证必填结构与占位规则） */
export function newNode(kind: 'field' | 'table' | 'section', seq: number): TemplateSchemaNode {
  if (kind === 'field') {
    return { name: '新字段', key: `new_field_${seq}`, type: 'string', placeholder: '——（占位）' };
  }
  if (kind === 'table') {
    return {
      type: 'table',
      key: `new_table_${seq}`,
      name: '新表格',
      dynamic_rows: true,
      columns: [{ name: '列头', key: 'col_1', type: 'string' }],
    };
  }
  return { type: 'section', key: `new_section_${seq}`, name: '新章节', children: [] };
}

export interface SchemaNodeEditorProps {
  node: TemplateSchemaNode;
  depth: number;
  onChange: (next: TemplateSchemaNode) => void;
  onRemove: () => void;
  onMove: (direction: -1 | 1) => void;
}

/** 递归编辑单个 Schema 节点（字段 / 表格 / 章节） */
export function SchemaNodeEditor({ node, depth, onChange, onRemove, onMove }: SchemaNodeEditorProps) {
  const children: TemplateSchemaNode[] = isSectionNode(node) ? node.children ?? [] : [];

  const setChildren = (list: TemplateSchemaNode[]) => {
    if (!isSectionNode(node)) return;
    onChange({ ...node, children: list });
  };

  return (
    <div
      style={{
        border: '1px solid #f0f0f0',
        borderRadius: 6,
        padding: '8px 10px',
        marginTop: 8,
        background: depth % 2 === 0 ? '#fafafa' : '#fff',
      }}
    >
      <Space size={6} wrap style={{ marginBottom: 4 }}>
        <Input
          size="small"
          style={{ width: 170 }}
          value={node.name}
          placeholder="名称（与模板一致）"
          onChange={(event) => onChange({ ...node, name: event.target.value })}
        />
        <Input
          size="small"
          style={{ width: 150 }}
          value={node.key}
          placeholder="key"
          onChange={(event) => onChange({ ...node, key: event.target.value })}
        />
        {isSectionNode(node) ? (
          <Input
            size="small"
            style={{ width: 110 }}
            value={node.no ?? ''}
            placeholder="章节编号"
            onChange={(event) => onChange({ ...node, no: event.target.value })}
          />
        ) : null}
        {isFieldNode(node) ? (
          <>
            <Select
              size="small"
              style={{ width: 100 }}
              value={node.type}
              options={FIELD_TYPE_OPTIONS}
              onChange={(value) => onChange({ ...node, type: value })}
            />
            <Space size={4}>
              <Text type="secondary" style={{ fontSize: 12 }}>必填</Text>
              <Switch
                size="small"
                checked={Boolean(node.required)}
                onChange={(checked) => onChange({ ...node, required: checked })}
              />
            </Space>
            <Input
              size="small"
              style={{ width: 170 }}
              value={node.placeholder ?? ''}
              placeholder="占位文案"
              onChange={(event) => onChange({ ...node, placeholder: event.target.value })}
            />
          </>
        ) : null}
        <Space size={0}>
          <Button size="small" type="text" icon={<ArrowUpOutlined />} onClick={() => onMove(-1)} />
          <Button size="small" type="text" icon={<ArrowDownOutlined />} onClick={() => onMove(1)} />
          <Popconfirm title="确认删除该节点及其子节点？" onConfirm={onRemove}>
            <Button size="small" type="text" danger icon={<DeleteOutlined />} />
          </Popconfirm>
        </Space>
      </Space>

      {isTableNode(node) ? <TableColumnsEditor table={node} onChange={onChange} /> : null}

      {isSectionNode(node) ? (
        <div style={{ paddingLeft: 12, borderLeft: '2px solid #f0f0f0' }}>
          {children.map((child, index) => (
            <SchemaNodeEditor
              key={`${child.key}_${index}`}
              node={child}
              depth={depth + 1}
              onChange={(next) => {
                const list = [...children];
                list[index] = next;
                setChildren(list);
              }}
              onRemove={() => {
                const list = [...children];
                list.splice(index, 1);
                setChildren(list);
              }}
              onMove={(direction) => {
                const list = [...children];
                const target = index + direction;
                if (target < 0 || target >= list.length) return;
                [list[index], list[target]] = [list[target], list[index]];
                setChildren(list);
              }}
            />
          ))}
          <Space size={6} wrap style={{ marginTop: 8 }}>
            <Button
              size="small"
              icon={<PlusOutlined />}
              onClick={() => setChildren([...children, newNode('field', children.length + 1)])}
            >
              加字段
            </Button>
            <Button
              size="small"
              icon={<PlusOutlined />}
              onClick={() => setChildren([...children, newNode('table', children.length + 1)])}
            >
              加表格
            </Button>
            <Button
              size="small"
              icon={<PlusOutlined />}
              onClick={() => setChildren([...children, newNode('section', children.length + 1)])}
            >
              加章节
            </Button>
          </Space>
        </div>
      ) : null}
    </div>
  );
}

/** 表格列头编辑（列头是模板契约的一部分，顺序变化计为变更） */
function TableColumnsEditor({
  table,
  onChange,
}: {
  table: TemplateSchemaTable;
  onChange: (next: TemplateSchemaNode) => void;
}) {
  const columns = table.columns ?? [];
  const setColumns = (list: TemplateSchemaField[]) => onChange({ ...table, columns: list });

  return (
    <div style={{ marginTop: 6 }}>
      <Space size={6} wrap>
        <Tag bordered={false} color="cyan">表格列头</Tag>
        <Text type="secondary" style={{ fontSize: 12 }}>列头名称 / 顺序必须与模板 100% 一致</Text>
      </Space>
      {columns.map((column, index) => (
        <div key={`${column.key}_${index}`} style={{ marginTop: 6 }}>
          <Space size={6} wrap>
            <Input
              size="small"
              style={{ width: 160 }}
              value={column.name}
              placeholder="列头名称"
              onChange={(event) => {
                const list = [...columns];
                list[index] = { ...column, name: event.target.value };
                setColumns(list);
              }}
            />
            <Input
              size="small"
              style={{ width: 130 }}
              value={column.key}
              placeholder="key"
              onChange={(event) => {
                const list = [...columns];
                list[index] = { ...column, key: event.target.value };
                setColumns(list);
              }}
            />
            <Select
              size="small"
              style={{ width: 90 }}
              value={column.type}
              options={FIELD_TYPE_OPTIONS}
              onChange={(value) => {
                const list = [...columns];
                list[index] = { ...column, type: value };
                setColumns(list);
              }}
            />
            <Button
              size="small"
              type="text"
              icon={<ArrowUpOutlined />}
              onClick={() => {
                const list = [...columns];
                const target = index - 1;
                if (target < 0) return;
                [list[index], list[target]] = [list[target], list[index]];
                setColumns(list);
              }}
            />
            <Button
              size="small"
              type="text"
              icon={<ArrowDownOutlined />}
              onClick={() => {
                const list = [...columns];
                const target = index + 1;
                if (target >= list.length) return;
                [list[index], list[target]] = [list[target], list[index]];
                setColumns(list);
              }}
            />
            <Button
              size="small"
              type="text"
              danger
              icon={<DeleteOutlined />}
              onClick={() => {
                const list = [...columns];
                list.splice(index, 1);
                setColumns(list);
              }}
            />
          </Space>
        </div>
      ))}
      <Button
        size="small"
        icon={<PlusOutlined />}
        style={{ marginTop: 6 }}
        onClick={() => setColumns([...columns, { name: '新列头', key: `col_${columns.length + 1}`, type: 'string' }])}
      >
        加列头
      </Button>
    </div>
  );
}
