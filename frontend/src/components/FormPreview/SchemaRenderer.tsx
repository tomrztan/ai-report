/**
 * 模板 Schema 渲染器：按 schema_json 的章节/字段/表格结构渲染 filled_data。
 * 严格保持字段名称、顺序、类型与模板一致；空字段保留占位（不可删除/合并/跳过）。
 */
/* eslint-disable react-refresh/only-export-components --
 * 文件内与组件共存导出的类型守卫 / normalizeSchema 为纯函数，被多个模块复用，拆分独立文件收益低 */
import { Empty, Popover, Table, Tag, Tooltip, Typography } from 'antd';
import {
  ExclamationCircleOutlined,
  PictureOutlined,
  QuestionCircleOutlined,
  SafetyCertificateOutlined,
} from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import type { FieldEvidence } from '@/types/agent';
import type {
  TemplateSchemaField,
  TemplateSchemaNode,
  TemplateSchemaSection,
  TemplateSchemaTable,
} from '@/types/template';
import { nodesFromSectionsSchema } from '@/utils/schemaAdapter';
import styles from './FormPreview.module.css';

const { Text } = Typography;

/** 类型守卫 */
export function isSection(node: TemplateSchemaNode): node is TemplateSchemaSection {
  return 'type' in node && node.type === 'section';
}

export function isTable(node: TemplateSchemaNode): node is TemplateSchemaTable {
  return 'type' in node && node.type === 'table';
}

export function isField(node: TemplateSchemaNode): node is TemplateSchemaField {
  // 字段与章节/表格的判别不能看是否含 type 属性：字段的 type 是业务类型（string/date/…），
  // 也存在该属性；只有 section/table 的 type 是字面量判别值
  return !isSection(node) && !isTable(node);
}

/** 把 schema_json（数组 / 带 children 的对象 / 后端 sections 字典）规范化为节点数组 */
export function normalizeSchema(schema: unknown): TemplateSchemaNode[] {
  if (Array.isArray(schema)) return schema as TemplateSchemaNode[];
  if (schema && typeof schema === 'object') {
    const record = schema as Record<string, unknown>;
    if (Array.isArray(record.sections)) return nodesFromSectionsSchema(schema);
    if (Array.isArray(record.nodes)) return record.nodes as TemplateSchemaNode[];
    if (Array.isArray(record.children)) return record.children as TemplateSchemaNode[];
  }
  return [];
}

/** 空值占位文案 */
function placeholderOf(node: TemplateSchemaField): string {
  return node.placeholder ?? '待填写';
}

function renderValue(value: unknown, node: TemplateSchemaField): string {
  if (value === null || value === undefined || value === '') {
    return placeholderOf(node);
  }
  if (Array.isArray(value)) return value.map((item) => String(item)).join('、');
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

/** 字段填写提示（hint）tooltip 图标 */
function HintIcon({ hint }: { hint: string }) {
  return (
    <Tooltip title={hint}>
      <QuestionCircleOutlined className={styles.hintIcon} />
    </Tooltip>
  );
}

/** 仅 verified / unverified 两种状态出标识（no_evidence 等其余状态维持既有渲染不变） */
function isBadgeableEvidence(evidence: FieldEvidence): boolean {
  return evidence.evidence_state === 'verified' || evidence.evidence_state === 'unverified';
}

/**
 * QL-06 字段证据标识：verified 绿色盾牌 / unverified 警示色感叹号；
 * 悬停 Tooltip 提示核验结论，点击 Popover 展示后端留存的引文摘录（QL-01 evidence）。
 */
function EvidenceBadge({ evidence }: { evidence: FieldEvidence }) {
  const verified = evidence.evidence_state === 'verified';
  const excerpt = evidence.evidence ?? '';
  return (
    <Popover
      trigger="click"
      title={verified ? '证据引文（已验证：与原文一致）' : '存疑引文（机器未能证实）'}
      content={
        excerpt ? (
          <pre className={styles.evidenceQuote}>{excerpt}</pre>
        ) : (
          <span className={styles.evidenceQuoteEmpty}>后端未返回引文摘录</span>
        )
      }
    >
      <Tooltip title={verified ? '已验证：引文与原文一致' : '机器未能证实，建议人工核对'}>
        {verified ? (
          <SafetyCertificateOutlined className={styles.evidenceVerified} />
        ) : (
          <ExclamationCircleOutlined className={styles.evidenceUnverified} />
        )}
      </Tooltip>
    </Popover>
  );
}

export interface SchemaRendererProps {
  schema: TemplateSchemaNode[];
  data: Record<string, unknown>;
  /** 章节层级（用于编号缩进） */
  depth?: number;
  /** QL-06 字段 key → 证据条目索引（confidence_details.evidence 收窄而来；空 Map 时渲染与旧版逐字节一致） */
  evidenceByKey?: ReadonlyMap<string, FieldEvidence>;
}

export default function SchemaRenderer({ schema, data, depth = 0, evidenceByKey }: SchemaRendererProps) {
  if (schema.length === 0) {
    return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="模板 Schema 为空" />;
  }
  return (
    <div className={styles.schema}>
      {schema.map((node, index) => (
        <SchemaNodeBlock
          key={`${node.key ?? node.name}_${index}`}
          node={node}
          data={data}
          depth={depth}
          evidenceByKey={evidenceByKey}
        />
      ))}
    </div>
  );
}

interface SchemaNodeBlockProps {
  node: TemplateSchemaNode;
  data: Record<string, unknown>;
  depth: number;
  evidenceByKey?: ReadonlyMap<string, FieldEvidence>;
}

function SchemaNodeBlock({ node, data, depth, evidenceByKey }: SchemaNodeBlockProps) {
  if (isSection(node)) {
    return (
      <section className={styles.section} style={{ marginLeft: depth * 12 }}>
        <h4 className={styles.sectionTitle}>
          {node.no ? <Tag bordered={false}>{node.no}</Tag> : null}
          {node.name}
        </h4>
        <SchemaRenderer
          schema={normalizeSchema(node.children)}
          data={data}
          depth={depth + 1}
          evidenceByKey={evidenceByKey}
        />
      </section>
    );
  }

  if (isTable(node)) {
    return <SchemaTableBlock node={node} data={data} />;
  }

  if (isField(node)) {
    const value = data[node.key];
    const missing = value === null || value === undefined || value === '';
    // QL-06 证据标识仅渲染在标量字段行（QL-01 证据按字段级落库，表格行不涉及）
    const evidence = evidenceByKey?.get(node.key) ?? null;
    return (
      <div className={styles.fieldRow}>
        <span className={styles.fieldLabel}>
          {node.name}
          {node.hint ? <HintIcon hint={node.hint} /> : null}
          {node.required ? <em className={styles.required}>*</em> : null}
        </span>
        <Text className={missing ? styles.fieldValueMissing : styles.fieldValue} delete={false}>
          {node.type === 'image' && !missing ? (
            <Tag bordered={false} color="geekblue" icon={<PictureOutlined />}>
              附件 {String(value)}
            </Tag>
          ) : (
            renderValue(value, node)
          )}
        </Text>
        {evidence && isBadgeableEvidence(evidence) ? <EvidenceBadge evidence={evidence} /> : null}
        {node.type ? <span className={styles.fieldType}>{node.type}</span> : null}
      </div>
    );
  }

  return null;
}

function SchemaTableBlock({ node, data }: { node: TemplateSchemaTable; data: Record<string, unknown> }) {
  const raw = data[node.key];
  const rows = Array.isArray(raw) ? (raw as Record<string, unknown>[]) : [];

  const columns: ColumnsType<Record<string, unknown>> = node.columns.map((col) => ({
    title: (
      <span>
        {col.name}
        {col.hint ? <HintIcon hint={col.hint} /> : null}
        {col.required ? <em className={styles.required}>*</em> : null}
      </span>
    ),
    dataIndex: col.key,
    key: col.key,
    width: 140,
    render: (value: unknown) => {
      const missing = value === null || value === undefined || value === '';
      return (
        <span className={missing ? styles.cellMissing : styles.cell}>
          {renderValue(value, col)}
        </span>
      );
    },
  }));

  return (
    <div className={styles.tableBlock}>
      <div className={styles.tableHeader}>
        <span className={styles.tableTitle}>{node.name}</span>
        {node.dynamic_rows === false ? null : (
          <Tag bordered={false} color="blue">
            行数随数据动态生成 · 当前 {rows.length} 行
          </Tag>
        )}
      </div>
      {rows.length === 0 ? (
        <div className={styles.tableEmpty}>暂无数据行（保留表头与列结构）</div>
      ) : (
        <Table
          size="small"
          bordered
          columns={columns}
          dataSource={rows.map((row, index) => ({ ...row, __row_key: index }))}
          rowKey="__row_key"
          pagination={false}
          scroll={{ x: 'max-content' }}
        />
      )}
    </div>
  );
}
