/**
 * 可编辑渲染器：人工调整填报结果（普通字段按 type 编辑 + 表格单元格编辑与动态增删行）。
 * 受控组件：扁平编辑态（normalizeFilledData 形态）由父组件持有，经 onChange 回传，
 * 保存时由 packFilledData 按模板 Schema 还原 canonical 结构（保持字段顺序）。
 */
import { Button, DatePicker, Input, InputNumber, Select, Table, Tag } from 'antd';
import { DeleteOutlined, PlusOutlined } from '@ant-design/icons';
import dayjs, { type Dayjs } from 'dayjs';
import type { ColumnsType } from 'antd/es/table';
import type {
  TemplateSchemaField,
  TemplateSchemaNode,
  TemplateSchemaTable,
} from '@/types/template';
import { isSection, isTable, normalizeSchema } from './SchemaRenderer';
import styles from './FormPreview.module.css';

type Flat = Record<string, unknown>;

export interface EditableSchemaRendererProps {
  schema: TemplateSchemaNode[];
  /** 扁平编辑态（字段键值 + `${section.key}__table` 行数组） */
  value: Flat;
  onChange: (next: Flat) => void;
}

const EMPTY_ROW = Object.freeze({});

export default function EditableSchemaRenderer({ schema, value, onChange }: EditableSchemaRendererProps) {
  return (
    <div className={styles.schema}>
      {schema.map((node, index) => (
        <EditableNodeBlock
          key={`${node.key ?? node.name}_${index}`}
          node={node}
          value={value}
          onChange={onChange}
          depth={0}
        />
      ))}
    </div>
  );
}

interface EditableNodeBlockProps {
  node: TemplateSchemaNode;
  value: Flat;
  onChange: (next: Flat) => void;
  depth: number;
}

function EditableNodeBlock({ node, value, onChange, depth }: EditableNodeBlockProps) {
  if (isSection(node)) {
    return (
      <section className={styles.section} style={{ marginLeft: depth * 12 }}>
        <h4 className={styles.sectionTitle}>{node.name}</h4>
        <EditableSchemaRenderer
          schema={normalizeSchema(node.children)}
          value={value}
          onChange={onChange}
        />
      </section>
    );
  }
  if (isTable(node)) {
    return <EditableTableBlock node={node} value={value} onChange={onChange} />;
  }
  if (!('type' in node)) return null;
  const field = node as TemplateSchemaField;
  return (
    <div className={styles.fieldRow}>
      <span className={styles.fieldLabel}>
        {field.name}
        {field.required ? <em className={styles.required}>*</em> : null}
      </span>
      <FieldEditor field={field} value={value[field.key]} onChange={onChange} />
    </div>
  );
}

interface FieldEditorProps {
  field: TemplateSchemaField;
  value: unknown;
  onChange: (next: Flat) => void;
}

/** 按字段类型路由编辑控件；变更写回扁平态对应键 */
function FieldEditor({ field, value, onChange }: FieldEditorProps) {
  const setValue = (next: unknown) => onChange({ [field.key]: next ?? null });

  if (field.type === 'text') {
    return (
      <Input.TextArea
        autoSize={{ minRows: 1, maxRows: 4 }}
        value={value == null ? '' : String(value)}
        placeholder="待填写"
        onChange={(event) => setValue(event.target.value)}
      />
    );
  }
  if (field.type === 'number' || field.type === 'integer') {
    return (
      <InputNumber
        precision={field.type === 'integer' ? 0 : undefined}
        style={{ width: '100%' }}
        value={value == null || value === '' ? null : Number(value)}
        placeholder="待填写"
        onChange={(next) => setValue(next)}
      />
    );
  }
  if (field.type === 'date') {
    const parsed = typeof value === 'string' && value ? dayjs(value) : null;
    const valid = parsed != null && parsed.isValid() ? parsed : null;
    return (
      <DatePicker
        style={{ width: '100%' }}
        value={valid}
        placeholder="待填写（YYYY-MM-DD）"
        onChange={(next: Dayjs | null) => setValue(next ? next.format('YYYY-MM-DD') : null)}
      />
    );
  }
  if (field.type === 'boolean') {
    return (
      <Select
        style={{ width: '100%' }}
        value={value == null || value === '' ? undefined : Boolean(value)}
        placeholder="待选择"
        allowClear
        options={[
          { value: true, label: '是' },
          { value: false, label: '否' },
        ]}
        onChange={(next) => setValue(next)}
      />
    );
  }
  if (Array.isArray(field.options) && field.options.length > 0) {
    return (
      <Select
        style={{ width: '100%' }}
        value={value == null || value === '' ? undefined : String(value)}
        placeholder="待选择"
        allowClear
        options={field.options.map((option) => ({ value: option, label: option }))}
        onChange={(next) => setValue(next)}
      />
    );
  }
  return (
    <Input
      value={value == null ? '' : String(value)}
      placeholder="待填写"
      onChange={(event) => setValue(event.target.value)}
    />
  );
}

interface EditableTableBlockProps {
  node: TemplateSchemaTable;
  value: Flat;
  onChange: (next: Flat) => void;
}

function EditableTableBlock({ node, value, onChange }: EditableTableBlockProps) {
  const tableKey = node.key;
  const raw = value[tableKey];
  const rows: Flat[] = Array.isArray(raw)
    ? raw.map((row) => (row && typeof row === 'object' && !Array.isArray(row) ? (row as Flat) : {}))
    : [];
  const minRows = node.min_rows ?? 1;
  const dynamic = node.dynamic_rows !== false;

  const writeRows = (next: Flat[]) => onChange({ [tableKey]: next });

  const addRow = () => writeRows([...rows, { ...EMPTY_ROW }]);
  const removeRow = (index: number) =>
    writeRows(rows.filter((_, current) => current !== index));
  const setCell = (index: number, columnKey: string, cellValue: unknown) =>
    writeRows(
      rows.map((row, current) =>
        current === index ? { ...row, [columnKey]: cellValue ?? null } : row,
      ),
    );

  const columns: ColumnsType<Flat> = node.columns.map((col) => ({
    title: (
      <span>
        {col.name}
        {col.required ? <em className={styles.required}>*</em> : null}
      </span>
    ),
    dataIndex: col.key,
    key: col.key,
    width: 160,
    render: (_: unknown, record: Flat, index: number) => (
      <FieldEditor field={col} value={record[col.key]} onChange={(patch) => setCell(index, col.key, patch[col.key])} />
    ),
  }));

  return (
    <div className={styles.tableBlock}>
      <div className={styles.tableHeader}>
        <span className={styles.tableTitle}>{node.name}</span>
        <Tag bordered={false} color="blue">
          当前 {rows.length} 行{dynamic ? ' · 可增删行' : ` · 固定 ≥${minRows} 行`}
        </Tag>
        {dynamic ? (
          <Button size="small" type="dashed" icon={<PlusOutlined />} onClick={addRow}>
            增加一行
          </Button>
        ) : null}
      </div>
      <Table<Flat>
        size="small"
        bordered
        rowKey={(_, index) => String(index)}
        pagination={false}
        dataSource={rows}
        columns={[
          ...columns,
          ...(dynamic && rows.length > minRows
            ? [
                {
                  key: '__actions',
                  title: '操作',
                  width: 70,
                  render: (_: unknown, __: Flat, index: number) => (
                    <Button
                      type="text"
                      size="small"
                      danger
                      icon={<DeleteOutlined />}
                      onClick={() => removeRow(index)}
                    />
                  ),
                } as ColumnsType<Flat>[number],
              ]
            : []),
        ]}
        locale={{ emptyText: '暂无数据行' }}
      />
    </div>
  );
}
