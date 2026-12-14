/**
 * 模板 Schema 双向适配器：
 * 后端 canonical 形态为 sections 字典（{schema_version, template_no, title, sections:[{key,title,order,fields,table}]}），
 * 前端编辑器/渲染器节点模型为 {type:'section'|'table'} + 字段 {name,key,type}。
 * 字段词表差异：label↔name、fields↔children、section.table↔table 节点。
 */
import type {
  TemplateSchemaField,
  TemplateSchemaNode,
  TemplateSchemaSection,
  TemplateSchemaTable,
} from '@/types/template';

type Unknown = Record<string, unknown>;

const asRecord = (value: unknown): Unknown => (value && typeof value === 'object' && !Array.isArray(value) ? value as Unknown : {});

const isSectionNode = (node: TemplateSchemaNode): node is TemplateSchemaSection =>
  'type' in node && node.type === 'section';
const isTableNode = (node: TemplateSchemaNode): node is TemplateSchemaTable =>
  'type' in node && node.type === 'table';

/** 后端 sections 字典 → 前端节点数组（章节含字段与表格子节点；表格 key 为 `${section.key}__table`） */
export function nodesFromSectionsSchema(schema: unknown): TemplateSchemaNode[] {
  const record = asRecord(schema);
  const sections = Array.isArray(record.sections) ? record.sections : [];
  return sections.map((raw, index) => {
    const section = asRecord(raw);
    const sectionKey = String(section.key ?? `section_${index + 1}`);
    const children: TemplateSchemaNode[] = [];

    for (const field of Array.isArray(section.fields) ? section.fields : []) {
      const item = asRecord(field);
      children.push({
        name: String(item.label ?? item.name ?? item.key ?? ''),
        key: String(item.key ?? ''),
        type: String(item.type ?? 'string'),
        required: Boolean(item.required),
        ...(item.options ? { options: item.options as string[] } : {}),
        ...(item.hint ? { hint: String(item.hint) } : {}),
        ...(item.placeholder_id != null ? { placeholder_id: Number(item.placeholder_id) } : {}),
        ...(Array.isArray(item.header_path) ? { header_path: item.header_path.map(String) } : {}),
      } as TemplateSchemaField);
    }

    const table = asRecord(section.table);
    if (Object.keys(table).length > 0) {
      const rowRule = asRecord(table.row_rule);
      const columns = (Array.isArray(table.columns) ? table.columns : []).map((col, colIndex) => {
        const item = asRecord(col);
        return {
          name: String(item.label ?? item.name ?? item.key ?? `列${colIndex + 1}`),
          key: String(item.key ?? ''),
          type: String(item.type ?? 'string'),
          required: Boolean(item.required),
          ...(item.options ? { options: item.options as string[] } : {}),
          ...(item.hint ? { hint: String(item.hint) } : {}),
          ...(item.placeholder_id != null ? { placeholder_id: Number(item.placeholder_id) } : {}),
          ...(Array.isArray(item.header_path) ? { header_path: item.header_path.map(String) } : {}),
        } as TemplateSchemaField;
      });
      children.push({
        type: 'table',
        key: `${sectionKey}__table`,
        name: String(section.title ?? sectionKey),
        columns,
        dynamic_rows: rowRule.dynamic !== false,
        ...(rowRule.min_rows != null ? { min_rows: Number(rowRule.min_rows) } : {}),
      } as TemplateSchemaTable);
    }

    return {
      type: 'section',
      key: sectionKey,
      name: String(section.title ?? sectionKey),
      children,
    } as TemplateSchemaSection;
  });
}

interface BuiltSection {
  key: string;
  title: string;
  order: number;
  /** schema 构建时为字段定义数组；filled_data 打包时为 {key: value} 字典 */
  fields?: Unknown[] | Unknown;
  table?: Unknown;
}

/** 节点字段 → 后端字段定义（name→label；保留 xlsx_placeholder 模板增强属性） */
function fieldToBackend(node: TemplateSchemaField): Unknown {
  const field: Unknown = { key: node.key, label: node.name, type: node.type || 'string' };
  if (node.required) field.required = true;
  if (node.options) field.options = node.options;
  if (node.hint) field.hint = node.hint;
  if (node.placeholder_id != null) field.placeholder_id = node.placeholder_id;
  if (node.header_path) field.header_path = node.header_path;
  return field;
}

/** 节点数组 → 后端 sections 字典（保留原 schema 顶层属性；嵌套章节拍平；游离字段/表格包成章节） */
export function sectionsSchemaFromNodes(
  nodes: TemplateSchemaNode[],
  base: unknown,
  fallbackTitle: string,
): Unknown {
  const original = asRecord(base);
  const sections: BuiltSection[] = [];

  const pushSection = (node: TemplateSchemaSection) => {
    const fields: Unknown[] = [];
    let table: Unknown | undefined;
    for (const child of node.children ?? []) {
      if (isSectionNode(child)) {
        pushSection(child); // 嵌套章节拍平（后端 sections 为扁平结构）
      } else if (isTableNode(child)) {
        table = {
          columns: child.columns.map((col) => fieldToBackend(col)),
          row_rule: { dynamic: child.dynamic_rows !== false, min_rows: child.min_rows ?? 1 },
        };
      } else {
        fields.push(fieldToBackend(child));
      }
    }
    sections.push({
      key: node.key,
      title: node.name,
      order: sections.length + 1,
      ...(fields.length > 0 ? { fields } : {}),
      ...(table ? { table } : {}),
    });
  };

  for (const node of nodes) {
    if (isSectionNode(node)) {
      pushSection(node);
    } else if (isTableNode(node)) {
      // 游离表格节点 → 独立章节（保持用户新增内容不丢失）
      pushSection({
        type: 'section',
        key: node.key,
        name: node.name,
        children: [node],
      });
    } else {
      // 游离字段节点 → 独立章节
      const key = node.key || `field_${sections.length + 1}`;
      sections.push({
        key,
        title: node.name || key,
        order: sections.length + 1,
        fields: [fieldToBackend(node)],
      });
    }
  }

  return {
    schema_version: String(original.schema_version ?? '1.0'),
    template_no: String(original.template_no ?? ''),
    title: String(original.title ?? fallbackTitle),
    placeholder: original.placeholder ?? null,
    // xlsx_placeholder 原格式输出依赖这两键，编辑保存必须原样保留
    ...(original.source_xlsx ? { source_xlsx: original.source_xlsx } : {}),
    ...(original.render_mode ? { render_mode: original.render_mode } : {}),
    sections,
  };
}

/** 后端 filled_data（sections 字典）→ 渲染器扁平数据（字段键值 + `${section.key}__table` 行数组） */
export function normalizeFilledData(data: unknown): Record<string, unknown> {
  const record = asRecord(data);
  if (!Array.isArray(record.sections)) return record;
  const flat: Unknown = { ...record };
  for (const raw of record.sections) {
    const section = asRecord(raw);
    const fields = section.fields;
    if (fields && typeof fields === 'object' && !Array.isArray(fields)) {
      Object.assign(flat, fields);
    }
    const table = asRecord(section.table);
    if (Array.isArray(table.rows)) {
      flat[`${String(section.key)}__table`] = table.rows;
    }
  }
  return flat;
}

/** 扁平编辑数据 → 后端 canonical filled_data（sections 字典）。
 * 按 schema sections 原序与字段定义顺序产出（validate_fill 校验键顺序），
 * 表格行取 `${section.key}__table`，顶层 template_no/title/schema_version/placeholder 沿用 schema。 */
export function packFilledData(flat: Record<string, unknown>, schema: unknown): Unknown {
  const record = asRecord(schema);
  const sectionsIn = Array.isArray(record.sections) ? record.sections : [];
  const sections: BuiltSection[] = sectionsIn.map((raw, index) => {
    const section = asRecord(raw);
    const sectionKey = String(section.key ?? `section_${index + 1}`);
    const packed: BuiltSection = {
      key: sectionKey,
      title: String(section.title ?? sectionKey),
      order: Number(section.order ?? index + 1),
    };

    const fieldDefs = Array.isArray(section.fields) ? section.fields : [];
    if (fieldDefs.length > 0) {
      const fields: Unknown = {};
      for (const fieldRaw of fieldDefs) {
        const item = asRecord(fieldRaw);
        const key = String(item.key ?? '');
        if (key && key in flat) fields[key] = flat[key] ?? null;
      }
      packed.fields = fields;
    }

    const tableDef = asRecord(section.table);
    if (Object.keys(tableDef).length > 0) {
      const rows = Array.isArray(flat[`${sectionKey}__table`])
        ? (flat[`${sectionKey}__table`] as unknown[]).map((row) => asRecord(row))
        : [];
      const rowRule = asRecord(tableDef.row_rule);
      packed.table = {
        columns: Array.isArray(tableDef.columns) ? tableDef.columns : [],
        rows,
        row_count: rows.length,
        dynamic: rowRule.dynamic !== false,
      };
    }
    return packed;
  });

  return {
    schema_version: String(record.schema_version ?? '1.0'),
    template_no: String(record.template_no ?? ''),
    title: String(record.title ?? ''),
    placeholder: record.placeholder ?? null,
    sections,
  };
}
