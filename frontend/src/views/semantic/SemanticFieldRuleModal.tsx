/** 字段填写规则新建 / 编辑弹窗（SC-09 / SC-10；template_id 由父级传入） */
import { useEffect } from 'react';
import { Form, Input, Modal, Select, message } from 'antd';
import { createSemanticFieldRule, updateSemanticFieldRule } from '@/api/semantic';
import { notifyError } from '@/api/http';
import type { SemanticFieldRule, SemanticStatus } from '@/types/semantic';
import { SEMANTIC_STATUS_TEXT } from '@/utils/constants';

export interface SemanticFieldRuleModalProps {
  open: boolean;
  templateId: string;
  /** 编辑目标；null 表示新建 */
  editing: SemanticFieldRule | null;
  onClose: () => void;
  onSaved: () => void;
}

interface RuleFormValues {
  field_key: string;
  field_label: string;
  rule_text: string;
  examples?: string;
  unit?: string;
  match_terms?: string[];
  status: SemanticStatus;
}

const STATUS_OPTIONS = Object.entries(SEMANTIC_STATUS_TEXT).map(([value, label]) => ({
  value,
  label,
}));

export default function SemanticFieldRuleModal({
  open,
  templateId,
  editing,
  onClose,
  onSaved,
}: SemanticFieldRuleModalProps) {
  const [form] = Form.useForm<RuleFormValues>();

  useEffect(() => {
    if (open) {
      form.setFieldsValue({
        field_key: editing?.field_key ?? '',
        field_label: editing?.field_label ?? '',
        rule_text: editing?.rule_text ?? '',
        examples: editing?.examples ?? '',
        unit: editing?.unit ?? '',
        match_terms: editing?.match_terms ?? [],
        status: editing?.status ?? 'draft',
      });
    }
  }, [open, editing, form]);

  const handleOk = () => {
    form
      .validateFields()
      .then(async (values: RuleFormValues) => {
        try {
          if (editing) {
            await updateSemanticFieldRule(editing.rule_id, values);
            message.success('字段规则已更新');
          } else {
            await createSemanticFieldRule({ ...values, template_id: templateId });
            message.success('字段规则已创建');
          }
          onSaved();
        } catch (error) {
          notifyError(error);
        }
      })
      .catch(() => undefined);
  };

  return (
    <Modal
      title={editing ? '编辑字段规则' : '新建字段规则'}
      open={open}
      onOk={handleOk}
      onCancel={onClose}
      okText="保存"
      cancelText="取消"
      destroyOnClose
      maskClosable={false}
    >
      <Form form={form} layout="vertical" preserve={false}>
        <Form.Item
          name="field_key"
          label="字段 Key（field_key）"
          rules={[{ required: true, message: '请输入模板 Schema 中的字段 key' }]}
          extra="同一模板内 field_key 唯一，重复保存返回 40901"
        >
          <Input placeholder="模板 Schema 字段 key" maxLength={100} />
        </Form.Item>
        <Form.Item
          name="field_label"
          label="字段名称（field_label）"
          rules={[{ required: true, message: '请输入字段名称' }]}
        >
          <Input placeholder="模板中展示的字段名" maxLength={200} />
        </Form.Item>
        <Form.Item
          name="rule_text"
          label="填写规则（rule_text）"
          rules={[{ required: true, message: '请输入填写规则' }]}
        >
          <Input.TextArea rows={3} placeholder="如：填写用人单位全称，与营业执照一致" maxLength={1000} />
        </Form.Item>
        <Form.Item name="examples" label="示例（examples）">
          <Input.TextArea rows={2} placeholder="如：某某化工有限公司（多个示例用；分隔）" maxLength={500} />
        </Form.Item>
        <Form.Item name="unit" label="单位（unit）">
          <Input placeholder="如：mg/m3、人、%" maxLength={50} />
        </Form.Item>
        <Form.Item
          name="match_terms"
          label="匹配别名（match_terms）"
          extra="额外精确匹配别名：资料中出现即视为命中该字段"
        >
          <Select mode="tags" tokenSeparators={[',']} placeholder="输入后回车确认，可多个" open={false} />
        </Form.Item>
        <Form.Item name="status" label="状态">
          <Select options={STATUS_OPTIONS} />
        </Form.Item>
      </Form>
    </Modal>
  );
}
