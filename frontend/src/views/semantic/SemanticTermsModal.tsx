/** 领域语义条目新建 / 编辑弹窗（SC-02 / SC-03；编辑保存后 embedded_at 由后端置空待重新嵌入） */
import { useEffect } from 'react';
import { Form, Input, Modal, Select, message } from 'antd';
import { createSemanticTerm, updateSemanticTerm } from '@/api/semantic';
import { notifyError } from '@/api/http';
import type { SemanticDomain, SemanticTerm } from '@/types/semantic';
import { SEMANTIC_DOMAIN_TEXT } from '@/utils/constants';

export interface SemanticTermsModalProps {
  open: boolean;
  /** 编辑目标；null 表示新建 */
  editing: SemanticTerm | null;
  onClose: () => void;
  onSaved: () => void;
}

interface TermFormValues {
  domain: SemanticDomain;
  term: string;
  aliases?: string[];
  definition: string;
  usage_note?: string;
}

const DOMAIN_OPTIONS = Object.entries(SEMANTIC_DOMAIN_TEXT).map(([value, label]) => ({
  value,
  label,
}));

export default function SemanticTermsModal({
  open,
  editing,
  onClose,
  onSaved,
}: SemanticTermsModalProps) {
  const [form] = Form.useForm<TermFormValues>();

  useEffect(() => {
    if (open) {
      form.setFieldsValue({
        domain: editing?.domain ?? 'occupational_hygiene',
        term: editing?.term ?? '',
        aliases: editing?.aliases ?? [],
        definition: editing?.definition ?? '',
        usage_note: editing?.usage_note ?? '',
      });
    }
  }, [open, editing, form]);

  const handleOk = () => {
    form
      .validateFields()
      .then(async (values: TermFormValues) => {
        try {
          if (editing) {
            await updateSemanticTerm(editing.term_id, values);
            message.success('语义条目已更新，嵌入状态已重置（待重新嵌入）');
          } else {
            await createSemanticTerm(values);
            message.success('语义条目已创建');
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
      title={editing ? '编辑语义条目' : '新建语义条目'}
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
          name="domain"
          label="领域"
          rules={[{ required: true, message: '请选择领域' }]}
        >
          <Select options={DOMAIN_OPTIONS} placeholder="选择领域" />
        </Form.Item>
        <Form.Item
          name="term"
          label="术语"
          rules={[{ required: true, message: '请输入术语' }]}
          extra="同一领域内术语唯一，重复保存返回 40901"
        >
          <Input placeholder="如：C_TWA" maxLength={100} />
        </Form.Item>
        <Form.Item name="aliases" label="别名">
          <Select mode="tags" tokenSeparators={[',']} placeholder="输入后回车确认，可多个" open={false} />
        </Form.Item>
        <Form.Item
          name="definition"
          label="定义"
          rules={[{ required: true, message: '请输入定义' }]}
        >
          <Input.TextArea rows={3} placeholder="术语的专业定义" maxLength={1000} />
        </Form.Item>
        <Form.Item name="usage_note" label="用途说明">
          <Input.TextArea rows={2} placeholder="说明该术语在填报 / 生成中的用途（可选）" maxLength={500} />
        </Form.Item>
      </Form>
    </Modal>
  );
}
